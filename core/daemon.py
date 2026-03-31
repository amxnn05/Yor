"""
core/daemon.py — Background daemon for YOR automation.

Runs a polling loop that triggers actions based on:
  - Battery level thresholds
  - Time-of-day rules (night mode)
  - Network state changes
  - System idle detection
  - System-aware Waybar eye emotions

Designed to run as a systemd user service.
"""

import json
import time
import logging
import subprocess
import signal
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("yor.daemon")

BASE_DIR = Path(__file__).resolve().parent.parent


class YorDaemon:
    """Background automation daemon."""

    def __init__(self, assistant):
        self.assistant = assistant
        self.settings = assistant.settings
        daemon_cfg = self.settings.get("daemon", {})
        self.poll_interval = daemon_cfg.get("poll_interval", 30)
        self.rules = daemon_cfg.get("rules", {})
        self._running = False

        # State tracking to avoid repeated triggers
        self._triggered: dict = {}  # rule_name → last_trigger_time
        self._last_battery: Optional[int] = None
        self._last_network_state: Optional[str] = None
        self._cooldown = 300  # 5 minutes between repeated triggers

        # System-aware eye emotions
        from core.eye_emotions import SystemEmotionMapper
        self._emotion_mapper = SystemEmotionMapper(self.settings)
        self._last_eye_emotion: Optional[str] = None

    def start(self):
        """Start the daemon loop."""
        self._running = True

        # Handle signals for clean shutdown
        signal.signal(signal.SIGTERM, self._signal_handler)
        signal.signal(signal.SIGINT, self._signal_handler)

        # Start the system activity monitor (Hyprland IPC, audio, etc.)
        from core.activity_monitor import ActivityMonitor
        self._activity_monitor = ActivityMonitor(
            set_emotion_fn=self.assistant.set_eye_emotion,
            settings=self.settings,
        )
        self._activity_monitor.start()

        logger.info(f"Daemon started (poll_interval={self.poll_interval}s)")
        self.assistant.set_eye_emotion("Normal")

        try:
            while self._running:
                self._poll()
                time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self._activity_monitor.stop()
            logger.info("Daemon stopped")

    def stop(self):
        """Stop the daemon loop."""
        self._running = False

    def _signal_handler(self, signum, frame):
        logger.info(f"Received signal {signum}, shutting down")
        self.stop()

    def _poll(self):
        """Run all enabled automation rules."""
        try:
            self._check_battery()
            self._check_time_rules()
            self._check_network()
            self._check_idle()
        except Exception as e:
            logger.error(f"Daemon poll error: {e}")

    # ── Battery Monitoring ───────────────────────────────────────────────

    def _check_battery(self):
        """Check battery level and trigger rules + eye emotions."""
        level = self._get_battery_level()
        if level is None:
            return

        charging = self._is_charging()

        # Set eye emotion based on battery state (event-driven)
        bat_emotion = self._emotion_mapper.get_battery_emotion(level=level, charging=charging)
        if bat_emotion:
            emotion_name = bat_emotion[0]
            if emotion_name != self._last_eye_emotion:
                self.assistant.set_eye_emotion(emotion_name)
                self._last_eye_emotion = emotion_name
                logger.debug(f"Battery eye emotion → {emotion_name} (level={level}%)")
        elif self._last_eye_emotion and self._last_eye_emotion != "Normal":
            # Battery is fine now — reset to Normal
            self.assistant.set_eye_emotion("Normal")
            self._last_eye_emotion = "Normal"

        # Battery low rule
        rule = self.rules.get("battery_low", {})
        if rule.get("enabled", False):
            threshold = rule.get("threshold", 20)
            if level <= threshold and not charging:
                self._trigger_rule("battery_low", rule.get("actions", []))

        # Battery critical rule
        rule = self.rules.get("battery_critical", {})
        if rule.get("enabled", False):
            threshold = rule.get("threshold", 10)
            if level <= threshold and not charging:
                self._trigger_rule("battery_critical", rule.get("actions", []))

        self._last_battery = level

    def _get_battery_level(self) -> Optional[int]:
        """Read battery level from sysfs."""
        try:
            bat_path = Path("/sys/class/power_supply/BAT0/capacity")
            if not bat_path.exists():
                bat_path = Path("/sys/class/power_supply/BAT1/capacity")
            if bat_path.exists():
                return int(bat_path.read_text().strip())
        except (ValueError, OSError):
            pass
        return None

    def _is_charging(self) -> bool:
        """Check if battery is charging."""
        try:
            for bat in ("BAT0", "BAT1"):
                status_path = Path(f"/sys/class/power_supply/{bat}/status")
                if status_path.exists():
                    status = status_path.read_text().strip().lower()
                    return status in ("charging", "full")
        except OSError:
            pass
        return False

    # ── Time-of-Day Rules ────────────────────────────────────────────────

    def _check_time_rules(self):
        """Check time-based automation rules."""
        rule = self.rules.get("night_mode", {})
        if not rule.get("enabled", False):
            return

        current_hour = time.localtime().tm_hour
        start_hour = rule.get("start_hour", 22)
        end_hour = rule.get("end_hour", 6)

        is_night = False
        if start_hour > end_hour:
            # Crosses midnight (e.g., 22 → 6)
            is_night = current_hour >= start_hour or current_hour < end_hour
        else:
            is_night = start_hour <= current_hour < end_hour

        if is_night:
            self._trigger_rule("night_mode", rule.get("actions", []))

    # ── Network Monitoring ───────────────────────────────────────────────

    def _check_network(self):
        """Monitor network state changes."""
        try:
            result = subprocess.run(
                ["nmcli", "-t", "-f", "WIFI", "general"],
                capture_output=True, text=True, timeout=5,
            )
            state = result.stdout.strip()
            if self._last_network_state and state != self._last_network_state:
                logger.info(f"Network state changed: {self._last_network_state} → {state}")
            self._last_network_state = state
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            pass

    # ── Idle Detection ───────────────────────────────────────────────────

    def _check_idle(self):
        """Check system idle time (Hyprland/Wayland)."""
        rule = self.rules.get("idle_lock", {})
        if not rule.get("enabled", False):
            return

        idle_minutes = rule.get("idle_minutes", 15)
        idle_ms = self._get_idle_time_ms()

        if idle_ms is not None and idle_ms > idle_minutes * 60 * 1000:
            self._trigger_rule("idle_lock", rule.get("actions", []))

    def _get_idle_time_ms(self) -> Optional[int]:
        """Get idle time in milliseconds using hyprctl."""
        try:
            result = subprocess.run(
                ["hyprctl", "cursorpos"],
                capture_output=True, text=True, timeout=3,
            )
            # Basic idle detection: if cursor hasn't moved, increment
            # More sophisticated: use hypridle or swayidle
            return None  # Placeholder — integrate with hypridle for real idle detection
        except (FileNotFoundError, OSError):
            return None

    # ── Rule Execution ───────────────────────────────────────────────────

    def _trigger_rule(self, rule_name: str, actions: list):
        """Execute actions for a triggered rule (with cooldown)."""
        now = time.time()
        last_trigger = self._triggered.get(rule_name, 0)

        if now - last_trigger < self._cooldown:
            return  # Still in cooldown

        logger.info(f"Triggering rule: {rule_name} → {actions}")
        self._triggered[rule_name] = now

        for action_name in actions:
            try:
                # Route through the assistant's normal processing pipeline
                result = self.assistant.process_confirmed(action_name)
                logger.info(f"  Action {action_name}: {result.get('message', '')}")
            except Exception as e:
                logger.error(f"  Action {action_name} failed: {e}")


def run_daemon(assistant):
    """Entry point for daemon mode."""
    daemon = YorDaemon(assistant)
    daemon.start()
