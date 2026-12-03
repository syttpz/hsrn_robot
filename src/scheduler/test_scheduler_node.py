"""Unit tests for the ROS 2 scheduler node.

Mocks ROS 2 modules so tests can run without ROS 2 installed.
Tests robot state updates, task scheduling, Dispatch Publisher,
and Action Client behavior.
"""

import sys
import json
import math
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch


# --------------------------------------------------
# Mock ROS 2 modules before importing scheduler_node
# --------------------------------------------------

rclpy = ModuleType("rclpy")
rclpy_node = ModuleType("rclpy.node")
rclpy_action = ModuleType("rclpy.action")

sensor_msgs = ModuleType("sensor_msgs")
sensor_msgs_msg = ModuleType("sensor_msgs.msg")

nav_msgs = ModuleType("nav_msgs")
nav_msgs_msg = ModuleType("nav_msgs.msg")

std_msgs = ModuleType("std_msgs")
std_msgs_msg = ModuleType("std_msgs.msg")

hsrn_interfaces = ModuleType("hsrn_interfaces")
hsrn_interfaces_action = ModuleType("hsrn_interfaces.action")


class MockNode:
    def get_logger(self):
        return MagicMock()


class MockString:
    def __init__(self):
        self.data = ""


class MockExecuteTask:
    class Goal:
        def __init__(self):
            self.target_x = 0.0
            self.target_y = 0.0


rclpy_node.Node = MockNode
rclpy_action.ActionClient = MagicMock

sensor_msgs_msg.BatteryState = type("BatteryState", (), {})
nav_msgs_msg.Odometry = type("Odometry", (), {})
std_msgs_msg.String = MockString
hsrn_interfaces_action.ExecuteTask = MockExecuteTask

mock_modules = {
    "rclpy": rclpy,
    "rclpy.node": rclpy_node,
    "rclpy.action": rclpy_action,
    "sensor_msgs": sensor_msgs,
    "sensor_msgs.msg": sensor_msgs_msg,
    "nav_msgs": nav_msgs,
    "nav_msgs.msg": nav_msgs_msg,
    "std_msgs": std_msgs,
    "std_msgs.msg": std_msgs_msg,
    "hsrn_interfaces": hsrn_interfaces,
    "hsrn_interfaces.action": hsrn_interfaces_action,
}

with patch.dict(sys.modules, mock_modules):
    from scheduler_node import SchedulerNode

from scheduler import Robot, Task, Scheduler, Status


class TestSchedulerNode(unittest.TestCase):

    def setUp(self):
        # Create node without starting real ROS 2 subscriptions
        self.node = SchedulerNode.__new__(SchedulerNode)

        self.node.robot = Robot(
            robot_id="R1",
            battery=100.0,
            position=(0.0, 0.0, 0.0),
            capabilities={"depth_camera", "temperature_humidity"},
            status=Status.IDLE
        )

        self.node.scheduler = Scheduler(
            mode="non_preemptive",
            max_distance=10
        )

        self.node.task_queue = []

        self.node.latest_battery_msg = None
        self.node.latest_odom_msg = None

        self.node.battery_received = False
        self.node.odom_received = False

        self.node.pending_goal_task = None

        # Mock Action Client
        self.node.action_client = MagicMock()
        self.node.action_client.server_is_ready.return_value = True

        # Mock Dispatch Publisher
        self.node.dispatch_pub = MagicMock()
        self.node.dispatch_pub.get_subscription_count.return_value = 1

        # Mock logger
        self.logger = MagicMock()
        self.node.get_logger = MagicMock(return_value=self.logger)

    # --------------------------------------------------
    # Test helpers
    # --------------------------------------------------

    def create_task(self, task_id="T1"):
        return Task(
            task_id=task_id,
            task_type="temperature collection",
            priority=2,
            target=(5.0, 0.0, -1.116),
            required_capabilities={"temperature_humidity"}
        )

    def create_odom_message(self, yaw=0.5, frame_id="map"):
        return SimpleNamespace(
            header=SimpleNamespace(frame_id=frame_id),
            pose=SimpleNamespace(
                pose=SimpleNamespace(
                    position=SimpleNamespace(x=2.5, y=3.0),
                    orientation=SimpleNamespace(
                        x=0.0,
                        y=0.0,
                        z=math.sin(yaw / 2),
                        w=math.cos(yaw / 2)
                    )
                )
            ),
            twist=SimpleNamespace(
                twist=SimpleNamespace(
                    linear=SimpleNamespace(x=0.5, y=0.2)
                )
            )
        )

    def create_task_message(self, target=None):
        msg = MockString()
        msg.data = json.dumps({
            "task_id": "T1",
            "task_type": "temperature collection",
            "priority": 2,
            "target": (
                [5.0, 0.0, -1.116]
                if target is None else target
            ),
            "required_capabilities": ["temperature_humidity"]
        })
        return msg

    def make_robot_data_ready(self):
        self.node.battery_received = True
        self.node.odom_received = True

    # --------------------------------------------------
    # Battery tests
    # --------------------------------------------------

    def test_battery_message_storage(self):
        msg = SimpleNamespace(percentage=0.85)

        self.node.battery_callback(msg)

        self.assertIs(self.node.latest_battery_msg, msg)
        self.assertAlmostEqual(self.node.robot.battery, 85.0)
        self.assertTrue(self.node.battery_received)

    def test_battery_message_update(self):
        first_msg = SimpleNamespace(percentage=0.90)
        second_msg = SimpleNamespace(percentage=0.60)

        self.node.battery_callback(first_msg)
        self.node.battery_callback(second_msg)

        self.assertIs(self.node.latest_battery_msg, second_msg)
        self.assertAlmostEqual(self.node.robot.battery, 60.0)

    def test_invalid_battery_percentage(self):
        msg = SimpleNamespace(percentage=-1.0)

        self.node.battery_callback(msg)

        self.assertIs(self.node.latest_battery_msg, msg)
        self.assertAlmostEqual(self.node.robot.battery, 100.0)
        self.assertFalse(self.node.battery_received)
        self.logger.warning.assert_called_once()

    # --------------------------------------------------
    # Odometry tests
    # --------------------------------------------------

    def test_odometry_message_storage(self):
        msg = self.create_odom_message()

        self.node.odom_callback(msg)

        self.assertIs(self.node.latest_odom_msg, msg)
        self.assertAlmostEqual(self.node.robot.position[0], 2.5)
        self.assertAlmostEqual(self.node.robot.position[1], 3.0)
        self.assertAlmostEqual(self.node.robot.position[2], 0.5)
        self.assertEqual(self.node.robot.velocity, (0.5, 0.2))
        self.assertTrue(self.node.odom_received)

    def test_negative_yaw(self):
        msg = self.create_odom_message(yaw=-1.116)

        self.node.odom_callback(msg)

        self.assertAlmostEqual(
            self.node.robot.position[2], -1.116
        )
        self.assertTrue(self.node.odom_received)

    def test_invalid_odometry_frame(self):
        msg = self.create_odom_message(frame_id="odom")

        self.node.odom_callback(msg)

        self.assertFalse(self.node.odom_received)
        self.node.dispatch_pub.publish.assert_not_called()

    def test_invalid_quaternion(self):
        msg = self.create_odom_message()
        msg.pose.pose.orientation = SimpleNamespace(
            x=0.0, y=0.0, z=0.0, w=0.0
        )

        self.node.odom_callback(msg)

        self.assertFalse(self.node.odom_received)
        self.node.dispatch_pub.publish.assert_not_called()

    # --------------------------------------------------
    # Task queue tests
    # --------------------------------------------------

    def test_receive_task(self):
        task = self.create_task()

        self.node.receive_task(task)

        self.assertIn(task, self.node.task_queue)
        self.assertEqual(task.status, "pending")

    def test_receive_external_task(self):
        msg = self.create_task_message()

        self.node.task_callback(msg)

        self.assertEqual(len(self.node.task_queue), 1)

        task = self.node.task_queue[0]

        self.assertEqual(task.task_id, "T1")
        self.assertEqual(task.priority, 2)
        self.assertEqual(task.target, (5.0, 0.0, -1.116))
        self.assertEqual(
            task.required_capabilities,
            {"temperature_humidity"}
        )
        self.assertEqual(task.status, "pending")

    def test_invalid_task_json(self):
        msg = MockString()
        msg.data = "invalid json"

        self.node.task_callback(msg)

        self.assertEqual(len(self.node.task_queue), 0)
        self.node.dispatch_pub.publish.assert_not_called()

    def test_invalid_task_target(self):
        msg = self.create_task_message(target=[5.0, 0.0])

        self.node.task_callback(msg)

        self.assertEqual(len(self.node.task_queue), 0)
        self.node.dispatch_pub.publish.assert_not_called()

    def test_wait_for_robot_data(self):
        task = self.create_task()
        self.node.receive_task(task)

        # Only battery data is available
        self.node.battery_callback(
            SimpleNamespace(percentage=0.80)
        )

        self.assertIn(task, self.node.task_queue)
        self.assertEqual(task.status, "pending")
        self.assertEqual(self.node.robot.status, Status.IDLE)

        self.node.dispatch_pub.publish.assert_not_called()
        self.node.action_client.send_goal_async.assert_not_called()

    # --------------------------------------------------
    # Dispatch Publisher tests
    # --------------------------------------------------

    def test_publish_target_coordinates(self):
        task = self.create_task()
        self.make_robot_data_ready()

        self.node.receive_task(task)

        self.node.dispatch_pub.publish.assert_called_once()

        # Inspect the Dispatch message
        msg = self.node.dispatch_pub.publish.call_args[0][0]
        data = json.loads(msg.data)

        self.assertEqual(data["task_id"], "T1")
        self.assertEqual(data["robot_id"], "R1")
        self.assertAlmostEqual(data["x"], 5.0)
        self.assertAlmostEqual(data["y"], 0.0)
        self.assertAlmostEqual(data["yaw"], -1.116)

        self.assertEqual(task.status, "dispatched")
        self.assertEqual(self.node.robot.status, Status.BUSY)
        self.assertIs(self.node.robot.current_task, task)
        self.assertNotIn(task, self.node.task_queue)

    def test_dispatch_subscriber_unavailable(self):
        self.node.dispatch_pub.get_subscription_count.return_value = 0

        task = self.create_task()
        self.make_robot_data_ready()

        self.node.receive_task(task)

        self.node.dispatch_pub.publish.assert_not_called()

        self.assertEqual(task.status, "pending")
        self.assertIn(task, self.node.task_queue)
        self.assertEqual(self.node.robot.status, Status.IDLE)

    def test_dispatch_when_subscriber_available(self):
        self.node.dispatch_pub.get_subscription_count.return_value = 0

        task = self.create_task()
        self.make_robot_data_ready()

        self.node.receive_task(task)

        self.node.dispatch_pub.publish.assert_not_called()

        # A Dispatch subscriber becomes available
        self.node.dispatch_pub.get_subscription_count.return_value = 1

        self.node.battery_callback(
            SimpleNamespace(percentage=0.85)
        )

        self.node.dispatch_pub.publish.assert_called_once()
        self.assertEqual(task.status, "dispatched")
        self.assertNotIn(task, self.node.task_queue)

    def test_no_duplicate_dispatch(self):
        task = self.create_task()
        self.make_robot_data_ready()

        self.node.receive_task(task)

        self.node.dispatch_pub.publish.assert_called_once()

        # Simulate additional robot state updates
        self.node.battery_callback(
            SimpleNamespace(percentage=0.75)
        )

        self.node.odom_callback(
            self.create_odom_message()
        )

        self.node.dispatch_pub.publish.assert_called_once()
        self.assertEqual(task.status, "dispatched")
        self.assertEqual(self.node.robot.status, Status.BUSY)
        self.assertEqual(len(self.node.task_queue), 0)

    # --------------------------------------------------
    # Action Client tests
    # --------------------------------------------------

    def test_send_target_coordinates(self):
        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        # Test the existing Action Client directly
        self.node.send_task(task)

        self.node.action_client.send_goal_async.assert_called_once()

        goal = self.node.action_client.send_goal_async.call_args[0][0]

        self.assertAlmostEqual(goal.target_x, 5.0)
        self.assertAlmostEqual(goal.target_y, 0.0)

        self.assertEqual(task.status, "pending")
        self.assertIs(self.node.pending_goal_task, task)

    def test_goal_accepted(self):
        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        self.node.send_task(task)

        goal_handle = SimpleNamespace(accepted=True)

        future = MagicMock()
        future.result.return_value = goal_handle

        self.node.goal_response_callback(future)

        self.assertEqual(task.status, "assigned")
        self.assertEqual(self.node.robot.status, Status.BUSY)
        self.assertIs(self.node.robot.current_task, task)
        self.assertNotIn(task, self.node.task_queue)
        self.assertIsNone(self.node.pending_goal_task)

    def test_goal_rejected(self):
        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        self.node.send_task(task)

        goal_handle = SimpleNamespace(accepted=False)

        future = MagicMock()
        future.result.return_value = goal_handle

        self.node.goal_response_callback(future)

        self.assertEqual(task.status, "pending")
        self.assertIn(task, self.node.task_queue)
        self.assertEqual(self.node.robot.status, Status.IDLE)
        self.assertIsNone(self.node.robot.current_task)
        self.assertIsNone(self.node.pending_goal_task)

    def test_action_server_unavailable(self):
        self.node.action_client.server_is_ready.return_value = False

        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        self.node.send_task(task)

        self.node.action_client.send_goal_async.assert_not_called()

        self.assertEqual(task.status, "pending")
        self.assertIn(task, self.node.task_queue)
        self.assertIsNone(self.node.pending_goal_task)

    def test_no_duplicate_goal_while_waiting(self):
        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        self.node.send_task(task)

        self.node.action_client.send_goal_async.assert_called_once()

        self.node.battery_callback(
            SimpleNamespace(percentage=0.75)
        )

        self.node.odom_callback(
            self.create_odom_message()
        )

        self.node.action_client.send_goal_async.assert_called_once()
        self.node.dispatch_pub.publish.assert_not_called()

        self.assertIs(self.node.pending_goal_task, task)

    # --------------------------------------------------
    # Scheduler integration tests
    # --------------------------------------------------

    def test_low_battery_task_remains_pending(self):
        task = self.create_task()

        self.node.receive_task(task)

        self.node.battery_callback(
            SimpleNamespace(percentage=0.10)
        )

        self.node.odom_callback(
            self.create_odom_message()
        )

        self.assertEqual(task.status, "pending")
        self.assertIn(task, self.node.task_queue)
        self.assertEqual(self.node.robot.status, Status.IDLE)

        self.node.dispatch_pub.publish.assert_not_called()
        self.node.action_client.send_goal_async.assert_not_called()

    def test_no_duplicate_dispatch_after_acceptance(self):
        task = self.create_task()
        self.node.task_queue.append(task)
        self.make_robot_data_ready()

        self.node.send_task(task)

        future = MagicMock()
        future.result.return_value = SimpleNamespace(
            accepted=True
        )

        self.node.goal_response_callback(future)

        # New robot messages arrive after acceptance
        self.node.battery_callback(
            SimpleNamespace(percentage=0.75)
        )

        self.node.odom_callback(
            self.create_odom_message()
        )

        self.node.action_client.send_goal_async.assert_called_once()
        self.node.dispatch_pub.publish.assert_not_called()
        self.assertEqual(task.status, "assigned")
        self.assertEqual(self.node.robot.status, Status.BUSY)
        self.assertEqual(len(self.node.task_queue), 0)

    def test_external_task_to_dispatch(self):
        # Receive an external task
        self.node.task_callback(
            self.create_task_message()
        )

        self.assertEqual(len(self.node.task_queue), 1)
        self.node.dispatch_pub.publish.assert_not_called()

        # Receive robot battery and position
        self.node.battery_callback(
            SimpleNamespace(percentage=0.85)
        )

        self.node.odom_callback(
            self.create_odom_message()
        )

        # Verify the complete scheduling flow
        self.node.dispatch_pub.publish.assert_called_once()

        msg = self.node.dispatch_pub.publish.call_args[0][0]
        data = json.loads(msg.data)

        self.assertEqual(data, {
            "task_id": "T1",
            "robot_id": "R1",
            "x": 5.0,
            "y": 0.0,
            "yaw": -1.116
        })

        self.assertEqual(len(self.node.task_queue), 0)
        self.assertEqual(self.node.robot.status, Status.BUSY)

    def test_busy_robot_does_not_dispatch_second_task(self):
        self.make_robot_data_ready()

        first_task = self.create_task("T1")
        second_task = self.create_task("T2")

        self.node.receive_task(first_task)
        self.node.receive_task(second_task)

        self.node.dispatch_pub.publish.assert_called_once()

        self.assertEqual(first_task.status, "dispatched")
        self.assertEqual(second_task.status, "pending")
        self.assertIn(second_task, self.node.task_queue)


if __name__ == "__main__":
    unittest.main()