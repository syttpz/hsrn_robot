"""Simulated robot + map server + Nav2 (A*, Regulated Pure Pursuit) + RViz.

explore:=true turns on frontier exploration: map_server publishes the full map on
/map_truth, sim_robot's fake camera uncovers it on /map, and explore_lite sends Nav2
goals to the frontiers until none are left.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, IncludeLaunchDescription,
                            OpaqueFunction)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node
from nav2_common.launch import RewrittenYaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARAMS = os.path.join(ROOT, 'config', 'nav2_params.yaml')
RVIZ = os.path.join(ROOT, 'config', 'nav2.rviz')
EXPLORE_PARAMS = os.path.join(ROOT, 'config', 'explore.yaml')
EXPLORE_BT = os.path.join(ROOT, 'behavior_trees', 'explore_navigate_to_pose.xml')


def launch_nodes(context):
    map_yaml = context.launch_configurations['map']
    explore = context.launch_configurations['explore'].lower() == 'true'
    bringup = get_package_share_directory('nav2_bringup')

    if explore:
        # The full map is only ground truth for the fake camera; /map is what it has seen.
        truth_topic = 'map_truth'
        # Turn in place after each goal so the narrow camera sees past the frontier.
        nav2_params = RewrittenYaml(source_file=PARAMS, convert_types=True,
                                    param_rewrites={'default_nav_to_pose_bt_xml': EXPLORE_BT})
    else:
        truth_topic = 'map'
        nav2_params = PARAMS

    nodes = [
        ExecuteProcess(cmd=['python3', os.path.join(ROOT, 'scripts', 'sim_robot.py'),
                            '--ros-args', '-p', f'reveal:={str(explore).lower()}'],
                       name='sim_robot', output='screen'),

        # Perfect localization: the map and odom frames coincide.
        Node(package='tf2_ros', executable='static_transform_publisher', output='log',
             arguments=['--frame-id', 'map', '--child-frame-id', 'odom']),

        Node(package='nav2_map_server', executable='map_server', name='map_server', output='screen',
             parameters=[PARAMS, {'yaml_filename': map_yaml}],
             remappings=[('map', truth_topic)]),
        Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
             name='lifecycle_manager_map', output='screen',
             parameters=[{'autostart': True, 'node_names': ['map_server']}]),

        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(bringup, 'launch', 'navigation_launch.py')),
            launch_arguments={'params_file': nav2_params, 'use_sim_time': 'False',
                              'autostart': 'True'}.items()),

        Node(package='rviz2', executable='rviz2', output='log', arguments=['-d', RVIZ]),
    ]
    if explore:
        nodes.append(Node(package='explore_lite', executable='explore', name='explore_node',
                          output='screen', parameters=[EXPLORE_PARAMS]))
    return nodes


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('map', description='Nav2 map YAML'),
        DeclareLaunchArgument('explore', default_value='false',
                              description='true = start with an unknown map and explore it'),
        OpaqueFunction(function=launch_nodes),
    ])
