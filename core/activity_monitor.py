"""
core/activity_monitor.py — System-wide activity → eye emotion bridge.

Watches real-time events on the desktop (Hyprland IPC, audio, keyboard)
and triggers contextual Waybar eye emotions.

Events monitored:
  - Hyprland IPC: window open/close, workspace switch, fullscreen,
    active window change, urgent window, submap changes
  - Audio: music/media playing
  - Keyboard: typing activity

Runs as a daemon thread alongside the YOR daemon.
"""

import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("yor.activity")


# ── Event → Emotion Mapping ─────────────────────────────────────────────────

# Hyprland IPC events → emotion (event_name: emotion)
HYPR_EVENT_EMOTIONS = {
    "openwindow": "Surprised",
    "closewindow": "Normal",
    "workspace": "Focused",
    "focusedmon": "Focused",
    "fullscreen": "Amazed",
    "activewindow": "Normal",  # Will be overridden by app-specific below
    "urgent": "Worried",
    "minimize": "Sleepy",
    "windowtitle": None,  # Ignore title changes
    "submap": "Focused",
}

# App-specific emotions when window gets focus
APP_EMOTIONS = {
    # Browsers
    "firefox": "Focused",
    "chromium": "Focused",
    "brave": "Focused",
    "google-chrome": "Focused",
    # Terminals
    "ghostty": "Focused",
    "alacritty": "Focused",
    "foot": "Focused",
    "wezterm": "Focused",
    # Code editors
    "code": "Focused",
    "code-oss": "Focused",
    "cursor": "Focused",
    "nvim": "Focused",
    "neovide": "Focused",
    # Media
    "mpv": "Happiness",
    "vlc": "Happiness",
    "spotify": "Glee",
    "cava": "Glee",
    # File managers
    "thunar": "Normal",
    "nautilus": "Normal",
    "nemo": "Normal",
    # Communication
    "discord": "Excited",
    "telegram": "Excited",
    "slack": "Excited",
    # Games
    "steam": "Excited",
    "lutris": "Excited",
    # System
    "pavucontrol": "Normal",
    "nm-connection-editor": "Normal",
    "btop": "Focused",
    "htop": "Focused",
}

# Special events
EMOTION_ON_TYPING = "Focused"
EMOTION_ON_AUDIO_PLAYING = "Happiness"
EMOTION_ON_IDLE = "Normal"
EMOTION_RESET_DELAY = 4.0  # seconds before reverting to Normal

# ── IPC State File (direct write, no assistant needed) ───────────────────────

STATE_FILE = Path("/tmp/waybar-eyes-emotion")


def _default_set_emotion(name: str):
    """Write emotion directly to the IPC state file."""
    try:
        STATE_FILE.write_text(name.strip())
    except OSError as e:
        logger.debug(f"Failed to write emotion state: {e}")


class ActivityMonitor:
    """Watches system activity and triggers eye emotions."""

    def __init__(
        self, set_emotion_fn: Callable[[str], None] = None, settings: dict = None
    ):
        """
        Args:
            set_emotion_fn: Function to call with emotion name.
                            Defaults to writing directly to /tmp/waybar-eyes-emotion.
            settings: Optional settings dict
        """
        self.set_emotion = set_emotion_fn or _default_set_emotion
        self._settings = settings or {}
        self._running = False
        self._threads: list[threading.Thread] = []

        # State tracking
        self._current_emotion = "Normal"
        self._emotion_lock = threading.Lock()
        self._last_emotion_time = 0.0
        self._reset_timer: Optional[threading.Timer] = None

    def start(self):
        """Start all activity monitoring threads."""
        self._running = True

        # Write initial Normal state
        self.set_emotion("Normal")

        # Hyprland IPC listener (main event source)
        t1 = threading.Thread(
            target=self._hyprland_listener, daemon=True, name="hypr-ipc"
        )
        t1.start()
        self._threads.append(t1)

        # Audio state poller
        t2 = threading.Thread(target=self._audio_poller, daemon=True, name="audio-poll")
        t2.start()
        self._threads.append(t2)

        logger.info("Activity monitor started")

    def stop(self):
        """Stop all monitoring."""
        self._running = False
        if self._reset_timer:
            self._reset_timer.cancel()
        for t in self._threads:
            t.join(timeout=2.0)
        self.set_emotion("Normal")
        logger.info("Activity monitor stopped")

    def run(self):
        """Run the activity monitor in the foreground (blocking).
        Use this for standalone mode (yor --watch).
        """
        self.start()
        try:
            while self._running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    # ── Emotion Control ──────────────────────────────────────────────────

    def _trigger_emotion(self, emotion: str, duration: float = EMOTION_RESET_DELAY):
        """Set an emotion and schedule reset to Normal after duration.

        Priority: won't override if the same emotion is already active.
        Thread-safe.
        """
        if not emotion or emotion == self._current_emotion:
            return

        with self._emotion_lock:
            self._current_emotion = emotion
            self._last_emotion_time = time.time()

        try:
            self.set_emotion(emotion)
            logger.debug(f"Activity emotion → {emotion}")
        except Exception as e:
            logger.debug(f"Emotion set error: {e}")

        # Cancel existing reset timer
        if self._reset_timer:
            self._reset_timer.cancel()

        # Schedule reset to Normal (unless it's already Normal)
        if emotion != "Normal" and duration > 0:
            self._reset_timer = threading.Timer(duration, self._reset_to_normal)
            self._reset_timer.daemon = True
            self._reset_timer.start()

    def _reset_to_normal(self):
        """Reset eyes to Normal after emotion expires."""
        self._trigger_emotion("Normal", duration=0)

    # ── Hyprland IPC ─────────────────────────────────────────────────────

    def _find_hypr_socket(self) -> Optional[str]:
        """Find the Hyprland IPC socket2 path."""
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        suffixes = [".socket2.sock", ".socket2"]

        if sig:
            for base in [f"/tmp/hypr/{sig}", f"/run/user/{os.getuid()}/hypr/{sig}"]:
                for s in suffixes:
                    p = f"{base}/{s}"
                    if os.path.exists(p):
                        return p

        # Fallback searches
        search_dirs = [
            Path("/tmp/hypr"),
            Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
            / "hypr",
        ]

        for d in search_dirs:
            if d.exists():
                for entry in d.iterdir():
                    if entry.is_dir():
                        for s in suffixes:
                            sock = entry / s
                            if sock.exists():
                                return str(sock)

        return None

    def _hyprland_listener(self):
        """Listen to Hyprland IPC socket2 for real-time events."""
        while self._running:
            sock_path = self._find_hypr_socket()
            if not sock_path:
                logger.debug("Hyprland socket not found, retrying in 10s")
                time.sleep(10)
                continue

            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(5.0)
                sock.connect(sock_path)
                logger.info(f"Connected to Hyprland IPC: {sock_path}")

                buffer = ""
                while self._running:
                    try:
                        data = sock.recv(4096).decode("utf-8", errors="replace")
                    except socket.timeout:
                        continue
                    except (ConnectionError, OSError):
                        break

                    if not data:
                        break

                    buffer += data
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        if line:
                            self._handle_hypr_event(line)

            except (ConnectionError, OSError) as e:
                logger.debug(f"Hyprland IPC error: {e}")
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

            if self._running:
                time.sleep(3)  # Reconnect delay

    def _handle_hypr_event(self, line: str):
        """Parse and handle a Hyprland IPC event line.

        Format: EVENT>>DATA
        Examples:
            openwindow>>ADDR,WORKSPACE,CLASS,TITLE
            closewindow>>ADDR
            workspace>>NAME
            activewindow>>CLASS,TITLE
            fullscreen>>STATE
            urgent>>ADDR
        """
        if ">>" not in line:
            return

        event, _, data = line.partition(">>")
        event = event.strip().lower()

        # Direct event emotions
        emotion = HYPR_EVENT_EMOTIONS.get(event)

        # Special handling for activewindow — check app-specific emotions
        if event == "activewindow" and data:
            parts = data.split(",", 1)
            app_class = parts[0].strip().lower() if parts else ""

            # Check app-specific emotion
            app_emotion = self._match_app_emotion(app_class)
            if app_emotion:
                emotion = app_emotion

        # Special handling for fullscreen
        if event == "fullscreen":
            emotion = "Amazed" if data.strip() == "1" else "Normal"

        # Special handling for openwindow — extract class for app emotion
        if event == "openwindow" and data:
            # Format: ADDR,WORKSPACE,CLASS,TITLE
            parts = data.split(",")
            if len(parts) >= 3:
                app_class = parts[2].strip().lower()
                app_emotion = self._match_app_emotion(app_class)
                if app_emotion:
                    emotion = app_emotion
                else:
                    emotion = "Surprised"

        if emotion:
            # Longer duration for "active" states like Focused
            duration = 8.0 if emotion == "Focused" else EMOTION_RESET_DELAY
            self._trigger_emotion(emotion, duration=duration)

    def _match_app_emotion(self, app_class: str) -> Optional[str]:
        """Match an app class name to an emotion."""
        if not app_class:
            return None

        # Exact match first
        if app_class in APP_EMOTIONS:
            return APP_EMOTIONS[app_class]

        # Substring match
        for pattern, emotion in APP_EMOTIONS.items():
            if pattern in app_class or app_class in pattern:
                return emotion

        return None

    # ── Audio Poller ─────────────────────────────────────────────────────

    def _audio_poller(self):
        """Periodically check if audio/media is playing."""
        last_playing = False

        while self._running:
            try:
                playing = self._is_audio_playing()
                if playing and not last_playing:
                    self._trigger_emotion(EMOTION_ON_AUDIO_PLAYING, duration=0)
                elif not playing and last_playing:
                    self._trigger_emotion("Normal")
                last_playing = playing
            except Exception:
                pass

            time.sleep(5)  # Check every 5 seconds

    @staticmethod
    def _is_audio_playing() -> bool:
        """Check if audio is currently playing via PipeWire/PulseAudio."""
        # Try PipeWire/wpctl first
        try:
            r = subprocess.run(
                ["wpctl", "status"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if r.returncode == 0:
                # Look for "running" sinks in wpctl output
                return "RUNNING" in r.stdout.upper() or "running" in r.stdout
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        # Fallback: pactl
        try:
            r = subprocess.run(
                ["pactl", "list", "sink-inputs", "short"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if r.returncode == 0:
                return bool(r.stdout.strip())
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        return False
