"""
drone_telemetry.py
Monitors onboard computer CPU temperature, memory, and PX4 flight status.
"""

import subprocess


def get_system_telemetry():
    """Reads system stats from Linux and VOXL services."""
    stats = {
        "cpu_temp_c": "N/A",
        "cpu_usage_pct": "N/A",
        "px4_active": False,
        "qvio_active": False,
    }

    # Check thermal zone
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
            temp_raw = int(f.read().strip())
            stats["cpu_temp_c"] = f"{temp_raw / 1000.0:.1f} C"
    except Exception:
        pass

    # Check services status
    try:
        qvio_check = subprocess.getoutput("systemctl is-active voxl-qvio-server")
        stats["qvio_active"] = "active" in qvio_check
    except Exception:
        pass

    try:
        px4_check = subprocess.getoutput("systemctl is-active voxl-px4")
        stats["px4_active"] = "active" in px4_check
    except Exception:
        pass

    return stats
