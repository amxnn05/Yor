"""
core/memory.py — Learning and memory system for YOR.

Three-tier persistence:
  1. history.json   — raw log of every interaction
  2. patterns.json  — learned input→action frequency map (built from history)
  3. preferences.json — user habit tracking (app usage, levels, times)

Short-term memory: last N interactions kept in-memory for fast context.
Long-term learning: periodic `learn()` rebuilds patterns from history.
"""

import json
import time
import os
from pathlib import Path
from collections import defaultdict
from typing import Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
LEARNING_DIR = BASE_DIR / "learning"

HISTORY_FILE = LEARNING_DIR / "history.json"
PATTERNS_FILE = LEARNING_DIR / "patterns.json"
PREFERENCES_FILE = LEARNING_DIR / "preferences.json"


class Memory:
    """Manages learning from user interactions."""

    def __init__(self, max_short_term: int = 10, auto_learn_interval: int = 50):
        self.max_short_term = max_short_term
        self.auto_learn_interval = auto_learn_interval
        self.short_term: list = []  # recent interactions in-memory
        self.patterns: dict = {}       # input_normalized → {action: count}
        self.preferences: dict = {}
        self._interaction_count = 0
        self._load_patterns()
        self._load_preferences()

    # ── Persistence ──────────────────────────────────────────────────────

    def _load_patterns(self):
        """Load learned patterns from disk."""
        try:
            if PATTERNS_FILE.exists():
                text = PATTERNS_FILE.read_text().strip()
                if text:
                    self.patterns = json.loads(text)
        except (json.JSONDecodeError, OSError):
            self.patterns = {}

    def _save_patterns(self):
        """Persist patterns to disk."""
        try:
            PATTERNS_FILE.write_text(json.dumps(self.patterns, indent=2))
        except OSError:
            pass

    def _load_preferences(self):
        """Load user preferences from disk."""
        try:
            if PREFERENCES_FILE.exists():
                text = PREFERENCES_FILE.read_text().strip()
                if text:
                    self.preferences = json.loads(text)
        except (json.JSONDecodeError, OSError):
            self.preferences = {}

    def _save_preferences(self):
        """Persist preferences to disk."""
        try:
            PREFERENCES_FILE.write_text(json.dumps(self.preferences, indent=2))
        except OSError:
            pass

    # ── History ──────────────────────────────────────────────────────────

    def record(self, user_input: str, action: str, module: str,
               params: dict = None, success: bool = True):
        """Record an interaction to history and short-term memory."""
        entry = {
            "timestamp": time.time(),
            "input": user_input,
            "action": action,
            "module": module,
            "params": params or {},
            "success": success,
        }

        # Short-term memory
        self.short_term.append(entry)
        if len(self.short_term) > self.max_short_term:
            self.short_term = self.short_term[-self.max_short_term:]

        # Append to history file
        self._append_history(entry)

        # Update preferences
        self._update_preferences(module, action, params)

        # Auto-learn periodically
        self._interaction_count += 1
        if self._interaction_count % self.auto_learn_interval == 0:
            self.learn()

    def _append_history(self, entry: dict):
        """Append a single entry to history.json."""
        try:
            history = []
            if HISTORY_FILE.exists():
                text = HISTORY_FILE.read_text().strip()
                if text:
                    history = json.loads(text)
            history.append(entry)
            HISTORY_FILE.write_text(json.dumps(history, indent=2))
        except (json.JSONDecodeError, OSError):
            pass

    # ── Pattern Learning ─────────────────────────────────────────────────

    def learn(self):
        """Rebuild patterns.json from history. Maps normalized inputs → best action."""
        try:
            if not HISTORY_FILE.exists():
                return
            text = HISTORY_FILE.read_text().strip()
            if not text:
                return
            history = json.loads(text)
        except (json.JSONDecodeError, OSError):
            return

        freq: dict = defaultdict(lambda: defaultdict(int))

        for entry in history:
            if not entry.get("success", True):
                continue
            inp = self._normalize(entry.get("input", ""))
            action = entry.get("action", "")
            if inp and action:
                freq[inp][action] += 1

        # Build patterns: for each input, store the action distribution
        patterns = {}
        for inp, actions in freq.items():
            total = sum(actions.values())
            best_action = max(actions, key=actions.get)
            best_count = actions[best_action]
            patterns[inp] = {
                "action": best_action,
                "confidence": round(best_count / total, 3),
                "count": best_count,
                "total": total,
            }

        self.patterns = patterns
        self._save_patterns()

    def match_pattern(self, user_input: str,
                      confidence_threshold: float = 0.6) -> Optional[Tuple[str, float]]:
        """Try to match input against learned patterns.
        Returns (action_name, confidence) or None."""
        normalized = self._normalize(user_input)

        # Exact match
        if normalized in self.patterns:
            p = self.patterns[normalized]
            if p["confidence"] >= confidence_threshold:
                return (p["action"], p["confidence"])

        # Substring match (check if any pattern is contained in input)
        best_match = None
        best_conf = 0.0
        for pattern_input, p in self.patterns.items():
            if p["confidence"] < confidence_threshold:
                continue
            if pattern_input in normalized or normalized in pattern_input:
                # Prefer longer matches
                if p["confidence"] > best_conf or (
                    p["confidence"] == best_conf and
                    best_match and len(pattern_input) > len(best_match)
                ):
                    best_match = p["action"]
                    best_conf = p["confidence"]

        if best_match:
            return (best_match, best_conf)
        return None

    # ── Preferences ──────────────────────────────────────────────────────

    def _update_preferences(self, module: str, action: str, params: dict = None):
        """Track user habits and preferences."""
        if "app_usage" not in self.preferences:
            self.preferences["app_usage"] = {}
        if "preferred_levels" not in self.preferences:
            self.preferences["preferred_levels"] = {}
        if "hourly_activity" not in self.preferences:
            self.preferences["hourly_activity"] = {}

        # Track app usage (action is command name like "app_open")
        if module == "apps" and "open" in action and params:
            app = params.get("app", "")
            if app:
                self.preferences["app_usage"][app] = \
                    self.preferences["app_usage"].get(app, 0) + 1

        # Track brightness/volume levels user sets
        if module in ("volume", "brightness") and action == "set" and params:
            level = params.get("level")
            if level is not None:
                key = f"{module}_level"
                levels = self.preferences["preferred_levels"].get(key, [])
                levels.append(level)
                # Keep last 20
                self.preferences["preferred_levels"][key] = levels[-20:]

        # Track hourly activity
        hour = str(time.localtime().tm_hour)
        self.preferences["hourly_activity"][hour] = \
            self.preferences["hourly_activity"].get(hour, 0) + 1

        self._save_preferences()

    def get_preferred_level(self, module: str) -> Optional[int]:
        """Get the user's average preferred level for volume/brightness."""
        key = f"{module}_level"
        levels = self.preferences.get("preferred_levels", {}).get(key, [])
        if levels:
            return round(sum(levels) / len(levels))
        return None

    def get_top_apps(self, n: int = 5) -> list:
        """Get most frequently used apps."""
        usage = self.preferences.get("app_usage", {})
        sorted_apps = sorted(usage.items(), key=lambda x: x[1], reverse=True)
        return sorted_apps[:n]

    # ── Fine-Tuning Dataset ──────────────────────────────────────────────

    def export_training_data(self, output_path: str = None) -> list:
        """Export history as LoRA fine-tuning dataset format.
        Format: [{"input": "...", "output": "action_name"}, ...]
        """
        try:
            if not HISTORY_FILE.exists():
                return []
            history = json.loads(HISTORY_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return []

        dataset = []
        for entry in history:
            if entry.get("success", True):
                dataset.append({
                    "input": entry.get("input", ""),
                    "output": entry.get("action", ""),
                })

        if output_path:
            Path(output_path).write_text(json.dumps(dataset, indent=2))

        return dataset

    # ── Utilities ────────────────────────────────────────────────────────

    @staticmethod
    def _normalize(text: str) -> str:
        """Normalize user input for pattern matching."""
        return " ".join(text.lower().strip().split())

    def get_recent(self, n: int = 5) -> list:
        """Get last N interactions from short-term memory."""
        return self.short_term[-n:]
