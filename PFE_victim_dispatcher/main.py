#!/usr/bin/env python3
"""Minimal ROS 2 Foxy listener that reacts when voxl-tflite-server detects a person."""

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from voxl_msgs.msg import Aidetection

MIN_CONFIDENCE = 0.70


class HumanHelloNode(Node):
    """Subscribes to /tflite_data and runs a hook when a person is detected."""

    def __init__(self):
        super().__init__("human_hello_node")
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
            history=HistoryPolicy.KEEP_LAST,
            depth=5,
        )
        self.create_subscription(Aidetection, "/tflite_data", self.on_detection, qos)
        self.get_logger().info("Listening for humans on /tflite_data...")

    def on_detection(self, msg):
        """Handle incoming AI detection messages."""
        confidence = float(
            msg.class_confidence if msg.class_confidence > 0.0 else msg.detection_confidence
        )
        if msg.class_name.strip().lower() == "person" and confidence >= MIN_CONFIDENCE:
            print("Hello world! Human detected (conf={:.2f})".format(confidence), flush=True)
            # do stuff here


def main(args=None):
    rclpy.init(args=args)
    node = HumanHelloNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
