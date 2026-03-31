"""
modules/scripts.py — User script execution module.

Runs whitelisted bash scripts from the scripts/ directory.
Only scripts physically located in the scripts directory are allowed.

Actions: run, list
"""

import subprocess
import logging
import os
from pathlib import Path

logger = logging.getLogger("yor.modules.scripts")

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"


def execute(action: str, params: dict = None) -> dict:
    """Execute a script action."""
    params = params or {}
    actions = {
        "run": lambda: _run_script(params.get("name", "")),
        "list": _list_scripts,
    }

    handler = actions.get(action)
    if not handler:
        return {"success": False, "message": f"Unknown scripts action: {action}"}

    return handler()


def _list_scripts() -> dict:
    """List available scripts in scripts/ directory."""
    if not SCRIPTS_DIR.exists():
        return {"success": True, "message": "No scripts directory found"}

    scripts = []
    for f in sorted(SCRIPTS_DIR.iterdir()):
        if f.is_file() and not f.name.startswith("."):
            scripts.append(f.name)

    if not scripts:
        return {"success": True, "message": "No scripts available"}

    lines = [f"  • {s}" for s in scripts]
    return {"success": True, "message": "Available scripts:\n" + "\n".join(lines)}


def _run_script(name: str) -> dict:
    """Run a user script (must be in scripts/ directory)."""
    if not name:
        return {"success": False, "message": "No script name provided"}

    # Security: only allow scripts in the scripts/ directory
    script_path = (SCRIPTS_DIR / name).resolve()

    # Prevent path traversal
    if not str(script_path).startswith(str(SCRIPTS_DIR.resolve())):
        return {"success": False, "message": "⛔ Security: Path traversal detected"}

    if not script_path.exists():
        # Try with .sh extension
        script_path = (SCRIPTS_DIR / f"{name}.sh").resolve()
        if not str(script_path).startswith(str(SCRIPTS_DIR.resolve())):
            return {"success": False, "message": "⛔ Security: Path traversal detected"}

    if not script_path.exists():
        return {"success": False, "message": f"Script not found: {name}"}

    if not os.access(script_path, os.X_OK):
        return {"success": False, "message": f"Script not executable: {name}. Run: chmod +x {script_path}"}

    try:
        result = subprocess.run(
            [str(script_path)],
            capture_output=True, text=True,
            timeout=30,
            cwd=str(SCRIPTS_DIR),
        )
        output = result.stdout.strip()
        if result.returncode == 0:
            return {"success": True, "message": f"Script {name} ✓" + (f"\n{output}" if output else "")}
        return {
            "success": False,
            "message": f"Script {name} exited with code {result.returncode}\n{result.stderr.strip()}",
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "message": f"Script {name} timed out (30s limit)"}
    except Exception as e:
        return {"success": False, "message": f"Script execution error: {e}"}
