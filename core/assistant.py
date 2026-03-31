"""
core/assistant.py — Main orchestrator for YOR.

Initializes all components, processes input (CLI or voice), dispatches
to the router, executes module actions, updates state/memory, and
triggers eye emotions based on action outcomes.
"""

import json
import sys
import logging
import importlib
from pathlib import Path
from typing import Optional

logger = logging.getLogger("yor.assistant")

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
LOGS_DIR = BASE_DIR / "logs"


class YorAssistant:
    """Main assistant orchestrator."""

    def __init__(self):
        self.settings = self._load_settings()
        self._setup_logging()

        # Core components (lazy init)
        self.state = None
        self.memory = None
        self.llm = None
        self.router = None
        self.voice = None
        self.eyes = None

        # Module registry
        self._modules: dict = {}

        self._initialize()

    def _load_settings(self) -> dict:
        """Load global settings."""
        try:
            return json.loads((CONFIG_DIR / "settings.json").read_text())
        except (json.JSONDecodeError, OSError) as e:
            logger.error(f"Failed to load settings: {e}")
            return {}

    def _setup_logging(self):
        """Configure logging."""
        LOGS_DIR.mkdir(exist_ok=True)
        log_level = self.settings.get("assistant", {}).get("log_level", "INFO")
        log_file = BASE_DIR / self.settings.get("assistant", {}).get("log_file", "logs/yor.log")

        logging.basicConfig(
            level=getattr(logging, log_level, logging.INFO),
            format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler(sys.stderr),
            ],
        )

    def _initialize(self):
        """Initialize all core components."""
        from core.state import SessionState
        from core.memory import Memory
        from core.llm import OllamaLLM
        from core.router import CommandRouter

        learn_cfg = self.settings.get("learning", {})

        self.state = SessionState()
        self.memory = Memory(
            auto_learn_interval=learn_cfg.get("auto_learn_interval", 50),
        )
        self.llm = OllamaLLM(self.settings)
        self.router = CommandRouter(self.memory, self.llm, self.state, self.settings)

        # Load system modules
        self._load_modules()

        # Initialize eyes bridge
        self._init_eyes()

        logger.info("YOR initialized successfully")

    def _load_modules(self):
        """Dynamically load all system control modules."""
        modules_dir = BASE_DIR / "modules"
        module_names = [
            "wifi", "volume", "brightness", "apps",
            "hyprland", "system", "scripts",
        ]

        for name in module_names:
            module_file = modules_dir / f"{name}.py"
            if module_file.exists():
                try:
                    spec = importlib.util.spec_from_file_location(
                        f"modules.{name}", module_file
                    )
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)

                    if hasattr(mod, "execute"):
                        self._modules[name] = mod
                        logger.debug(f"Loaded module: {name}")
                    else:
                        logger.warning(f"Module {name} has no execute() function")
                except Exception as e:
                    logger.error(f"Failed to load module {name}: {e}")

    def _init_eyes(self):
        """Initialize Waybar eyes bridge."""
        eyes_cfg = self.settings.get("eyes", {})
        if not eyes_cfg.get("enabled", False):
            return

        engine_path = eyes_cfg.get("engine_path", "")
        if engine_path and Path(engine_path).exists():
            try:
                sys.path.insert(0, engine_path)
                from eye_engine import set_emotion as _set_emotion
                self.eyes = _set_emotion
                logger.info("Waybar eyes connected")
            except ImportError:
                logger.warning("Could not import eye_engine from configured path")
        else:
            logger.debug("Eyes engine path not found, eyes disabled")

    def set_eye_emotion(self, emotion: str):
        """Set Waybar eye emotion if available."""
        if self.eyes:
            try:
                self.eyes(emotion)
            except Exception as e:
                logger.debug(f"Eye emotion error: {e}")

    # ── Main Processing Pipeline ─────────────────────────────────────────

    def process(self, user_input: str) -> dict:
        """Process a user input string. Returns result dict.

        Result:
            success: bool
            message: str
            action: str (if matched)
            module: str (if matched)
            source: str — "keyword", "pattern", "llm", "context"
        """
        from core.eye_emotions import get_action_emotion

        # Show thinking eyes
        self.set_eye_emotion("Focused")

        # Route the input
        route_result = self.router.route(user_input)

        if not route_result:
            # Fallback to general conversational Q&A
            chat_reply = None
            if self.llm:
                chat_reply = self.llm.chat(user_input, self.state.get_context() if self.state else None)
                
            if chat_reply:
                self.set_eye_emotion("Happiness")
                logger.info(f"Chat mode activated: {user_input}")
                return {
                    "success": True,
                    "message": chat_reply,
                    "action": "chat",
                    "module": "llm",
                    "source": "llm_chat"
                }

            # No match found and no chat reply
            self.set_eye_emotion("Confused")
            logger.info(f"No command matched: {user_input}")
            return {
                "success": False,
                "message": f"I don't understand: '{user_input}'",
                "action": None,
                "module": None,
                "source": None,
            }

        # Execute the matched action
        module_name = route_result["module"]
        module_action = route_result["module_action"]
        params = route_result.get("params", {})
        action_name = route_result["action"]

        # Safety check for dangerous actions
        safety_cfg = self.settings.get("safety", {})
        dangerous = safety_cfg.get("dangerous_actions", [])
        if module_action in dangerous and safety_cfg.get("confirm_dangerous", True):
            self.set_eye_emotion("Scared")
            return {
                "success": False,
                "message": f"⚠ Dangerous action '{module_action}' requires confirmation. "
                           f"Run: yor --confirm {action_name}",
                "action": action_name,
                "module": module_name,
                "source": route_result.get("source"),
                "needs_confirm": True,
            }

        # Execute
        result = self._execute_module(module_name, module_action, params)

        # Update state and memory
        self.state.update(
            module=module_name,
            action=action_name,
            params=params,
            user_input=user_input,
        )
        self.memory.record(
            user_input=user_input,
            action=action_name,
            module=module_name,
            params=params,
            success=result["success"],
        )

        # Set contextual eye emotion based on action + outcome
        emotion = get_action_emotion(action_name, module_name, result["success"])
        self.set_eye_emotion(emotion)

        result["action"] = action_name
        result["module"] = module_name
        result["source"] = route_result.get("source")
        result["description"] = route_result.get("description", "")
        return result

    def _execute_module(self, module_name: str, action: str, params: dict) -> dict:
        """Execute an action on a loaded module."""
        if module_name not in self._modules:
            return {
                "success": False,
                "message": f"Module '{module_name}' not loaded",
            }

        try:
            mod = self._modules[module_name]
            result = mod.execute(action, params)
            if isinstance(result, dict):
                return result
            return {"success": True, "message": str(result) if result else "Done"}
        except Exception as e:
            logger.error(f"Module execution error: {module_name}.{action}: {e}")
            return {
                "success": False,
                "message": f"Error executing {module_name}.{action}: {e}",
            }

    def process_confirmed(self, action_name: str) -> dict:
        """Execute a previously blocked dangerous action."""
        cmd_info = self.router.get_command_info(action_name)
        if not cmd_info:
            return {"success": False, "message": f"Unknown action: {action_name}"}

        result = self._execute_module(
            cmd_info["module"], cmd_info["action"], cmd_info.get("params", {})
        )
        result["action"] = action_name
        result["module"] = cmd_info["module"]
        return result

    # ── Status and Info ──────────────────────────────────────────────────

    def status(self) -> dict:
        """Get full assistant status."""
        return {
            "name": self.settings.get("assistant", {}).get("name", "Yor"),
            "version": self.settings.get("assistant", {}).get("version", "1.0.0"),
            "state": self.state.to_dict(),
            "modules_loaded": list(self._modules.keys()),
            "llm_available": self.llm.is_available() if self.llm else False,
            "eyes_connected": self.eyes is not None,
            "voice_available": False,  # Updated when voice starts
            "total_commands": len(self.router.commands) if self.router else 0,
            "learned_patterns": len(self.memory.patterns) if self.memory else 0,
        }

    def learn(self):
        """Manually trigger pattern learning from history."""
        if self.memory:
            self.memory.learn()
            return {"success": True, "message": f"Learned {len(self.memory.patterns)} patterns"}
        return {"success": False, "message": "Memory not initialized"}
