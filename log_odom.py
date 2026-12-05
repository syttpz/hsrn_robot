#!/usr/bin/env python3
"""Save a ROS 2 nav_msgs/Odometry topic as a TUM camera trajectory."""

import argparse

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import qos_profile_sensor_data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic")
    parser.add_argument("trajectory")
    args = parser.parse_args()
    with open(args.trajectory, "x", buffering=1) as stream:
        rclpy.init()
        node = rclpy.create_node("soundmap_odom_logger")
        frames = None

        def save(message):
            nonlocal frames
            current = message.header.frame_id, message.child_frame_id
            if frames is None:
                frames = current
                stream.write(f"# parent={frames[0]} child={frames[1]}\n")
                node.get_logger().info(f"Saving {frames[1]} poses in {frames[0]}")
            if current != frames:
                node.get_logger().error(f"Ignoring unexpected coordinate frames {current}")
                return
            stamp = message.header.stamp
            pose = message.pose.pose
            p, q = pose.position, pose.orientation
            stream.write(f"{stamp.sec}.{stamp.nanosec:09d} "
                         f"{p.x} {p.y} {p.z} {q.x} {q.y} {q.z} {q.w}\n")

        subscription = node.create_subscription(Odometry, args.topic, save, qos_profile_sensor_data)
        try:
            rclpy.spin(node)
        except KeyboardInterrupt:
            pass
        finally:
            node.destroy_subscription(subscription)
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == "__main__":
    main()
