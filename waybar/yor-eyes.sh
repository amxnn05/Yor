#!/bin/bash
# yor-eyes.sh — Bridge script for Waybar eyes integration
#
# This script provides a bash-level interface to control the
# Waybar eye emotions from YOR's modules.
#
# Usage:
#   ./yor-eyes.sh <emotion>      Set emotion (e.g., happy, angry, idle)
#   ./yor-eyes.sh list           List available emotions
#   ./yor-eyes.sh current        Show current emotion
#
# The Python eye_engine at /home/amxnn05/Dev/testing/esp32-eyes/waybar-eyes/
# reads /tmp/waybar-eyes-emotion every frame.

EYE_CTL="/home/amxnn05/Dev/testing/esp32-eyes/waybar-eyes/eye_ctl.py"
STATE_FILE="/tmp/waybar-eyes-emotion"

if [ -z "$1" ]; then
    echo "Usage: yor-eyes.sh <emotion|list|current>"
    echo "Examples:"
    echo "  yor-eyes.sh happy"
    echo "  yor-eyes.sh idle"
    echo "  yor-eyes.sh list"
    exit 1
fi

case "$1" in
    list)
        python3 "$EYE_CTL" list
        ;;
    current)
        if [ -f "$STATE_FILE" ]; then
            cat "$STATE_FILE"
        else
            echo "idle"
        fi
        ;;
    *)
        # Write directly to state file for speed
        echo "$1" > "$STATE_FILE"
        echo "→ $1"
        ;;
esac
