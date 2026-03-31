"""
modules/hyprland.py — Hyprland window manager control via hyprctl.

Actions: workspace, fullscreen, close_window, toggle_float, move, split
"""

import subprocess
import logging

logger = logging.getLogger("yor.modules.hyprland")


def execute(action: str, params: dict = None) -> dict:
    """Execute a Hyprland action."""
    params = params or {}
    actions = {
        "workspace": lambda: _workspace(params.get("number", 1)),
        "fullscreen": _fullscreen,
        "close_window": _close_window,
        "toggle_float": _toggle_float,
        "move": lambda: _move_window(params.get("direction", "l")),
        "focus": lambda: _focus(params.get("direction", "l")),
        "split": lambda: _split(params.get("orientation", "h")),
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown hyprland action: {action}"}

    return handler()


def _dispatch(cmd: str) -> dict:
    """Run a hyprctl dispatch command."""
    try:
        result = subprocess.run(
            ["hyprctl", "dispatch", cmd],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            return {"success": True, "message": f"hyprctl dispatch {cmd} ✓"}
        return {"success": False, "message": f"hyprctl error: {result.stderr.strip()}"}
    except FileNotFoundError:
        return {"success": False, "message": "hyprctl not found. Is Hyprland running?"}
    except subprocess.TimeoutExpired:
        return {"success": False, "message": "hyprctl timed out"}


def _dispatch_args(cmd: str, *args) -> dict:
    """Run a hyprctl dispatch command with arguments."""
    try:
        full_cmd = ["hyprctl", "dispatch", cmd] + list(args)
        result = subprocess.run(
            full_cmd,
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            return {"success": True, "message": f"hyprctl dispatch {cmd} {' '.join(args)} ✓"}
        return {"success": False, "message": f"hyprctl error: {result.stderr.strip()}"}
    except FileNotFoundError:
        return {"success": False, "message": "hyprctl not found"}
    except subprocess.TimeoutExpired:
        return {"success": False, "message": "hyprctl timed out"}


def _workspace(number: int) -> dict:
    return _dispatch_args("workspace", str(number))


def _fullscreen() -> dict:
    return _dispatch("fullscreen")


def _close_window() -> dict:
    return _dispatch("killactive")


def _toggle_float() -> dict:
    return _dispatch("togglefloating")


def _move_window(direction: str) -> dict:
    dir_map = {"l": "l", "r": "r", "u": "u", "d": "d",
               "left": "l", "right": "r", "up": "u", "down": "d"}
    d = dir_map.get(direction, direction)
    return _dispatch_args("movewindow", d)


def _focus(direction: str) -> dict:
    dir_map = {"l": "l", "r": "r", "u": "u", "d": "d",
               "left": "l", "right": "r", "up": "u", "down": "d"}
    d = dir_map.get(direction, direction)
    return _dispatch_args("movefocus", d)


def _split(orientation: str) -> dict:
    # Toggle split direction
    return _dispatch("togglesplit")
