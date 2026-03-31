#!/bin/bash
# setup.sh — Install and configure YOR
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="$HOME/.local/bin"

echo "╔══════════════════════════════════╗"
echo "║       YOR Setup Script           ║"
echo "╚══════════════════════════════════╝"
echo

# 1. Python dependencies
echo "[1/5] Installing Python dependencies..."
pip install --user -r "$SCRIPT_DIR/requirements.txt" 2>/dev/null || {
    echo "  ⚠ pip install failed. Install manually: pip install requests vosk pyaudio"
}

# 2. System dependencies (Arch Linux)
echo "[2/5] Checking system dependencies..."
DEPS=("pamixer" "brightnessctl" "nmcli" "hyprctl" "notify-send")
MISSING=()
for dep in "${DEPS[@]}"; do
    if ! command -v "$dep" &>/dev/null; then
        MISSING+=("$dep")
    fi
done

if [ ${#MISSING[@]} -gt 0 ]; then
    echo "  ⚠ Missing system tools: ${MISSING[*]}"
    echo "  Install with: sudo pacman -S pamixer brightnessctl networkmanager libnotify"
else
    echo "  ✓ All system dependencies found"
fi

# 3. Make CLI executable and symlink
echo "[3/5] Setting up CLI command..."
chmod +x "$SCRIPT_DIR/yor"
chmod +x "$SCRIPT_DIR/waybar/yor-eyes.sh"
mkdir -p "$BIN_DIR"

if [ -L "$BIN_DIR/yor" ]; then
    rm "$BIN_DIR/yor"
fi
ln -s "$SCRIPT_DIR/yor" "$BIN_DIR/yor"
echo "  ✓ Symlinked: $BIN_DIR/yor → $SCRIPT_DIR/yor"

# Ensure ~/.local/bin is in PATH
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo "  ⚠ Add to your shell config: export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

# 4. systemd service
echo "[4/5] Setting up systemd service..."
SYSTEMD_DIR="$HOME/.config/systemd/user"
mkdir -p "$SYSTEMD_DIR"
cp "$SCRIPT_DIR/yor.service" "$SYSTEMD_DIR/yor.service"
systemctl --user daemon-reload
echo "  ✓ Service installed (enable with: systemctl --user enable --now yor.service)"

# 5. Create logs directory
echo "[5/5] Initializing..."
mkdir -p "$SCRIPT_DIR/logs"
touch "$SCRIPT_DIR/logs/yor.log"
echo "  ✓ Logs directory ready"

echo
echo "══════════════════════════════════════"
echo "  YOR is ready! Quick start:"
echo
echo "    yor --status              Check status"
echo "    yor turn off wifi         Run a command"
echo "    yor volume up             Adjust volume"
echo "    yor open firefox          Launch app"
echo "    yor --listen              Voice mode"
echo "    yor --daemon              Background mode"
echo "══════════════════════════════════════"
