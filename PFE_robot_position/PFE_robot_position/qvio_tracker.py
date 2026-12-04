"""
qvio_tracker.py
Monitors real-time 3D position and orientation from VOXL QVIO server.
"""

import re
import subprocess
import threading
import time


class QvioTracker:
    def __init__(self):
        self._pose_regex = re.compile(
            r"\|\s*([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s*\|"
        )
        self._rpy_regex = re.compile(
            r"\|\s*[-0-9.]+\s+[-0-9.]+\s+[-0-9.]+\|\s*([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)\s*\|"
        )
        self._quality_regex = re.compile(r"\|\s*(\d+)\s*\|\s*(\d+)%\s*\|\s*([A-Za-z]+)")

        self.lock = threading.Lock()
        self.raw_x = 0.0
        self.raw_y = 0.0
        self.raw_z = 0.0
        self.rel_x = 0.0
        self.rel_y = 0.0
        self.rel_z = 0.0
        self.origin_x = None
        self.origin_y = None
        self.origin_z = None
        self.origin_yaw = None

        self.roll = 0.0
        self.pitch = 0.0
        self.yaw = 0.0
        self.rel_yaw = 0.0
        self.features = 0
        self.quality = 0
        self.state = "INIT"
        self.last_update = 0.0

        self._running = False
        self._thread = None
        self._proc = None

    def reset_origin(self):
        """Re-zero the reference position to the current location."""
        with self.lock:
            self.origin_x = self.raw_x
            self.origin_y = self.raw_y
            self.origin_z = self.raw_z
            self.origin_yaw = self.yaw
            self.rel_x = 0.0
            self.rel_y = 0.0
            self.rel_z = 0.0
            self.rel_yaw = 0.0

    def start(self):
        """Starts background tracking thread."""
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """Stops tracking."""
        self._running = False
        if self._proc:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def _run_loop(self):
        while self._running:
            try:
                self._proc = subprocess.Popen(
                    ["voxl-inspect-qvio"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    universal_newlines=True,
                    bufsize=1,
                )

                for line in self._proc.stdout:
                    if not self._running:
                        break
                    line = line.strip()
                    if not line:
                        continue

                    pose_match = self._pose_regex.search(line)
                    rpy_match = self._rpy_regex.search(line)
                    q_match = self._quality_regex.search(line)

                    if pose_match and rpy_match:
                        with self.lock:
                            self.raw_x = float(pose_match.group(1))
                            self.raw_y = float(pose_match.group(2))
                            self.raw_z = float(pose_match.group(3))

                            self.roll = float(rpy_match.group(1))
                            self.pitch = float(rpy_match.group(2))
                            self.yaw = float(rpy_match.group(3))

                            if q_match:
                                self.features = int(q_match.group(1))
                                self.quality = int(q_match.group(2))
                                self.state = q_match.group(3)

                            # Auto-zero on first good reading
                            if self.origin_x is None and self.state == "OKAY":
                                self.origin_x = self.raw_x
                                self.origin_y = self.raw_y
                                self.origin_z = self.raw_z
                                self.origin_yaw = self.yaw

                            if self.origin_x is not None:
                                self.rel_x = self.raw_x - self.origin_x
                                self.rel_y = self.raw_y - self.origin_y
                                self.rel_z = self.raw_z - self.origin_z
                                dyaw = self.yaw - self.origin_yaw
                                while dyaw > 180: dyaw -= 360
                                while dyaw < -180: dyaw += 360
                                self.rel_yaw = dyaw

                            self.last_update = time.time()
            except Exception as e:
                time.sleep(1.0)

    def get_pose(self):
        """Returns snapshot of latest position and attitude."""
        with self.lock:
            return {
                "rel_x": self.rel_x,
                "rel_y": self.rel_y,
                "rel_z": self.rel_z,
                "raw_x": self.raw_x,
                "raw_y": self.raw_y,
                "raw_z": self.raw_z,
                "roll": self.roll,
                "pitch": self.pitch,
                "yaw": self.yaw,
                "rel_yaw": self.rel_yaw,
                "is_zeroed": self.origin_x is not None,
                "features": self.features,
                "quality": self.quality,
                "state": self.state,
                "age_sec": round(time.time() - self.last_update, 2) if self.last_update else 999.0,
            }
