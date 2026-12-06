"""Colour the 3D map by temperature (or humidity) and save it as a PLY.

    ros2 run temperature_humidity export_temperature_ply --csv maps/environment/<csv>
    ros2 run temperature_humidity export_temperature_ply --csv ... --color_by humidity

--color_by: temperature (C), humidity (relative, %), or absolute_humidity (g/m3 of water
vapour, from temperature and relative humidity; unlike relative humidity it doesn't change
when the air only warms up or cools down).

1. Readings are averaged per --bin floor cell, which smooths sensor noise and keeps the
   next step fast at 10 readings a second.
2. rtabmap-export builds the 3D point cloud of the map database (default maps/203.db).
3. Every map point gets the temperature and humidity of the cells near it, weighted by
   inverse distance along the floor (x, y). Points with no reading within --radius are grey.
4. Each cell is also drawn as a small column at the spot where it was measured.

The output has red/green/blue (blue = lowest reading, red = highest) plus all three values
per point, so CloudCompare or MeshLab can also show them as scalar fields.
The CSV must come from a run localized on the same database, or the frames won't line up.
"""
import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

MAPS = Path('/root/ros2_ws/maps')
NO_READING_RGB = (110, 110, 110)
# blue -> cyan -> green -> yellow -> red
COLORMAP = np.array([[0, 0, 255], [0, 255, 255], [0, 255, 0], [255, 255, 0], [255, 0, 0]],
                    dtype=np.float32)
# Per-point values after x, y, z: (PLY property name, unit). Readings carry them in this order
# from column 3 on.
FIELDS = [('temperature', 'C'), ('humidity', '%'), ('absolute_humidity', 'g/m3')]
PLY_TYPES = {'char': 'i1', 'uchar': 'u1', 'short': 'i2', 'ushort': 'u2', 'int': 'i4',
             'uint': 'u4', 'float': 'f4', 'double': 'f8'}


def export_cloud(db, voxel, max_range, workdir):
    """Run rtabmap-export on a copy of the database and return the PLY path."""
    copy = Path(workdir) / 'map.db'   # rtabmap may have the original open
    shutil.copyfile(db, copy)
    cmd = ['rtabmap-export', '--cloud', '--voxel', str(voxel), '--max_range', str(max_range),
           '--output_dir', workdir, '--output', 'map', str(copy)]
    print(f'[export] building the 3D cloud of {db} ...')
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ply = Path(workdir) / 'map_cloud.ply'
    if result.returncode != 0 or not ply.exists():
        sys.exit(f'[export] rtabmap-export failed:\n{result.stdout[-2000:]}')
    return ply


def read_ply_vertices(path):
    """Read x, y, z and red, green, blue of a binary little-endian PLY's vertices."""
    with open(path, 'rb') as f:
        if f.readline().strip() != b'ply':
            sys.exit(f'[export] {path} is not a PLY file')
        fields, count, in_vertex = [], 0, False
        while True:
            words = f.readline().decode().split()
            if words[0] == 'format' and words[1] != 'binary_little_endian':
                sys.exit(f'[export] unsupported PLY format {words[1]}')
            elif words[0] == 'element':
                in_vertex = words[1] == 'vertex'
                if in_vertex:
                    count = int(words[2])
            elif words[0] == 'property' and in_vertex:
                fields.append((words[2], '<' + PLY_TYPES[words[1]]))
            elif words[0] == 'end_header':
                break
        # The vertex element comes first, right after the header.
        v = np.fromfile(f, dtype=np.dtype(fields), count=count)
    xyz = np.stack([v['x'], v['y'], v['z']], axis=1).astype(np.float32)
    return xyz


def absolute_humidity(temp_c, rh_percent):
    """Water vapour in g/m3 from temperature and relative humidity (Magnus formula)."""
    saturation_hpa = 6.112 * np.exp(17.67 * temp_c / (temp_c + 243.5))
    return 216.74 * saturation_hpa * rh_percent / 100.0 / (273.15 + temp_c)


def read_readings(paths):
    """x, y, z, then the FIELDS values, one row per reading."""
    rows = []
    for path in paths:
        with open(path, newline='') as f:
            for row in csv.DictReader(f):
                rows.append([float(row['x_m']), float(row['y_m']), float(row['z_m']),
                             float(row['temperature_C']), float(row['humidity_percent'])])
    if not rows:
        sys.exit('[export] no readings in ' + ', '.join(map(str, paths)))
    rows = np.array(rows, dtype=np.float32)
    return np.column_stack([rows, absolute_humidity(rows[:, 3], rows[:, 4])])


def bin_readings(readings, size):
    """Average the readings that fall in the same size x size floor cell."""
    cells = np.floor(readings[:, :2] / size).astype(np.int64)
    _, cell_of, counts = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
    cell_of = cell_of.ravel()
    sums = np.zeros((len(counts), readings.shape[1]), dtype=np.float64)
    np.add.at(sums, cell_of, readings)
    return (sums / counts[:, None]).astype(np.float32)


def interpolate(points_xy, readings, radius, power):
    """Inverse-distance weighted FIELDS values; NaN where nothing is within radius."""
    sx, sy, values = readings[:, 0], readings[:, 1], readings[:, 3:]
    out = np.full((len(points_xy), values.shape[1]), np.nan, dtype=np.float32)
    chunk = max(1000, 2_000_000 // len(readings))   # ~8 MB per points x readings array
    for start in range(0, len(points_xy), chunk):
        p = points_xy[start:start + chunk]
        d = np.hypot(p[:, 0, None] - sx[None, :], p[:, 1, None] - sy[None, :])
        w = np.where(d <= radius, 1.0 / np.maximum(d, 0.05) ** power, 0.0)
        total = w.sum(axis=1)
        has = total > 0
        out[start:start + chunk][has] = (w[has] @ values) / total[has, None]
    return out


def colorize(temps, tmin, tmax):
    rgb = np.empty((len(temps), 3), dtype=np.uint8)
    rgb[:] = NO_READING_RGB
    known = ~np.isnan(temps)
    t = np.clip((temps[known] - tmin) / max(tmax - tmin, 1e-6), 0.0, 1.0)
    stops = np.linspace(0.0, 1.0, len(COLORMAP))
    for c in range(3):
        rgb[known, c] = np.interp(t, stops, COLORMAP[:, c]).astype(np.uint8)
    return rgb


def reading_columns(readings, height=0.3, step=0.015, width=0.015):
    """A small vertical column of points at each reading, for seeing where it was taken."""
    offsets = np.arange(-width, width + 1e-6, step)
    ring = np.array([[dx, dy] for dx in offsets for dy in offsets], dtype=np.float32)
    zs = np.arange(0.0, height + 1e-6, step, dtype=np.float32)
    shape = np.array([[dx, dy, dz] for dz in zs for dx, dy in ring], dtype=np.float32)
    xyz = (readings[:, None, :3] + shape[None, :, :]).reshape(-1, 3)
    values = np.repeat(readings[:, 3:], len(shape), axis=0)
    return xyz, values


def write_ply(path, xyz, rgb, values):
    dtype = np.dtype([('x', '<f4'), ('y', '<f4'), ('z', '<f4'),
                      ('red', 'u1'), ('green', 'u1'), ('blue', 'u1')]
                     + [(name, '<f4') for name, _ in FIELDS])
    v = np.empty(len(xyz), dtype=dtype)
    v['x'], v['y'], v['z'] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    v['red'], v['green'], v['blue'] = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    for i, (name, _) in enumerate(FIELDS):
        v[name] = values[:, i]
    units = ', '.join(f'{name} in {unit}' for name, unit in FIELDS)
    header = '\n'.join([
        'ply', 'format binary_little_endian 1.0',
        f'comment {units}; NaN where no reading was within range',
        f'element vertex {len(v)}',
        'property float x', 'property float y', 'property float z',
        'property uchar red', 'property uchar green', 'property uchar blue']
        + [f'property float {name}' for name, _ in FIELDS] + ['end_header', ''])
    with open(path, 'wb') as f:
        f.write(header.encode())
        v.tofile(f)


def main():
    parser = argparse.ArgumentParser(
        description='Colour the RTAB-Map 3D map by recorded temperature and save a PLY.')
    parser.add_argument('--csv', nargs='+', required=True, type=Path,
                        help='CSV(s) from environment_recorder')
    parser.add_argument('--db', type=Path, default=MAPS / '203.db',
                        help='RTAB-Map database the run was localized on (default: %(default)s)')
    parser.add_argument('--out', type=Path,
                        help='Output PLY (default: next to the first CSV, *_<color_by>.ply)')
    parser.add_argument('--bin', type=float, default=0.2,
                        help='Floor cell size (m) readings are averaged over (default 0.2)')
    parser.add_argument('--radius', type=float, default=1.5,
                        help='Max distance (m) from a reading to colour a point (default 1.5)')
    parser.add_argument('--power', type=float, default=2.0,
                        help='Inverse distance weighting power (default 2)')
    parser.add_argument('--voxel', type=float, default=0.03,
                        help='Voxel size (m) of the exported cloud (default 0.03)')
    parser.add_argument('--max_range', type=float, default=4.0,
                        help='Max camera depth (m) used for the cloud (default 4)')
    parser.add_argument('--color_by', choices=[name for name, _ in FIELDS],
                        default='temperature', help='What the colours show (default: %(default)s)')
    parser.add_argument('--min', '--tmin', dest='vmin', type=float,
                        help='Value shown as blue (default: lowest reading)')
    parser.add_argument('--max', '--tmax', dest='vmax', type=float,
                        help='Value shown as red (default: highest reading)')
    args = parser.parse_args()

    raw = read_readings(args.csv)
    readings = bin_readings(raw, args.bin)
    field = [name for name, _ in FIELDS].index(args.color_by)
    unit = FIELDS[field][1]
    shown = readings[:, 3 + field]
    vmin = args.vmin if args.vmin is not None else float(shown.min())
    vmax = args.vmax if args.vmax is not None else float(shown.max())
    out = args.out or args.csv[0].with_name(f'{args.csv[0].stem}_{args.color_by}.ply')
    print(f'[export] {len(raw)} readings in {len(readings)} cells of {args.bin} m, '
          f'{readings[:, 3].min():.2f} to {readings[:, 3].max():.2f} C, '
          f'{readings[:, 4].min():.1f} to {readings[:, 4].max():.1f}% humidity, '
          f'{readings[:, 5].min():.2f} to {readings[:, 5].max():.2f} g/m3 water vapour')

    with tempfile.TemporaryDirectory() as workdir:
        cloud = read_ply_vertices(export_cloud(args.db, args.voxel, args.max_range, workdir))
    print(f'[export] colouring {len(cloud)} map points ...')
    values = interpolate(cloud[:, :2], readings, args.radius, args.power)

    column_xyz, column_values = reading_columns(readings)
    xyz = np.concatenate([cloud, column_xyz])
    values = np.concatenate([values, column_values])
    write_ply(out, xyz, colorize(values[:, field], vmin, vmax), values)

    coloured = np.count_nonzero(~np.isnan(values[:len(cloud), 0]))
    print(f'[export] {coloured}/{len(cloud)} map points within {args.radius} m of a reading')
    print(f'[export] {args.color_by}: blue = {vmin:.2f} {unit}, red = {vmax:.2f} {unit}, '
          'grey = no reading nearby')
    print(f'[export] saved {out}')


if __name__ == '__main__':
    main()
