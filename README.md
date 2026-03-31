
# YOR — Local AI Assistant for Linux

> A lightweight, offline-first AI assistant with system control, learning, voice, and Waybar eyes UI.

## Quick Start

```bash
# Install
./setup.sh

# Use
yor turn off wifi
yor volume up
yor open firefox
yor workspace 3
yor --status
```

## Architecture

```
Yor/
├── yor                 # CLI entry point
├── core/
│   ├── assistant.py    # Main orchestrator
│   ├── router.py       # 3-tier command routing
│   ├── llm.py          # Ollama integration
│   ├── memory.py       # Learning engine
│   ├── state.py        # Session context
│   ├── voice.py        # Vosk speech recognition
│   └── daemon.py       # Background automation
├── modules/
│   ├── wifi.py         # nmcli wrapper
│   ├── volume.py       # pamixer wrapper
│   ├── brightness.py   # brightnessctl wrapper
│   ├── apps.py         # App launcher
│   ├── hyprland.py     # hyprctl dispatcher
│   ├── system.py       # Battery, CPU, shutdown…
│   └── scripts.py      # User script runner
├── config/
│   ├── settings.json   # Global config
│   └── commands.json   # Keyword → action map
├── learning/
│   ├── history.json    # Interaction log
│   ├── patterns.json   # Learned input→action map
│   └── preferences.json# User habits
├── waybar/
│   └── yor-eyes.sh     # Waybar eyes bridge
├── scripts/            # User bash scripts
├── logs/               # Runtime logs
├── yor.service         # systemd unit
├── setup.sh            # Install script
└── requirements.txt    # Python deps
```

## Command Routing Pipeline

```
User Input
    │
    ▼
1. Keyword Match (commands.json) ──→ Instant execution
    │ miss
    ▼
2. Learned Patterns (patterns.json) ──→ Execute if confidence ≥ 0.6
    │ miss
    ▼
3. LLM Command Extraction (Ollama) ──→ Structured JSON → whitelist check
    │ miss
    ▼
4. General Q&A Chat (Ollama) ──→ Conversational response
```

## CLI Usage

| Command | Description |
|---------|-------------|
| `yor <text>` | Process natural language command |
| `yor --status` | Show assistant status |
| `yor --listen` | Voice mode (requires Vosk) |
| `yor --daemon` | Background automation daemon |
| `yor --watch` | Standalone event-driven activity monitor |
| `yor --learn` | Rebuild patterns from history |
| `yor --confirm <action>` | Confirm dangerous action |
| `yor --export-dataset` | Export LoRA training data |

## Learning System

YOR improves over time:

1. Every command is logged to `learning/history.json`
2. After every 50 interactions (configurable), patterns are auto-rebuilt
3. Patterns map normalized inputs → best action with confidence score
4. Learned patterns are checked BEFORE the LLM

Manual rebuild: `yor --learn`

## Voice Mode

Requires: `pip install vosk pyaudio` + [Vosk model](https://alphacephei.com/vosk/models)

```bash
# Download a small English model
mkdir -p ~/.local/share/vosk
cd ~/.local/share/vosk
wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip vosk-model-small-en-us-0.15.zip
mv vosk-model-small-en-us-0.15 model
```

Then: `yor --listen`

## Daemon Mode

Background automation (battery, night mode, idle lock):

```bash
# One-time
yor --daemon

# Or as systemd service
systemctl --user enable --now yor.service
```

Configure rules in `config/settings.json` → `daemon.rules`.

## Waybar Eyes Integration

YOR integrates heavily with its custom Waybar eye animation engine:

1. **System-Aware Emotions:** YOR reacts to system state continuously:
   - **Battery**: Starts `Tired` at 35%, `Worried` at 20%, `Scared` at 10%, `Despair` at 5%. Shows `Happiness` when charging, `Glee` when full.
   - **Performance**: Gets `Focused` (CPU > 50%), `Frustrated` (CPU > 75%), `Furious` (CPU > 90%). Shows `Annoyed` if RAM > 90%.
   - **Connectivity**: Shows `Disappointed` when WiFi disconnects.
   - **Time & Idle**: Gets `Sleepy` late at night, and visibly falls `Asleep` on long idles.

2. **Action Feedback:** Emotions react directly to individual command outcomes:
   - **Success** → Happiness 😊 (or specialized emotions like `Surprised` when an app opens)
   - **Error** → Confused 😕 (or `Skeptical` for bad parameters)
   - **Thinking** → Focused 🤔
   - **Listening** → Surprised 👀
   - **Dangerous** → Scared 😟

3. **Event-Driven Activity Monitor (`yor --watch`)**: Hooks directly into Hyprland IPC and PulseAudio metrics, eliminating polling overhead and instantly reacting to workspace switches or media playback.

## Safety

- Only predefined commands in `commands.json` can execute
- LLM output is validated against whitelist — unknown actions are rejected
- No direct shell execution from AI output
- Dangerous actions (shutdown/reboot/suspend) require `--confirm`
- Scripts module only runs files physically in `scripts/` directory (path traversal protected)

## Dependencies

**System** (Arch): `pamixer brightnessctl networkmanager hyprland libnotify`

**Python**: `requests` (required), `vosk pyaudio` (optional, for voice)

**Optional**: [Ollama](https://ollama.ai/) with `phi3` or `mistral` model for LLM
