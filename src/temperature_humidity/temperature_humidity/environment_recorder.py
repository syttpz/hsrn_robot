"""Record temperature and humidity together with where the robot is on the map.

Each BME280 reading is paired with the map -> base_link transform at the same time
(from RTAB-Map localization in robot.launch.py) and written as one CSV row.
export_temperature_ply turns the CSV into a point cloud coloured by temperature.
"""
import csv
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import Temperature, RelativeHumidity
from tf2_ros import Buffer, TransformException, TransformListener

# A reading whose map -> base_link isn't available this long after it arrived is dropped.
# RTAB-Map's map -> odom usually lags a few tenths of a second.
TF_WAIT = 2.0


class EnvironmentRecorder(Node):

    def __init__(self):
        super().__init__('environment_recorder')
        self.map_frame = self.declare_parameter('map_frame', 'map').value
        self.base_frame = self.declare_parameter('base_frame', 'base_link').value
        # Height of the sensor above base_link; it sits roughly at the robot's centre.
        self.sensor_z = self.declare_parameter('sensor_z', 0.1).value
        output_dir = Path(self.declare_parameter(
            'output_dir', '/root/ros2_ws/maps/environment').value)

        output_dir.mkdir(parents=True, exist_ok=True)
        self.path = output_dir / datetime.now().strftime('environment_%Y%m%d_%H%M%S.csv')
        self.file = self.path.open('x', newline='')
        self.writer = csv.writer(self.file)
        self.writer.writerow(
            ['stamp', 'x_m', 'y_m', 'z_m', 'temperature_C', 'humidity_percent'])
        self.file.flush()

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.halves = {}        # stamp (ns) -> {'temperature': msg} or {'humidity': msg}
        self.readings = deque()  # (arrival, stamp, temperature msg, humidity msg)
        self.count = 0

        self.create_subscription(
            Temperature, '/temperature', lambda m: self.on_half(m, 'temperature'), 10)
        self.create_subscription(
            RelativeHumidity, '/humidity', lambda m: self.on_half(m, 'humidity'), 10)
        self.create_timer(0.1, self.record_ready)
        self.get_logger().info(f'Saving to: {self.path}')
        self.get_logger().info('Waiting for temperature, humidity and map -> base_link...')

    def on_half(self, msg, kind):
        # sensor_publisher stamps both messages of a reading with the same time, but the
        # two topics can arrive in either order.
        stamp = Time.from_msg(msg.header.stamp)
        pair = self.halves.setdefault(stamp.nanoseconds, {})
        pair[kind] = msg
        if len(pair) == 2:
            del self.halves[stamp.nanoseconds]
            self.readings.append(
                (time.monotonic(), stamp, pair['temperature'], pair['humidity']))
        # Forget halves whose partner never came.
        for key in [k for k in self.halves if k < stamp.nanoseconds - 2e9]:
            del self.halves[key]

    def record_ready(self):
        while self.readings:
            arrival, stamp, temp, humid = self.readings[0]
            try:
                tf = self.tf_buffer.lookup_transform(self.map_frame, self.base_frame, stamp)
            except TransformException as error:
                if time.monotonic() - arrival < TF_WAIT:
                    return  # transform for this time may still be on its way
                self.readings.popleft()
                self.get_logger().warning(
                    f'No {self.map_frame} -> {self.base_frame}, reading skipped ({error})',
                    throttle_duration_sec=5.0)
                continue
            self.readings.popleft()
            self.write(stamp, tf.transform.translation, temp, humid)

    def write(self, stamp, p, temp, humid):
        z = p.z + self.sensor_z
        humidity = humid.relative_humidity * 100.0
        self.writer.writerow([
            f'{stamp.nanoseconds / 1e9:.3f}', f'{p.x:.3f}', f'{p.y:.3f}', f'{z:.3f}',
            f'{temp.temperature:.2f}', f'{humidity:.2f}'])
        self.file.flush()
        self.count += 1
        self.get_logger().info(
            f'#{self.count} x={p.x:.2f} y={p.y:.2f}  '
            f'{temp.temperature:.2f} C  {humidity:.1f}%', throttle_duration_sec=1.0)


def main(args=None):
    rclpy.init(args=args)
    node = EnvironmentRecorder()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        # No destroy_node(): a second Ctrl-C from launch would interrupt it mid-way.
        node.file.close()
        print(f'[environment_recorder] {node.count} readings saved to {node.path}', flush=True)
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
