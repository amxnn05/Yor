"""
core/eye_emotions.py — System-aware emotion engine for YOR's Waybar eyes.

Reads battery, CPU, RAM, network, idle, and time-of-day state and
resolves the most appropriate eye emotion using a priority system.

Priority levels (highest wins):
  CRITICAL  — battery dying, system overloaded
  HIGH      — battery low, wifi lost, high RAM
  NORMAL    — moderate load, action feedback
  LOW       — charging, comfortable state
  AMBIENT   — time-of-day, idle

Usage:
    mapper = SystemEmotionMapper(settings)
    emotion = mapper.resolve()          # → "Tired", "Sleepy", etc.
    emotion = mapper.resolve(battery=15, cpu=80)  # override readings
"""

import logging
import subprocess
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger("yor.eye_emotions")


# ── Priority Levels ──────────────────────────────────────────────────────────

PRIORITY_CRITICAL = 100
PRIORITY_HIGH = 75
PRIORITY_NORMAL = 50
PRIORITY_LOW = 25
PRIORITY_AMBIENT = 10
PRIORITY_DEFAULT = 0


# ── Action → Emotion map (used by assistant.py) ─────────────────────────────

ACTION_EMOTIONS = {
    # WiFi
    "wifi_on":              "Excited",
    "wifi_off":             "Skeptical",
    "wifi_status":          "Focused",
    "wifi_connect":         "Happiness",
    "wifi_list":            "Focused",
    # Volume
    "volume_up":            "Happiness",
    "volume_down":          "Normal",
    "volume_mute":          "Annoyed",
    "volume_unmute":        "Surprised",
    "volume_set":           "Normal",
    # Brightness
    "brightness_up":        "Happiness",
    "brightness_down":      "Squint",
    "brightness_set":       "Normal",
    # Apps
    "app_open":             "Surprised",
    "app_close":            "Normal",
    # Hyprland
    "hypr_workspace":       "Focused",
    "hypr_fullscreen":      "Amazed",
    "hypr_float":           "Normal",
    "hypr_move":            "Focused",
    # System
    "sys_battery":          "Focused",
    "sys_info":             "Focused",
    "sys_shutdown":         "Scared",
    "sys_reboot":           "Worried",
    "sys_suspend":          "Sleepy",
    "sys_lock":             "Asleep",
    "sys_uptime":           "Normal",
    "sys_notify":           "Surprised",
    # Scripts
    "script_run":           "Excited",
    "script_list":          "Focused",
    # Learning
    "learn":                "Awe",
    # Greetings / special
    "greeting":             "Love",
}

# Error emotions per module
MODULE_ERROR_EMOTIONS = {
    "wifi":       "Disappointed",
    "volume":     "Confused",
    "brightness": "Confused",
    "apps":       "Frustrated",
    "hyprland":   "Confused",
    "system":     "Worried",
    "scripts":    "Scared",
}


def get_action_emotion(action: str, module: str = "", success: bool = True) -> str:
    """Get the appropriate eye emotion for a command action.

    Returns an emotion name suitable for set_eye_emotion().
    """
    if not success:
        return MODULE_ERROR_EMOTIONS.get(module, "Confused")
    return ACTION_EMOTIONS.get(action, "Happiness" if success else "Confused")


# ── System State → Emotion ───────────────────────────────────────────────────


class SystemEmotionMapper:
    """Maps system state to the best eye emotion via priority resolution."""

    def __init__(self, settings: dict):
        cfg = settings.get("eyes", {}).get("system_emotions", {})
        self.enabled = cfg.get("enabled", True)

        # Battery thresholds
        bat_t = cfg.get("battery_thresholds", {})
        self.bat_critical = bat_t.get("critical", 10)
        self.bat_low = bat_t.get("low", 20)
        self.bat_medium = bat_t.get("medium", 35)

        # CPU / RAM
        self.cpu_high = cfg.get("cpu_threshold_high", 75)
        self.cpu_critical = cfg.get("cpu_threshold_critical", 90)
        self.ram_critical = cfg.get("ram_threshold_critical", 90)

        # Idle minutes
        self.idle_bored = cfg.get("idle_bored_minutes", 10)
        self.idle_sleepy = cfg.get("idle_sleepy_minutes", 20)
        self.idle_asleep = cfg.get("idle_asleep_minutes", 30)

        # Night hours
        self.night_start = cfg.get("night_start", 22)
        self.night_end = cfg.get("night_end", 6)

        # State
        self._last_emotion: str = "Normal"
        self._last_change: float = 0.0
        self._min_hold: float = cfg.get("min_hold_seconds", 5.0)

    # ── Individual system state checks ───────────────────────────────────

    def get_battery_emotion(
        self, level: Optional[int] = None, charging: Optional[bool] = None
    ) -> Optional[tuple[str, int]]:
        """Return (emotion, priority) based on battery state, or None."""
        if level is None:
            level = self._read_battery_level()
        if level is None:
            return None

        if charging is None:
            charging = self._is_charging()

        # Charging / full overrides
        if charging:
            if level >= 95:
                return ("Glee", PRIORITY_LOW)
            return ("Happiness", PRIORITY_LOW)

        # Discharging thresholds
        if level <= 5:
            return ("Despair", PRIORITY_CRITICAL)
        if level <= self.bat_critical:
            return ("Scared", PRIORITY_CRITICAL)
        if level <= self.bat_low:
            return ("Worried", PRIORITY_HIGH)
        if level <= self.bat_medium:
            return ("Tired", PRIORITY_HIGH)

        return None  # Battery is fine

    def get_time_emotion(self, hour: Optional[int] = None) -> Optional[tuple[str, int]]:
        """Return (emotion, priority) based on time of day."""
        if hour is None:
            hour = time.localtime().tm_hour

        if 0 <= hour < 4:
            return ("Asleep", PRIORITY_AMBIENT)
        if 4 <= hour < 6:
            return ("Sleepy", PRIORITY_AMBIENT)
        if 6 <= hour < 8:
            return ("Tired", PRIORITY_AMBIENT)
        if self.night_start <= hour <= 23:
            return ("Sleepy", PRIORITY_AMBIENT)

        return None  # Daytime

    def get_load_emotion(
        self, cpu: Optional[float] = None, ram: Optional[float] = None
    ) -> Optional[tuple[str, int]]:
        """Return (emotion, priority) based on CPU/RAM usage."""
        if cpu is None:
            cpu = self._read_cpu_usage()
        if ram is None:
            ram = self._read_ram_usage()

        # CPU takes precedence
        if cpu is not None:
            if cpu > self.cpu_critical:
                return ("Furious", PRIORITY_HIGH)
            if cpu > self.cpu_high:
                return ("Frustrated", PRIORITY_NORMAL)
            if cpu > 50:
                return ("Focused", PRIORITY_LOW)

        # RAM
        if ram is not None and ram > self.ram_critical:
            return ("Annoyed", PRIORITY_HIGH)

        return None

    def get_network_emotion(self, connected: Optional[bool] = None) -> Optional[tuple[str, int]]:
        """Return (emotion, priority) based on WiFi state."""
        if connected is None:
            connected = self._is_wifi_connected()
        if connected is None:
            return None  # Couldn't determine

        if not connected:
            return ("Disappointed", PRIORITY_HIGH)
        return None  # WiFi fine, no override

    def get_idle_emotion(self, idle_minutes: Optional[float] = None) -> Optional[tuple[str, int]]:
        """Return (emotion, priority) based on idle time."""
        if idle_minutes is None:
            idle_minutes = self._read_idle_minutes()
        if idle_minutes is None:
            return None

        if idle_minutes >= self.idle_asleep:
            return ("Asleep", PRIORITY_AMBIENT)
        if idle_minutes >= self.idle_sleepy:
            return ("Sleepy", PRIORITY_AMBIENT)
        if idle_minutes >= self.idle_bored:
            return ("Bored", PRIORITY_AMBIENT)

        return None

    # ── Priority Resolution ──────────────────────────────────────────────

    def resolve(
        self,
        battery: Optional[int] = None,
        charging: Optional[bool] = None,
        cpu: Optional[float] = None,
        ram: Optional[float] = None,
        wifi_connected: Optional[bool] = None,
        idle_minutes: Optional[float] = None,
        hour: Optional[int] = None,
    ) -> str:
        """Resolve the highest-priority emotion from all system states.

        All parameters are optional — if None, real system values are read.
        Returns the emotion name (e.g., "Tired", "Sleepy", "Normal").
        """
        if not self.enabled:
            return self._last_emotion

        candidates: list[tuple[str, int]] = []

        for getter, kwargs in [
            (self.get_battery_emotion, {"level": battery, "charging": charging}),
            (self.get_load_emotion, {"cpu": cpu, "ram": ram}),
            (self.get_network_emotion, {"connected": wifi_connected}),
            (self.get_idle_emotion, {"idle_minutes": idle_minutes}),
            (self.get_time_emotion, {"hour": hour}),
        ]:
            result = getter(**kwargs)
            if result:
                candidates.append(result)

        if not candidates:
            emotion = "Normal"
        else:
            # Pick highest priority; on tie, first added (battery > load > net > idle > time)
            candidates.sort(key=lambda x: x[1], reverse=True)
            emotion = candidates[0][0]

        # Anti-flicker: hold emotion for min_hold seconds
        now = time.time()
        if emotion != self._last_emotion:
            if now - self._last_change >= self._min_hold:
                self._last_emotion = emotion
                self._last_change = now
                logger.debug(f"System emotion → {emotion}")

        return self._last_emotion

    # ── System Readers ───────────────────────────────────────────────────

    @staticmethod
    def _read_battery_level() -> Optional[int]:
        """Read battery percentage from sysfs."""
        try:
            for bat in ("BAT0", "BAT1"):
                path = Path(f"/sys/class/power_supply/{bat}/capacity")
                if path.exists():
                    return int(path.read_text().strip())
        except (ValueError, OSError):
            pass
        return None

    @staticmethod
    def _is_charging() -> bool:
        """Check if battery is charging."""
        try:
            for bat in ("BAT0", "BAT1"):
                path = Path(f"/sys/class/power_supply/{bat}/status")
                if path.exists():
                    status = path.read_text().strip().lower()
                    return status in ("charging", "full")
        except OSError:
            pass
        return False

    @staticmethod
    def _read_cpu_usage() -> Optional[float]:
        """Quick CPU usage sample from /proc/stat (300ms sample)."""
        try:
            with open("/proc/stat") as f:
                line1 = f.readline()
            time.sleep(0.3)
            with open("/proc/stat") as f:
                line2 = f.readline()

            vals1 = [int(x) for x in line1.split()[1:]]
            vals2 = [int(x) for x in line2.split()[1:]]
            idle1, idle2 = vals1[3], vals2[3]
            total1, total2 = sum(vals1), sum(vals2)
            diff_total = total2 - total1
            if diff_total == 0:
                return 0.0
            return round(100.0 * (1 - (idle2 - idle1) / diff_total), 1)
        except (OSError, ValueError, IndexError):
            return None

    @staticmethod
    def _read_ram_usage() -> Optional[float]:
        """RAM usage percentage from /proc/meminfo."""
        try:
            with open("/proc/meminfo") as f:
                lines = f.readlines()
            mem = {}
            for line in lines[:5]:
                parts = line.split()
                if len(parts) >= 2:
                    mem[parts[0].rstrip(":")] = int(parts[1])
            total = mem.get("MemTotal", 0)
            avail = mem.get("MemAvailable", 0)
            if total == 0:
                return None
            return round(100.0 * (total - avail) / total, 1)
        except (OSError, ValueError):
            return None

    @staticmethod
    def _is_wifi_connected() -> Optional[bool]:
        """Check WiFi connection via nmcli."""
        try:
            r = subprocess.run(
                ["nmcli", "-t", "-f", "WIFI", "general"],
                capture_output=True, text=True, timeout=3,
            )
            return r.stdout.strip().lower() == "enabled"
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return None

    @staticmethod
    def _read_idle_minutes() -> Optional[float]:
        """Read idle time from hypridle or xprintidle (in minutes)."""
        # Try hyprctl first
        try:
            r = subprocess.run(
                ["hypridle", "--get-idle"],
                capture_output=True, text=True, timeout=3,
            )
            if r.returncode == 0:
                return float(r.stdout.strip()) / 60000.0  # ms → minutes
        except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, OSError):
            pass

        # Fallback: xprintidle
        try:
            r = subprocess.run(
                ["xprintidle"],
                capture_output=True, text=True, timeout=3,
            )
            if r.returncode == 0:
                return float(r.stdout.strip()) / 60000.0
        except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, OSError):
            pass

        return None
