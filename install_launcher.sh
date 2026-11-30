#!/usr/bin/env bash
# Creates an app-menu entry and a clickable launcher for Gesture Tweaks.
#   ./install_launcher.sh          install
#   ./install_launcher.sh remove   uninstall
set -e
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="$HOME/.local/share/applications"
ENTRY="gesture-tweaks.desktop"

if [ "${1:-}" = "remove" ]; then
  rm -f "$APPS/$ENTRY" "$DIR/Gesture Tweaks.desktop"
  update-desktop-database "$APPS" 2>/dev/null || true
  echo "Launcher removed."; exit 0
fi

chmod +x "$DIR/run.sh"
mkdir -p "$APPS"
cat > "$APPS/$ENTRY" <<DESK
[Desktop Entry]
Type=Application
Version=1.0
Name=Gesture Tweaks
Comment=Control your PC with hand gestures
Exec="$DIR/run.sh"
Icon=$DIR/icon.svg
Terminal=false
Categories=Utility;
Keywords=gesture;hand;camera;
StartupNotify=false
DESK
cp "$APPS/$ENTRY" "$DIR/Gesture Tweaks.desktop"
chmod +x "$DIR/Gesture Tweaks.desktop"
gio set "$DIR/Gesture Tweaks.desktop" metadata::trusted true 2>/dev/null || true
update-desktop-database "$APPS" 2>/dev/null || true

echo "Done!"
echo " - Open your apps menu and search for: Gesture Tweaks"
echo " - Or double-click 'Gesture Tweaks.desktop' in this folder (if it asks, choose Allow Launching)."
echo "If it does not start, read the log:  cat ~/.cache/gesture-tweaks.log"
