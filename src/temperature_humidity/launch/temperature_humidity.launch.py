from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        Node(
            package='temperature_humidity',
            executable='sensor_publisher',
            name='temperature_humidity_publisher',
            output='screen',
            parameters=[{
                'i2c_address': 0x76,
                'publish_interval': 1.0,
                'frame_id': 'environment_sensor',
                'simulate': False,
            }],
        ),
    ])
