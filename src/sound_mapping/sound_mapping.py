#!/usr/bin/env python3
"""Preview sound and map pose, record timestamped samples, or export an RGB PLY."""

import array
import csv
from datetime import datetime
import itertools
import math
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import wave

RATE = 16000
WINDOW_FRAMES = RATE // 10
WINDOW_BYTES = WINDOW_FRAMES * 8
FIELDS = ("unix_s", "x", "y", "z", "dbfs", "bearing_board_rad", "bearing_map_rad")


def audio_command(device):
    return ["arecord", "-q", "-D", device, "-t", "raw", "-f", "S32_LE",
            "-r", str(RATE), "-c", "2", "--period-time=25000", "--buffer-time=100000"]


def level(data):
    samples = array.array("i", data)
    if sys.byteorder != "little":
        samples.byteswap()
    power = sum(value * value for value in samples) / len(samples) / (2**31)**2
    return 10 * math.log10(max(power, 1e-12))


def test_audio(device):
    result = subprocess.run(audio_command(device) + ["-d", "1"],
                            capture_output=True, check=True, timeout=8)
    if len(result.stdout) != 8 * RATE:
        raise RuntimeError("Audio device did not return one full second of stereo PCM")
    print(f"{device}: 16 kHz, stereo S32_LE, {level(result.stdout):.1f} dBFS")


def read_base_vertices(path):
    if path is None:
        yield 0
        return
    with open(path, encoding="ascii") as stream:
        if stream.readline().strip() != "ply":
            raise ValueError("Expected a PLY file")
        if stream.readline().strip() != "format ascii 1.0":
            raise ValueError("Export the RTAB-Map base with --cloud --ascii")
        properties, count, element = [], None, None
        for line in stream:
            pieces = line.split()
            if pieces[:1] == ["element"]:
                element, size = pieces[1], int(pieces[2])
                if count is None:
                    if element != "vertex":
                        raise ValueError("PLY must start with vertex data")
                    count = size
                elif element != "camera" and size:
                    raise ValueError("Expected an RTAB-Map point cloud without mesh faces")
            elif element == "vertex" and pieces[:1] == ["property"]:
                properties.append(pieces[-1])
            elif pieces == ["end_header"]:
                break
        else:
            raise ValueError("PLY header is incomplete")
        if count is None:
            raise ValueError("PLY vertex count missing")
        indexes = [properties.index(name) for name in ("x", "y", "z", "red", "green", "blue")]
        yield count
        for _ in range(count):
            values = stream.readline().split()
            if len(values) != len(properties):
                raise ValueError("Truncated or invalid PLY vertex data")
            yield tuple(values[index] for index in indexes)


def export_ply(csv_path, output, base=None):
    import colorsys
    with open(csv_path, newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError("No map-aligned sound samples")
    if Path(output).exists():
        raise FileExistsError(output)
    background = read_base_vertices(base)
    base_count = next(background)
    vertices = []
    for row in rows:
        x, y, z, db = (float(row[key]) for key in ("x", "y", "z", "dbfs"))
        ratio = max(0.0, min(1.0, (db + 50) / 40))
        rgb = tuple(round(v * 255) for v in colorsys.hls_to_rgb(.625 * (1-ratio), .48, .86))
        vertices.append((x, y, z, *rgb))
        if not row["bearing_map_rad"]:
            continue
        bearing = float(row["bearing_map_rad"])
        u, v = math.cos(bearing), math.sin(bearing)
        for step in range(1, 11):
            distance = .025 * step
            vertices.append((x + distance*u, y + distance*v, z, *rgb))
        for side, step in itertools.product((-1, 1), range(1, 5)):
            back, width = step * .012, side * step * .008
            vertices.append((x + (.25-back)*u - width*v,
                             y + (.25-back)*v + width*u, z, *rgb))
    with open(output, "x") as stream:
        stream.write(f"ply\nformat ascii 1.0\nelement vertex {base_count + len(vertices)}\n")
        stream.write("property float x\nproperty float y\nproperty float z\n"
                     "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
        for point in itertools.chain(background, vertices):
            stream.write(" ".join(map(str, point)) + "\n")


def run_ros():
    import rclpy
    from geometry_msgs.msg import PoseStamped
    from rclpy.node import Node
    from rclpy.time import Time
    from std_srvs.srv import SetBool
    from tf2_ros import Buffer, TransformException, TransformListener

    class Mapper(Node):
        def __init__(self):
            super().__init__("sound_mapping")
            defaults = {
                "device": "hw:CARD=B16k,DEV=0", "frame": "map", "body": "base_link",
                "output_dir": "/root/ros2_ws/maps/sound", "bridge_tool": "",
                "serial_port": "/dev/ttyACM0", "bearing_offset_deg": 0.0,
                "bearing_sign": 1, "bearing_calibrated": False,
            }
            for name, value in defaults.items():
                self.declare_parameter(name, value)
            self.params = {key: self.get_parameter(key).value for key in defaults}
            if self.params["bearing_sign"] not in (-1, 1):
                raise ValueError("bearing_sign must be 1 or -1")
            self.buffer = Buffer()
            self.listener = TransformListener(self.buffer, self)
            self.pub = self.create_publisher(PoseStamped, "~/pose", 10)
            self.service = self.create_service(SetBool, "~/record", self.record)
            self.samples = queue.Queue(maxsize=3)
            self.stop = threading.Event()
            self.audio = self.wav = self.csv_file = self.folder = None
            self.bearing = (0., None)
            self.last_audio = 0.
            self.last_pose = None
            self.next_probe = self.next_log = 0.
            self.create_timer(.10, self.update)
            if self.params["bridge_tool"]:
                threading.Thread(target=self.read_bearing, daemon=True).start()

        def read_bearing(self):
            command = [sys.executable, self.params["bridge_tool"], "--port",
                       self.params["serial_port"], "AUDIO_MGR_SELECTED_AZIMUTHS"]
            while not self.stop.is_set():
                try:
                    result = subprocess.run(command, capture_output=True, text=True, timeout=2)
                    match = re.search(r"AZIMUTHS:\s*\(([^,]+),", result.stdout)
                    angle = float(match[1]) if match else math.nan
                    self.bearing = (time.time(), angle if math.isfinite(angle) else None)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    self.bearing = (0., None)
                self.stop.wait(.25)

        def read_audio(self, process):
            while not self.stop.is_set():
                data = process.stdout.read(WINDOW_BYTES)
                if len(data) != WINDOW_BYTES:
                    break
                sample = (time.time() - .05, data, level(data))
                try:
                    self.samples.put(sample, timeout=.15)
                except queue.Full:
                    break
            if process.poll() is None:
                process.terminate()

        def finish_recording(self):
            if self.wav:
                self.wav.close()
                self.csv_file.close()
                self.wav = self.csv_file = None

        def record(self, request, response):
            if not request.data:
                self.finish_recording()
                response.success, response.message = True, str(self.folder or "Idle")
                return response
            if self.wav:
                response.success, response.message = True, str(self.folder)
                return response
            if self.last_pose is None or time.time() - self.last_audio > 1:
                response.message = "Waiting for both fresh map pose and audio"
                return response
            self.folder = Path(self.params["output_dir"]) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            self.folder.mkdir(parents=True)
            self.csv_file = (self.folder / "samples.csv").open("x", newline="", buffering=1)
            self.csv = csv.writer(self.csv_file)
            self.csv.writerow(FIELDS)
            self.wav = wave.open(str(self.folder / "audio.wav"), "wb")
            self.wav.setparams((2, 4, RATE, 0, "NONE", "not compressed"))
            response.success, response.message = True, str(self.folder)
            return response

        def update(self):
            now = time.time()
            if (self.audio is None or self.audio.poll() is not None) and now >= self.next_probe:
                self.next_probe = now + 3
                try:
                    self.audio = subprocess.Popen(audio_command(self.params["device"]),
                                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    threading.Thread(target=self.read_audio, args=(self.audio,), daemon=True).start()
                except OSError as error:
                    self.get_logger().warning(f"Cannot start ALSA capture: {error}", throttle_duration_sec=10.)
            try:
                transform = self.buffer.lookup_transform(self.params["frame"], self.params["body"], Time())
                stamp = Time.from_msg(transform.header.stamp).nanoseconds / 1e9
                self.last_pose = transform if stamp == 0 or abs(now-stamp) < 1.5 else None
            except TransformException:
                self.last_pose = None
            if self.last_pose:
                pose = PoseStamped()
                pose.header = self.last_pose.header
                pos = self.last_pose.transform.translation
                pose.pose.position.x, pose.pose.position.y, pose.pose.position.z = pos.x, pos.y, pos.z
                pose.pose.orientation = self.last_pose.transform.rotation
                self.pub.publish(pose)
            db = None
            while True:
                try:
                    timestamp, data, db = self.samples.get_nowait()
                except queue.Empty:
                    break
                self.last_audio = now
                if not self.wav:
                    continue
                self.wav.writeframesraw(data)
                if not self.last_pose:
                    continue
                pos = self.last_pose.transform.translation
                rotation = self.last_pose.transform.rotation
                bearing_stamp, angle = self.bearing
                board = angle if angle is not None and abs(timestamp-bearing_stamp) < .4 else None
                map_angle = None
                if board is not None and self.params["bearing_calibrated"]:
                    yaw = math.atan2(2*(rotation.w*rotation.z + rotation.x*rotation.y),
                                     1-2*(rotation.y**2 + rotation.z**2))
                    map_angle = yaw + math.radians(self.params["bearing_offset_deg"]) + self.params["bearing_sign"]*board
                self.csv.writerow((timestamp, pos.x, pos.y, pos.z, round(db, 3), board, map_angle))
            if now >= self.next_log:
                self.next_log = now + 2
                pose_text = "waiting for map pose"
                if self.last_pose:
                    pos = self.last_pose.transform.translation
                    pose_text = f"X={pos.x:.3f} m  Y={pos.y:.3f} m"
                audio_text = "audio ready" if now-self.last_audio < 1 else "waiting for audio"
                self.get_logger().info(f"{pose_text}  |  {audio_text}")

        def close(self):
            self.stop.set()
            if self.audio and self.audio.poll() is None:
                self.audio.terminate()
            self.finish_recording()

    rclpy.init()
    node = Mapper()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--check-audio"]:
        test_audio(sys.argv[2] if len(sys.argv) > 2 else "hw:CARD=B16k,DEV=0")
    elif sys.argv[1:2] == ["--export-ply"] and len(sys.argv) in (4, 5):
        export_ply(*sys.argv[2:])
    else:
        run_ros()
