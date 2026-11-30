"""
GESTURE ACTIONS - engine. Tracks your hand, recognises gestures and runs an action for each.
It never moves your mouse. Use the window app:  python gesture_tweaks.py
(Debug mode without the window app: python gesture_actions.py [--dry-run])
"""
import argparse, ctypes, math, os, re, shutil, struct, subprocess, sys, threading, time, webbrowser
import cv2
import numpy as np
import mediapipe as mp

FONT = cv2.FONT_HERSHEY_SIMPLEX
YELLOW = (102, 255, 255)
CONN = mp.solutions.hands.HAND_CONNECTIONS
PLAT = sys.platform

def bgr(h):
    h = h.lstrip("#"); return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))
PCOLS = [bgr(c) for c in ("#4f3dff", "#ff2d55", "#22c55e", "#ffd60a", "#ffffff", "#ff2bd6", "#111111")]
PSTART = [PCOLS[0], PCOLS[5]]      # colors the first / second hand start with
DRY = False            # True = only print actions, change nothing

def set_dry(v):
    global DRY; DRY = bool(v)

# ============================ ACTIONS (per operating system) ============================
def sh(cmd):
    if DRY:
        print("[dry-run]", cmd); return True
    try:
        subprocess.Popen(cmd, shell=isinstance(cmd, str), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); return True
    except Exception as e:
        print("[!]", e); return False

def volume(d):
    word = "Volume UP" if d > 0 else "Volume DOWN"
    if DRY: return sh(["volume", d]) and word
    if PLAT.startswith("win"):
        vk = 0xAF if d > 0 else 0xAE
        for _ in range(2):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0); ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
    elif PLAT == "darwin":
        sh(["osascript", "-e", f"set volume output volume ((output volume of (get volume settings)) + {6 * d})"])
    elif shutil.which("wpctl"):
        sh(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+" if d > 0 else "5%-"])
    elif shutil.which("pactl"):
        sh(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%" if d > 0 else "-5%"])
    elif shutil.which("amixer"):
        sh(["amixer", "-q", "sset", "Master", "5%+" if d > 0 else "5%-"])
    else:
        return "No volume tool found (install wpctl / pactl / amixer)"
    return word

def _run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        return r.returncode == 0, (r.stdout or r.stderr).strip()
    except Exception as e:
        return False, str(e)

def gnome_brightness(d):
    """GNOME exposes the screen brightness over D-Bus: works on Wayland, no special permissions."""
    if not shutil.which("gdbus"): return None
    base = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power",
            "--object-path", "/org/gnome/SettingsDaemon/Power", "--method"]
    ok, out = _run(base + ["org.freedesktop.DBus.Properties.Get", "org.gnome.SettingsDaemon.Power.Screen", "Brightness"])
    m = re.search(r"int32\s+(-?\d+)", out) if ok else None
    if not m or int(m.group(1)) < 0: return None
    new = max(10, min(100, int(m.group(1)) + 10 * d))            # never darker than 10 %
    ok, _ = _run(base + ["org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Power.Screen", "Brightness", f"<int32 {new}>"])
    return f"Brightness {new}%" if ok else None

def brightness(d):
    word = "Brightness UP" if d > 0 else "Brightness DOWN"
    if DRY: return sh(["brightness", d]) and word
    if PLAT.startswith("win"):
        try:
            import screen_brightness_control as sbc
            sbc.set_brightness(("+" if d > 0 else "-") + "10")
        except Exception:
            return "Run: pip install screen-brightness-control"
    elif PLAT == "darwin":
        sh(["osascript", "-e", f'tell application "System Events" to key code {144 if d > 0 else 145}'])
    else:
        r = gnome_brightness(d)
        if r: return r
        if shutil.which("brightnessctl"):
            ok, out = _run(["brightnessctl", "--min-value=10%", "set", "5%+" if d > 0 else "5%-"])
            if not ok: return "brightnessctl failed: " + (out.splitlines() or ["?"])[-1][:70]
        elif shutil.which("xbacklight"):
            sh(["xbacklight", "-inc" if d > 0 else "-dec", "5"])
        else:
            return "Install brightnessctl (sudo apt install brightnessctl)"
    return word

def open_youtube():
    if DRY: print("[dry-run] open youtube"); return "Opening YouTube"
    return "Opening YouTube" if webbrowser.open("https://www.youtube.com") else "Couldn't find a web browser"

def open_terminal():
    if DRY: print("[dry-run] open terminal"); return "Opening terminal"
    if PLAT.startswith("win"):
        sh("start wt" if shutil.which("wt") else "start cmd")
    elif PLAT == "darwin":
        sh(["open", "-a", "Terminal"])
    else:
        for t in ("x-terminal-emulator", "gnome-terminal", "ptyxis", "cosmic-term", "konsole", "xfce4-terminal",
                  "kitty", "alacritty", "foot", "tilix", "xterm"):
            if shutil.which(t):
                sh([t]); break
        else:
            return "No terminal program found"
    return "Opening terminal"

# ---- typing keys on Linux, including Wayland: a virtual keyboard through /dev/uinput (xdotool / wtype cannot do this on GNOME) ----
UI_KEYS = {"ctrl": 29, "shift": 42, "alt": 56, "super": 125, "tab": 15, "equal": 13, "minus": 12,
           "pageup": 104, "pagedown": 109, "left": 105, "right": 106}
KEYS_HELP = "Keys blocked: run setup_uinput.sh once, then log out and in"
_ui = {"fd": None, "lock": threading.Lock()}

def uinput_status():
    """(ok, text) for the System page."""
    if not sys.platform.startswith("linux"): return False, "Linux only"
    if not os.path.exists("/dev/uinput"): return False, "Missing - run setup_uinput.sh once"
    if not os.access("/dev/uinput", os.W_OK): return False, "No permission - run setup_uinput.sh, then log out and in"
    return True, "Ready"

def _ui_open():
    import fcntl
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, 0x40045564, 1)                                    # UI_SET_EVBIT: this device sends key events
        for c in UI_KEYS.values(): fcntl.ioctl(fd, 0x40045565, c)         # UI_SET_KEYBIT
        fcntl.ioctl(fd, 0x405c5503, struct.pack("HHHH80sI", 3, 0x1209, 0x7777, 1, b"Gesture Tweaks keyboard", 0))   # UI_DEV_SETUP
        fcntl.ioctl(fd, 0x5501)                                           # UI_DEV_CREATE
    except Exception:
        os.close(fd); raise
    time.sleep(0.4)                                                       # let the desktop notice the new keyboard
    return fd

def _ui_emit(fd, typ, code, val):
    os.write(fd, struct.pack("llHHi", 0, 0, typ, code, val))

def uinput_press(names):
    with _ui["lock"]:
        if _ui["fd"] is None: _ui["fd"] = _ui_open()
        fd, codes = _ui["fd"], [UI_KEYS[n] for n in names]
        for c in codes: _ui_emit(fd, 1, c, 1); _ui_emit(fd, 0, 0, 0); time.sleep(0.012)
        time.sleep(0.03)
        for c in reversed(codes): _ui_emit(fd, 1, c, 0); _ui_emit(fd, 0, 0, 0); time.sleep(0.012)

def key_combo(names, xdo, wt):
    """Press a key combination on Linux. Wayland: uinput first (xdotool only reaches old X11 apps there)."""
    wayland = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
    for b in (["uinput", "wtype", "xdotool"] if wayland else ["xdotool", "uinput", "wtype"]):
        try:
            if b == "uinput" and uinput_status()[0]: uinput_press(names); return True
            if b == "xdotool" and shutil.which("xdotool"): sh(["xdotool", "key", xdo]); return True
            if b == "wtype" and shutil.which("wtype"): sh(["wtype"] + wt); return True
        except Exception as e: print("[!] key backend", b, "failed:", e)
    return False

WIN_VK = {"ctrl": 0x11, "shift": 0x10, "tab": 0x09, "equal": 0xBB, "minus": 0xBD, "next": 0xB0, "prev": 0xB1,
          "win": 0x5B, "left": 0x25, "right": 0x27}
def win_press(*names):
    ks = [WIN_VK[n] for n in names]
    for k in ks: ctypes.windll.user32.keybd_event(k, 0, 0, 0)
    for k in reversed(ks): ctypes.windll.user32.keybd_event(k, 0, 2, 0)

def zoom(d):
    word = "Zoom IN" if d > 0 else "Zoom OUT"
    if DRY: sh(["zoom", d]); return word
    if PLAT.startswith("win"): win_press("ctrl", "equal" if d > 0 else "minus")
    elif PLAT == "darwin":
        sh(["osascript", "-e", f'tell application "System Events" to keystroke "{"=" if d > 0 else "-"}" using command down'])
    elif not key_combo(["ctrl", "equal" if d > 0 else "minus"], "ctrl+equal" if d > 0 else "ctrl+minus",
                       ["-M", "ctrl", "-k", "equal" if d > 0 else "minus", "-m", "ctrl"]):
        return KEYS_HELP
    return word

def track(d):
    word = "Next track" if d > 0 else "Previous track"
    if DRY: sh(["track", d]); return word
    if PLAT.startswith("win"): win_press("next" if d > 0 else "prev")
    elif PLAT == "darwin":
        cmd = "next track" if d > 0 else "previous track"
        sh(["osascript", "-e", f'if application "Spotify" is running then tell application "Spotify" to {cmd}\n'
            f'if application "Music" is running then tell application "Music" to {cmd}'])
    elif shutil.which("playerctl"): sh(["playerctl", "next" if d > 0 else "previous"])
    else: return "Install playerctl (sudo apt install playerctl)"
    return word

def tab(d):
    word = "Next tab" if d > 0 else "Previous tab"
    if DRY: sh(["tab", d]); return word
    if PLAT.startswith("win"): win_press(*(("ctrl", "tab") if d > 0 else ("ctrl", "shift", "tab")))
    elif PLAT == "darwin":
        sh(["osascript", "-e", f'tell application "System Events" to key code 48 using {{control down{"" if d > 0 else ", shift down"}}}'])
    elif not key_combo(["ctrl", "tab"] if d > 0 else ["ctrl", "shift", "tab"], "ctrl+Tab" if d > 0 else "ctrl+shift+Tab",
                       ["-M", "ctrl"] + ([] if d > 0 else ["-M", "shift"]) + ["-k", "Tab"] + ([] if d > 0 else ["-m", "shift"]) + ["-m", "ctrl"]):
        return KEYS_HELP
    return word

def screen(d):
    """Next / previous desktop (workspace)."""
    word = "Next screen" if d > 0 else "Previous screen"
    if DRY: sh(["screen", d]); return word
    if PLAT.startswith("win"): win_press("ctrl", "win", "right" if d > 0 else "left")
    elif PLAT == "darwin":
        sh(["osascript", "-e", f'tell application "System Events" to key code {124 if d > 0 else 123} using control down'])
    elif not key_combo(["super", "pagedown" if d > 0 else "pageup"], "super+Next" if d > 0 else "super+Prior",
                       ["-M", "logo", "-k", "Next" if d > 0 else "Prior", "-m", "logo"]):
        return KEYS_HELP
    return word

# gesture key -> (legend name, action label, function)
GESTURES = {
    "ILY":        ("ILY sign",    "Open YouTube",   lambda: open_youtube()),
    "THUMB_UP":   ("Thumbs up",   "Brightness +",   lambda: brightness(+1)),
    "THUMB_DOWN": ("Thumbs down", "Brightness -",   lambda: brightness(-1)),
    "POINT_UP":   ("Point up",    "Volume +",       lambda: volume(+1)),
    "POINT_DOWN": ("Point down",  "Volume -",       lambda: volume(-1)),
    "PEACE":      ("Peace",       "Open terminal",  lambda: open_terminal()),
    "FIST":       ("Fist",        "Move this app window", None),
    "PALM":       ("Open palm",   "(wave / swipe)", None),
    "WAVE":       ("Wave",        "Hello message",  None),
    "SWIPE":      ("Swipe L/R",   "Previous / next track", None),
    "ZOOM":       ("2 palms",     "Zoom in / out",  None),
    "MODE":       ("Two fists",   "Switch Control / Paint mode", None),
}
ONE_SHOT = ("ILY", "PEACE")      # need a longer hold, fire once
REPEATING = ("THUMB_UP", "THUMB_DOWN", "POINT_UP", "POINT_DOWN")
GCOL = {"ILY": (60, 60, 255), "THUMB_UP": (0, 215, 255), "THUMB_DOWN": (0, 140, 255), "POINT_UP": (80, 220, 80),
        "POINT_DOWN": (200, 200, 60), "PEACE": (255, 120, 60), "FIST": (220, 80, 220),
        "PALM": (230, 230, 230), "WAVE": (255, 200, 80), "SWIPE": (120, 255, 200), "ZOOM": (255, 120, 200), "MODE": (255, 170, 120)}

# ============================ GESTURE RECOGNITION ============================
def classify(lm, w, h, f):
    """f = finger states [thumb,index,middle,ring,pinky] (1 = extended)."""
    P = lambda i: np.array([lm[i].x * w, lm[i].y * h])
    scale = np.linalg.norm(P(0) - P(9)) or 1.0
    t, i, m, r, p = f
    th = P(4) - P(2); thl = np.linalg.norm(th) or 1.0
    ix = P(8) - P(5); ixl = np.linalg.norm(ix) or 1.0
    thumb_ext, thumb_vert = thl / scale, -th[1] / thl        # +1 = pointing up, -1 = down
    idx_vert = -ix[1] / ixl
    if t and i and m and r and p: return "PALM"
    if t and i and not m and not r and p: return "ILY"
    if i and m and not r and not p: return "PEACE"
    ys = [P(k)[1] for k in (5, 9, 13, 17)]
    above = (min(ys) - P(4)[1]) / scale          # how far the thumb tip sticks up above the knuckles
    below = (P(4)[1] - max(ys)) / scale          # ... or hangs down below them
    if not (i or m or r or p):
        if thumb_ext > .7 and thumb_vert > .7 and above > .35: return "THUMB_UP"
        if thumb_ext > .7 and thumb_vert < -.7 and below > .35: return "THUMB_DOWN"
        return "FIST"
    if i and not m and not r and not p:
        if idx_vert > .5: return "POINT_UP"
        if idx_vert < -.5: return "POINT_DOWN"
    return None

def open_palm(lm, w, h):
    d = lambda a, b: math.hypot((lm[a].x - lm[b].x) * w, (lm[a].y - lm[b].y) * h) or 1e-6
    return d(4, 17) / d(3, 17) > 1.05 and all(d(t, 0) / d(p, 0) > 1.05 for t, p in ((8, 6), (12, 10), (16, 14), (20, 18)))

def reversals(xs, amp):
    """How many times the hand changed direction by at least `amp` pixels (wave detector)."""
    ext, d, rev = xs[0], 0, 0
    for x in xs[1:]:
        if d == 0:
            if abs(x - ext) >= amp: d = 1 if x > ext else -1; ext = x
        elif d == 1:
            if x > ext: ext = x
            elif ext - x >= amp: d = -1; ext = x; rev += 1
        else:
            if x < ext: ext = x
            elif x - ext >= amp: d = 1; ext = x; rev += 1
    return rev

def fist_like(lm, w, h):
    d = lambda a, b: math.hypot((lm[a].x - lm[b].x) * w, (lm[a].y - lm[b].y) * h) or 1e-6
    return all(d(t, 0) / d(p, 0) < 1.0 for t, p in ((8, 6), (12, 10), (16, 14), (20, 18)))

def upd_fingers(f, lm, w, h):
    d = lambda a, b: math.hypot((lm[a].x - lm[b].x) * w, (lm[a].y - lm[b].y) * h) or 1e-6
    r = [d(4, 17) / d(3, 17)] + [d(t, 0) / d(p, 0) for t, p in ((8, 6), (12, 10), (16, 14), (20, 18))]
    for i, v in enumerate(r):                       # hysteresis stops flicker
        if v > 1.08: f[i] = 1
        elif v < 1.0: f[i] = 0

def smooth_pt(cur, tip):
    """Adaptive smoothing: steady when slow, responsive when fast."""
    if cur is None: return [float(tip[0]), float(tip[1])]
    dx, dy = tip[0] - cur[0], tip[1] - cur[1]; sp = math.hypot(dx, dy)
    if sp > 1.5:
        a = min(.85, .3 + sp / 90); cur[0] += dx * a; cur[1] += dy * a
    return cur

class PaintHand:
    def __init__(self, key, color): self.key, self.color = key, color; self.reset()
    def reset(self):
        self.f = [0] * 5; self.mode = "IDLE"; self.cand = "IDLE"; self.n = 0
        self.cur = None; self.last = None; self.pts = None; self.miss = 0; self.hover = -1

class App:
    def __init__(self, cam=0, minimal=False):
        self.cam, self.minimal = cam, minimal
        self.det = mp.solutions.hands.Hands(max_num_hands=2, model_complexity=0,
                                            min_detection_confidence=.6, min_tracking_confidence=.5)
        # ---- settings (the window app changes these) ----
        self.armed = True
        self.enabled = {k: True for k in GESTURES}
        self.hold_once = 0.7        # seconds for ILY / Peace
        self.rep_every = 0.30       # seconds between repeats (volume / brightness)
        self.swipe_dist = 0.22      # swipe length as a fraction of the picture width
        self.wave_rev = 3           # direction changes needed for a wave
        self.swipe_mode = "tabs"    # "tabs", "screens" or "media"
        # ---- state ----
        self.f = [0] * 5; self.pts = None; self.lm = None; self.miss = 0; self.nh = 0; self.others = []
        self.raw = None; self.rawn = 0; self.cg = None; self.t0 = 0.0; self.fired = False
        self.rep = 0.0; self.last_one = 0.0; self.hold = 0.0
        self.toast = ("", 0.0, 1.6); self.flash = ("", 0.0); self.anchor = None; self.anchors2 = None
        self.zoom = 1.0; self.zref = None; self.zbase = 1.0; self.zd = 1.0; self.zlost = 0; self.last_zoom = 0.0
        self.hist = []; self.pend = None; self.last_wave = 0.0; self.last_swipe = 0.0; self.palm_t = -10.0; self.fist_start = -10.0
        self.custom = {}            # gestures you taught by voice: {"PEACE": function that runs your command}
        self.fist = None; self.fist_t = -10.0; self.view_zoom = 1.0
        self.fps = 0.0; self._f = 0; self._t = time.time(); self._n = 0; self.bright = 0
        # ---- modes + paint ----
        self.mode = "control"                       # "control" or "paint": only one works at a time
        self.sw_t0 = None; self.sw_prog = 0.0; self.sw_mid = None; self.sw_wait = False
        self.brush = 8; self.glow = True; self.canvas_bg = "camera"      # camera / black / white
        self.strokes = None; self.smask = None; self.sb = None; self.dirty = False; self.cc = None
        self.gc = None; self.gdirty = False; self.last_glow = 0.0
        self.phands = {}; self.last_clear = -10.0; self.last_size = -10.0; self.clean = None

    def say(self, msg, now, dur=1.6):
        if DRY: msg += " (dry-run)"
        self.toast = (msg, now, dur)

    def update_fingers(self, w, h):
        lm = self.lm
        d = lambda a, b: math.hypot((lm[a].x - lm[b].x) * w, (lm[a].y - lm[b].y) * h) or 1e-6
        r = [d(4, 17) / d(3, 17)] + [d(t, 0) / d(p, 0) for t, p in ((8, 6), (12, 10), (16, 14), (20, 18))]
        for i, v in enumerate(r):                       # hysteresis stops flicker
            if v > 1.08: self.f[i] = 1
            elif v < 1.0: self.f[i] = 0

    def _action(self, g):
        return self.custom.get(g) or GESTURES[g][2]

    def act(self, now, w, h):
        g = self.cg
        # fist: the window app reads self.fist (hand position 0..1) and moves its own window
        can = self.anchor is not None and self.armed and self.enabled["FIST"]
        if g == "FIST" and can:
            if now - self.fist_t > .35: self.fist_start = now       # a new fist begins
            self.fist_t = now
        # drag only after a steady 0.3 s fist (a passing fist while changing gestures must not grab the window);
        # a 0.35 s misread does not drop the window
        holding = can and now - self.fist_t < .35 and self.fist_t - self.fist_start >= .3
        self.fist = (self.anchor[0] / w, self.anchor[1] / h) if holding else None
        if holding and g != "FIST":                        # glitch while dragging: ignore it, no actions
            self.hold = 0.0; return
        if not g or g in ("FIST", "PALM") or not self.armed or not self.enabled.get(g, True) or GESTURES[g][2] is None:
            self.hold = 0.0; return
        if g in ONE_SHOT:
            self.hold = min(1.0, (now - self.t0) / self.hold_once)
            if self.hold >= 1.0 and not self.fired and now - self.last_one > 1.5:
                self.say(self._action(g)() or GESTURES[g][1], now); self.fired = True; self.last_one = now
        else:                                           # repeating: starts after 0.25 s, then every rep_every
            self.hold = min(1.0, (now - self.t0) / .25)
            if self.hold >= 1.0 and now - self.rep >= self.rep_every:
                self.say(self._action(g)() or GESTURES[g][1], now); self.rep = now

    def two_hand_zoom(self, now, w, h, L):
        """Like pinch-to-zoom on a phone: two open palms, spread apart = zoom in, bring together = zoom out."""
        self.anchors2 = None
        ok = self.armed and self.enabled["ZOOM"] and self.nh == 2 and all(open_palm(l.landmark, w, h) for l in L)
        if ok:
            self.zlost = 0
            a = [(sum(l.landmark[i].x for i in (0, 5, 9, 13, 17)) / 5 * w, sum(l.landmark[i].y for i in (0, 5, 9, 13, 17)) / 5 * h) for l in L]
            self.anchors2 = a
            d = math.hypot(a[0][0] - a[1][0], a[0][1] - a[1][1]) or 1.0
            if self.zref is None:
                self.zref, self.zbase, self.zd = d, self.zoom, d   # start of this zoom: remember distance and zoom level
            else:
                self.zd += (d - self.zd) * .35                  # smooth out hand-tracking noise
                d = self.zd
                self.zoom = min(3.0, max(1.0, self.zbase * d / self.zref))   # zoom follows the hand distance directly
                self.flash = ("ZOOM", now)
        elif self.zref is not None:
            self.zlost += 1                                     # tolerate a few frames where a hand is not seen
            if self.zlost > 8: self.zref = None

    def motion(self, now, w):
        """Wave (shake open palm) and swipe (quick sideways move of the open palm)."""
        if not self.armed: self.hist = []; self.pend = None; return
        palm = self.cg == "PALM" and self.anchor is not None and self.nh == 1
        if palm:
            self.palm_t = now
            self.hist.append((now, self.anchor[0]))
            self.hist = [p for p in self.hist if now - p[0] <= 1.5]
        elif now - self.palm_t > .3:                    # palm lost for good (a few missed frames during a fast flick are fine)
            self.hist = []; self.pend = None; return
        xs = [p[1] for p in self.hist]
        if not xs: return
        if palm and self.enabled["WAVE"] and now - self.last_wave > 3 and len(xs) > 8 and reversals(xs, .035 * w) >= self.wave_rev:
            self.last_wave = now; self.hist = []; self.pend = None
            self.say("Hello there!", now, 2.4); self.flash = ("WAVE", now); return
        if not self.enabled["SWIPE"]: return
        if self.pend:                                   # swipe waits 0.25 s: if the hand turns back it was a wave, not a swipe
            t0, d = self.pend
            if now - t0 >= .25:
                self.pend = None
                stroke = [p[1] for p in self.hist if p[0] >= t0 - .45]
                if len(stroke) < 2 or reversals(stroke, .05 * w) == 0:        # the hand kept going, even overshooting: that is a swipe
                    fn = {"tabs": tab, "screens": screen}.get(self.swipe_mode, track)
                    self.say(fn(d), now, 1.4)
                    self.flash = ("SWIPE", now); self.last_swipe = now; self.hist = []
            return
        rec = [p for p in self.hist if now - p[0] <= .45]
        if palm and len(rec) >= 4 and now - self.last_swipe > .9:
            dx, dt = rec[-1][1] - rec[0][1], rec[-1][0] - rec[0][0]
            if dt > .08 and abs(dx) > self.swipe_dist * w and abs(dx) / dt > .55 * w:
                self.pend = (now, 1 if dx > 0 else -1)

    # ============================ MODES + PAINT ============================
    def set_mode(self, mode, now=None):
        if mode == self.mode: return
        self.mode = mode
        self.hist = []; self.pend = None; self.zref = None; self.fist = None; self.hold = 0.0
        self.cg = self.raw = None; self.rawn = 0; self.pts = None; self.others = []; self.anchor = None; self.anchors2 = None
        for ph in self.phands.values(): ph.cur = ph.last = None
        if now: self.say("Paint mode" if mode == "paint" else "Control mode", now, 1.5)

    def check_switch(self, L, w, h, now):
        """Hold both fists for 1 second to switch between Control and Paint mode."""
        both = self.enabled.get("MODE", True) and len(L) == 2 and all(fist_like(l.landmark, w, h) for l in L)
        if not both:
            self.sw_t0 = None; self.sw_prog = 0.0; self.sw_wait = False; return False
        cx = lambda l: sum(l.landmark[i].x for i in (0, 5, 9, 13, 17)) / 5 * w
        cy = lambda l: sum(l.landmark[i].y for i in (0, 5, 9, 13, 17)) / 5 * h
        self.sw_mid = ((cx(L[0]) + cx(L[1])) / 2, (cy(L[0]) + cy(L[1])) / 2)
        if self.sw_wait: self.sw_prog = 0.0; return True          # after a switch: release the fists first
        if self.sw_t0 is None: self.sw_t0 = now
        self.sw_prog = min(1.0, (now - self.sw_t0) / 1.0)
        if self.sw_prog >= 1.0:
            self.sw_wait = True; self.sw_t0 = None; self.sw_prog = 0.0
            self.set_mode("control" if self.mode == "paint" else "paint", now)
        return True

    def ppal(self, w):
        s, g = 40, 8
        items = [("c", c) for c in PCOLS] + [("-", None), ("+", None), ("clr", None)]
        x0 = w - 14 - (len(items) * (s + g) - g)
        return [(x0 + i * (s + g), 14, s, k, v) for i, (k, v) in enumerate(items)]

    def mark(self, c):
        pad = self.brush + 45
        b = [c[0] - pad, c[1] - pad, c[0] + pad, c[1] + pad]
        self.sb = b if self.sb is None else [min(self.sb[0], b[0]), min(self.sb[1], b[1]), max(self.sb[2], b[2]), max(self.sb[3], b[3])]
        self.dirty = True; self.gdirty = True

    def clear_canvas(self):
        if self.strokes is not None: self.strokes[:] = 0; self.smask[:] = 0
        self.sb = None; self.dirty = True; self.gdirty = True; self.cc = self.gc = None

    def save_image(self):
        if self.clean is None: return None
        import datetime, os
        d = os.path.join(os.path.expanduser("~"), "Pictures"); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, datetime.datetime.now().strftime("air-paint-%Y%m%d-%H%M%S.png"))
        cv2.imwrite(p, self.clean); self.say("Saved to Pictures", time.time(), 2.0); return p

    def status_text(self):
        if self.mode == "paint":
            act = [f"{k.replace('2', '')}: {ph.mode}" for k, ph in self.phands.items() if ph.pts]
            return "Painting - " + (", ".join(act) if act else "no hand")
        return GESTURES[self.cg][0] if self.cg else "none"

    def paint_frame(self, frame, res, L, w, h, now, fisting):
        if self.strokes is None or self.strokes.shape[:2] != (h, w):
            self.strokes = np.zeros((h, w, 3), np.uint8); self.smask = np.zeros((h, w), np.uint8); self.sb = None; self.cc = self.gc = None
        self.pts = None; self.others = []; self.anchor = None; self.anchors2 = None; self.fist = None; self.cg = None; self.hold = 0.0
        handed = res.multi_handedness or []
        seen = set()
        for idx, l in enumerate(L):
            lab = handed[idx].classification[0].label if idx < len(handed) else str(idx)
            key = lab + "2" if lab in seen else lab
            seen.add(key)
            ph = self.phands.get(key)
            if ph is None: ph = self.phands[key] = PaintHand(key, PSTART[len(self.phands) % 2])
            ph.miss = 0; lm = l.landmark
            ph.pts = [(int(p.x * w), int(p.y * h)) for p in lm]
            upd_fingers(ph.f, lm, w, h)
            _, i, m, r, p = ph.f
            raw = ("DRAW" if i and not m and not r and not p else "SELECT" if i and m and not r and not p
                   else "ERASE" if i and m and r and p else "IDLE")
            ph.n = ph.n + 1 if raw == ph.cand else 1
            ph.cand = raw
            if ph.n >= 2 and ph.mode != raw: ph.mode = raw; ph.cur = ph.last = None
            if fisting: ph.mode = "IDLE"; ph.cur = ph.last = None         # two fists = switching mode, never draw
            else: self.paint_step(ph, w, now)
        for k, ph in self.phands.items():
            if k not in seen:
                ph.miss += 1
                if ph.miss > 4: ph.reset()

    def paint_step(self, ph, w, now):
        ph.hover = -1
        if ph.mode == "IDLE": ph.last = None; return
        tip = ph.pts[9] if ph.mode == "ERASE" else ph.pts[8]
        ph.cur = smooth_pt(ph.cur, tip)
        c = (int(ph.cur[0]), int(ph.cur[1]))
        if ph.mode == "DRAW":
            sz = self.brush
            if ph.last:
                cv2.line(self.strokes, ph.last, c, ph.color, sz, cv2.LINE_AA); cv2.line(self.smask, ph.last, c, 255, sz, cv2.LINE_AA)
            else:
                cv2.circle(self.strokes, c, max(1, sz // 2), ph.color, -1, cv2.LINE_AA); cv2.circle(self.smask, c, max(1, sz // 2), 255, -1, cv2.LINE_AA)
            ph.last = c; self.mark(c)
        else:
            ph.last = None
        if ph.mode == "ERASE":
            cv2.circle(self.strokes, c, 55, (0, 0, 0), -1); cv2.circle(self.smask, c, 55, 0, -1); self.dirty = True; self.gdirty = True
        if ph.mode == "SELECT":
            for i, (x, y, s, k, v) in enumerate(self.ppal(w)):
                if x < c[0] < x + s and y < c[1] < y + s:
                    ph.hover = i
                    if k == "c": ph.color = v
                    elif k in ("+", "-") and now - self.last_size > .2:
                        self.brush = min(40, self.brush + 2) if k == "+" else max(2, self.brush - 2); self.last_size = now
                    elif k == "clr" and now - self.last_clear > .8: self.clear_canvas(); self.last_clear = now

    def render_paint(self, f, w, h):
        """Background + strokes + soft glow. Strokes are sharp every frame; the glow refreshes ~14x a second (cheap, looks the same)."""
        if self.canvas_bg == "black": f[:] = (24, 24, 24)
        elif self.canvas_bg == "white": f[:] = (246, 246, 246)
        if self.sb is None or self.strokes is None: return
        now = time.time()
        x0, y0, x1, y1 = max(0, self.sb[0]), max(0, self.sb[1]), min(w, self.sb[2]), min(h, self.sb[3])
        if x1 <= x0 or y1 <= y0: return
        if self.dirty or self.cc is None:                          # sharp strokes layer
            st, mk = self.strokes[y0:y1, x0:x1], self.smask[y0:y1, x0:x1]
            self.cc = ((x0, y0, x1, y1), st, cv2.merge([255 - mk] * 3)); self.dirty = False
        if self.glow and (self.gc is None or (self.gdirty and now - self.last_glow > .07)):
            st, mk = self.strokes[y0:y1, x0:x1], self.smask[y0:y1, x0:x1]
            sig = self.brush + 6; sw, sh = max(1, (x1 - x0) // 2), max(1, (y1 - y0) // 2)   # blur at half size: 4x cheaper
            gl = cv2.GaussianBlur(cv2.resize(st, (sw, sh), interpolation=cv2.INTER_AREA), (0, 0), sig / 2)
            ga = cv2.GaussianBlur(cv2.resize(mk, (sw, sh), interpolation=cv2.INTER_AREA), (0, 0), sig / 2)
            gl = cv2.convertScaleAbs(cv2.resize(gl, (x1 - x0, y1 - y0)), alpha=2.2)
            inv_g = cv2.merge([255 - cv2.convertScaleAbs(cv2.resize(ga, (x1 - x0, y1 - y0)), alpha=2.2)] * 3)
            self.gc = ((x0, y0, x1, y1), gl, inv_g); self.gdirty = False; self.last_glow = now
        if self.glow and self.gc:
            (gx0, gy0, gx1, gy1), gl, inv_g = self.gc
            f[gy0:gy1, gx0:gx1] = cv2.add(cv2.multiply(f[gy0:gy1, gx0:gx1], inv_g, scale=1 / 255.0), gl)
        (cx0, cy0, cx1, cy1), st, inv_m = self.cc
        f[cy0:cy1, cx0:cx1] = cv2.add(cv2.multiply(f[cy0:cy1, cx0:cx1], inv_m, scale=1 / 255.0), st)

    def draw_ring(self, f):
        if self.sw_prog > 0 and self.sw_mid:
            c = (int(self.sw_mid[0]), int(self.sw_mid[1]))
            cv2.ellipse(f, c, (70, 70), 0, -90, -90 + 360 * self.sw_prog, GCOL["MODE"], 8, cv2.LINE_AA)
            cv2.putText(f, "switching mode...", (c[0] - 95, c[1] + 105), FONT, .6, (255, 255, 255), 2, cv2.LINE_AA)

    def draw_toast(self, f, w, h, now):
        msg, t0, dur = self.toast
        if msg and now - t0 < dur:
            (tw, th), _ = cv2.getTextSize(msg, FONT, 1.0, 2)
            ov = f.copy(); cv2.rectangle(ov, (w // 2 - tw // 2 - 18, 20), (w // 2 + tw // 2 + 18, 20 + th + 28), (20, 20, 20), -1)
            cv2.addWeighted(ov, .8, f, .2, 0, f)
            cv2.putText(f, msg, (w // 2 - tw // 2, 20 + th + 12), FONT, 1.0, (255, 255, 255), 2, cv2.LINE_AA)

    def draw_paint(self, f, w, h, now):
        hands = [ph for ph in self.phands.values() if ph.pts]
        for ph in hands:
            pts = ph.pts
            for a, b in CONN: cv2.line(f, pts[a], pts[b], (255, 255, 255), 1, cv2.LINE_AA)
            for i, p in enumerate(pts):
                tip = i in (4, 8, 12, 16, 20)
                cv2.circle(f, p, 4 if tip else 2, ph.color if tip else (59, 59, 255), -1, cv2.LINE_AA)
            if ph.cur and ph.mode != "IDLE":
                c = (int(ph.cur[0]), int(ph.cur[1]))
                r = 55 if ph.mode == "ERASE" else 16 if ph.mode == "SELECT" else self.brush // 2 + 6
                cv2.circle(f, c, r, ph.color if ph.mode == "DRAW" else (255, 255, 255), 2, cv2.LINE_AA)
            x1, y1 = min(p[0] for p in pts) - 10, min(p[1] for p in pts) - 14
            txt = f"{ph.key.replace('2', '')} - {ph.mode}"
            (tw, th), _ = cv2.getTextSize(txt, FONT, .5, 1)
            cv2.rectangle(f, (x1, y1 - th - 10), (x1 + tw + 10, y1), ph.color, -1)
            cv2.putText(f, txt, (x1 + 5, y1 - 5), FONT, .5, (0, 0, 0) if ph.color in ((255, 255, 255), (10, 214, 255)) else (255, 255, 255), 1, cv2.LINE_AA)
        pal = self.ppal(w)
        ov = f.copy(); cv2.rectangle(ov, (pal[0][0] - 8, 6), (w - 6, 62), (20, 20, 20), -1); cv2.addWeighted(ov, .55, f, .45, 0, f)
        used = [ph.color for ph in hands]
        for i, (x, y, s, k, v) in enumerate(pal):
            hov = any(ph.hover == i for ph in hands)
            cv2.rectangle(f, (x, y), (x + s, y + s), v if k == "c" else (60, 60, 60), -1)
            on = hov or (k == "c" and v in used)
            cv2.rectangle(f, (x, y), (x + s, y + s), (255, 255, 255) if on else (140, 140, 140), 4 if hov else 2 if on else 1, cv2.LINE_AA)
            if k in ("-", "+"): cv2.line(f, (x + 10, y + 20), (x + 30, y + 20), (255, 255, 255), 3, cv2.LINE_AA)
            if k == "+": cv2.line(f, (x + 20, y + 10), (x + 20, y + 30), (255, 255, 255), 3, cv2.LINE_AA)
            if k == "clr": cv2.putText(f, "CLR", (x + 4, y + 26), FONT, .5, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(f, f"brush {self.brush}px", (pal[0][0], 82), FONT, .55, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.rectangle(f, (16, h - 50), (190, h - 16), (255, 61, 79), -1)
        cv2.putText(f, "PAINT MODE", (28, h - 26), FONT, .65, (255, 255, 255), 2, cv2.LINE_AA)
        self.draw_ring(f); self.draw_toast(f, w, h, now)

    def process(self, frame):
        h, w = frame.shape[:2]
        now = time.time()
        det_in = cv2.resize(frame, (512, int(512 * h / w))) if w > 512 else frame   # detect on a small copy = faster
        res = self.det.process(cv2.cvtColor(det_in, cv2.COLOR_BGR2RGB))
        g = None
        L = res.multi_hand_landmarks or []
        self.nh = len(L)
        fisting = self.check_switch(L, w, h, now)
        if self.mode == "paint":
            self.paint_frame(frame, res, L, w, h, now, fisting)
            self.render_paint(frame, w, h)
            self.clean = frame.copy()
        else:
            self.others = [[(int(p.x * w), int(p.y * h)) for p in l.landmark] for l in L[1:]]
            self.two_hand_zoom(now, w, h, L)
            if L:
                self.miss = 0
                self.lm = L[0].landmark
                self.pts = [(int(p.x * w), int(p.y * h)) for p in self.lm]
                self.update_fingers(w, h)
                g = classify(self.lm, w, h, self.f) if self.nh == 1 else None   # two hands = zoom only
                self.anchor = (sum(self.pts[i][0] for i in (0, 5, 9, 13, 17)) / 5, sum(self.pts[i][1] for i in (0, 5, 9, 13, 17)) / 5)
            else:
                self.miss += 1
                if self.miss > 4: self.pts = self.lm = self.anchor = None; self.f = [0] * 5
            self.rawn = self.rawn + 1 if g == self.raw else 1
            self.raw = g
            need = 2                                               # a gesture must last 2 frames ...
            if g in ("THUMB_UP", "THUMB_DOWN"): need = 6 if self.cg == "FIST" else 4   # ... thumbs need longer (fist glitch)
            if self.rawn >= need and self.raw != self.cg:
                self.cg = self.raw; self.t0 = now; self.fired = False; self.rep = 0.0
            self.act(now, w, h)
            self.motion(now, w)
        self._n += 1
        if self._n % 15 == 0: self.bright = int(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean())
        self._f += 1
        if now - self._t >= 1: self.fps = self._f / (now - self._t); self._f = 0; self._t = now
        self.draw(frame, w, h, now)
        return frame

    # ============================ DRAWING ============================
    def draw(self, f, w, h, now):
        if self.mode == "paint": return self.draw_paint(f, w, h, now)
        col = GCOL.get(self.cg, (200, 200, 200))
        if self.pts:
            for a, b in CONN: cv2.line(f, self.pts[a], self.pts[b], (255, 255, 255), 2, cv2.LINE_AA)
            for i, p in enumerate(self.pts):
                cv2.circle(f, p, 5 if i in (4, 8, 12, 16, 20) else 3, col if i in (4, 8, 12, 16, 20) else (59, 59, 255), -1, cv2.LINE_AA)
            xs, ys = [p[0] for p in self.pts], [p[1] for p in self.pts]
            x1, y1, x2, y2 = min(xs) - 22, min(ys) - 22, max(xs) + 22, max(ys) + 22
            cv2.rectangle(f, (x1, y1), (x2, y2), col, 2, cv2.LINE_AA)
            if self.cg:
                txt = GESTURES[self.cg][0]
                (tw, th), _ = cv2.getTextSize(txt, FONT, .6, 1)
                cv2.rectangle(f, (x1, y1 - th - 14), (x1 + tw + 12, y1), col, -1)
                cv2.putText(f, txt, (x1 + 6, y1 - 7), FONT, .6, (0, 0, 0), 1, cv2.LINE_AA)
            if self.hold > 0 and self.anchor:
                cv2.ellipse(f, (int(self.anchor[0]), int(self.anchor[1])), (55, 55), 0, -90, -90 + 360 * self.hold, col, 6, cv2.LINE_AA)
        for op in self.others:
            for a, b in CONN: cv2.line(f, op[a], op[b], (255, 255, 255), 2, cv2.LINE_AA)
            for p in op: cv2.circle(f, p, 3, (59, 59, 255), -1, cv2.LINE_AA)
        if self.anchors2:
            p1, p2 = [(int(a[0]), int(a[1])) for a in self.anchors2]
            cv2.line(f, p1, p2, GCOL["ZOOM"], 3, cv2.LINE_AA)
        self.draw_ring(f)
        # digital zoom of the camera view (smooth), applied after the hand is drawn
        self.view_zoom += (self.zoom - self.view_zoom) * .25
        z = self.view_zoom
        if z > 1.01:
            ch, cw = int(h / z), int(w / z); y0, x0 = (h - ch) // 2, (w - cw) // 2
            f[:] = cv2.resize(f[y0:y0 + ch, x0:x0 + cw], (w, h), interpolation=cv2.INTER_LINEAR)
        if z > 1.01 or self.anchors2:
            cv2.rectangle(f, (16, h - 52), (190, h - 16), (20, 20, 20), -1)
            cv2.putText(f, f"ZOOM {z:.2f}x", (28, h - 27), FONT, .7, GCOL["ZOOM"], 2, cv2.LINE_AA)
        if not self.minimal:
            rows = [f"FPS: {self.fps:.1f} | Hands: {self.nh} | Fingers: {' '.join(map(str, self.f))}",
                    f"Gesture: {GESTURES[self.cg][0] if self.cg else '-'} | Actions: {'ARMED' if self.armed else 'PAUSED'}",
                    "P arm/pause | Q quit"]
            ov = f.copy(); cv2.rectangle(ov, (10, 10), (470, 40 + 22 * len(rows)), (20, 14, 10), -1)
            cv2.addWeighted(ov, .72, f, .28, 0, f)
            for i, r in enumerate(rows): cv2.putText(f, r, (20, 34 + 22 * i), FONT, .55, (255, 255, 255), 1, cv2.LINE_AA)
        self.draw_toast(f, w, h, now)

def main():
    ap = argparse.ArgumentParser(description="Gesture Actions (debug window)")
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true", help="only print actions, don't run them")
    a = ap.parse_args(); set_dry(a.dry_run)
    cap = cv2.VideoCapture(a.camera)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280); cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened(): print("Cannot open the camera."); return
    app = App(a.camera); win = "Gesture Actions"
    while True:
        ok, frame = cap.read()
        if not ok: break
        frame = cv2.flip(frame, 1); fh, fw = frame.shape[:2]
        if fh != 720: frame = cv2.resize(frame, (int(fw * 720 / fh), 720))
        cv2.imshow(win, app.process(frame))
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("q"), 27): break
        elif k == ord("p"): app.armed = not app.armed
    cap.release(); cv2.destroyAllWindows()

if __name__ == "__main__":
    main()
