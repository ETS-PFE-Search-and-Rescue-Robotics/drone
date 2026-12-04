"""
tag_tracker.py
Reads AprilTag detections from voxl-inspect-tags.
"""

import math
import re
import subprocess
import threading
import time


class TagTracker:
    def __init__(self):
        self._id_regex = re.compile(r"\bid:\s*(\d+)")
        self._cam_regex = re.compile(r"\bcam:\s*([^\s]+)")
        self._xyz_regex = re.compile(r"\bXYZ:\s*(\S+)\s+(\S+)\s+(\S+)")

        self.lock = threading.Lock()
        self.detected_tags = {}
        self.last_detection_time = 0.0

        self._running = False
        self._thread = None
        self._proc = None

    def start(self):
        """Starts the background tag tracking thread."""
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """Stops tag tracking."""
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
                    ["voxl-inspect-tags"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    universal_newlines=True,
                    bufsize=1,
                )

                current_id = None
                current_xyz = None

                for line in self._proc.stdout:
                    if not self._running:
                        break

                    line = line.strip()
                    if not line:
                        continue

                    # Each new id starts a new detection record.
                    id_match = self._id_regex.search(line)
                    if id_match:
                        current_id = int(id_match.group(1))
                        current_xyz = None

                    # Your output uses "XYZ:", not "T_tag_wrt_cam:".
                    xyz_match = self._xyz_regex.search(line)
                    if xyz_match:
                        try:
                            current_xyz = tuple(
                                float(xyz_match.group(i)) for i in range(1, 4)
                            )
                        except ValueError:
                            current_xyz = None

                    # In your output, cam appears after XYZ. Save the record here.
                    cam_match = self._cam_regex.search(line)
                    if cam_match and current_id is not None:
                        camera = cam_match.group(1)

                        # This dashboard is for the down camera.
                        if camera == "tracking_down":
                            xyz_is_valid = (
                                current_xyz is not None
                                and all(math.isfinite(v) for v in current_xyz)
                            )

                            if xyz_is_valid:
                                tx, ty, tz = current_xyz
                                dist = math.sqrt(tx * tx + ty * ty + tz * tz)
                            else:
                                tx = ty = tz = dist = None

                            now = time.time()
                            item = {
                                "id": current_id,
                                "camera": camera,
                                "x_cam": tx,
                                "y_cam": ty,
                                "z_cam": tz,
                                "dist_m": dist,
                                "timestamp": now,
                            }

                            with self.lock:
                                self.detected_tags[(camera, current_id)] = item
                                self.last_detection_time = now

                        # Clear the current record after its cam line.
                        current_id = None
                        current_xyz = None

            except Exception as exc:
                print(f"[TAG] Error reading voxl-inspect-tags: {exc}")
                time.sleep(1.0)

            if self._running:
                time.sleep(0.2)

    def get_tags(self):
        """Returns detections seen within the last 3 seconds."""
        now = time.time()
        with self.lock:
            active = []
            for data in self.detected_tags.values():
                age = round(now - data["timestamp"], 1)
                if age <= 3.0:
                    item = dict(data)
                    item["age_sec"] = age
                    active.append(item)
            return active

