from array import array
from collections import deque

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from cv_bridge import CvBridge
from ultralytics import YOLO
import cv2
import time
import sqlite3
import os
import numpy as np  # 新增，用于处理深度图矩阵


class YoloRosNode(Node):
    def __init__(self):
        super().__init__('yolo_detector_node')

        # ================= 配置区 =================
        current_dir = os.path.dirname(os.path.abspath(__file__))
        
        # 模型路径
        self.model_path = os.path.join(current_dir, '..', 'best.pt')
        
        # 数据库路径
        self.db_path = os.path.join(current_dir, 'yolo_detections.db')

        # 难例保存路径
        self.hard_dir = os.path.join(current_dir, '..', 'hard_examples')
        os.makedirs(self.hard_dir, exist_ok=True)
        self.get_logger().info(f"📸 难例图片将保存至: {self.hard_dir}")
        
        # 订阅的话题名
        self.image_topic = "/camera/camera/color/image_raw" 
        # 改动：使用已对齐到彩色图的深度，允许通过 ROS 参数覆盖话题名。
        self.depth_topic = self.declare_parameter(
            'depth_topic', '/camera/camera/aligned_depth_to_color/image_raw'
        ).value
        self.depth_frames = deque(maxlen=5)
        # =========================================

        self.get_logger().info(f"正在加载模型: {self.model_path}")
        self.model = YOLO(self.model_path)
        self.bridge = CvBridge()

        # 初始化数据库
        self.init_db()

        # 订阅彩色图像话题
        self.subscription = self.create_subscription(
            Image,
            self.image_topic,
            self.image_callback,
            qos_profile_sensor_data)

        # 订阅深度图像话题
        self.depth_sub = self.create_subscription(
            Image,
            self.depth_topic,
            self.depth_callback,
            qos_profile_sensor_data)

        # 发布带框图像的话题
        self.publisher_ = self.create_publisher(Image, '/yolo/image_annotated', 10)

        self.frame_id = 0
        self.get_logger().info(f"✅ 节点已启动！等待接收话题...\n彩色: {self.image_topic}\n深度: {self.depth_topic}")

    def init_db(self):
        self.conn = sqlite3.connect(self.db_path)
        self.cursor = self.conn.cursor()
        
        # 升级表结构，增加 distance 字段
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS yolo_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                frame_id INTEGER,
                class_id INTEGER,
                class_name TEXT,
                confidence REAL,
                x_center REAL, y_center REAL, width REAL, height REAL,
                distance REAL
            )
        ''')
        self.conn.commit()

    def depth_callback(self, msg):
        try:
            if msg.encoding not in ('16UC1', '32FC1'):
                self.get_logger().warning(f'不支持的深度编码: {msg.encoding}')
                return
            depth_image = self.bridge.imgmsg_to_cv2(msg, desired_encoding='passthrough')
            scale = 0.001 if msg.encoding == '16UC1' else 1.0
            self.depth_frames.append((self.stamp_ns(msg), depth_image, scale))
        except Exception as e:
            self.get_logger().error(f"深度图转换失败: {e}")

    @staticmethod
    def stamp_ns(msg):
        return msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec

    def matching_depth(self, color_stamp, color_shape):
        # 改动：只使用尺寸一致、时间最接近且相差不超过 50 毫秒的已收到深度帧。
        if color_stamp <= 0:
            return None
        matches = (
            (abs(stamp - color_stamp), depth, scale)
            for stamp, depth, scale in self.depth_frames
            if stamp > 0 and depth.shape == color_shape
        )
        match = min(matches, key=lambda item: item[0], default=None)
        if match is None or match[0] > 50_000_000:
            return None
        return match[1], match[2]

    @staticmethod
    def box_distance(depth_match, x1, y1, x2, y2):
        # 改动：取框中心附近的有效深度中位数，过滤空洞和非有限值。
        if depth_match is None:
            return None
        depth, scale = depth_match
        height, width = depth.shape
        left, right = max(0, int(np.ceil(x1))), min(width - 1, int(np.floor(x2)))
        top, bottom = max(0, int(np.ceil(y1))), min(height - 1, int(np.floor(y2)))
        cx, cy = int((x1 + x2) / 2), int((y1 + y2) / 2)
        if not (left <= cx <= right and top <= cy <= bottom):
            return None
        region = depth[max(top, cy - 2):min(bottom, cy + 2) + 1,
                       max(left, cx - 2):min(right, cx + 2) + 1]
        valid = region[np.isfinite(region) & (region > 0)]
        return float(np.median(valid)) * scale if valid.size >= 3 else None

    def image_callback(self, msg):
        try:
            cv_img = self.bridge.imgmsg_to_cv2(msg, desired_encoding='bgr8')
        except Exception as e:
            self.get_logger().error(f"图像转换失败: {e}")
            return

        color_stamp = self.stamp_ns(msg)
        timestamp = color_stamp / 1_000_000_000
        depth_match = self.matching_depth(color_stamp, cv_img.shape[:2])

        # 1. YOLO 推理（注意：为了抓取低置信度难例，这里把阈值降到0.25）
        results = self.model(cv_img, conf=0.25, verbose=False)
        result = results[0]
        distance_labels = []

        # 2. 遍历预测框
        for box in result.boxes:
            cls_id = int(box.cls[0].cpu().numpy())
            cls_name = self.model.names[cls_id]
            conf = float(box.conf[0].cpu().numpy())
            x, y, w, h = box.xywhn[0].cpu().numpy()
            
            # 获取框的像素坐标 (左上角 x1,y1 和 右下角 x2,y2)
            x1, y1, x2, y2 = box.xyxy[0].cpu().numpy()

            # ================= 选项 A：难例挖掘 =================
            # 只有在 0.30 到 0.55 之间，模型才是在“犹豫”
            if 0.30 <= conf <= 0.55:
                img_name = f"hard_{int(timestamp)}_{self.frame_id}_{cls_name}_{conf:.2f}.jpg"
                save_path = os.path.join(self.hard_dir, img_name)
                cv2.imwrite(save_path, cv_img)
                self.get_logger().info(f"📸 抓到一只难例！已保存: {img_name}")
            # ====================================================

            # 存入 SQLite 数据库 (只有 conf > 0.4 的框才存，过滤掉太差的杂音)
            if conf >= 0.4:
                # 改动：数据库和画面共用同一个测距结果，无有效深度时写入 NULL。
                distance = self.box_distance(depth_match, x1, y1, x2, y2)
                if distance is not None:
                    distance_labels.append((int(x2), int(y2), distance))
                self.cursor.execute('''
                    INSERT INTO yolo_logs (timestamp, frame_id, class_id, class_name, confidence, x_center, y_center, width, height, distance)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (timestamp, self.frame_id, cls_id, cls_name, conf, x, y, w, h, distance))

        # 每10帧提交一次，避免频繁读写伤硬盘
        if self.frame_id % 10 == 0:
            self.conn.commit()

        # 3. 画图
        annotated_frame = result.plot()
        
        for x2, y2, distance in distance_labels:
            cv2.putText(annotated_frame, f'{distance:.1f}m', (x2 - 40, y2 + 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 2)

        # 在画面左上角打上当前帧数
        cv2.putText(annotated_frame, f"Frame: {self.frame_id}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)

        # 改动：手动封装带框图像，绕开 CvBridge 输出转换的 KeyError: 16。
        # 图像仍是 BGR8，原始相机帧的时间戳和坐标系也一并保留。
        if (annotated_frame.dtype != np.uint8 or annotated_frame.ndim != 3
                or annotated_frame.shape[2] != 3):
            self.get_logger().error('带框图像格式异常，预期为三通道 uint8 BGR')
            return

        out_msg = Image()
        out_msg.height, out_msg.width = annotated_frame.shape[:2]
        out_msg.encoding = 'bgr8'
        out_msg.is_bigendian = 0
        out_msg.step = out_msg.width * 3
        out_msg.data = array('B', annotated_frame.tobytes())
        out_msg.header = msg.header
        self.publisher_.publish(out_msg)

        self.frame_id += 1
        if self.frame_id % 30 == 0:
            self.get_logger().info(f"已处理 {self.frame_id} 帧")

    def __del__(self):
        self.conn.close()


def main(args=None):
    rclpy.init(args=args)
    node = YoloRosNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        node.get_logger().info("收到 Ctrl+C，准备退出...")
    finally:
        node.conn.commit()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
