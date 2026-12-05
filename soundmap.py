#!/usr/bin/env python3
"""Offline 3D localization of one stationary source from stop-and-record observations."""

import argparse
import array
import csv
import itertools
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import wave

RATE = 16000
PAIRS = list(itertools.combinations(range(4), 2))
FIELDS = ["wav", "tx", "ty", "tz", "qx", "qy", "qz", "qw"]


def rotate(point, quaternion):
    x, y, z, w = quaternion
    norm = math.hypot(x, y, z, w)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("Invalid quaternion")
    x, y, z, w = (v / norm for v in quaternion)
    a, b, c = point
    u, v, s = 2 * (y*c - z*b), 2 * (z*a - x*c), 2 * (x*b - y*a)
    return a + w*u + y*s - z*v, b + w*v + z*u - x*s, c + w*s + x*v - y*u


def transform(point, pose):
    return tuple(a + b for a, b in zip(rotate(point, pose[3:]), pose[:3]))


def capture(args):
    wav = Path(args.wav)
    if wav.exists():
        raise ValueError(f"File already exists: {wav}")
    if args.seconds < 1:
        raise ValueError("Recording duration must be at least 1 second")
    subprocess.run(
        ["arecord", "-D", args.device, "-t", "wav", "-f", "S16_LE",
         "-r", str(RATE), "-c", "6", "-d", str(args.seconds), str(wav)],
        check=True,
    )


def add_pose(args):
    manifest = Path(args.manifest).resolve()
    wav = Path(args.wav).resolve(strict=True)
    if not math.isfinite(args.time):
        raise ValueError("Timestamp must be finite")
    with open(args.trajectory) as stream:
        rows = []
        for line in stream:
            line = line.partition("#")[0].strip()
            if line:
                values = tuple(map(float, line.split()))
                if len(values) != 8 or not all(map(math.isfinite, values)):
                    raise ValueError("Expected finite TUM rows: time tx ty tz qx qy qz qw")
                rows.append(values)
    if not rows:
        raise ValueError("Trajectory is empty")
    match = min(rows, key=lambda row: abs(row[0] - args.time))
    if abs(match[0] - args.time) > 0.2:
        raise ValueError("No pose within 0.2 s of the requested trajectory timestamp")
    existing = manifest.exists() and manifest.stat().st_size > 0
    if existing:
        with manifest.open(newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != FIELDS:
                raise ValueError(f"Unexpected manifest header in {manifest}")
            if any((manifest.parent / row["wav"]).resolve() == wav for row in reader):
                raise ValueError(f"Recording already present: {wav}")
    with manifest.open("a", newline="") as stream:
        writer = csv.writer(stream)
        if not existing:
            writer.writerow(FIELDS)
        writer.writerow([str(wav), *match[1:]])
    print(f"Added {wav.name} at trajectory time {match[0]:.6f}")


def read_correlations(path, channels, lag):
    size = 1024
    sums = [[0.0] * (2 * lag + 1) for _ in PAIRS]
    used = 0
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (6, 2, RATE):
            raise ValueError(f"{path}: expected six-channel 16 kHz signed 16-bit PCM")
        while chunk := wav.readframes(size):
            if len(chunk) != size * 12:
                break
            samples = array.array("h", chunk)
            if sys.byteorder != "little":
                samples.byteswap()
            raw = [samples[ch::6] for ch in channels]
            # First difference removes DC and reduces the influence of low frequencies.
            signals = [[b - a for a, b in zip(values, values[1:])] for values in raw]
            energy = [sum(v*v for v in signal) for signal in signals]
            if min(energy) < size * 4:
                continue
            for (i, j), total in zip(PAIRS, sums):
                left = signals[i][lag:-lag]
                scale = math.sqrt(energy[i] * energy[j])
                for index, delta in enumerate(range(-lag, lag + 1)):
                    # If mic i is farther away, sample i at a later index.
                    right = signals[j][lag-delta:len(signals[j])-lag-delta]
                    total[index] += sum(a*b for a, b in zip(left, right)) / scale
            used += 1
    if used == 0:
        raise ValueError(f"{path}: no usable audio windows")
    return [[value / used for value in total] for total in sums]


def axis(lo, hi, step):
    return [lo + k*step for k in range(math.floor((hi - lo)/step + 1e-9) + 1)]


def solve(args):
    geometry = json.loads(Path(args.geometry).read_text())
    microphones = geometry["microphones_camera_m"]
    channels = geometry["raw_channels_zero_based"]
    if len(microphones) != 4 or any(len(mic) != 3 for mic in microphones):
        raise ValueError("Provide four XYZ microphone coordinates in camera frame")
    if not all(math.isfinite(v) for mic in microphones for v in mic):
        raise ValueError("Microphone coordinates must be finite")
    if len(channels) != 4 or len(set(channels)) != 4 or any(
        type(ch) is not int or not 0 <= ch < 6 for ch in channels
    ):
        raise ValueError("Provide four distinct zero-based WAV channel indices")
    if not math.isfinite(args.speed) or args.speed <= 0:
        raise ValueError("Speed of sound must be positive")
    lag = math.ceil(RATE * max(math.dist(microphones[i], microphones[j])
                              for i, j in PAIRS) / args.speed) + 1
    if lag >= 128 or len({tuple(mic) for mic in microphones}) != 4:
        raise ValueError("Check the microphone coordinates and units (metres)")
    if not math.isfinite(args.step) or args.step <= 0:
        raise ValueError("Grid step must be positive")
    if any(not math.isfinite(v) for v in args.bounds):
        raise ValueError("Grid bounds must be finite")
    bounds = list(zip(args.bounds[::2], args.bounds[1::2]))
    if any(hi < lo for lo, hi in bounds):
        raise ValueError("Grid maxima must be at least the minima")
    count = math.prod(math.floor((hi-lo)/args.step + 1e-9) + 1 for lo, hi in bounds)
    if count > 500_000:
        raise ValueError("Grid exceeds 500,000 points. Increase --step or shrink --bounds")
    manifest = Path(args.manifest)
    observations = []
    with manifest.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"Expected CSV header: {','.join(FIELDS)}")
        for row in reader:
            pose = [float(row[key]) for key in FIELDS[1:]]
            if not all(map(math.isfinite, pose)):
                raise ValueError("Pose values must be finite")
            positions = [transform(mic, pose) for mic in microphones]
            path = manifest.parent / row["wav"]
            observations.append((positions, read_correlations(path, channels, lag)))
            print(f"Loaded {path.name}", file=sys.stderr)
    if len(observations) < 3:
        raise ValueError("Collect at least three observations")
    if len({tuple(positions[0]) for positions, _ in observations}) < 2:
        raise ValueError("Observations need a translation baseline")
    results = []
    for point in itertools.product(*(axis(lo, hi, args.step) for lo, hi in bounds)):
        score = 0.0
        for positions, correlations in observations:
            distances = [math.dist(point, mic) for mic in positions]
            for (i, j), correlation in zip(PAIRS, correlations):
                index = lag + (distances[i] - distances[j]) * RATE / args.speed
                lower = math.floor(index)
                fraction = index - lower
                score += correlation[lower] * (1 - fraction) + correlation[lower+1] * fraction
        results.append((point, score / (len(PAIRS) * len(observations))))
    best, maximum = max(results, key=lambda item: item[1])
    minimum = min(score for _, score in results)
    path = Path(args.output)
    with path.open("w") as stream:
        stream.write(f"ply\nformat ascii 1.0\nelement vertex {len(results)}\n")
        stream.write("property float x\nproperty float y\nproperty float z\n")
        stream.write("property uchar red\nproperty uchar green\nproperty uchar blue\n")
        stream.write("property float score\nend_header\n")
        for (x, y, z), score in results:
            ratio = (score-minimum)/(maximum-minimum) if maximum > minimum else 0
            stream.write(f"{x:.6f} {y:.6f} {z:.6f} {round(255*ratio)} 0 "
                         f"{round(255*(1-ratio))} {score:.8f}\n")
    print(json.dumps({"xyz_m": best, "score": maximum, "grid_points": count,
                      "peak_on_boundary": any(
                          math.isclose(v, lo, abs_tol=1e-9)
                          or hi - v < args.step - 1e-9
                          or math.isclose(v, hi, abs_tol=1e-9)
                          for v, (lo, hi) in zip(best, bounds)),
                      "output": str(path)}, ensure_ascii=False))


def demo(args):
    directory = Path(args.directory)
    directory.mkdir(parents=True, exist_ok=False)
    microphones = [[.025, 0, 0], [0, .025, 0], [-.025, 0, 0], [0, -.025, 0]]
    target = (1.4, 1.0, 1.2)
    poses = [(0, 0, .6, 0, 0, 0, 1), (1.3, 0, .9, 0, 0, 0, 1),
             (0, 1.7, 1.4, .3826834, 0, 0, .9238795),
             (2.2, 1.8, .5, 0, 0, .3826834, .9238795)]
    (directory / "geometry.json").write_text(json.dumps({
        "microphones_camera_m": microphones, "raw_channels_zero_based": [2, 3, 4, 5]
    }, indent=2))
    with (directory / "poses.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for number, pose in enumerate(poses, start=1):
            filename = f"stop{number}.wav"
            writer.writerow([filename, *pose])
            rng = random.Random(number)
            # Band-limited random-phase waveform evaluated at fractionally delayed times.
            tones = [(2*math.pi*f/RATE, rng.uniform(0, 2*math.pi))
                     for f in range(450, 3600, 115)]
            delays = [math.dist(target, transform(mic, pose)) * RATE / 343
                      for mic in microphones]
            frames = array.array("h")
            for n in range(4096):
                frames.extend((0, 0))
                for delay in delays:
                    frames.append(round(500 * sum(math.sin(omega*(n-delay)+phase)
                                                  for omega, phase in tones)))
            if sys.byteorder != "little":
                frames.byteswap()
            with wave.open(str(directory / filename), "wb") as wav:
                wav.setparams((6, 2, RATE, 0, "NONE", "not compressed"))
                wav.writeframes(frames.tobytes())
    print(f"Demo target XYZ (m): {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("record", help="Capture a WAV via ALSA")
    command.add_argument("device")
    command.add_argument("wav")
    command.add_argument("--seconds", type=int, default=3)
    command.set_defaults(run=capture)
    command = commands.add_parser("add-pose", help="Add a stationary WAV and its TUM pose")
    command.add_argument("manifest")
    command.add_argument("wav")
    command.add_argument("trajectory")
    command.add_argument("time", type=float)
    command.set_defaults(run=add_pose)
    command = commands.add_parser("solve", help="Write a scored 3D grid to a PLY file")
    command.add_argument("manifest")
    command.add_argument("geometry")
    command.add_argument("output")
    command.add_argument("--bounds", nargs=6, type=float, required=True,
                         metavar=("XMIN", "XMAX", "YMIN", "YMAX", "ZMIN", "ZMAX"))
    command.add_argument("--step", type=float, default=.1)
    command.add_argument("--speed", type=float, default=343)
    command.set_defaults(run=solve)
    command = commands.add_parser("demo", help="Generate a synthetic four-stop experiment")
    command.add_argument("directory")
    command.set_defaults(run=demo)
    args = parser.parse_args()
    try:
        args.run(args)
    except (OSError, ValueError, KeyError, TypeError, wave.Error, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
