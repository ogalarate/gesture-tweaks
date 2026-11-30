"""
VOICE CONTROL - say "Jarvis, open YouTube" and it happens.

 * Listens through the microphone, cuts speech out of the noise, and turns it into text with
   faster-whisper (runs on this laptop, nothing is sent to the internet after the first model download).
 * Needs the wake word first ("Jarvis ..."), either in one sentence or as "Jarvis" -> "Yes sir?" -> command.
 * Runs the same actions as the gestures (volume, brightness, YouTube, terminal ...) and speaks the answer.
"""
import collections, ctypes, difflib, glob, json, os, queue, re, shutil, subprocess, sys, threading, time, urllib.parse, webbrowser
import numpy as np
import gesture_actions as ga

SR = 16000
PLAT = sys.platform

# ============================ text helpers ============================
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
FIXES = [(r"\byou tube\b|\bu tube\b|\butube\b|\byou two\b", "youtube"),
         (r"\bspot if i\b|\bspotty fi\b|\bspotter fi\b|\bspot a fi\b|\bspotifi\b|\bspot if eye\b|\bspotty five\b|\bspotty fy\b", "spotify"),
         (r"\bturn of\b", "turn off")]

def words_to_digits(t):
    toks, out, i, n = t.split(), [], 0, len(t.split())
    while i < n:
        w = toks[i]
        if w in ("a", "one") and i + 1 < n and toks[i + 1] == "hundred": out.append("100"); i += 2; continue
        if w == "hundred": out.append("100"); i += 1; continue
        if w in TENS:
            v = TENS[w]
            if i + 1 < n and toks[i + 1] in UNITS and 1 <= UNITS[toks[i + 1]] <= 9: v += UNITS[toks[i + 1]]; i += 1
            out.append(str(v)); i += 1; continue
        if w in UNITS and (w != "one" or (out and out[-1] in ("to", "at", "by"))): out.append(str(UNITS[w])); i += 1; continue
        out.append(w); i += 1
    return " ".join(out)

def normalize(text):
    t = text.lower().replace("%", " percent ")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    for pat, rep in FIXES: t = re.sub(pat, rep, t)
    return re.sub(r"\s+", " ", words_to_digits(t)).strip()

JARVIS_HEARD_AS = {"travis", "service", "jarvas", "jarves", "jarvus", "jervis", "gervis", "gervais", "javis", "darvis", "charvis", "jarvi", "jarvey"}

def split_wake(text, wake="jarvis"):
    """Find the wake word (even if it was misheard a little). Returns (found, text after it)."""
    toks = re.findall(r"[a-z0-9']+", text.lower())
    wake = wake.lower().strip()
    for i, tok in enumerate(toks[:5]):
        for span in (1, 2):                                   # "jar vis" -> "jarvis"
            cand = "".join(toks[i:i + span])
            if len(cand) >= 3 and (difflib.SequenceMatcher(None, cand, wake).ratio() >= 0.72
                                   or (wake == "jarvis" and cand in JARVIS_HEARD_AS)):
                return True, " ".join(toks[i + span:])
    return False, text

# ============================ actions that gestures did not have ============================
def _dry(*a):
    if ga.DRY: print("[dry-run]", *a); return True
    return False

def set_volume(p):
    p = max(0, min(100, int(p)))
    if _dry("volume to", p): return True
    if PLAT == "darwin": ga.sh(["osascript", "-e", f"set volume output volume {p}"])
    elif PLAT.startswith("win"): return False
    elif shutil.which("wpctl"): ga.sh(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{p}%"])
    elif shutil.which("pactl"): ga.sh(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{p}%"])
    elif shutil.which("amixer"): ga.sh(["amixer", "-q", "sset", "Master", f"{p}%"])
    else: return False
    return True

def set_mute(on):
    if _dry("mute", on): return True
    if PLAT.startswith("win"):
        ctypes.windll.user32.keybd_event(0xAD, 0, 0, 0); ctypes.windll.user32.keybd_event(0xAD, 0, 2, 0)
    elif PLAT == "darwin": ga.sh(["osascript", "-e", f"set volume output muted {'true' if on else 'false'}"])
    elif shutil.which("wpctl"): ga.sh(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0"])
    elif shutil.which("pactl"): ga.sh(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if on else "0"])
    elif shutil.which("amixer"): ga.sh(["amixer", "-q", "sset", "Master", "mute" if on else "unmute"])
    else: return False
    return True

def set_brightness(p):
    p = max(10, min(100, int(p)))
    if _dry("brightness to", p): return True
    if PLAT.startswith("win"):
        try:
            import screen_brightness_control as sbc; sbc.set_brightness(p); return True
        except Exception: return False
    if PLAT == "darwin": return False
    if shutil.which("gdbus"):
        base = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power", "--object-path",
                "/org/gnome/SettingsDaemon/Power", "--method"]
        ok, _ = ga._run(base + ["org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Power.Screen", "Brightness", f"<int32 {p}>"])
        if ok: return True
    if shutil.which("brightnessctl"): return ga._run(["brightnessctl", "--min-value=10%", "set", f"{p}%"])[0]
    return False

def media(cmd):
    """cmd: play-pause / next / previous"""
    if _dry("media", cmd): return True
    if PLAT.startswith("win"):
        vk = {"play-pause": 0xB3, "next": 0xB0, "previous": 0xB1}[cmd]
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0); ctypes.windll.user32.keybd_event(vk, 0, 2, 0); return True
    if PLAT == "darwin":
        c = {"play-pause": "playpause", "next": "next track", "previous": "previous track"}[cmd]
        ga.sh(["osascript", "-e", f'if application "Spotify" is running then tell application "Spotify" to {c}']); return True
    if shutil.which("playerctl"): return ga._run(["playerctl", cmd])[0]
    return False

def lock_screen():
    if _dry("lock screen"): return True
    if PLAT.startswith("win"): ga.sh("rundll32.exe user32.dll,LockWorkStation")
    elif PLAT == "darwin": ga.sh(["pmset", "displaysleepnow"])
    else: ga.sh(["loginctl", "lock-session"])
    return True

# ============================ opening apps and websites ============================
WEB = {"youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
       "github": "https://github.com", "maps": "https://maps.google.com", "google maps": "https://maps.google.com",
       "translate": "https://translate.google.com", "wikipedia": "https://www.wikipedia.org", "claude": "https://claude.ai",
       "chatgpt": "https://chatgpt.com", "netflix": "https://www.netflix.com", "twitter": "https://x.com",
       "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com", "reddit": "https://www.reddit.com"}

def installed_apps():
    dirs = ["/usr/share/applications", "/usr/local/share/applications", os.path.expanduser("~/.local/share/applications"),
            "/var/lib/flatpak/exports/share/applications", os.path.expanduser("~/.local/share/flatpak/exports/share/applications"),
            "/var/lib/snapd/desktop/applications"]
    apps = {}
    for d in dirs:
        for p in glob.glob(d + "/*.desktop"):
            try:
                name, hide = None, False
                for ln in open(p, encoding="utf-8", errors="ignore"):
                    if ln.startswith("Name=") and name is None: name = ln[5:].strip().lower()
                    if ln.strip() in ("NoDisplay=true", "Hidden=true"): hide = True
                    if ln.startswith("[Desktop Action"): break
                if name and not hide: apps.setdefault(name, p)
            except OSError: pass
    return apps

def open_app(name):
    """Open any installed program by its name. Returns the name that was opened, or None."""
    if _dry("open app", name): return name
    if PLAT.startswith("win"): ga.sh(f"start {name}"); return name
    if PLAT == "darwin": return name if ga._run(["open", "-a", name])[0] else None
    apps = installed_apps()
    hit = next((k for k in apps if k == name), None) \
        or next((k for k in apps if name in k.split() or k.startswith(name + " ")), None) \
        or next(iter(difflib.get_close_matches(name, list(apps), n=1, cutoff=0.75)), None)
    if not hit: return None
    path = apps[hit]
    if shutil.which("gio"): ga.sh(["gio", "launch", path])
    elif shutil.which("gtk-launch"): ga.sh(["gtk-launch", os.path.basename(path)])
    else: return None
    return hit.title()

def open_url(url, label):
    if _dry("open", url): return f"Opening {label}"
    return f"Opening {label}" if webbrowser.open(url) else "I couldn't find a web browser"

def open_target(target):
    target = re.sub(r"\b(the|app|application|website|site|please|for me|up)\b", " ", target); target = re.sub(r"\s+", " ", target).strip()
    if target in WEB: return open_url(WEB[target], target.title() if target != "youtube" else "YouTube")
    if target in ("terminal", "console", "command line", "shell", "command prompt"): return ga.open_terminal()
    if target in ("browser", "web browser", "internet"): return open_url("https://www.google.com", "the browser")
    if target == "spotify":
        return "Opening Spotify" if open_app("spotify") else open_url("https://open.spotify.com", "Spotify on the web")
    if target in ("files", "file manager", "my files"): target = "files"
    got = open_app(target)
    return f"Opening {got}" if got else f"I couldn't find {target}"

# ============================ favourites + special greeting (saved in a file) ============================
def config_dir():
    if PLAT.startswith("win"): base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif PLAT == "darwin": base = os.path.expanduser("~/Library/Application Support")
    else: base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "gesture_tweaks")

class Personal:
    """Your favourite links and your special greeting. Saved to personal.json so they survive restarts."""
    def __init__(self):
        self.path = os.path.join(config_dir(), "personal.json")
        self.favs = []                                   # [{"name": "music", "link": "https://..."}]
        self.greet_on = True
        self.greet_phrase = "wake up daddy's home"
        self.greet_reply = "Welcome, sir."
        self.tts_piper = True                            # True = natural Piper voice, False = robotic system voice
        self.tts_voice = "en_US-ryan-high"
        self.tts_robot = 40                              # 0 = pure human voice ... 100 = very robotic
        self.tts_speed = 100                             # percent: 70 = slower ... 130 = faster
        self.tts_pitch = 0                               # semitones: -4 = deeper ... +4 = higher
        self.load()
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError): return
        if not isinstance(d, dict): return
        self.favs = [{"name": str(x["name"]), "link": str(x["link"])} for x in d.get("favorites", [])
                     if isinstance(x, dict) and x.get("name") and x.get("link")]
        g = d.get("greeting") if isinstance(d.get("greeting"), dict) else {}
        self.greet_on = bool(g.get("enabled", True))
        self.greet_phrase = g.get("phrase") or self.greet_phrase
        self.greet_reply = g.get("reply") or self.greet_reply
        t = d.get("voice") if isinstance(d.get("voice"), dict) else {}
        self.tts_piper = bool(t.get("piper", True)); self.tts_voice = t.get("name") or self.tts_voice
        for attr, key, lo, hi in (("tts_robot", "robot", 0, 100), ("tts_speed", "speed", 70, 130), ("tts_pitch", "pitch", -4, 4)):
            try: setattr(self, attr, max(lo, min(hi, int(t.get(key, getattr(self, attr))))))
            except (TypeError, ValueError): pass
    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"favorites": self.favs, "greeting": {"enabled": self.greet_on, "phrase": self.greet_phrase,
                                                                 "reply": self.greet_reply},
                           "voice": {"piper": self.tts_piper, "name": self.tts_voice, "robot": self.tts_robot, "speed": self.tts_speed, "pitch": self.tts_pitch}}, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError as e: print("[!] could not save favourites:", e)
    def set_fav(self, name, link):
        name, link = name.strip(), link.strip()
        for f in self.favs:
            if normalize(f["name"]) == normalize(name): f["name"], f["link"] = name, link; break
        else: self.favs.append({"name": name, "link": link})
        self.save()
    def remove_fav(self, name):
        self.favs = [f for f in self.favs if f["name"] != name]; self.save()
    def find(self, query):
        """'music' -> the favourite called music. Also works for 'music video', 'my gym music' and small mishearings."""
        q = normalize(query)
        if not q or not self.favs: return None
        names = [(normalize(f["name"]), f) for f in self.favs]
        for n, f in names:
            if n == q: return f
        inside = [(n, f) for n, f in names if n and re.search(r"\b" + re.escape(n) + r"\b", q)]
        if inside: return max(inside, key=lambda x: len(x[0]))[1]       # the longest saved name that you said
        for n, f in names:
            if re.search(r"\b" + re.escape(q) + r"\b", n): return f      # you said part of a saved name
        hit = difflib.get_close_matches(q, [n for n, _ in names], n=1, cutoff=0.7)
        return next(f for n, f in names if n == hit[0]) if hit else None

PERSONAL = Personal()

def clean_link(link):
    link = link.strip().strip('"')
    p = os.path.expanduser(link)
    if os.path.exists(p): return p                                       # a file on this computer
    if re.match(r"^[a-z][a-z0-9+.\-]*:", link, re.I): return link         # https:..., spotify:..., etc.
    return "https://" + link                                             # "youtube.com/..." -> https://youtube.com/...

def open_link(link, ok_msg):
    if _dry("open", link): return ok_msg
    target = clean_link(link)
    try:
        if os.path.exists(target) or not re.match(r"^https?://", target, re.I):   # file or app link: let the system pick the program
            if PLAT.startswith("win"): os.startfile(target)
            elif PLAT == "darwin": ga.sh(["open", target])
            else: ga.sh(["xdg-open", target])
        elif not webbrowser.open(target): return "I couldn't find a web browser"
    except Exception as e:
        print("[!] open link:", e); return "I couldn't open that link"
    return ok_msg

def play_favourite(q):
    q = re.sub(r"\b(please|for me|now|the)\b", " ", q); q = re.sub(r"\s+", " ", q).strip()
    if not PERSONAL.favs: return "You have not saved any favourites yet"
    names = ", ".join(f["name"] for f in PERSONAL.favs[:4])
    if not q: return f"Which one? You saved {names}"
    fav = PERSONAL.find(q)
    if not fav: return f"I do not have a favourite {q}. You saved {names}"
    verb = "Playing" if re.search(r"music|song|playlist|video|movie|show|podcast|film", fav["name"].lower()) else "Opening"
    return open_link(fav["link"], f"{verb} your favourite {fav['name']}")

# ============================ understanding commands ============================
def step_volume(d):
    r = ga.volume(d); ga.volume(d)                     # two 5 % steps = a clear change
    return ("Volume up" if d > 0 else "Volume down") if r.startswith("Volume") else r

UP = r"\b(up|increase|raise|higher|louder|more|boost|brighter)\b"
DOWN = r"\b(down|decrease|lower|reduce|quieter|softer|less|drop|dimmer|dim)\b"

YES_WORDS = r"\b(yes|yeah|yep|yup|sure|confirm|do it|go ahead|save it|save routine|save|okay|ok)\b"
NO_WORDS = r"\b(no|nope|cancel|never mind|discard|don't|do not|stop)\b"

def parse(text, eng=None):
    """text -> (name, function). The function does the job and returns what Jarvis should say. (None, None) = not understood."""
    t = normalize(text)
    S = lambda p: re.search(p, t)
    num = S(r"\b(\d{1,3})\b"); num = int(num.group(1)) if num else None
    need = lambda: "That needs the Gesture Tweaks window."

    # ----- your favourites: "my favourite music", "play my favourite video" -----
    m = S(r"\bfavou?rites?\b\s*(.*)$")
    if m: q = m.group(1); return "favourite", lambda: play_favourite(q)

    # ----- the app itself -----
    if S(r"\b(paint(ing)?|drawing) mode\b|\b(open|start|enter|switch to|go to|let's) paint(ing)?\b|\bstart painting\b"):
        return "paint_mode", lambda: (eng.set_mode("paint", time.time()), "Paint mode")[1] if eng else need()
    if S(r"\b(control|gesture) mode\b|\bback to control\b|\bstop painting\b|\bexit paint"):
        return "control_mode", lambda: (eng.set_mode("control", time.time()), "Control mode")[1] if eng else need()
    if S(r"\b(clear|erase|wipe|reset)\b.*\b(canvas|drawing|painting|board|everything)\b"):
        return "clear", lambda: (eng.clear_canvas(), "Canvas cleared")[1] if eng else need()
    if S(r"\bsave\b.*\b(drawing|painting|picture|image|canvas|art)\b"):
        return "save", lambda: (eng.save_image(), "Saved to your Pictures folder")[1] if eng else need()

    # ----- searching -----
    m = S(r"\bplay (.+?) on youtube\b") or S(r"\bsearch youtube for (.+)$") or S(r"\bsearch for (.+?) on youtube\b")
    if m: q = m.group(1); return "youtube_search", lambda: open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q), f"YouTube for {q}")
    m = S(r"\b(?:search|look up|google)(?: for)? (.+)$")
    if m: q = m.group(1); return "search", lambda: open_url("https://www.google.com/search?q=" + urllib.parse.quote_plus(q), f"a search for {q}")

    # ----- music -----
    if S(r"\b(next|skip)\b") and not S(r"\b(volume|brightness)\b"): return "next", lambda: ("Next track" if media("next") else "I need playerctl for that")
    if S(r"\b(previous|last|back)\b.*\b(song|track)\b|\bprevious\b"): return "previous", lambda: ("Previous track" if media("previous") else "I need playerctl for that")
    if S(r"\b(pause|stop|resume|continue|unpause)\b.*\b(music|song|track|video|playback|media|spotify|it)\b|^(pause|resume|play)$|\bplay (the )?(music|song|track)\b"):
        return "play_pause", lambda: ("Okay" if media("play-pause") else "I need playerctl for that")

    # ----- volume -----
    if S(r"\bunmute\b"): return "unmute", lambda: ("Unmuted" if set_mute(False) else "I can't reach the sound system")
    if S(r"\bmute\b") and not S(r"\bvolume (up|down)\b"): return "mute", lambda: ("Muted" if set_mute(True) else "I can't reach the sound system")
    if S(r"\b(volume|sound|audio|louder|quieter)\b"):
        if num is not None and S(r"\b(to|at|percent)\b"): return "volume_set", lambda: (f"Volume {min(num, 100)} percent" if set_volume(num) else "I can't set an exact volume here")
        if S(r"\b(max|maximum|full)\b"): return "volume_set", lambda: ("Volume at maximum" if set_volume(100) else "I can't set an exact volume here")
        if S(r"\b(minimum|zero)\b"): return "volume_set", lambda: ("Volume at zero" if set_volume(0) else "I can't set an exact volume here")
        up, down = S(UP), S(DOWN)
        if up and not down: return "volume_up", lambda: step_volume(+1)
        if down and not up: return "volume_down", lambda: step_volume(-1)

    # ----- brightness -----
    if S(r"\b(brightness|brighter|dimmer|dim|screen|display)\b"):
        if num is not None and S(r"\b(to|at|percent)\b") and S(r"\b(brightness|screen|display)\b"):
            return "brightness_set", lambda: (f"Brightness {max(10, min(num, 100))} percent" if set_brightness(num) else "I can't set an exact brightness here")
        if S(r"\b(max|maximum|full)\b"): return "brightness_set", lambda: ("Full brightness" if set_brightness(100) else "I can't set brightness here")
        up, down = S(UP), S(DOWN)
        if up and not down: return "brightness_up", lambda: (ga.brightness(+1) if not ga.DRY else "Brightness up")
        if down and not up: return "brightness_down", lambda: (ga.brightness(-1) if not ga.DRY else "Brightness down")

    # ----- routines you saved on the AI page (built-in commands above always win): "run study mode" -----
    try:
        import ai_helper
        r = ai_helper.match_routine(t)
    except Exception: r = None
    if r: return "routine", lambda: ai_helper.run_routine(r, eng)

    # ----- opening things -----
    m = S(r"^(?:please )?(?:open|launch|start|run|show me|go to|take me to|bring up)\s+(.+)$")
    if m: tgt = m.group(1); return "open", lambda: open_target(tgt)

    # ----- the computer and small talk -----
    if S(r"\block\b.*\b(screen|computer|laptop|pc)\b"): return "lock", lambda: (lock_screen(), "Locking the screen")[1]
    if S(r"\bwhat( is|'s)? the time\b|\bwhat time\b|\bthe time\b"):
        n = time.localtime(); return "time", lambda: f"It is {(n.tm_hour % 12) or 12}:{n.tm_min:02d} {'AM' if n.tm_hour < 12 else 'PM'}"
    if S(r"\bwhat( is|'s)? the date\b|\bwhat day\b|\btoday's date\b"): return "date", lambda: time.strftime("Today is %A, %B %d")
    if S(r"\bhow are you\b"): return "chat", lambda: "All systems are running smoothly"
    if S(r"\bwho are you\b|\byour name\b"): return "chat", lambda: "I am your gesture and voice assistant"
    if S(r"\bthank(s| you)\b"): return "chat", lambda: "You are welcome"
    if S(r"^(hello|hi|hey)\b"): return "chat", lambda: "At your service"
    if S(r"\bnever mind\b|\bcancel\b|\bforget it\b"): return "cancel", lambda: "Very well"
    return None, None

# ============================ natural voice (Piper, runs offline) ============================
VOICE_DIR = os.path.join(config_dir(), "voices")
VOICES = [   # (file name, short label, what the model card says about the licence)
    ("en_US-ryan-high", "Ryan (US)", "Trained on RyanSpeech: CC BY-NC-SA 4.0 (credit the dataset, non-commercial use only)."),
    ("en_GB-alan-medium", "Alan (UK)", "Model card says only \"See URL\" (a Mimic3 dataset page). Licence not confirmed, check it before publishing."),
]
PRESETS = {"calm": dict(voice="en_GB-alan-medium", speed=92, pitch=-1, robot=30),     # a starting point to tune by ear
           "default": dict(voice="en_US-ryan-high", speed=100, pitch=0, robot=40)}
def voice_info(name):
    for n, label, lic in VOICES:
        if n == name: return label, lic
    return name, "Licence unknown. Check the voice's model card."
def apply_preset(key):
    pr = PRESETS[key]; PERSONAL.tts_voice, PERSONAL.tts_speed, PERSONAL.tts_pitch, PERSONAL.tts_robot = pr["voice"], pr["speed"], pr["pitch"], pr["robot"]; PERSONAL.save()
_piper = {"name": None, "voice": None}; _piper_lock = threading.Lock()

def piper_files(name):
    m = os.path.join(VOICE_DIR, name + ".onnx")
    return m if os.path.exists(m) and os.path.exists(m + ".json") else None

def piper_ready():
    """(ok, message) for the Voice page."""
    try: import piper  # noqa: F401
    except ImportError: return False, "Run: pip install piper-tts"
    if not piper_files(PERSONAL.tts_voice): return False, "Voice file not downloaded yet"
    return True, "Ready"

def download_voice(name=None):
    from pathlib import Path
    from piper.download_voices import download_voice as dl
    os.makedirs(VOICE_DIR, exist_ok=True)
    dl(name or PERSONAL.tts_voice, Path(VOICE_DIR))
    with _piper_lock: _piper["name"] = None                  # reload next time

def _load_piper():
    name, path = PERSONAL.tts_voice, piper_files(PERSONAL.tts_voice)
    if not path: return None
    with _piper_lock:
        if _piper["name"] != name:
            from piper import PiperVoice
            _piper["voice"] = PiperVoice.load(path); _piper["name"] = name
        return _piper["voice"]

def warm_piper():
    """Load the voice early so the first answer is not slow."""
    try:
        if PERSONAL.tts_piper: _load_piper()
    except Exception as e: print("[!] piper warm-up:", e)

def play_wav(path):
    if PLAT.startswith("win"):
        import winsound; winsound.PlaySound(path, winsound.SND_FILENAME); return True
    cmds = [["afplay", path]] if PLAT == "darwin" else [["pw-play", path], ["paplay", path], ["aplay", "-q", path],
                                                         ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path]]
    for c in cmds:
        if shutil.which(c[0]):
            if subprocess.run(c, timeout=40, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0: return True
    return False

def robot_filter(path, amount):
    """Mix a metallic version of the voice into the human one. amount 0..100 (0 = untouched)."""
    if amount <= 0: return
    import wave
    import numpy as np
    with wave.open(path, "rb") as r:
        ch, sw, fr, n = r.getnchannels(), r.getsampwidth(), r.getframerate(), r.getnframes(); raw = r.readframes(n)
    if sw != 2 or n == 0: return
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1: x = x.reshape(-1, ch).mean(axis=1)
    a = min(1.0, amount / 100.0)
    ring = x * np.sin(2 * np.pi * 70.0 * np.arange(len(x)) / fr)          # 70 Hz ring modulation: the "robot" buzz
    d = max(1, int(fr * 0.006))                                           # two tiny echoes: the "metal tube" colour
    comb = x.copy(); comb[d:] += 0.7 * x[:-d]
    if len(x) > 2 * d: comb[2 * d:] += 0.4 * x[:-2 * d]
    out = (1 - a) * x + a * (0.6 * comb + 0.5 * ring)
    rms_in, rms_out = float(np.sqrt(np.mean(x * x))), float(np.sqrt(np.mean(out * out)))
    if rms_out > 0: out *= rms_in / rms_out                               # same average loudness as the original voice
    out = 0.95 * np.tanh(out / 0.95)                                      # soft limiter: never clips
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(fr); w.writeframes(pcm.tobytes())

def set_wav_rate(path, factor):
    """Pitch shift: declare a different sample rate for the same samples (higher rate = higher pitch and shorter)."""
    import wave
    with wave.open(path, "rb") as r: ch, sw, fr, frames = r.getnchannels(), r.getsampwidth(), r.getframerate(), r.readframes(r.getnframes())
    with wave.open(path, "wb") as w: w.setnchannels(ch); w.setsampwidth(sw); w.setframerate(max(8000, int(round(fr * factor)))); w.writeframes(frames)

def speak_piper(text):
    voice = _load_piper()
    if voice is None: return False
    import tempfile, wave
    pitch = 2.0 ** (PERSONAL.tts_pitch / 12.0)                                  # +1 semitone = about 6% higher
    base = getattr(getattr(voice, "config", None), "length_scale", None) or 1.0   # keep the voice's own natural pace as the starting point
    length = base * (100.0 / max(1, PERSONAL.tts_speed)) * pitch                 # speak longer when the pitch will speed playback up, and the reverse
    fd, tmp = tempfile.mkstemp(suffix=".wav"); os.close(fd)
    try:
        with wave.open(tmp, "wb") as wf:
            try:
                from piper import SynthesisConfig
                voice.synthesize_wav(text, wf, syn_config=SynthesisConfig(length_scale=length))
            except (ImportError, TypeError):                                    # older Piper: no speed control, speak normally
                voice.synthesize_wav(text, wf)
        try: robot_filter(tmp, PERSONAL.tts_robot)
        except Exception as e: print("[!] robot effect skipped:", e)             # still speaks, just without the effect
        if PERSONAL.tts_pitch:
            try: set_wav_rate(tmp, pitch)
            except Exception as e: print("[!] pitch change skipped:", e)
        return play_wav(tmp)
    finally:
        try: os.remove(tmp)
        except OSError: pass

# ============================ speaking ============================
def speak(text):
    """Say text out loud (blocks until finished). Returns False if there is no speech tool."""
    if ga.DRY: print("[dry-run] say:", text); return True
    if PERSONAL.tts_piper:
        try:
            if speak_piper(text): return True
        except Exception as e: print("[!] natural voice failed, using the basic voice:", e)
    try:
        if PLAT.startswith("win"):
            safe = text.replace("'", "")
            subprocess.run(["powershell", "-Command", f"Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"], timeout=20); return True
        if PLAT == "darwin": subprocess.run(["say", text], timeout=20); return True
        for cmd in (["espeak-ng", "-v", "en-gb-x-rp", "-s", "160", "-p", "30"], ["espeak", "-s", "160"], ["spd-say", "-w"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd + [text], timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); return True
    except Exception as e: print("[!] speak:", e)
    return False

def mic_ready():
    try:
        import sounddevice  # noqa: F401
        return True, ""
    except ImportError: return False, "Run: uv pip install sounddevice faster-whisper"
    except OSError: return False, "Run: sudo apt install libportaudio2"

# ============================ listening ============================
class Segmenter:
    """Cuts speech out of the microphone stream: starts when it gets loud, ends after 0.6 s of quiet."""
    def __init__(self, min_rms=0.010):
        self.pre = collections.deque(maxlen=4); self.buf = None; self.silence = 0; self.noise = 0.004; self.min_rms = min_rms; self.loud = 0
    def push(self, x):                                    # x = 0.1 s of float32 audio
        rms = float(np.sqrt(np.mean(x * x))) + 1e-9
        thr = max(self.min_rms, self.noise * 3.0)
        if self.buf is None:
            self.noise = 0.95 * self.noise + 0.05 * rms
            self.pre.append(x)
            if rms > thr: self.buf = list(self.pre); self.silence = 0; self.loud = 1
            return None, rms
        self.buf.append(x)
        self.silence = self.silence + 1 if rms < thr * 0.8 else 0
        self.loud += rms >= thr
        if self.silence >= 6 or len(self.buf) >= 100:    # 0.6 s of quiet, or 10 s max
            audio = np.concatenate(self.buf); self.buf = None; self.silence = 0; self.pre.clear()
            return (audio if self.loud >= 3 else None), rms      # a click or keystroke is not speech
        return None, rms

class VoiceEngine:
    def __init__(self, eng=None, on_state=None, on_heard=None, on_said=None, on_level=None):
        self.eng = eng
        self.on_state = on_state or (lambda s: None); self.on_heard = on_heard or (lambda s: None)
        self.on_said = on_said or (lambda s: None); self.on_level = on_level or (lambda v: None)
        self.wake, self.title, self.replies = "jarvis", "sir", True
        self.model_name, self.device = "base.en", None
        self.model = None; self.awaiting_until = 0.0; self.mute_until = 0.0
        self.ai = None; self.pending = None; self.on_ai = lambda: None   # optional AI helper, and something waiting for a spoken yes / no
        self._stop = threading.Event(); self.thread = None
        self.transcribe = self._whisper                  # (tests replace this)

    # ---- start / stop ----
    def start(self):
        if self.thread and self.thread.is_alive() and not self._stop.is_set(): return
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True); self.thread.start()
    def stop(self, wait=False):
        self._stop.set()
        if wait and self.thread: self.thread.join(3)
        self.on_state("Voice is off")

    # ---- the conversation ----
    def say(self, text, title=True):
        full = f"{text}, {self.title}." if (title and self.title) else text
        self.on_said(full)
        if self.replies: speak(full)
        self.mute_until = time.time() + 0.5              # do not listen to my own voice
    def handle_text(self, text):
        text = (text or "").strip()
        if not text: return
        self.on_heard(text)
        if self.is_greeting(text):                                  # works without saying the wake word
            self.awaiting_until = 0.0; self.greet(); return
        now = time.time()
        found, rest = split_wake(text, self.wake)
        if not found and now > self.awaiting_until: return          # not talking to me
        self.awaiting_until = 0.0
        if not rest.strip():                                        # only the wake word
            self.say("Yes", True); self.awaiting_until = time.time() + 7
            self.on_state(f"Listening for your command... (say it now)"); return
        self.run_command(rest)
    def is_greeting(self, text):
        """True if you said the special phrase (even slightly misheard, even with extra words around it)."""
        P = PERSONAL
        if not P.greet_on: return False
        strip = lambda x: re.sub(r"[^a-z0-9 ]+", "", normalize(x))          # "daddy's" -> "daddys"
        t, phrase = strip(text), strip(P.greet_phrase)
        if not phrase or not t: return False
        if phrase in t: return True
        words, n = t.split(), len(phrase.split())
        return any(difflib.SequenceMatcher(None, phrase, " ".join(words[i:i + k])).ratio() >= 0.82
                   for k in (n - 1, n, n + 1) if k > 0 for i in range(max(1, len(words) - k + 1)))
    def greet(self):
        reply = PERSONAL.greet_reply
        if self.eng: self.eng.say(reply, time.time(), 2.5)
        self.say(reply, title=False)                                         # the reply already says "sir"
        self.on_state(f'Listening for "{self.wake.title()}"')
    def _speak_reply(self, reply, title=True):
        if self.eng: self.eng.say(reply, time.time(), 2.0)
        self.say(reply, title=title)
        self.on_state(f'Listening for "{self.wake.title()}"')

    def run_command(self, text):
        t = normalize(text)
        if self.pending:                                                 # Jarvis asked "say yes to confirm"
            p, self.pending = self.pending, None
            if time.time() < p["until"]:
                if re.search(NO_WORDS, t): self._speak_reply("Okay, cancelled"); return
                if re.search(YES_WORDS, t):
                    try: reply = self.ai.apply(p, self.eng) if self.ai else "Okay"
                    except Exception as e: print("[!] could not finish:", e); reply = "Something went wrong"
                    self._speak_reply(reply); self.on_ai(); return
        ai = self.ai if (self.ai is not None and self.ai.enabled()) else None
        forced = None                                                    # "Jarvis, do ..." / "Jarvis, ask ..." means: use the AI if you need to
        m = re.match(r"^(?:please )?(do|ask)\s+(.+)$", t)
        if m and len(m.group(2).split()) >= 2: forced, text, t = m.group(1), m.group(2), m.group(2)
        if forced and ai is None:
            self._speak_reply("AI is turned off. You can turn it on in the AI page", title=False); return
        name, fn = (None, None) if forced == "ask" else parse(text, self.eng)     # "do" tries your normal commands first, "ask" goes straight to the AI
        if fn and ai and name in ("time", "date", "chat") and len(t.split()) > 5 and re.match(r"(what|why|how|who|when|explain|tell me|describe)\b", t):
            fn = None                                                    # a real question that only looks like "what time": let the AI answer
        if fn:
            try: reply = fn() or "Done"
            except Exception as e: print("[!] command failed:", e); reply = "Something went wrong"
            self._speak_reply(reply); return
        if ai is None or len(t.split()) < 2 or re.fullmatch(rf"(?:{YES_WORDS}|{NO_WORDS}|\s)+", t):       # one stray word is usually noise: not worth a request
            self._speak_reply("Sorry, I did not catch that"); return
        self.on_state("Thinking...")
        out = ai.interpret(text, self.eng)
        if out.kind == "run":
            try: reply = out.fn() or "Done"
            except Exception as e: print("[!] command failed:", e); reply = "Something went wrong"
            self._speak_reply(reply)
        elif out.kind == "pending":
            self.pending = dict(out.pending, until=time.time() + 15); self.awaiting_until = time.time() + 15
            self._speak_reply(out.pending["say"], title=False)
        elif out.kind in ("say", "error"): self._speak_reply(out.reply, title=len(out.reply) <= 40)
        else: self._speak_reply("Sorry, I did not catch that")
        self.on_ai()

    # ---- speech to text ----
    def _whisper(self, audio):
        prompt = f"{self.wake.title()}, open YouTube. Open Spotify. Volume up. Volume down. Brightness down. Paint mode."
        prompt += f" {PERSONAL.greet_phrase.capitalize()}." + "".join(f" My favourite {f['name']}." for f in PERSONAL.favs[:4])
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, vad_filter=True,
                                        vad_parameters={"min_silence_duration_ms": 400}, initial_prompt=prompt,
                                        condition_on_previous_text=False, temperature=0.0, no_speech_threshold=0.6)
        return " ".join(s.text for s in segs if not (s.no_speech_prob > .6 and s.avg_logprob < -1.0)).strip()

    def _run(self, stop):
        threading.Thread(target=warm_piper, daemon=True).start()
        try:
            import sounddevice as sd
            from faster_whisper import WhisperModel
        except ImportError:
            self.on_state("Missing: uv pip install faster-whisper sounddevice"); return
        except OSError:
            self.on_state("Missing: sudo apt install libportaudio2"); return
        try:
            self.on_state("Loading the voice model... (the first time it downloads about 150 MB)")
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=3)
            if stop.is_set(): return
        except Exception as e:
            self.on_state(f"Could not load the voice model: {str(e)[:90]}"); return
        q = queue.Queue(); seg = Segmenter()
        def cb(indata, frames, t, status): q.put(bytes(indata))
        try:
            with sd.RawInputStream(samplerate=SR, channels=1, dtype="int16", blocksize=1600, device=self.device, callback=cb):
                self.on_state(f'Listening for "{self.wake.title()}"')
                while not stop.is_set():
                    try: raw = q.get(timeout=.3)
                    except queue.Empty: continue
                    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
                    if time.time() < self.mute_until: seg = Segmenter(); continue
                    audio, rms = seg.push(x); self.on_level(min(100.0, rms * 600))
                    if audio is None: continue
                    try: self.handle_text(self.transcribe(audio))
                    except Exception as e: print("[!] voice:", e)
                    while not q.empty():                 # drop audio that piled up while thinking
                        try: q.get_nowait()
                        except queue.Empty: break
        except Exception as e:
            self.on_state(f"Microphone problem: {str(e)[:90]}")
