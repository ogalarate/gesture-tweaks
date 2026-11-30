#!/usr/bin/env bash
# Starts Gesture Tweaks with the Python 3.12 environment that lives next to this file.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
# opened from the app menu (no terminal)? keep messages in a log file
if [ ! -t 1 ]; then
  mkdir -p "$HOME/.cache"
  exec >> "$HOME/.cache/gesture-tweaks.log" 2>&1
  echo "---- $(date) ----"
fi
if [ ! -x .venv/bin/python ]; then
  echo "No .venv/bin/python here. Create it with:  uv venv --python 3.12  then:  uv pip install -r requirements.txt"
  exit 1
fi
export QT_QPA_PLATFORM=xcb      # X11 mode: needed for the fist gesture to move the window
# call the environment's python directly: it keeps working even if you move this folder
exec .venv/bin/python gesture_tweaks.py "$@"
