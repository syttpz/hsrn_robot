import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


SENSOR_STREAMS = (
    ('temperature_corelink_bridge', '/temperature',
     'sensor_msgs/msg/Temperature', 'hsrn_environment_temperature'),
    ('humidity_corelink_bridge', '/humidity',
     'sensor_msgs/msg/RelativeHumidity', 'hsrn_environment_humidity'),
    ('pressure_corelink_bridge', '/pressure',
     'sensor_msgs/msg/FluidPressure', 'hsrn_environment_pressure'),
)


def generate_launch_description():
    bridge_share = get_package_share_directory('ros2_bridge_node')
    default_params = os.path.join(bridge_share, 'config', 'robot_side.yaml')
    default_credentials = os.path.join(
        bridge_share, 'config', 'credentials.yaml.example')

    direction = LaunchConfiguration('direction')
    protocol = LaunchConfiguration('protocol')
    params_file = LaunchConfiguration('params_file')
    credentials_file = LaunchConfiguration('credentials_file')

    actions = [
        DeclareLaunchArgument('direction', default_value='to_corelink'),
        DeclareLaunchArgument('start_sensor', default_value='true'),
        DeclareLaunchArgument('simulate', default_value='false'),
        DeclareLaunchArgument('i2c_address', default_value='118'),
        DeclareLaunchArgument('publish_interval', default_value='1.0'),
        DeclareLaunchArgument('protocol', default_value='udp'),
        DeclareLaunchArgument('reliability', default_value='reliable'),
        DeclareLaunchArgument('params_file', default_value=default_params),
        DeclareLaunchArgument(
            'credentials_file', default_value=default_credentials,
            description='Corelink credentials YAML; override this in production'),
        Node(
            package='temperature_humidity',
            executable='sensor_publisher',
            name='temperature_humidity_publisher',
            output='screen',
            condition=IfCondition(LaunchConfiguration('start_sensor')),
            parameters=[{
                'i2c_address': ParameterValue(
                    LaunchConfiguration('i2c_address'), value_type=int),
                'publish_interval': ParameterValue(
                    LaunchConfiguration('publish_interval'), value_type=float),
                'frame_id': 'environment_sensor',
                'simulate': ParameterValue(
                    LaunchConfiguration('simulate'), value_type=bool),
            }],
        ),
    ]

    for name, topic, message_type, stream_type in SENSOR_STREAMS:
        actions.append(Node(
            package='ros2_bridge_node',
            executable='ros2_bridge_node',
            name=name,
            output='screen',
            parameters=[
                params_file,
                credentials_file,
                {
                    'topic.name': topic,
                    'topic.type': message_type,
                    'topic.direction': direction,
                    'corelink.stream_type': stream_type,
                    'corelink.data_protocol': protocol,
                    'qos.reliability': LaunchConfiguration('reliability'),
                },
            ],
        ))

    return LaunchDescription(actions)
