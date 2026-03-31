"""
core/router.py — Three-tier command routing pipeline for YOR.

Resolution order:
  1. Keyword match (instant) — scans commands.json
  2. Learned pattern match — checks patterns.json (confidence threshold)
  3. LLM fallback — calls Ollama for natural language understanding

Also handles context-aware follow-up resolution via SessionState.
"""

import json
import re
import logging
from pathlib import Path
from typing import Optional, Tuple
from functools import lru_cache

logger = logging.getLogger("yor.router")

BASE_DIR = Path(__file__).resolve().parent.parent
COMMANDS_FILE = BASE_DIR / "config" / "commands.json"


class CommandRouter:
    """Routes user input to the appropriate module/action."""

    def __init__(self, memory, llm, state, settings: dict):
        self.memory = memory
        self.llm = llm
        self.state = state
        self.settings = settings
        self.commands: dict = {}
        self._keyword_index: dict = {}  # keyword → command_name
        self._load_commands()

        # Configure LLM with valid actions
        if self.llm:
            self.llm.set_valid_actions(list(self.commands.keys()))

        learn_cfg = settings.get("learning", {})
        self.pattern_confidence = learn_cfg.get("pattern_confidence_threshold", 0.6)

    def _load_commands(self):
        """Load command definitions from commands.json."""
        try:
            self.commands = json.loads(COMMANDS_FILE.read_text())
        except (json.JSONDecodeError, OSError) as e:
            logger.error(f"Failed to load commands: {e}")
            self.commands = {}

        # Build keyword index for fast lookup
        self._keyword_index = {}
        for cmd_name, cmd_def in self.commands.items():
            for keyword in cmd_def.get("keywords", []):
                self._keyword_index[keyword.lower()] = cmd_name

    def route(self, user_input: str) -> Optional[dict]:
        """Route user input through the three-tier pipeline.

        Returns dict with:
            action: str — command name from commands.json
            module: str — module name
            module_action: str — action within the module
            params: dict — parameters
            source: str — "keyword", "pattern", "llm", or "context"
            confidence: float — match confidence (1.0 for keyword)
        """
        text = user_input.strip()
        if not text:
            return None

        # 0. Context resolution for follow-up commands
        result = self._resolve_followup(text)
        if result:
            logger.info(f"Follow-up resolved: {text} → {result['action']}")
            return result

        # 1. Keyword match (instant, highest priority)
        result = self._keyword_match(text)
        if result:
            logger.info(f"Keyword match: {text} → {result['action']}")
            return result

        # 2. Learned pattern match
        result = self._pattern_match(text)
        if result:
            logger.info(f"Pattern match: {text} → {result['action']} "
                        f"(conf={result['confidence']:.2f})")
            return result

        # 3. LLM fallback
        result = self._llm_match(text)
        if result:
            logger.info(f"LLM match: {text} → {result['action']}")
            return result

        logger.warning(f"No match found for: {text}")
        return None

    # ── Tier 1: Keyword Matching ─────────────────────────────────────────

    def _keyword_match(self, text: str) -> Optional[dict]:
        """Fast keyword matching against commands.json."""
        text_lower = text.lower()

        # Direct keyword match (longest match first)
        best_match = None
        best_len = 0
        for keyword, cmd_name in self._keyword_index.items():
            if keyword in text_lower and len(keyword) > best_len:
                best_match = cmd_name
                best_len = len(keyword)

        if best_match:
            cmd = self.commands[best_match]
            result = {
                "action": best_match,
                "module": cmd["module"],
                "module_action": cmd["action"],
                "params": dict(cmd.get("params", {})),
                "source": "keyword",
                "confidence": 1.0,
                "description": cmd.get("description", ""),
            }
            # Extract dynamic params from input
            self._extract_params(text_lower, result)
            return result

        return None

    def _extract_params(self, text: str, result: dict):
        """Extract dynamic parameters from user input (numbers, names, etc.)."""
        module = result["module"]
        action = result["module_action"]

        # Extract numbers (for volume/brightness levels, workspace numbers)
        numbers = re.findall(r'\b(\d+)\b', text)

        if module in ("volume", "brightness") and action == "set" and numbers:
            result["params"]["level"] = min(100, max(0, int(numbers[0])))
        elif module in ("volume", "brightness") and action in ("up", "down") and numbers:
            result["params"]["step"] = int(numbers[0])
        elif module == "hyprland" and action == "workspace" and numbers:
            result["params"]["number"] = int(numbers[0])

        # Extract app name for open/close
        if module == "apps" and action in ("open", "close"):
            # Remove the action keyword and extract remaining as app name
            app_keywords = ["open", "launch", "start", "run", "close", "kill", "quit", "exit", "terminate"]
            words = text.split()
            app_words = [w for w in words if w.lower() not in app_keywords]
            if app_words:
                result["params"]["app"] = " ".join(app_words)

        # Extract SSID for wifi connect
        if module == "wifi" and action == "connect":
            parts = text.split("to", 1)
            if len(parts) > 1:
                result["params"]["ssid"] = parts[1].strip()

        # Extract script name
        if module == "scripts" and action == "run":
            run_keywords = ["run", "execute", "script"]
            words = text.split()
            script_words = [w for w in words if w.lower() not in run_keywords]
            if script_words:
                result["params"]["name"] = " ".join(script_words)

    # ── Tier 2: Learned Pattern Matching ─────────────────────────────────

    def _pattern_match(self, text: str) -> Optional[dict]:
        """Match against learned patterns from memory."""
        match = self.memory.match_pattern(text, self.pattern_confidence)
        if not match:
            return None

        action_name, confidence = match
        if action_name not in self.commands:
            return None

        cmd = self.commands[action_name]
        result = {
            "action": action_name,
            "module": cmd["module"],
            "module_action": cmd["action"],
            "params": dict(cmd.get("params", {})),
            "source": "pattern",
            "confidence": confidence,
            "description": cmd.get("description", ""),
        }
        self._extract_params(text.lower(), result)
        return result

    # ── Tier 3: LLM Fallback ────────────────────────────────────────────

    def _llm_match(self, text: str) -> Optional[dict]:
        """Use LLM to parse natural language into a command."""
        if not self.llm or not self.llm.is_available():
            return None

        context = self.state.get_context() if self.state else None
        llm_result = self.llm.query(text, context)

        if not llm_result:
            return None

        action_name = llm_result.get("action", "")
        if action_name == "unknown" or action_name not in self.commands:
            return None

        cmd = self.commands[action_name]
        params = dict(cmd.get("params", {}))
        # Merge LLM-extracted params
        llm_params = llm_result.get("params", {})
        if isinstance(llm_params, dict):
            params.update(llm_params)

        return {
            "action": action_name,
            "module": cmd["module"],
            "module_action": cmd["action"],
            "params": params,
            "source": "llm",
            "confidence": 0.7,
            "description": cmd.get("description", ""),
        }

    # ── Follow-up Resolution ────────────────────────────────────────────

    def _resolve_followup(self, text: str) -> Optional[dict]:
        """Resolve follow-up commands using session context.

        Examples:
            "lower it" → last module was volume → volume_down
            "increase it" → last module was brightness → brightness_up
            "do it again" → repeat last action
        """
        if not self.state or not self.state.is_followup_possible():
            return None

        text_lower = text.lower().strip()

        # Follow-up patterns
        followup_patterns = {
            "increase": "up",
            "raise": "up",
            "higher": "up",
            "more": "up",
            "decrease": "down",
            "lower": "down",
            "less": "down",
            "reduce": "down",
            "again": None,  # repeat
            "do it again": None,
            "repeat": None,
            "undo": None,
        }

        matched_direction = None
        is_repeat = False

        for pattern, direction in followup_patterns.items():
            if pattern in text_lower:
                if direction is None:
                    is_repeat = True
                else:
                    matched_direction = direction
                break

        # Also check pronouns referencing last action
        if not matched_direction and not is_repeat:
            pronouns = ["it", "that", "this"]
            has_pronoun = any(p in text_lower.split() for p in pronouns)
            if has_pronoun:
                for pattern, direction in followup_patterns.items():
                    if direction and pattern in text_lower:
                        matched_direction = direction
                        break

        if not matched_direction and not is_repeat:
            return None

        last_module = self.state.last_module
        last_action = self.state.last_action

        if is_repeat and last_action:
            # Repeat the last action
            if last_action in self.commands:
                cmd = self.commands[last_action]
                return {
                    "action": last_action,
                    "module": cmd["module"],
                    "module_action": cmd["action"],
                    "params": dict(self.state.last_params or cmd.get("params", {})),
                    "source": "context",
                    "confidence": 0.9,
                    "description": f"Repeat: {cmd.get('description', '')}",
                }

        if matched_direction and last_module:
            # Build action name from module + direction
            action_name = f"{last_module}_{matched_direction}"
            if action_name in self.commands:
                cmd = self.commands[action_name]
                result = {
                    "action": action_name,
                    "module": cmd["module"],
                    "module_action": cmd["action"],
                    "params": dict(cmd.get("params", {})),
                    "source": "context",
                    "confidence": 0.85,
                    "description": cmd.get("description", ""),
                }
                self._extract_params(text_lower, result)
                return result

        return None

    def get_all_actions(self) -> list:
        """Return list of all available action names."""
        return list(self.commands.keys())

    def get_command_info(self, action: str) -> Optional[dict]:
        """Get info about a specific command."""
        return self.commands.get(action)
