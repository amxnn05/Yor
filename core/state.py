"""
core/state.py — Session state manager for YOR.

Tracks the current session context: last action, last module, last entity.
Enables follow-up understanding (e.g., "lower it" → refers to last-used volume module).
Persists state to /tmp/yor_state.json for cross-process access.
"""

import json
import time
from pathlib import Path
from typing import Any, Optional

STATE_FILE = Path("/tmp/yor_state.json")


class SessionState:
    """Manages session context for follow-up command resolution."""

    def __init__(self):
        self.last_module: Optional[str] = None
        self.last_action: Optional[str] = None
        self.last_entity: Optional[str] = None
        self.last_params: dict = {}
        self.last_input: Optional[str] = None
        self.last_timestamp: float = 0.0
        self.session_start: float = time.time()
        self.interaction_count: int = 0
        self.recent_modules: list = []  # last 5 modules used
        self._load()

    def _load(self):
        """Load state from disk if available."""
        try:
            if STATE_FILE.exists():
                data = json.loads(STATE_FILE.read_text())
                self.last_module = data.get("last_module")
                self.last_action = data.get("last_action")
                self.last_entity = data.get("last_entity")
                self.last_params = data.get("last_params", {})
                self.last_input = data.get("last_input")
                self.last_timestamp = data.get("last_timestamp", 0.0)
                self.interaction_count = data.get("interaction_count", 0)
                self.recent_modules = data.get("recent_modules", [])
        except (json.JSONDecodeError, OSError):
            pass

    def save(self):
        """Persist state to disk."""
        data = {
            "last_module": self.last_module,
            "last_action": self.last_action,
            "last_entity": self.last_entity,
            "last_params": self.last_params,
            "last_input": self.last_input,
            "last_timestamp": self.last_timestamp,
            "session_start": self.session_start,
            "interaction_count": self.interaction_count,
            "recent_modules": self.recent_modules,
        }
        try:
            STATE_FILE.write_text(json.dumps(data, indent=2))
        except OSError:
            pass

    def update(self, module: str, action: str, params: dict = None,
               entity: str = None, user_input: str = None):
        """Update state after a command execution."""
        self.last_module = module
        self.last_action = action
        self.last_params = params or {}
        self.last_entity = entity
        self.last_input = user_input
        self.last_timestamp = time.time()
        self.interaction_count += 1

        # Track recent modules (max 5)
        if module and (not self.recent_modules or self.recent_modules[-1] != module):
            self.recent_modules.append(module)
            self.recent_modules = self.recent_modules[-5:]

        self.save()

    def get_context(self) -> dict:
        """Get current context for follow-up resolution."""
        return {
            "last_module": self.last_module,
            "last_action": self.last_action,
            "last_entity": self.last_entity,
            "last_params": self.last_params,
            "seconds_since_last": time.time() - self.last_timestamp if self.last_timestamp else None,
        }

    def is_followup_possible(self, timeout: float = 120.0) -> bool:
        """Check if a follow-up command is plausible (within timeout)."""
        if not self.last_module or not self.last_timestamp:
            return False
        return (time.time() - self.last_timestamp) < timeout

    def clear(self):
        """Reset session state."""
        self.last_module = None
        self.last_action = None
        self.last_entity = None
        self.last_params = {}
        self.last_input = None
        self.last_timestamp = 0.0
        self.interaction_count = 0
        self.recent_modules = []
        self.save()

    def to_dict(self) -> dict:
        """Full state as dict for status display."""
        return {
            "last_module": self.last_module,
            "last_action": self.last_action,
            "last_entity": self.last_entity,
            "last_input": self.last_input,
            "interaction_count": self.interaction_count,
            "uptime_seconds": round(time.time() - self.session_start, 1),
            "recent_modules": self.recent_modules,
        }
