import rclpy
from rclpy.node import Node
from sensor_msgs.msg import FluidPressure, RelativeHumidity, Temperature

from temperature_humidity.bme280_sensor import (
    BME280Sensor,
    SimulatedBME280Sensor,
)


class SensorPublisher(Node):
    def __init__(self):
        super().__init__('temperature_humidity_publisher')
        self.declare_parameter('i2c_address', 0x76)
        self.declare_parameter('publish_interval', 1.0)
        self.declare_parameter('frame_id', 'environment_sensor')
        self.declare_parameter('simulate', False)

        address = self.get_parameter('i2c_address').value
        interval = self.get_parameter('publish_interval').value
        self.frame_id = self.get_parameter('frame_id').value
        self.simulate = self.get_parameter('simulate').value

        self.temp_pub = self.create_publisher(Temperature, 'temperature', 10)
        self.humidity_pub = self.create_publisher(
            RelativeHumidity, 'humidity', 10)
        self.pressure_pub = self.create_publisher(
            FluidPressure, 'pressure', 10)
        self.sensor = None
        self.address = address
        self.timer = self.create_timer(interval, self.publish_readings)
        mode = 'simulation' if self.simulate else f'I2C address {address:#04x}'
        self.get_logger().info(f'BME280 publisher configured for {mode}')

    def connect_sensor(self):
        if self.sensor is None:
            if self.simulate:
                self.sensor = SimulatedBME280Sensor()
            else:
                self.sensor = BME280Sensor(self.address)

    def publish_readings(self):
        try:
            self.connect_sensor()
            reading = self.sensor.read()
        except (OSError, RuntimeError, ValueError) as exc:
            self.get_logger().error(
                f'Unable to read BME280 at {self.address:#04x}: {exc}',
                throttle_duration_sec=10.0)
            self.close_sensor()
            return

        stamp = self.get_clock().now().to_msg()

        temp = Temperature()
        temp.header.stamp = stamp
        temp.header.frame_id = self.frame_id
        temp.temperature = reading['temperature']

        humidity = RelativeHumidity()
        humidity.header.stamp = stamp
        humidity.header.frame_id = self.frame_id
        humidity.relative_humidity = reading['humidity'] / 100.0

        pressure = FluidPressure()
        pressure.header.stamp = stamp
        pressure.header.frame_id = self.frame_id
        pressure.fluid_pressure = reading['pressure'] * 100.0

        self.temp_pub.publish(temp)
        self.humidity_pub.publish(humidity)
        self.pressure_pub.publish(pressure)
        self.get_logger().info(
            'BME280: %.2f C, %.2f%% RH, %.2f hPa'
            % (reading['temperature'], reading['humidity'], reading['pressure']))

    def close_sensor(self):
        if self.sensor is not None:
            self.sensor.close()
            self.sensor = None


def main(args=None):
    rclpy.init(args=args)
    node = SensorPublisher()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close_sensor()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
