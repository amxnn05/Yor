"""
modules/brightness.py — Brightness control module using brightnessctl.

Actions: up, down, set, get
"""

import subprocess
import logging

logger = logging.getLogger("yor.modules.brightness")


def execute(action: str, params: dict = None) -> dict:
    """Execute a brightness action."""
    params = params or {}
    actions = {
        "up": lambda: _brightness_change("+", params.get("step", 10)),
        "down": lambda: _brightness_change("-", params.get("step", 10)),
        "set": lambda: _brightness_set(params.get("level", 50)),
        "get": _brightness_get,
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown brightness action: {action}"}

    return handler()


def _run(cmd: list) -> tuple:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return -1, "", "brightnessctl not found"
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"


def _brightness_change(direction: str, step: int) -> dict:
    arg = f"{step}%{direction}"
    code, out, err = _run(["brightnessctl", "set", arg])
    if code != 0:
        return {"success": False, "message": f"Brightness change failed: {err}"}

    level = _get_percent()
    icon = "☀" if direction == "+" else "🔅"
    return {"success": True, "message": f"Brightness {icon} → {level}%"}


def _brightness_set(level: int) -> dict:
    level = max(1, min(100, level))
    code, _, err = _run(["brightnessctl", "set", f"{level}%"])
    if code == 0:
        return {"success": True, "message": f"Brightness set to {level}%"}
    return {"success": False, "message": f"Failed to set brightness: {err}"}


def _brightness_get() -> dict:
    level = _get_percent()
    if level is not None:
        return {"success": True, "message": f"Brightness: {level}%"}
    return {"success": False, "message": "Failed to get brightness"}


def _get_percent() -> int:
    """Get current brightness as percentage."""
    try:
        code, out, _ = _run(["brightnessctl", "info"])
        if code == 0:
            # Parse "(XX%)" from output
            for part in out.split():
                if part.startswith("(") and part.endswith("%)"):
                    return int(part[1:-2])
    except (ValueError, IndexError):
        pass
    return None
