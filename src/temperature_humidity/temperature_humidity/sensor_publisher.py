import bme280
import rclpy
import smbus2
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import Temperature, RelativeHumidity


class SensorPublisher(Node):
    """Reads the BME280 on I2C and publishes /temperature and /humidity at `rate` Hz."""

    def __init__(self):
        super().__init__('temperature_humidity_publisher')
        bus = self.declare_parameter('i2c_bus', 1).value
        self.address = self.declare_parameter('address', 0x76).value
        # One read takes ~20 ms, so 10 Hz leaves plenty of margin.
        rate = self.declare_parameter('rate', 10.0).value
        self.bus = smbus2.SMBus(bus)
        try:
            self.calibration = bme280.load_calibration_params(self.bus, self.address)
        except OSError:
            self.get_logger().error(
                f'No BME280 at 0x{self.address:02x} on /dev/i2c-{bus}. Check the wiring.')
            raise

        self.temp_pub = self.create_publisher(
            Temperature, '/temperature', 10)
        self.humidity_pub = self.create_publisher(
            RelativeHumidity, '/humidity', 10)
        self.timer = self.create_timer(1.0 / rate, self.publish_readings)
        self.get_logger().info(f'BME280 at 0x{self.address:02x} on /dev/i2c-{bus}, {rate:g} Hz')

    def publish_readings(self):
        try:
            data = bme280.sample(self.bus, self.address, self.calibration)
        except OSError as error:
            self.get_logger().error(f'Sensor read failed: {error}')
            return
        if not rclpy.ok():
            return  # Ctrl-C arrived during the ~20 ms read

        stamp = self.get_clock().now().to_msg()

        temp = Temperature()
        temp.header.stamp = stamp
        temp.header.frame_id = 'environment_sensor'
        temp.temperature = float(data.temperature)

        humidity = RelativeHumidity()
        humidity.header.stamp = stamp
        humidity.header.frame_id = 'environment_sensor'
        humidity.relative_humidity = float(data.humidity) / 100.0

        # Temperature first: environment_recorder pairs them when the humidity arrives.
        self.temp_pub.publish(temp)
        self.humidity_pub.publish(humidity)
        self.get_logger().info(
            f'{data.temperature:.2f} C, {data.humidity:.1f}% humidity',
            throttle_duration_sec=10.0)


def main(args=None):
    rclpy.init(args=args)
    node = SensorPublisher()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        # No destroy_node(): a second Ctrl-C from launch would interrupt it mid-way.
        node.bus.close()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
