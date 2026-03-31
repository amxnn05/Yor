"""
modules/volume.py — Volume control module using pamixer.

Actions: up, down, set, mute, unmute, get
"""

import subprocess
import logging

logger = logging.getLogger("yor.modules.volume")


def execute(action: str, params: dict = None) -> dict:
    """Execute a volume action."""
    params = params or {}
    actions = {
        "up": lambda: _volume_change("--increase", params.get("step", 5)),
        "down": lambda: _volume_change("--decrease", params.get("step", 5)),
        "set": lambda: _volume_set(params.get("level", 50)),
        "mute": _volume_mute,
        "unmute": _volume_unmute,
        "get": _volume_get,
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown volume action: {action}"}

    return handler()


def _run(cmd: list) -> tuple:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return -1, "", "pamixer not found"
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"


def _volume_change(flag: str, step: int) -> dict:
    code, _, err = _run(["pamixer", flag, str(step)])
    if code != 0:
        return {"success": False, "message": f"Volume change failed: {err}"}

    # Get new level
    _, level, _ = _run(["pamixer", "--get-volume"])
    direction = "↑" if "increase" in flag else "↓"
    return {"success": True, "message": f"Volume {direction} → {level}%"}


def _volume_set(level: int) -> dict:
    level = max(0, min(100, level))
    code, _, err = _run(["pamixer", "--set-volume", str(level)])
    if code == 0:
        return {"success": True, "message": f"Volume set to {level}%"}
    return {"success": False, "message": f"Failed to set volume: {err}"}


def _volume_mute() -> dict:
    code, _, err = _run(["pamixer", "--mute"])
    if code == 0:
        return {"success": True, "message": "Audio muted 🔇"}
    return {"success": False, "message": f"Failed to mute: {err}"}


def _volume_unmute() -> dict:
    code, _, err = _run(["pamixer", "--unmute"])
    if code == 0:
        _, level, _ = _run(["pamixer", "--get-volume"])
        return {"success": True, "message": f"Audio unmuted 🔊 ({level}%)"}
    return {"success": False, "message": f"Failed to unmute: {err}"}


def _volume_get() -> dict:
    code, level, err = _run(["pamixer", "--get-volume"])
    if code != 0:
        return {"success": False, "message": f"Failed to get volume: {err}"}

    _, mute_str, _ = _run(["pamixer", "--get-mute"])
    muted = mute_str.lower() == "true"

    return {
        "success": True,
        "message": f"Volume: {level}%" + (" (muted)" if muted else ""),
    }
