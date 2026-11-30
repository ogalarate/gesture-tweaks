# Gesture Tweaks

A GNOME-Tweaks-style window app that tracks your hand and runs an action for each gesture.
It never moves your mouse.

## Install (Python 3.12 environment, from the project folder)
```
uv pip uninstall opencv-python          # only if you installed it earlier (it clashes with the window toolkit)
uv pip install -r requirements.txt
```
## Run
```
python gesture_tweaks.py
```
If the window does not open: `sudo apt install libxcb-cursor0`, or try `QT_QPA_PLATFORM=xcb python gesture_tweaks.py`.

## IMPORTANT: test mode
Actions only print (nothing really happens) while **Test mode (dry run)** is on. It is OFF by default in the window app.
In the old command-line version, `--dry-run` did exactly that, which is why YouTube never opened.

## Voice control ("Jarvis")
Open the **Voice** page and turn on **Listen for the wake word**. Say "Jarvis, open YouTube" in one sentence, or say "Jarvis", wait for "Yes, sir?" and then give the command.
The first time it downloads a speech model (about 150 MB); after that it works offline.

One-time setup (Debian/Ubuntu):
```
sudo apt install libportaudio2 espeak-ng
uv pip install -r requirements.txt
```
Examples: open YouTube / Spotify / the terminal / any installed app | volume up, set the volume to 40 percent, mute |
brightness up, dim the screen, lock the screen | pause the music, next song | paint mode, clear the canvas, save the drawing |
search for lo-fi beats, play jazz on YouTube, what time is it.
If it mishears you, switch the model to "Accurate" on the Voice page and watch the "I heard" line to see what it understood.

## Two modes (only one works at a time)
**Control mode** runs actions with your gestures. **Paint mode** lets you draw in the air (glow brush, two hands, eraser, colors, brush size, camera / black / white canvas).
Switch by holding **both fists for 1 second**, or with the Mode box on the Camera page. In Paint mode no Control gesture does anything.
Paint gestures: index finger = draw | index + middle = touch the squares at the top right (color, brush - / +, CLR) | open palm = erase.

## Gestures
ILY sign = YouTube | Thumbs up/down = brightness | Point up/down = volume | Peace = terminal |
Fist = drag the active window | Wave = hello | Swipe = previous/next track (or tab) | Two palms apart/together = zoom

## Tools for real actions (Debian/Ubuntu)
`sudo apt install brightnessctl playerctl xdotool`  (the System page shows what is missing)
Window drag and keyboard zoom need X11 windows; on GNOME Wayland they only work for XWayland apps.
