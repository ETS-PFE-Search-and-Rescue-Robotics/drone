#!/usr/bin/env python3
"""Geometry utilities for projecting 2D image pixels to 3D ground coordinates (meters).

Implements the pixel-to-meters projection pipeline described in ROADMAP_DRONE_VICTIM_DISPATCH.md:
1. Pixel / bounding-box center -> undistorted unit ray in camera frame (r_cam).
2. Camera frame -> body frame (extrinsics) -> QVIO fixed frame (o_fixed, d_fixed).
3. Ray intersection with the ground plane (z = z_ground) with range & direction guardrails.

Compatible with Python 3.6.9+ and NumPy 1.19.5+ (no cv2 or scipy required).
"""

import json
import math
import re
from typing import Any, Dict, Optional, Sequence, Tuple, Union

import numpy as np


# Default ModalAI Starling 2 Max (d0012_starling_2_max_c29_with_tof) extrinsics
# from /etc/modalai/extrinsics.conf (translations in meters, RPY intrinsic XYZ in degrees).
DEFAULT_BODY_TO_IMU_T = (0.0303, -0.0057, -0.0116)
DEFAULT_BODY_TO_IMU_RPY_DEG = (0.0, 0.0, 0.0)

DEFAULT_IMU_TO_HIRES_DOWN_T = (-0.08875, 0.011, 0.0348)
DEFAULT_IMU_TO_HIRES_DOWN_RPY_DEG = (0.0, 0.0, 90.0)

DEFAULT_BODY_TO_GROUND_Z = 0.0776


def rpy_intrinsic_xyz_deg_to_matrix(roll_deg, pitch_deg, yaw_deg):
    # type: (float, float, float) -> np.ndarray
    """Convert ModalAI intrinsic XYZ Tait-Bryan angles (degrees) to a 3x3 rotation matrix.

    R_parent_to_child = Rx(roll) @ Ry(pitch) @ Rz(yaw), such that
    v_parent = R_parent_to_child @ v_child.
    """
    rx = math.radians(roll_deg)
    ry = math.radians(pitch_deg)
    rz = math.radians(yaw_deg)

    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)

    mat_x = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, cx, -sx],
            [0.0, sx, cx],
        ],
        dtype=np.float64,
    )
    mat_y = np.array(
        [
            [cy, 0.0, sy],
            [0.0, 1.0, 0.0],
            [-sy, 0.0, cy],
        ],
        dtype=np.float64,
    )
    mat_z = np.array(
        [
            [cz, -sz, 0.0],
            [sz, cz, 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return mat_x @ mat_y @ mat_z


def quaternion_xyzw_to_matrix(qx, qy, qz, qw):
    # type: (float, float, float, float) -> np.ndarray
    """Convert a unit quaternion (x, y, z, w) to a 3x3 rotation matrix."""
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if norm <= 1e-12:
        raise ValueError("Quaternion has zero norm.")
    x = qx / norm
    y = qy / norm
    z = qz / norm
    w = qw / norm

    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z

    return np.array(
        [
            [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
            [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
            [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
        ],
        dtype=np.float64,
    )


def scale_camera_matrix(camera_matrix, from_size, to_size):
    # type: (np.ndarray, Tuple[int, int], Tuple[int, int]) -> np.ndarray
    """Scale a 3x3 camera intrinsic matrix K from (w_src, h_src) to (w_dst, h_dst)."""
    w_src, h_src = float(from_size[0]), float(from_size[1])
    w_dst, h_dst = float(to_size[0]), float(to_size[1])
    if w_src <= 0 or h_src <= 0 or w_dst <= 0 or h_dst <= 0:
        raise ValueError("Image dimensions must be positive.")

    sx = w_dst / w_src
    sy = h_dst / h_src

    scaled = np.array(camera_matrix, dtype=np.float64, copy=True)
    scaled[0, 0] *= sx
    scaled[0, 2] *= sx
    scaled[1, 1] *= sy
    scaled[1, 2] *= sy
    return scaled


def _strip_c_comments(text):
    # type: (str) -> str
    """Remove /* ... */ and // ... comments from ModalAI JSON-like config files."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"//.*?$", "", text, flags=re.MULTILINE)
    return text


def load_extrinsics_transform(
    extrinsics_path, parent_frame="body", child_frame="hires_down", via_frame="imu_apps"
):
    # type: (str, str, str, Optional[str]) -> Tuple[np.ndarray, np.ndarray]
    """Load (R_parent_to_child, t_child_wrt_parent) from a ModalAI extrinsics.conf file."""
    with open(extrinsics_path, "r", encoding="utf-8") as f:
        data = json.loads(_strip_c_comments(f.read()))

    entries = {}
    for item in data.get("extrinsics", []):
        key = (item["parent"], item["child"])
        t = np.asarray(item["T_child_wrt_parent"], dtype=np.float64)
        rpy = item["RPY_parent_to_child"]
        rot = rpy_intrinsic_xyz_deg_to_matrix(rpy[0], rpy[1], rpy[2])
        entries[key] = (rot, t)

    if (parent_frame, child_frame) in entries:
        return entries[(parent_frame, child_frame)]

    if via_frame is not None and (parent_frame, via_frame) in entries and (via_frame, child_frame) in entries:
        r_pv, t_pv = entries[(parent_frame, via_frame)]
        r_vc, t_vc = entries[(via_frame, child_frame)]
        r_pc = r_pv @ r_vc
        t_pc = t_pv + r_pv @ t_vc
        return r_pc, t_pc

    raise KeyError(
        "Extrinsic transform from '{}' to '{}' (via '{}') not found in {}.".format(
            parent_frame, child_frame, via_frame, extrinsics_path
        )
    )


def load_opencv_intrinsics_yaml(yaml_path):
    # type: (str) -> Dict[str, Any]
    """Parse an OpenCV YAML camera calibration file without requiring PyYAML or cv2."""
    with open(yaml_path, "r", encoding="utf-8") as f:
        text = f.read()

    def _extract_int(name):
        match = re.search(r"^\s*{}:\s*(\d+)".format(name), text, flags=re.MULTILINE)
        return int(match.group(1)) if match else None

    def _extract_matrix_data(block_name):
        pattern = r"{}:\s*!!opencv-matrix\s*(.*?)data:\s*\[(.*?)\]".format(block_name)
        match = re.search(pattern, text, flags=re.DOTALL)
        if not match:
            raise ValueError("Could not find OpenCV matrix '{}' in {}.".format(block_name, yaml_path))
        raw_vals = match.group(2).replace("\n", " ")
        vals = [float(v.strip()) for v in raw_vals.split(",") if v.strip()]
        return vals

    width = _extract_int("image_width")
    height = _extract_int("image_height")

    k_vals = _extract_matrix_data("camera_matrix")
    if len(k_vals) != 9:
        raise ValueError("Expected 9 elements in camera_matrix, got {}.".format(len(k_vals)))
    camera_matrix = np.asarray(k_vals, dtype=np.float64).reshape((3, 3))

    d_vals = _extract_matrix_data("distortion_coefficients")
    dist_coeffs = np.asarray(d_vals, dtype=np.float64)

    model_match = re.search(r"^\s*distortion_model:\s*[\"']?([A-Za-z0-9_\-]+)[\"']?", text, flags=re.MULTILINE)
    distortion_model = model_match.group(1).lower() if model_match else "plumb_bob"

    return {
        "image_size": (width, height) if width and height else None,
        "camera_matrix": camera_matrix,
        "distortion_coeffs": dist_coeffs,
        "distortion_model": distortion_model,
    }


class PixelToGroundProjector:
    """Projects 2D camera pixel coordinates onto a horizontal ground plane in meters.

    Coordinate conventions:
    - Camera frame: +X right in image, +Y down in image, +Z out of the lens.
    - Body frame (VOXL): +X forward, +Y right, +Z down (FRD), or whatever frame QVIO
      reports as `body` in `T_fixed_body`.
    - Fixed frame (QVIO): determined by `z_convention`:
        - "z_up": +Z points upward; a downward-pointing ray has d_z < 0.
        - "z_down": +Z points downward (NED); a downward-pointing ray has d_z > 0.
        - "auto": allows either sign as long as intersection parameter t is in range.
    """

    def __init__(
        self,
        camera_matrix,
        distortion_coeffs=None,
        distortion_model="plumb_bob",
        image_size=None,
        calibration_size=None,
        r_body_cam=None,
        t_body_cam=None,
        z_ground=0.0,
        z_convention="z_up",
        min_range_m=0.4,
        max_range_m=15.0,
        min_abs_dz=0.05,
        undistort_iters=15,
    ):
        # type: (Sequence[Sequence[float]], Optional[Sequence[float]], str, Optional[Tuple[int, int]], Optional[Tuple[int, int]], Optional[Sequence[Sequence[float]]], Optional[Sequence[float]], float, str, float, float, float, int) -> None
        K = np.asarray(camera_matrix, dtype=np.float64)
        if K.shape != (3, 3):
            raise ValueError("camera_matrix must have shape (3, 3).")

        if calibration_size is not None and image_size is not None and tuple(calibration_size) != tuple(image_size):
            K = scale_camera_matrix(K, calibration_size, image_size)

        self.camera_matrix = K
        self.fx = float(K[0, 0])
        self.fy = float(K[1, 1])
        self.cx = float(K[0, 2])
        self.cy = float(K[1, 2])
        if self.fx == 0.0 or self.fy == 0.0:
            raise ValueError("Focal lengths fx and fy must be non-zero.")

        self.image_size = tuple(image_size) if image_size is not None else None
        self.distortion_coeffs = (
            np.asarray(distortion_coeffs, dtype=np.float64).ravel()
            if distortion_coeffs is not None
            else np.zeros(5, dtype=np.float64)
        )
        self.distortion_model = distortion_model.lower()
        if self.distortion_model not in ("plumb_bob", "radtan", "rational_polynomial", "fisheye", "equidistant"):
            raise ValueError("Unsupported distortion_model: {}".format(distortion_model))

        if r_body_cam is not None and t_body_cam is not None:
            self.r_body_cam = np.asarray(r_body_cam, dtype=np.float64)
            self.t_body_cam = np.asarray(t_body_cam, dtype=np.float64).ravel()
        else:
            r_bi = rpy_intrinsic_xyz_deg_to_matrix(*DEFAULT_BODY_TO_IMU_RPY_DEG)
            t_bi = np.asarray(DEFAULT_BODY_TO_IMU_T, dtype=np.float64)
            r_ic = rpy_intrinsic_xyz_deg_to_matrix(*DEFAULT_IMU_TO_HIRES_DOWN_RPY_DEG)
            t_ic = np.asarray(DEFAULT_IMU_TO_HIRES_DOWN_T, dtype=np.float64)
            self.r_body_cam = r_bi @ r_ic
            self.t_body_cam = t_bi + r_bi @ t_ic

        if self.r_body_cam.shape != (3, 3):
            raise ValueError("r_body_cam must have shape (3, 3).")
        if self.t_body_cam.shape != (3,):
            raise ValueError("t_body_cam must have shape (3,).")

        self.z_ground = float(z_ground)
        if z_convention not in ("z_up", "z_down", "auto"):
            raise ValueError("z_convention must be 'z_up', 'z_down', or 'auto'.")
        self.z_convention = z_convention
        self.min_range_m = float(min_range_m)
        self.max_range_m = float(max_range_m)
        self.min_abs_dz = float(min_abs_dz)
        self.undistort_iters = int(undistort_iters)

    @classmethod
    def from_config_files(
        cls,
        intrinsics_yaml_path,
        extrinsics_conf_path=None,
        image_size=(1024, 768),
        camera_frame="hires_down",
        z_ground=0.0,
        z_convention="z_up",
        min_range_m=0.4,
        max_range_m=15.0,
    ):
        # type: (str, Optional[str], Optional[Tuple[int, int]], str, float, str, float, float) -> PixelToGroundProjector
        """Create a projector from ModalAI OpenCV YAML intrinsics and extrinsics.conf."""
        intr = load_opencv_intrinsics_yaml(intrinsics_yaml_path)
        r_bc, t_bc = (None, None)
        if extrinsics_conf_path is not None:
            r_bc, t_bc = load_extrinsics_transform(
                extrinsics_conf_path, parent_frame="body", child_frame=camera_frame, via_frame="imu_apps"
            )

        return cls(
            camera_matrix=intr["camera_matrix"],
            distortion_coeffs=intr["distortion_coeffs"],
            distortion_model=intr["distortion_model"],
            image_size=image_size,
            calibration_size=intr["image_size"],
            r_body_cam=r_bc,
            t_body_cam=t_bc,
            z_ground=z_ground,
            z_convention=z_convention,
            min_range_m=min_range_m,
            max_range_m=max_range_m,
        )

    def bbox_to_pixel(self, x_min, y_min, x_max, y_max, normalized=False):
        # type: (float, float, float, float, bool) -> Tuple[float, float]
        """Return the center (u, v) in pixels of a 2D bounding box."""
        u = 0.5 * (float(x_min) + float(x_max))
        v = 0.5 * (float(y_min) + float(y_max))
        if normalized:
            if self.image_size is None:
                raise ValueError("image_size must be set to convert normalized bbox coordinates.")
            u *= float(self.image_size[0])
            v *= float(self.image_size[1])
        return u, v

    def undistort_pixel_to_ray(self, u, v):
        # type: (float, float) -> np.ndarray
        """Convert pixel coordinates (u, v) into a unit 3D ray in the camera frame."""
        xd = (float(u) - self.cx) / self.fx
        yd = (float(v) - self.cy) / self.fy

        if self.distortion_coeffs.size == 0 or np.all(self.distortion_coeffs == 0.0):
            xu, yu = xd, yd
        elif self.distortion_model in ("fisheye", "equidistant"):
            xu, yu = self._undistort_fisheye(xd, yd)
        else:
            xu, yu = self._undistort_plumb_bob(xd, yd)

        ray = np.array([xu, yu, 1.0], dtype=np.float64)
        ray /= np.linalg.norm(ray)
        return ray

    def _undistort_plumb_bob(self, xd, yd):
        # type: (float, float) -> Tuple[float, float]
        """Iterative Brown-Conrady / plumb-bob undistortion matching OpenCV's undistortPoints."""
        d = self.distortion_coeffs
        k1 = float(d[0]) if d.size > 0 else 0.0
        k2 = float(d[1]) if d.size > 1 else 0.0
        p1 = float(d[2]) if d.size > 2 else 0.0
        p2 = float(d[3]) if d.size > 3 else 0.0
        k3 = float(d[4]) if d.size > 4 else 0.0
        k4 = float(d[5]) if d.size > 5 else 0.0
        k5 = float(d[6]) if d.size > 6 else 0.0
        k6 = float(d[7]) if d.size > 7 else 0.0

        x, y = xd, yd
        for _ in range(self.undistort_iters):
            r2 = x * x + y * y
            r4 = r2 * r2
            r6 = r4 * r2
            num = 1.0 + k1 * r2 + k2 * r4 + k3 * r6
            den = 1.0 + k4 * r2 + k5 * r4 + k6 * r6
            if abs(num) < 1e-12:
                break
            icdist = den / num
            delta_x = 2.0 * p1 * x * y + p2 * (r2 + 2.0 * x * x)
            delta_y = p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * x * y
            x_next = (xd - delta_x) * icdist
            y_next = (yd - delta_y) * icdist
            if abs(x_next - x) < 1e-12 and abs(y_next - y) < 1e-12:
                x, y = x_next, y_next
                break
            x, y = x_next, y_next
        return x, y

    def _undistort_fisheye(self, xd, yd):
        # type: (float, float) -> Tuple[float, float]
        """Iterative equidistant/fisheye undistortion."""
        d = self.distortion_coeffs
        k1 = float(d[0]) if d.size > 0 else 0.0
        k2 = float(d[1]) if d.size > 1 else 0.0
        k3 = float(d[2]) if d.size > 2 else 0.0
        k4 = float(d[3]) if d.size > 3 else 0.0

        rd = math.hypot(xd, yd)
        if rd < 1e-12:
            return xd, yd

        theta = rd
        for _ in range(self.undistort_iters):
            t2 = theta * theta
            t4 = t2 * t2
            t6 = t4 * t2
            t8 = t4 * t4
            poly = 1.0 + k1 * t2 + k2 * t4 + k3 * t6 + k4 * t8
            f = theta * poly - rd
            df = 1.0 + 3.0 * k1 * t2 + 5.0 * k2 * t4 + 7.0 * k3 * t6 + 9.0 * k4 * t8
            if abs(df) < 1e-12:
                break
            step = f / df
            theta -= step
            if abs(step) < 1e-12:
                break

        theta = max(-0.5 * math.pi + 1e-6, min(0.5 * math.pi - 1e-6, theta))
        scale = math.tan(theta) / rd
        return xd * scale, yd * scale

    def ray_in_fixed_frame(self, r_cam, drone_position, drone_quat_xyzw):
        # type: (np.ndarray, Sequence[float], Sequence[float]) -> Tuple[np.ndarray, np.ndarray]
        """Transform a camera-frame unit ray into (origin_fixed, dir_fixed) in QVIO fixed frame."""
        p_fixed_body = np.asarray(drone_position, dtype=np.float64).ravel()
        if p_fixed_body.shape != (3,):
            raise ValueError("drone_position must have 3 elements (x, y, z).")

        qx, qy, qz, qw = [float(v) for v in drone_quat_xyzw]
        r_fixed_body = quaternion_xyzw_to_matrix(qx, qy, qz, qw)

        origin_fixed = p_fixed_body + r_fixed_body @ self.t_body_cam
        dir_fixed = r_fixed_body @ (self.r_body_cam @ r_cam)
        dir_fixed /= np.linalg.norm(dir_fixed)
        return origin_fixed, dir_fixed

    def intersect_ground_plane(self, origin_fixed, dir_fixed, z_ground=None):
        # type: (np.ndarray, np.ndarray, Optional[float]) -> Dict[str, Any]
        """Intersect a 3D ray with the horizontal plane z = z_ground."""
        z_g = self.z_ground if z_ground is None else float(z_ground)
        dz = float(dir_fixed[2])

        if abs(dz) < self.min_abs_dz:
            return {
                "valid": False,
                "reason": "ray_too_horizontal",
                "point_fixed": None,
                "distance_m": None,
            }

        if self.z_convention == "z_up" and dz >= 0.0:
            return {
                "valid": False,
                "reason": "ray_pointing_upward",
                "point_fixed": None,
                "distance_m": None,
            }
        if self.z_convention == "z_down" and dz <= 0.0:
            return {
                "valid": False,
                "reason": "ray_pointing_upward",
                "point_fixed": None,
                "distance_m": None,
            }

        t = (z_g - float(origin_fixed[2])) / dz
        if t < self.min_range_m or t > self.max_range_m:
            return {
                "valid": False,
                "reason": "range_out_of_bounds",
                "point_fixed": None,
                "distance_m": t,
            }

        point = np.array(
            [
                float(origin_fixed[0]) + t * float(dir_fixed[0]),
                float(origin_fixed[1]) + t * float(dir_fixed[1]),
                z_g,
            ],
            dtype=np.float64,
        )
        return {
            "valid": True,
            "reason": None,
            "point_fixed": point,
            "distance_m": t,
        }

    def project_pixel_detailed(self, u, v, drone_position, drone_quat_xyzw, z_ground=None):
        # type: (float, float, Sequence[float], Sequence[float], Optional[float]) -> Dict[str, Any]
        """Full pixel-to-meters projection with intermediate ray and validation details."""
        r_cam = self.undistort_pixel_to_ray(u, v)
        origin_fixed, dir_fixed = self.ray_in_fixed_frame(r_cam, drone_position, drone_quat_xyzw)
        result = self.intersect_ground_plane(origin_fixed, dir_fixed, z_ground=z_ground)
        result["pixel"] = (float(u), float(v))
        result["ray_cam"] = r_cam
        result["ray_origin_fixed"] = origin_fixed
        result["ray_dir_fixed"] = dir_fixed
        return result

    def project_pixel(self, u, v, drone_position, drone_quat_xyzw, z_ground=None):
        # type: (float, float, Sequence[float], Sequence[float], Optional[float]) -> Optional[np.ndarray]
        """Project pixel (u, v) to 3D ground coordinates [x, y, z] in meters, or None if invalid."""
        result = self.project_pixel_detailed(u, v, drone_position, drone_quat_xyzw, z_ground=z_ground)
        return result["point_fixed"] if result["valid"] else None

    def project_bbox(
        self,
        x_min,
        y_min,
        x_max,
        y_max,
        drone_position,
        drone_quat_xyzw,
        normalized=False,
        z_ground=None,
    ):
        # type: (float, float, float, float, Sequence[float], Sequence[float], bool, Optional[float]) -> Optional[np.ndarray]
        """Project a 2D bounding box center to 3D ground coordinates [x, y, z] in meters."""
        u, v = self.bbox_to_pixel(x_min, y_min, x_max, y_max, normalized=normalized)
        return self.project_pixel(u, v, drone_position, drone_quat_xyzw, z_ground=z_ground)
