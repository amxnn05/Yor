"""
modules/apps.py — Application launcher module.

Actions: open, close, list
Maps common app names to actual executable names.
"""

import subprocess
import logging
import os
import signal

logger = logging.getLogger("yor.modules.apps")

# Map friendly names to actual executable names
APP_ALIASES = {
    # Browsers
    "browser": "firefox",
    "firefox": "firefox",
    "chrome": "google-chrome-stable",
    "chromium": "chromium",
    "brave": "brave",
    # Terminals
    "terminal": "kitty",
    "kitty": "kitty",
    "alacritty": "alacritty",
    "foot": "foot",
    # Editors
    "code": "code",
    "vscode": "code",
    "vim": "nvim",
    "neovim": "nvim",
    "nano": "nano",
    # File managers
    "files": "thunar",
    "thunar": "thunar",
    "nautilus": "nautilus",
    "dolphin": "dolphin",
    "nemo": "nemo",
    # Media
    "spotify": "spotify",
    "vlc": "vlc",
    "mpv": "mpv",
    # Communication
    "discord": "discord",
    "telegram": "telegram-desktop",
    "slack": "slack",
    # Utilities
    "calculator": "gnome-calculator",
    "screenshot": "grim",
    "obs": "obs",
    "gimp": "gimp",
    "blender": "blender",
    # System
    "settings": "gnome-control-center",
    "monitor": "btop",
    "htop": "htop",
}


def execute(action: str, params: dict = None) -> dict:
    """Execute an app action."""
    params = params or {}
    actions = {
        "open": lambda: _app_open(params.get("app", "")),
        "close": lambda: _app_close(params.get("app", "")),
        "list": _app_list,
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown app action: {action}"}

    return handler()


def _resolve_app(name: str) -> str:
    """Resolve friendly name to executable."""
    name_lower = name.lower().strip()
    return APP_ALIASES.get(name_lower, name_lower)


def _app_open(app: str) -> dict:
    if not app:
        return {"success": False, "message": "No app specified. Usage: open <app_name>"}

    executable = _resolve_app(app)

    try:
        # Launch detached from the assistant process
        subprocess.Popen(
            [executable],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"success": True, "message": f"Launched {app} ({executable}) ✓"}
    except FileNotFoundError:
        return {"success": False, "message": f"App not found: {executable}"}
    except Exception as e:
        return {"success": False, "message": f"Failed to open {app}: {e}"}


def _app_close(app: str) -> dict:
    if not app:
        return {"success": False, "message": "No app specified. Usage: close <app_name>"}

    executable = _resolve_app(app)

    try:
        # Find PIDs
        result = subprocess.run(
            ["pgrep", "-f", executable],
            capture_output=True, text=True, timeout=5,
        )
        pids = result.stdout.strip().split("\n")
        pids = [p.strip() for p in pids if p.strip()]

        if not pids:
            return {"success": False, "message": f"No running process found for: {app}"}

        # Send SIGTERM (graceful)
        for pid in pids:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                continue

        return {"success": True, "message": f"Closed {app} (sent SIGTERM to {len(pids)} process(es)) ✓"}

    except FileNotFoundError:
        return {"success": False, "message": "pgrep not found"}
    except Exception as e:
        return {"success": False, "message": f"Failed to close {app}: {e}"}


def _app_list() -> dict:
    """List running GUI applications."""
    try:
        # Use hyprctl if available (Hyprland)
        result = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            import json
            clients = json.loads(result.stdout)
            apps = set()
            for c in clients:
                title = c.get("title", "")
                class_name = c.get("class", "")
                if class_name:
                    apps.add(f"{class_name}" + (f" - {title[:40]}" if title else ""))

            if not apps:
                return {"success": True, "message": "No GUI apps running"}

            lines = [f"  • {a}" for a in sorted(apps)]
            return {"success": True, "message": "Running apps:\n" + "\n".join(lines)}

    except (FileNotFoundError, Exception):
        pass

    # Fallback: basic process list
    try:
        result = subprocess.run(
            ["ps", "-eo", "comm", "--no-headers"],
            capture_output=True, text=True, timeout=5,
        )
        known = set(APP_ALIASES.values())
        running = set()
        for line in result.stdout.split("\n"):
            proc = line.strip()
            if proc in known:
                running.add(proc)

        if not running:
            return {"success": True, "message": "No known apps detected running"}

        lines = [f"  • {a}" for a in sorted(running)]
        return {"success": True, "message": "Running apps:\n" + "\n".join(lines)}

    except Exception as e:
        return {"success": False, "message": f"Failed to list apps: {e}"}
