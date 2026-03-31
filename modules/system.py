"""
modules/system.py — System information and control module.

Actions: battery, info, shutdown, reboot, suspend, lock, uptime, notify
"""

import subprocess
import logging
import time
from pathlib import Path

logger = logging.getLogger("yor.modules.system")


def execute(action: str, params: dict = None) -> dict:
    """Execute a system action."""
    params = params or {}
    actions = {
        "battery": _battery,
        "info": _system_info,
        "shutdown": _shutdown,
        "reboot": _reboot,
        "suspend": _suspend,
        "lock": _lock_screen,
        "uptime": _uptime,
        "notify": lambda: _notify(params.get("message", ""), params.get("title", "Yor")),
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown system action: {action}"}

    return handler()


def _run(cmd: list, timeout: int = 5) -> tuple:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return -1, "", f"Command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"


def _battery() -> dict:
    """Get battery status from sysfs."""
    try:
        for bat in ("BAT0", "BAT1"):
            cap_path = Path(f"/sys/class/power_supply/{bat}/capacity")
            status_path = Path(f"/sys/class/power_supply/{bat}/status")
            if cap_path.exists():
                level = int(cap_path.read_text().strip())
                status = status_path.read_text().strip() if status_path.exists() else "Unknown"

                icon = "🔌" if status.lower() in ("charging", "full") else "🔋"
                return {
                    "success": True,
                    "message": f"{icon} Battery: {level}% ({status})",
                }

        return {"success": True, "message": "No battery detected (desktop?)"}
    except (ValueError, OSError) as e:
        return {"success": False, "message": f"Battery read error: {e}"}


def _system_info() -> dict:
    """Get CPU, RAM, and basic system info."""
    info_parts = []

    # CPU usage (1-second sample)
    try:
        with open("/proc/stat") as f:
            line1 = f.readline()
        time.sleep(0.3)
        with open("/proc/stat") as f:
            line2 = f.readline()

        vals1 = [int(x) for x in line1.split()[1:]]
        vals2 = [int(x) for x in line2.split()[1:]]
        idle1, idle2 = vals1[3], vals2[3]
        total1, total2 = sum(vals1), sum(vals2)
        cpu_pct = round(100 * (1 - (idle2 - idle1) / max(1, total2 - total1)), 1)
        info_parts.append(f"CPU: {cpu_pct}%")
    except (OSError, ValueError, IndexError):
        info_parts.append("CPU: N/A")

    # RAM usage
    try:
        with open("/proc/meminfo") as f:
            lines = f.readlines()
        mem = {}
        for line in lines[:5]:
            parts = line.split()
            if len(parts) >= 2:
                mem[parts[0].rstrip(":")] = int(parts[1])

        total_mb = mem.get("MemTotal", 0) / 1024
        avail_mb = mem.get("MemAvailable", 0) / 1024
        used_mb = total_mb - avail_mb
        ram_pct = round(100 * used_mb / max(1, total_mb), 1)
        info_parts.append(f"RAM: {used_mb:.0f}/{total_mb:.0f} MB ({ram_pct}%)")
    except (OSError, ValueError):
        info_parts.append("RAM: N/A")

    # Uptime
    try:
        uptime_seconds = float(Path("/proc/uptime").read_text().split()[0])
        hours = int(uptime_seconds // 3600)
        minutes = int((uptime_seconds % 3600) // 60)
        info_parts.append(f"Uptime: {hours}h {minutes}m")
    except (OSError, ValueError):
        pass

    return {"success": True, "message": " | ".join(info_parts)}


def _shutdown() -> dict:
    code, _, err = _run(["systemctl", "poweroff"])
    if code == 0:
        return {"success": True, "message": "Shutting down..."}
    return {"success": False, "message": f"Shutdown failed: {err}"}


def _reboot() -> dict:
    code, _, err = _run(["systemctl", "reboot"])
    if code == 0:
        return {"success": True, "message": "Rebooting..."}
    return {"success": False, "message": f"Reboot failed: {err}"}


def _suspend() -> dict:
    code, _, err = _run(["systemctl", "suspend"])
    if code == 0:
        return {"success": True, "message": "Suspending..."}
    return {"success": False, "message": f"Suspend failed: {err}"}


def _lock_screen() -> dict:
    """Lock screen using swaylock, hyprlock, or loginctl."""
    for cmd in [["hyprlock"], ["swaylock"], ["loginctl", "lock-session"]]:
        code, _, _ = _run(cmd)
        if code == 0:
            return {"success": True, "message": f"Screen locked ✓ ({cmd[0]})"}

    return {"success": False, "message": "No lock screen tool found (hyprlock/swaylock)"}


def _uptime() -> dict:
    try:
        uptime_seconds = float(Path("/proc/uptime").read_text().split()[0])
        hours = int(uptime_seconds // 3600)
        minutes = int((uptime_seconds % 3600) // 60)
        return {"success": True, "message": f"Uptime: {hours}h {minutes}m"}
    except (OSError, ValueError):
        return {"success": False, "message": "Could not read uptime"}


def _notify(message: str, title: str = "Yor") -> dict:
    """Send a desktop notification."""
    if not message:
        return {"success": False, "message": "No notification message provided"}

    code, _, err = _run(["notify-send", "-a", "Yor", title, message])
    if code == 0:
        return {"success": True, "message": f"Notification sent: {message}"}
    return {"success": False, "message": f"Notification failed: {err}"}
