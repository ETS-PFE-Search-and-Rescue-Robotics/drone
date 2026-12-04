#!/usr/bin/env python3
"""
main.py
Main executive dashboard for Starling 2 Max / VOXL 2.
Runs real-time position tracking (QVIO) and visual AprilTag perception.
"""

import os
import sys
import time

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from qvio_tracker import QvioTracker
from tag_tracker import TagTracker
from drone_telemetry import get_system_telemetry


def clear_screen():
    print("\033[H\033[J", end="")


def main():
    print("[INIT] Starting Starling 2 Max Autonomous Core...")

    qvio = QvioTracker()
    tags = TagTracker()

    qvio.start()
    tags.start()

    time.sleep(1.0)
    print("[INIT] Services connected. Launching live dashboard...\n")

    try:
        while True:
            pose = qvio.get_pose()
            active_tags = tags.get_tags()
            telem = get_system_telemetry()

            clear_screen()
            print("======================================================================")
            print("           STARLING 2 MAX (VOXL 2) - LIVE TELEMETRY DASHBOARD          ")
            print("======================================================================")

            # 1. 3D POSITION & VIO
            status_indicator = "[OK]" if pose["state"] == "OKAY" else "[INIT]"
            zero_status = "CALIBRATED (Origin set to start point)" if pose["is_zeroed"] else "CALIBRATING..."
            print(f"\n {status_indicator} [3D POSITION - VISUAL INERTIAL ODOMETRY]")
            print(f"    State:    {pose['state']}  |  Quality: {pose['quality']}%  |  Features: {pose['features']}")
            print(f"    Zero Ref: {zero_status}")
            print(f"    -> RELATIVE: X: {pose['rel_x']:+06.2f} m  |  Y: {pose['rel_y']:+06.2f} m  |  Z: {pose['rel_z']:+06.2f} m  |  dYaw: {pose['rel_yaw']:+05.1f} deg")
            print(f"       Raw VIO:  X: {pose['raw_x']:+06.2f} m  |  Y: {pose['raw_y']:+06.2f} m  |  Z: {pose['raw_z']:+06.2f} m  |  Yaw:  {pose['yaw']:+05.1f} deg")
            print(f"       Attitude: Roll: {pose['roll']:+05.1f} deg |  Pitch: {pose['pitch']:+05.1f} deg")

            # 2. APRILTAG PERCEPTION
            print("\n [TAG] [PERCEPTION - APRILTAG DETECTOR (tracking_down)]")
            if active_tags:
                for t in active_tags:
                    if t["dist_m"] is None:
                        print(
                            f"    -> DETECTED Tag #{t['id']} | "
                            f"Cam: {t['camera']} | Pose unavailable "
                            f"(XYZ was not finite; seen {t['age_sec']}s ago)"
                        )
                    else:
                        print(
                            f"    -> DETECTED Tag #{t['id']} | "
                            f"Dist: {t['dist_m']:.2f} m | "
                            f"Cam Pose: X={t['x_cam']:+.2f}m, "
                            f"Y={t['y_cam']:+.2f}m, "
                            f"Z={t['z_cam']:+.2f}m "
                            f"(seen {t['age_sec']}s ago)"
                       )
            else:
    	        print("    No active AprilTags currently in down camera view.")

            # 3. SYSTEM HEALTH
            px4_str = "ACTIVE" if telem["px4_active"] else "INACTIVE"
            qvio_str = "ACTIVE" if telem["qvio_active"] else "INACTIVE"
            print("\n [SYS] [SYSTEM TELEMETRY]")
            print(f"    PX4 Autopilot: {px4_str}  |  QVIO Server: {qvio_str}  |  CPU Temp: {telem['cpu_temp_c']}")
            print("======================================================================")
            print(" [Press Ctrl+C to exit] - Live updating at 5 Hz")

            time.sleep(1)

    except KeyboardInterrupt:
        print("\n[STOP] Shutting down tracker services...")
        qvio.stop()
        tags.stop()
        print("[STOP] Done. Clean exit.")


if __name__ == "__main__":
    main()
