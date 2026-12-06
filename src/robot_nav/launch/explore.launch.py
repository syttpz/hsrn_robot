"""Frontier exploration on the real robot: map a new area without driving it by hand.

Exploration mode. (Normal mode, navigating on a finished map, is robot.launch.py.)
Starts everything except the Create 3:
    RealSense                  aligned depth for RTAB-Map
    static TF                  base_link -> camera_link
    RTAB-Map, mapping mode     builds /map from the camera and publishes map -> odom
    Nav2                       A* + Pure Pursuit, explore behavior tree (full turn after each goal)
    explore_lite               picks frontiers (edges of the known map) and sends them to Nav2

    src/explore.sh                                      # easiest: also saves the map when done
    ros2 launch src/robot_nav/launch/explore.launch.py  # by hand: save the map yourself (below)

Every run builds a fresh map in a new folder, /root/ros2_ws/maps/explore_<date-time>/
(./maps on the host); earlier maps are never touched. Run it only in an area you want to
map from scratch; for an area that is already mapped, use robot.launch.py.

The robot explores until explore_lite logs "All frontiers traversed/tried out", then
drives back to where it started. Before Ctrl-C, save the 2D map into the same folder:

    ros2 run nav2_map_server map_saver_cli -f /root/ros2_ws/maps/explore_<date-time>/my_map

Then Ctrl-C (RTAB-Map needs a few seconds to finish writing rtabmap.db). That folder's
my_map.yaml + rtabmap.db are a matching pair for robot.launch.py map:=... database:=...

Do not run src/startmapping.sh at the same time: both start RTAB-Map and the camera.
First runs: someone ready at the Create 3 button. Only what RTAB-Map has put into /map
is avoided; people or carts moving in the aisle are not.

explore_lite is built into the robot Docker image (see Dockerfile; patches in src/robot_nav/patches/).
"""

import os
from datetime import datetime

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare
from nav2_common.launch import RewrittenYaml

# Resolved relative to this file, like robot.launch.py.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, 'config')
NAV2_PARAMS = os.path.join(CONFIG, 'nav2_robot.yaml')
EXPLORE_PARAMS = os.path.join(CONFIG, 'explore.yaml')
EXPLORE_BT = os.path.join(ROOT, 'behavior_trees', 'explore_navigate_to_pose.xml')
MAPS = '/root/ros2_ws/maps'  # ./maps on the host, mounted by docker-compose.yml
CAM_NS = '/camera/camera'
QOS_BEST_EFFORT = 2
LOOK_AROUND_SPEED = 0.5  # rad/s; slow enough dfor RTAB-Map to keep tracking while turning


def rtabmap_node(context):
    """RTAB-Map in mapping mode, writing a fresh database into a new run folder."""
    database = context.launch_configurations['database']
    if not database:
        run_dir = os.path.join(MAPS, 'explore_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
        os.makedirs(run_dir, exist_ok=True)
        database = os.path.join(run_dir, 'rtabmap.db')
    print(f'[explore] map folder: {os.path.dirname(database)}')

    # Same inputs as localization.launch.py; differences: mapping instead of
    # localization, a fresh database, and a 2D grid tuned for exploration.
    return [Node(
        package='rtabmap_slam', executable='rtabmap', name='rtabmap', output='screen',
        arguments=['-d'],  # start with an empty database
        parameters=[{
            'frame_id': 'base_link',
            'odom_frame_id': '',          # take odometry from the /odom topic (Create 3)
            'subscribe_depth': True,
            'approx_sync': True,
            'topic_queue_size': 30,
            'sync_queue_size': 30,
            'qos_image': QOS_BEST_EFFORT,
            'qos_camera_info': QOS_BEST_EFFORT,
            'qos_odom': QOS_BEST_EFFORT,
            'publish_tf': True,           # map -> odom
            'wait_for_transform': 0.2,
            'database_path': database,
            'use_sim_time': False,
            # Keep publishing /map while the robot stands still: explore_lite only sees
            # maps published after it starts.
            'map_always_update': True,
            'Mem/IncrementalMemory': 'true',
            # 2D grid for exploration: unseen floor would otherwise become fake frontiers.
            'Grid/3D': 'false',
            'Grid/RayTracing': 'true',        # free space between the camera and what it sees
            'Grid/RangeMax': '3.5',           # depth beyond ~3.5 m is too noisy
            'Grid/NormalsSegmentation': 'false',
            'Grid/MaxGroundHeight': '0.05',   # floor: up to 5 cm above base_link
            'Grid/MaxObstacleHeight': '0.4',  # ignore shelf tops, ceilings, cable trays
        }],
        remappings=[
            ('rgb/image', CAM_NS + '/color/image_raw'),
            ('depth/image', CAM_NS + '/aligned_depth_to_color/image_raw'),
            ('rgb/camera_info', CAM_NS + '/color/camera_info'),
            ('odom', '/odom'),
        ])]


def generate_launch_description():
    bringup = get_package_share_directory('nav2_bringup')

    args = [
        DeclareLaunchArgument('database', default_value='',
                              description='Where to write rtabmap.db. Empty = a new folder '
                                          f'{MAPS}/explore_<date-time>/'),
        DeclareLaunchArgument('start_camera', default_value='true',
                              description='Start the RealSense driver. false if another '
                                          'driver already publishes aligned depth'),
        DeclareLaunchArgument('camera_frame', default_value='camera_link',
                              description='Root frame of the RealSense driver'),
        # Camera mount on the robot, metres / radians. Same defaults as robot.launch.py.
        DeclareLaunchArgument('cam_x', default_value='0.15'),
        DeclareLaunchArgument('cam_y', default_value='0.0'),
        DeclareLaunchArgument('cam_z', default_value='0.05'),
        DeclareLaunchArgument('cam_yaw', default_value='0.0'),
        # Time each process gets after Ctrl-C before it is killed (launch default 5 s);
        # RTAB-Map needs longer to finish writing the database.
        DeclareLaunchArgument('sigterm_timeout', default_value='20'),
    ]

    # Same profiles and config as localization.launch.py. Aligned depth is required by RTAB-Map.
    camera = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(PathJoinSubstitution(
            [FindPackageShare('realsense2_camera'), 'launch', 'rs_launch.py'])),
        condition=IfCondition(LaunchConfiguration('start_camera')),
        launch_arguments={
            'depth_module.depth_profile': '640x480x15',
            'rgb_camera.color_profile': '640x480x15',
            'align_depth.enable': 'true',
            'enable_gyro': 'false',
            'enable_accel': 'false',
            'config_file': os.path.join(CONFIG, 'realsense.yaml'),
        }.items())

    camera_tf = Node(
        package='tf2_ros', executable='static_transform_publisher',
        name='base_to_camera_tf', output='log',
        arguments=['--x', LaunchConfiguration('cam_x'),
                   '--y', LaunchConfiguration('cam_y'),
                   '--z', LaunchConfiguration('cam_z'),
                   '--yaw', LaunchConfiguration('cam_yaw'),
                   '--frame-id', 'base_link',
                   '--child-frame-id', LaunchConfiguration('camera_frame')])

    # nav2_robot.yaml with the explore tree, a slower turn, and planning into unknown
    # space: frontier goals sit on the edge of unseen floor, and with allow_unknown false
    # most of them got no path and were dropped, ending exploration early.
    nav2_params = RewrittenYaml(
        source_file=NAV2_PARAMS, convert_types=True,
        param_rewrites={'default_nav_to_pose_bt_xml': EXPLORE_BT,
                        'max_rotational_vel': str(LOOK_AROUND_SPEED),
                        'allow_unknown': 'true'})
    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(bringup, 'launch', 'navigation_launch.py')),
        launch_arguments={'params_file': nav2_params, 'use_sim_time': 'False',
                          'autostart': 'True'}.items())

    explore = Node(package='explore_lite', executable='explore', name='explore_node',
                   output='screen', parameters=[EXPLORE_PARAMS])

    return LaunchDescription(
        args + [camera, camera_tf, OpaqueFunction(function=rtabmap_node), nav2, explore])
