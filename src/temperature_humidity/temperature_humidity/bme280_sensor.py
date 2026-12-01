import random


class BME280Sensor:
    """Read a BME280 connected to the Raspberry Pi I2C bus."""

    def __init__(self, address=0x76):
        # Keep hardware imports here so package discovery and ROS tooling can run
        # on development machines that do not expose Raspberry Pi GPIO/I2C.
        import adafruit_bme280.basic as adafruit_bme280
        import board

        self._i2c = board.I2C()
        self._sensor = adafruit_bme280.Adafruit_BME280_I2C(
            self._i2c, address=address)

    def read(self):
        return {
            'temperature': float(self._sensor.temperature),
            'humidity': float(self._sensor.relative_humidity),
            'pressure': float(self._sensor.pressure),
        }

    def close(self):
        self._i2c.deinit()


class SimulatedBME280Sensor:
    """Generate plausible readings for integration tests without hardware."""

    def read(self):
        return {
            'temperature': random.uniform(20.0, 30.0),
            'humidity': random.uniform(35.0, 70.0),
            'pressure': random.uniform(1005.0, 1020.0),
        }

    def close(self):
        pass
