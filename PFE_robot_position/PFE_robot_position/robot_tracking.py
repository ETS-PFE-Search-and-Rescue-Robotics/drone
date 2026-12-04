import json
import math

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import PoseStamped
from std_msgs.msg import String

# voxl_mpa_to_ros2 publishes best-effort; match it so the subscriptions connect.
QOS = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)


def finite_or_none(value):
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def pose_stamped_dict(msg):
    """Convert a PoseStamped message to a dict with the same structure as the
    message itself (header + pose + position/orientation), so the JSON output
    looks like `ros2 topic echo /tag_detections`."""
    p = msg.pose.position
    q = msg.pose.orientation

    return {
        "header": {
            "stamp": {
                "sec": msg.header.stamp.sec,
                "nanosec": msg.header.stamp.nanosec,
            },
            "frame_id": msg.header.frame_id,
        },
        "pose": {
            "position": {
                "x": finite_or_none(p.x),
                "y": finite_or_none(p.y),
                "z": finite_or_none(p.z),
            },
            # Quaternion components in x, y, z, w order.
            "orientation": {
                "x": finite_or_none(q.x),
                "y": finite_or_none(q.y),
                "z": finite_or_none(q.z),
                "w": finite_or_none(q.w),
            },
        },
    }


def stamp_ns(record):
    stamp = record["header"]["stamp"]
    return stamp["sec"] * 1_000_000_000 + stamp["nanosec"]


def age_sec(record, now_ns):
    return (now_ns - stamp_ns(record)) / 1e9


class TrackingNode(Node):
    def __init__(self):
        super().__init__("tracking_node")

        # Latest messages, cached from the subscriptions (replaces the
        # QvioTracker / TagTracker pollers of the old node).
        self.latest_qvio = None    # last /qvio message, as pose_stamped_dict
        self.latest_tag = None     # (tag_id, pose_stamped_dict) of last detection

        self.pose_pub = self.create_publisher(String, "/tracking/qvio", 10)
        self.tags_pub = self.create_publisher(String, "/tracking/apriltags", 10)
        self.robot_tracking_pub = self.create_publisher(
            String, "/robot_tracking", 10
        )

        self.create_subscription(PoseStamped, "/qvio", self.qvio_callback, QOS)
        self.create_subscription(
            PoseStamped, "/tag_detections", self.tag_callback, QOS
        )

        # Poll the caches and publish at 10 Hz, like the old node.
        self.timer = self.create_timer(0.1, self.publish_tracking)

    def qvio_callback(self, msg):
        self.latest_qvio = pose_stamped_dict(msg)

    def tag_callback(self, msg):
        tag_frame_id = msg.header.frame_id
        tag_id = int(tag_frame_id) if tag_frame_id.isdigit() else tag_frame_id
        tag = pose_stamped_dict(msg)
        self.latest_tag = (tag_id, tag)

        # Latest tag position AND orientation, plus latest QVIO position and
        # orientation, in the same structure as a PoseStamped message.
        output = {
            "tag_id": tag_id,
            "tag": tag,
            "qvio": self.latest_qvio,
        }
        ros_msg = String()
        ros_msg.data = json.dumps(output, allow_nan=False)
        self.robot_tracking_pub.publish(ros_msg)

        # Display both poses in the console.
        tp = tag["pose"]["position"]
        if self.latest_qvio is None:
            self.get_logger().warning(
                f"Tag {tag_id}: xyz=({tp['x']:.3f}, {tp['y']:.3f}, {tp['z']:.3f}) m"
                " | QVIO: no message received yet!"
            )
        else:
            qp = self.latest_qvio["pose"]["position"]
            self.get_logger().info(
                f"Tag {tag_id}: "
                f"xyz=({tp['x']:.3f}, {tp['y']:.3f}, {tp['z']:.3f}) m | "
                f"QVIO xyz=({qp['x']:.3f}, {qp['y']:.3f}, {qp['z']:.3f}) m"
            )

    def publish_tracking(self):
        now_ns = self.get_clock().now().nanoseconds

        # --- /tracking/qvio ---
        if self.latest_qvio is not None:
            q = self.latest_qvio
            qvio_msg = String()
            qvio_msg.data = json.dumps({
                "position_m": [
                    q["pose"]["position"]["x"],
                    q["pose"]["position"]["y"],
                    q["pose"]["position"]["z"],
                ],
                "orientation_xyzw": [
                    q["pose"]["orientation"]["x"],
                    q["pose"]["orientation"]["y"],
                    q["pose"]["orientation"]["z"],
                    q["pose"]["orientation"]["w"],
                ],
                "age_sec": finite_or_none(age_sec(q, now_ns)),
            }, allow_nan=False)
            self.pose_pub.publish(qvio_msg)
        else:
            self.get_logger().warning(
                "No /qvio message received yet.", throttle_duration_sec=5.0
            )

        # --- /tracking/apriltags ---
        if self.latest_tag is not None:
            tag_id, tag = self.latest_tag
            p = tag["pose"]["position"]
            detections = [{
                "id": tag_id,
                "camera": tag["header"]["frame_id"],
                "pose_valid": p["x"] is not None,
                "position_camera_m": (
                    [p["x"], p["y"], p["z"]] if p["x"] is not None else None
                ),
                "distance_m": None,  # not provided by /tag_detections
                "age_sec": finite_or_none(age_sec(tag, now_ns)),
            }]

            tags_msg = String()
            tags_msg.data = json.dumps(detections, allow_nan=False)
            self.tags_pub.publish(tags_msg)
        else:
            self.get_logger().warning(
                "No /tag_detections message received yet.",
                throttle_duration_sec=5.0,
            )


def main():
    rclpy.init()
    node = TrackingNode()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()

