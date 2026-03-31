"""
modules/wifi.py — WiFi control module using nmcli.

Actions: on, off, status, list, connect
"""

import subprocess
import logging

logger = logging.getLogger("yor.modules.wifi")


def execute(action: str, params: dict = None) -> dict:
    """Execute a WiFi action."""
    params = params or {}
    actions = {
        "on": _wifi_on,
        "off": _wifi_off,
        "status": _wifi_status,
        "list": _wifi_list,
        "connect": lambda: _wifi_connect(params.get("ssid", "")),
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown wifi action: {action}"}

    return handler()


def _run(cmd: list, timeout: int = 10) -> tuple:
    """Run a command and return (returncode, stdout, stderr)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return -1, "", "nmcli not found"
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"


def _wifi_on() -> dict:
    code, out, err = _run(["nmcli", "radio", "wifi", "on"])
    if code == 0:
        return {"success": True, "message": "WiFi enabled ✓"}
    return {"success": False, "message": f"Failed to enable WiFi: {err}"}


def _wifi_off() -> dict:
    code, out, err = _run(["nmcli", "radio", "wifi", "off"])
    if code == 0:
        return {"success": True, "message": "WiFi disabled ✓"}
    return {"success": False, "message": f"Failed to disable WiFi: {err}"}


def _wifi_status() -> dict:
    code, out, err = _run(["nmcli", "-t", "-f", "WIFI", "general"])
    if code != 0:
        return {"success": False, "message": f"Failed to get WiFi status: {err}"}

    wifi_state = out.strip()

    # Get connected network if wifi is on
    connected = ""
    if wifi_state == "enabled":
        code2, out2, _ = _run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"])
        for line in out2.split("\n"):
            parts = line.split(":")
            if len(parts) >= 2 and "wireless" in parts[1].lower():
                connected = parts[0]
                break

    msg = f"WiFi: {wifi_state}"
    if connected:
        msg += f" | Connected to: {connected}"

    return {"success": True, "message": msg}


def _wifi_list() -> dict:
    code, out, err = _run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list"])
    if code != 0:
        return {"success": False, "message": f"Failed to scan networks: {err}"}

    networks = []
    for line in out.split("\n"):
        parts = line.split(":")
        if len(parts) >= 3 and parts[0]:
            networks.append({
                "ssid": parts[0],
                "signal": parts[1],
                "security": parts[2],
            })

    if not networks:
        return {"success": True, "message": "No networks found"}

    lines = [f"  {n['ssid']} ({n['signal']}% | {n['security']})" for n in networks[:15]]
    return {"success": True, "message": "Available networks:\n" + "\n".join(lines)}


def _wifi_connect(ssid: str) -> dict:
    if not ssid:
        return {"success": False, "message": "No SSID provided. Usage: connect to <network_name>"}

    code, out, err = _run(["nmcli", "device", "wifi", "connect", ssid], timeout=30)
    if code == 0:
        return {"success": True, "message": f"Connected to {ssid} ✓"}
    return {"success": False, "message": f"Failed to connect to {ssid}: {err}"}
