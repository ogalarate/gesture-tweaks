#!/bin/sh
# One-time setup so Gesture Tweaks can press keys (next tab, zoom, switch screen) on Wayland.
# It creates a small group called "uinput" and lets only that group use the virtual keyboard.
set -e
sudo modprobe uinput
echo uinput | sudo tee /etc/modules-load.d/uinput.conf > /dev/null
sudo groupadd -f uinput
echo 'KERNEL=="uinput", GROUP="uinput", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-uinput.rules > /dev/null
sudo usermod -aG uinput "$USER"
sudo udevadm control --reload-rules
sudo udevadm trigger
echo
echo "Done. Now LOG OUT and log back in once, then start Gesture Tweaks again."
