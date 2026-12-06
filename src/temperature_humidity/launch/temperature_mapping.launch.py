"""Temperature mapping: BME280 readings recorded with the robot's position on the map.

Run next to robot.launch.py (localization on maps/203.db), drive around, then Ctrl-C:

    ros2 launch temperature_humidity temperature_mapping.launch.py
    ros2 run temperature_humidity export_temperature_ply --csv maps/environment/<csv>
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('rate', default_value='10.0',
                              description='BME280 readings per second'),
        DeclareLaunchArgument('sensor_z', default_value='0.1',
                              description='Sensor height above base_link (m)'),
        DeclareLaunchArgument('output_dir', default_value='/root/ros2_ws/maps/environment',
                              description='Where the CSV is written'),
        Node(
            package='temperature_humidity',
            executable='sensor_publisher',
            name='temperature_humidity_publisher',
            output='screen',
            parameters=[{'rate': ParameterValue(LaunchConfiguration('rate'), value_type=float)}],
        ),
        Node(
            package='temperature_humidity',
            executable='environment_recorder',
            name='environment_recorder',
            output='screen',
            parameters=[{
                'sensor_z': ParameterValue(LaunchConfiguration('sensor_z'), value_type=float),
                'output_dir': LaunchConfiguration('output_dir'),
            }],
        ),
    ])
