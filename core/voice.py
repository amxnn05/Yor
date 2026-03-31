"""
core/voice.py — Offline speech recognition for YOR using Vosk.

Continuous listening loop with optional wake-word ("Hey Yor").
Pipeline: mic → Vosk STT → text → callback
Gracefully degrades if Vosk or PyAudio are not installed.

NOTE: Vosk models don't recognize "yor" (not an English word).
      We use fuzzy matching against common Vosk transcriptions like
      "hey your", "hey you are", "a your", etc.
"""

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("yor.voice")

# Lazy imports for optional dependencies
_vosk = None
_pyaudio = None

# Phonetic variants that Vosk may produce for "hey yor"
# Vosk doesn't know the word "yor", so it maps to real English words.
WAKE_WORD_VARIANTS = [
    "hey yor",
    "hey your",
    "hey you're",
    "hey you are",
    "hey yore",
    "hey yar",
    "hey you or",
    "a yor",
    "a your",
    "hey yah",
    "hey york",          # sometimes clips
    "he your",
    "he yor",
    "hay yor",
    "hay your",
]


def _build_wake_pattern(variants: list[str]) -> re.Pattern:
    """Build a compiled regex from a list of wake-word variants."""
    escaped = [re.escape(v.lower()) for v in variants]
    return re.compile("|".join(escaped))


def _import_vosk():
    global _vosk
    if _vosk is None:
        try:
            import vosk
            vosk.SetLogLevel(-1)  # Silence Vosk logs
            _vosk = vosk
        except ImportError:
            logger.warning("Vosk not installed. Voice disabled. Install with: pip install vosk")
    return _vosk


def _import_pyaudio():
    global _pyaudio
    if _pyaudio is None:
        try:
            import pyaudio
            _pyaudio = pyaudio
        except ImportError:
            logger.warning("PyAudio not installed. Voice disabled. Install with: pip install pyaudio")
    return _pyaudio


class VoiceListener:
    """Offline voice recognition using Vosk."""

    def __init__(self, settings: dict, on_command: Callable[[str], None] = None):
        voice_cfg = settings.get("voice", {})
        self.enabled = voice_cfg.get("enabled", False)
        self.model_path = Path(voice_cfg.get("model_path", "~/.local/share/vosk/model")).expanduser()
        self.wake_word = voice_cfg.get("wake_word", "hey yor").lower()
        self.sample_rate = voice_cfg.get("sample_rate", 16000)
        self.silence_timeout = voice_cfg.get("silence_timeout", 2.0)
        self.on_command = on_command

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._model = None
        self._recognizer = None
        self._wake_mode = bool(self.wake_word)
        self._awakened = False
        self._wake_detected_in_partial = False  # Track partial vs final detection

        # Build the fuzzy wake-word pattern
        self._wake_pattern = _build_wake_pattern(WAKE_WORD_VARIANTS)
        logger.debug(f"Wake word pattern: {self._wake_pattern.pattern}")

    def is_available(self) -> bool:
        """Check if Vosk and PyAudio are available and model exists."""
        vosk = _import_vosk()
        pa = _import_pyaudio()
        if not vosk or not pa:
            return False
        if not self.model_path.exists():
            logger.warning(f"Vosk model not found at: {self.model_path}")
            logger.info("Download a model from https://alphacephei.com/vosk/models")
            return False
        return True

    def start(self, force: bool = False):
        """Start the listening loop in a background thread.
        Set force=True to bypass the 'enabled' setting (e.g., from --listen flag).
        """
        if not self.enabled and not force:
            logger.info("Voice disabled in settings")
            return False

        if not self.is_available():
            return False

        vosk = _import_vosk()
        try:
            self._model = vosk.Model(str(self.model_path))
            self._recognizer = vosk.KaldiRecognizer(self._model, self.sample_rate)
        except Exception as e:
            logger.error(f"Failed to initialize Vosk: {e}")
            return False

        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        logger.info("Voice listener started")
        return True

    def stop(self):
        """Stop the listening loop."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=3.0)
        logger.info("Voice listener stopped")

    def _match_wake_word(self, text: str) -> Optional[re.Match]:
        """Check if text contains any wake-word variant. Returns match or None."""
        return self._wake_pattern.search(text.lower())

    def _listen_loop(self):
        """Main listening loop."""
        pa = _import_pyaudio()
        audio = pa.PyAudio()

        try:
            stream = audio.open(
                format=pa.paInt16,
                channels=1,
                rate=self.sample_rate,
                input=True,
                frames_per_buffer=4096,
            )
        except Exception as e:
            logger.error(f"Failed to open microphone: {e}")
            self._running = False
            return

        logger.info("Listening... " +
                     (f"Say '{self.wake_word}' to activate" if self._wake_mode else ""))

        try:
            while self._running:
                try:
                    data = stream.read(4096, exception_on_overflow=False)
                except Exception:
                    continue

                if self._recognizer.AcceptWaveform(data):
                    result = json.loads(self._recognizer.Result())
                    text = result.get("text", "").strip()
                    if text:
                        self._process_text(text)
                else:
                    # Partial result — use for early wake-word detection
                    partial = json.loads(self._recognizer.PartialResult())
                    partial_text = partial.get("partial", "").strip()
                    if self._wake_mode and not self._awakened and partial_text:
                        if self._match_wake_word(partial_text):
                            self._awakened = True
                            self._wake_detected_in_partial = True
                            logger.info(f"Wake word detected (partial): '{partial_text}'")
        finally:
            stream.stop_stream()
            stream.close()
            audio.terminate()

    def _process_text(self, text: str):
        """Process recognized text."""
        text_lower = text.lower().strip()

        if self._wake_mode:
            if not self._awakened:
                # Check for wake word in the final recognized text
                match = self._match_wake_word(text_lower)
                if match:
                    self._awakened = True
                    # Extract command after the wake word
                    command = text_lower[match.end():].strip()
                    if command:
                        logger.info(f"Wake + command in one utterance: '{command}'")
                        self._dispatch(command)
                        self._awakened = False  # Go back to listening
                    else:
                        logger.info("Wake word detected, waiting for command...")
                return

            # We're awakened — check if this text IS the wake-word utterance
            # (the final result from the partial that triggered wake)
            if self._wake_detected_in_partial:
                self._wake_detected_in_partial = False
                # This final result likely contains the wake word itself.
                # Check if there's a command after it.
                match = self._match_wake_word(text_lower)
                if match:
                    command = text_lower[match.end():].strip()
                    if command:
                        logger.info(f"Wake + command: '{command}'")
                        self._dispatch(command)
                        self._awakened = False
                    # else: wake word only, keep listening for next utterance
                    return
                # No wake word in final (unusual), treat as command
                self._dispatch(text)
                self._awakened = False
                return

            # Normal awakened mode — process the command
            if text_lower in ("stop", "cancel", "never mind", "nevermind", "go to sleep"):
                self._awakened = False
                logger.info("Deactivated, waiting for wake word")
                return

            self._dispatch(text)
            self._awakened = False  # Return to wake-word mode after command
        else:
            # No wake word mode, process everything
            self._dispatch(text)

    def _dispatch(self, text: str):
        """Send recognized text to the command callback."""
        logger.info(f"Voice command: '{text}'")
        if self.on_command:
            try:
                self.on_command(text)
            except Exception as e:
                logger.error(f"Command callback error: {e}")
