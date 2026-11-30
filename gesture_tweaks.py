"""
GESTURE TWEAKS - a GNOME-Tweaks-style window for the gesture engine.
Run:  python gesture_tweaks.py
"""
import ctypes.util, math, os, shutil, sys, threading, time
import cv2
from PySide6.QtCore import Qt, QThread, Signal, QRectF, QTimer, QPoint, QObject, QSize
from PySide6.QtGui import QImage, QPainter, QColor, QPainterPath, QGuiApplication
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QListWidget,
                               QListWidgetItem, QStackedWidget, QLabel, QFrame, QAbstractButton, QComboBox,
                               QSlider, QSpinBox, QScrollArea, QPushButton, QSizePolicy, QMenu, QLineEdit, QProgressBar,
                               QGridLayout, QGraphicsBlurEffect)
import gesture_actions as ga
import voice_control as vc
import ai_helper
from splash import Splash
from ui_kit import C, FlowGrid, nav_icon, STYLE, Switch, SplitButton, GestureTile, GestureOverlay, GINFO, ONE_HAND, MOTION

class VideoView(QWidget):
    def __init__(self):
        super().__init__(); self.img = None; self.msg = "Starting camera..."
        self.setMinimumHeight(300); self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    def set_image(self, img): self.img = img; self.update()
    def set_msg(self, m): self.img = None; self.msg = m; self.update()
    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()); path = QPainterPath(); path.addRoundedRect(r, 14, 14)
        p.setClipPath(path); p.fillRect(r, QColor(C["card"]))
        if self.img:
            s = self.img.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.drawImage(QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height()), self.img)
        else:
            p.setPen(QColor(C["muted"])); p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self.msg)

class OneEuro:
    """Smart smoothing: steady when your hand is slow or shaky, quick when you really move."""
    def __init__(self, mc=1.5, beta=0.0, dc=1.0): self.mc, self.beta, self.dc = mc, beta, dc; self.reset()
    def reset(self): self.x = None; self.dx = 0.0; self.t = None
    @staticmethod
    def a(cut, dt): tau = 1 / (2 * math.pi * cut); return 1 / (1 + tau / dt)
    def __call__(self, x, t):
        if self.x is None: self.x, self.t = x, t; return x
        dt = max(1e-3, t - self.t); self.t = t
        self.dx += self.a(self.dc, dt) * ((x - self.x) / dt - self.dx)
        self.x += self.a(self.mc + self.beta * abs(self.dx), dt) * (x - self.x)
        return self.x

class VoiceBridge(QObject):
    """Carries messages from the voice thread to the window safely."""
    state = Signal(str); heard = Signal(str); said = Signal(str); level = Signal(float); tts = Signal(str); ai_changed = Signal(); ai_status = Signal(str)

class Leash:
    """Hand tremor filter: the window ignores shakes smaller than radius r, and follows only real movements."""
    def __init__(self, r=.006): self.r = r; self.reset()
    def reset(self): self.p = None
    def __call__(self, x, y):
        if self.p is None: self.p = [x, y]; return x, y
        dx, dy = x - self.p[0], y - self.p[1]; d = math.hypot(dx, dy)
        if d > self.r: k = (d - self.r) / d; self.p[0] += dx * k; self.p[1] += dy * k
        return self.p[0], self.p[1]

class Worker(QThread):
    frame = Signal(QImage); error = Signal(str); fist = Signal(float, float, bool)
    def __init__(self, app, cam, size):
        super().__init__(); self.app, self.cam, self.size, self.on = app, cam, size, True
    def run(self):
        W, H = self.size
        cap = cv2.VideoCapture(self.cam)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, W); cap.set(cv2.CAP_PROP_FRAME_HEIGHT, H); cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            self.error.emit("Cannot open the camera.\nClose other apps that use it, or pick another camera number in System."); return
        while self.on:
            ok, f = cap.read()
            if not ok: self.error.emit("The camera stopped sending pictures."); break
            f = cv2.flip(f, 1); fh, fw = f.shape[:2]
            if fh != H: f = cv2.resize(f, (int(fw * H / fh), H), interpolation=cv2.INTER_AREA)
            out = self.app.process(f); h, w = out.shape[:2]
            self.frame.emit(QImage(out.data, w, h, 3 * w, QImage.Format_BGR888).copy())   # BGR straight to Qt: no conversion
            fp = self.app.fist; self.fist.emit(fp[0] if fp else 0.0, fp[1] if fp else 0.0, fp is not None)
        cap.release()
    def stop(self): self.on = False; self.wait(2000)

# ---------------- small layout helpers ----------------
def label(text, name=None, wrap=False):
    l = QLabel(text); l.setWordWrap(wrap)
    if name: l.setObjectName(name)
    return l

def row(title, sub, control):
    w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(16, 11, 16, 11)
    left = QVBoxLayout(); left.setSpacing(2); left.addWidget(label(title))
    if sub: left.addWidget(label(sub, "sub", True))
    h.addLayout(left, 1); h.addWidget(control, 0, Qt.AlignVCenter); return w

def card(rows):
    c = QFrame(); c.setObjectName("card"); v = QVBoxLayout(c); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
    for i, r in enumerate(rows):
        if i: s = QFrame(); s.setObjectName("sep"); v.addWidget(s)
        v.addWidget(r)
    return c

def intro(title, text):
    """Every page starts the same way: a title and one short line."""
    return [label(title, "hero"), label(text, "sub", True)]

def page(*widgets):
    """All pages share one column (max 880 px, centred) so widths, margins and section spacing match."""
    sa = QScrollArea(); sa.setWidgetResizable(True); host = QWidget(); host.setObjectName("page")
    outer = QHBoxLayout(host); outer.setContentsMargins(32, 16, 32, 28)
    col = QWidget(); col.setMaximumWidth(880); v = QVBoxLayout(col); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
    for w in widgets: v.addWidget(w)
    v.addStretch(1); outer.addStretch(1); outer.addWidget(col, 100); outer.addStretch(1)
    sa.setWidget(host); return sa

def slider_control(lo, hi, val, fmt, on_change):
    box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0)
    s = QSlider(Qt.Horizontal); s.setRange(lo, hi); s.setValue(val); s.setFixedWidth(200)
    v = QLabel(fmt(val)); v.setMinimumWidth(56); v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    def ch(x): v.setText(fmt(x)); on_change(x)
    s.valueChanged.connect(ch); h.addWidget(s); h.addWidget(v); return box

class Window(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("Gesture Tweaks"); self.resize(1120, 740)
        self.eng = ga.App(0, minimal=True); self.worker = None; self.cam = 0; self.fdrag = None
        self.sizes = [(640, 360), (960, 540), (1280, 720)]; self.size_i = 1          # default: medium = faster
        self.fx, self.fy, self.leash = OneEuro(), OneEuro(), Leash(); self.fpos = None; self.ftarget = None; self.ease_k = .2
        self.set_smooth(8)
        self.vb = VoiceBridge()
        self.voice = vc.VoiceEngine(self.eng, on_state=self.vb.state.emit, on_heard=self.vb.heard.emit,
                                    on_said=self.vb.said.emit, on_level=self.vb.level.emit)
        self.voice.ai = ai_helper.ASSISTANT; self.voice.on_ai = self.vb.ai_changed.emit      # optional: only used when you turn AI on
        ai_helper.install_taught(self.eng)                                                  # gestures you taught by voice
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        lay = QHBoxLayout(root); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)

        # ---- sidebar ----
        side = QWidget(); side.setObjectName("sidebar"); side.setFixedWidth(250); sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0); sv.setSpacing(0)
        hl = QWidget(); hl.setObjectName("headerL"); hl.setFixedHeight(48); hh = QHBoxLayout(hl); hh.setContentsMargins(8, 0, 8, 0)
        menu = QPushButton("☰"); menu.setObjectName("tool")
        m = QMenu(self); m.addAction("Pause / resume actions", lambda: self.armed_sw.click()); m.addAction("Quit", self.close); menu.setMenu(m)
        t = label("Gesture Tweaks", "title"); t.setAlignment(Qt.AlignCenter)
        srch = self.tool("🔍"); srch.setFocusPolicy(Qt.NoFocus); srch.setToolTip("Search (coming soon)")   # no action yet, so not in the tab order
        hh.addWidget(srch); hh.addWidget(t, 1); hh.addWidget(menu); sv.addWidget(hl)
        self.nav = QListWidget()
        for emo, n in (("📷", "Camera"), ("✋", "Gestures"), ("🎨", "Paint"), ("🎙", "Voice"), ("⭐", "Favourites"), ("✨", "AI"), ("⚡", "Actions"), ("🎚", "Sensitivity"), ("🧰", "System")):
            self.nav.addItem(QListWidgetItem(nav_icon(emo), "  " + n))                  # icons are redrawn in white + lavender
        self.nav.setIconSize(QSize(22, 22))
        sv.addWidget(self.nav, 1); lay.addWidget(side)

        # ---- content ----
        right = QWidget(); rv = QVBoxLayout(right); rv.setContentsMargins(0, 0, 0, 0); rv.setSpacing(0)
        hr = QWidget(); hr.setObjectName("headerR"); hr.setFixedHeight(48); rv.addWidget(hr)
        self.stack = QStackedWidget(); rv.addWidget(self.stack, 1); lay.addWidget(right, 1)
        self.stack.addWidget(self.camera_page()); self.stack.addWidget(self.gestures_page()); self.stack.addWidget(self.paint_page()); self.stack.addWidget(self.voice_page()); self.stack.addWidget(self.favs_page()); self.stack.addWidget(self.ai_page())
        self.stack.addWidget(self.actions_page()); self.stack.addWidget(self.sens_page()); self.stack.addWidget(self.system_page())
        self.overlay = GestureOverlay(right); self.overlay.alpha_changed.connect(self._blur)
        self.nav.currentRowChanged.connect(lambda i: (self.overlay.close_panel(True), self.stack.setCurrentIndex(i)))
        self.nav.setCurrentRow(0)
        self._first_focus = True

        self.timer = QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(250)
        self.ease = QTimer(self); self.ease.timeout.connect(self.tick); self.ease.start(16)   # ~60 moves per second
        QTimer.singleShot(200, lambda: self.cam_sw.setChecked(True))
        if os.environ.get("GESTURE_TWEAKS_NO_SPLASH") != "1":              # the intro animation: the skeleton hand moves, then the app appears
            self.splash = Splash(root); self.splash.setGeometry(root.rect()); QTimer.singleShot(0, self.splash.start)

    def showEvent(self, ev):
        super().showEvent(ev)
        if getattr(self, "_first_focus", False):                       # once, after the window is active: keyboard starts on the sidebar
            self._first_focus = False; QTimer.singleShot(30, self.nav.setFocus)

    def tool(self, txt):
        b = QPushButton(txt); b.setObjectName("tool"); return b

    # ---------- pages ----------
    def camera_page(self):
        self.video = VideoView(); self.video.setMinimumHeight(380)
        self.mode_cb = SplitButton(["Control", "Paint"])
        self.mode_cb.currentIndexChanged.connect(lambda i: self.eng.set_mode("paint" if i else "control", time.time()))
        self.armed_sw = Switch(True); self.armed_sw.toggled.connect(lambda v: setattr(self.eng, "armed", v))
        self.cam_sw = Switch(False); self.cam_sw.toggled.connect(self.toggle_cam)
        self.st_g, self.st_f, self.st_h = QLabel("-"), QLabel("-"), QLabel("-")
        for l in (self.st_g, self.st_f, self.st_h): l.setObjectName("sub")
        self.hello = label("Hi there", "hero")
        return page(self.hello, label("Live view", "h2"), self.video, label("Controls", "h2"),
                    card([row("Mode", "Control runs gestures. Paint draws in the air. Hold both fists for 1 second to switch.", self.mode_cb),
                          row("Gesture actions", "Pause every Control action. The camera keeps tracking.", self.armed_sw),
                          row("Camera", "Start or stop the camera.", self.cam_sw),
                          row("Zoom", "Move two open palms apart or together to zoom.", self.reset_btn())]),
                    label("Status", "h2"),
                    card([row("Now", None, self.st_g), row("Speed", None, self.st_f), row("Hands / light", None, self.st_h)]))

    def reset_btn(self):
        b = QPushButton("Reset zoom"); b.setObjectName("btn"); b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: setattr(self.eng, "zoom", 1.0)); return b

    def set_smooth(self, v):
        self.leash.r = .0008 * v                          # higher setting = bigger shake zone = steadier
        self.ease_k = max(.08, .36 - .028 * v)

    def on_fist(self, x, y, active):
        """Fist held: the window glides after the hand (needs X11 mode; Wayland blocks windows from moving themselves)."""
        if not active: self.fdrag = None; self.ftarget = None; return
        t = time.time()
        if self.fdrag is None:
            self.fx.reset(); self.fy.reset(); self.leash.reset(); self.leash(self.fx(x, t), self.fy(y, t))
            p = self.pos(); self.fdrag = (x, y, p); self.fpos = [float(p.x()), float(p.y())]; self.ftarget = tuple(self.fpos); return
        sx, sy = self.leash(self.fx(x, t), self.fy(y, t)); x0, y0, p0 = self.fdrag; sg = self.screen().availableGeometry()
        tx = max(sg.left(), min(p0.x() + (sx - x0) * sg.width() * 1.6, sg.right() - 200))
        ty = max(sg.top(), min(p0.y() + (sy - y0) * sg.height() * 1.6, sg.bottom() - 120))
        self.ftarget = (tx, ty)

    def tick(self):
        """Runs 60 times a second: eases the window toward the target so it never jumps or shakes."""
        if self.ftarget is None or self.fpos is None: return
        self.fpos[0] += (self.ftarget[0] - self.fpos[0]) * self.ease_k
        self.fpos[1] += (self.ftarget[1] - self.fpos[1]) * self.ease_k
        n = QPoint(round(self.fpos[0]), round(self.fpos[1]))
        if n != self.pos(): self.move(n)

    def gestures_page(self):
        self.tiles = {}
        def tiles_for(keys):
            out = []
            for k in keys:
                t = GestureTile(k, GINFO[k], self.eng.enabled.get(k, True)); self.tiles[k] = t
                t.clicked.connect(self.open_gesture)
                t.toggled.connect(lambda key, on: self.eng.enabled.__setitem__(key, on))
                out.append(t)
            return out
        one = tiles_for(ONE_HAND); motion = tiles_for(MOTION)
        return page(*intro("Gestures", "Select a card for details. Use its switch to turn the gesture on or off."),
                    label("One hand", "h2"), FlowGrid(one),
                    label("Motion and two hands", "h2"), FlowGrid(motion))

    def ai_page(self):
        S, A = ai_helper.SETTINGS, ai_helper.ASSISTANT
        lab = lambda t="": (lambda l: (l.setObjectName("sub"), l.setWordWrap(True), l.setMaximumWidth(420), l.setAlignment(Qt.AlignRight | Qt.AlignVCenter), l)[-1])(QLabel(t))
        def field(text, ph, name, secret=False, width=300):
            f = QLineEdit(text); f.setPlaceholderText(ph); f.setMinimumWidth(width); f.setAccessibleName(name)
            if secret: f.setEchoMode(QLineEdit.Password)
            return f
        use = Switch(S.enabled); use.setAccessibleName("Use AI"); use.toggled.connect(lambda v: (setattr(S, "enabled", v), S.save()))
        prov = SplitButton(["Gemini", "Local"], 0 if S.provider == "gemini" else 1)
        key = field(S.gemini_key, "Paste your Gemini API key", "Gemini API key", secret=True)
        gmodel = field(S.gemini_model, ai_helper.DEFAULT_GEMINI_MODEL, "Gemini model", width=240)
        lurl = field(S.ollama_url, "http://localhost:11434", "Ollama address", width=240)
        lmodel = field(S.ollama_model, "llama3.2", "Ollama model", width=240)
        def commit():
            S.gemini_key = key.text().strip(); S.gemini_model = gmodel.text().strip() or ai_helper.DEFAULT_GEMINI_MODEL
            S.ollama_url = lurl.text().strip() or "http://localhost:11434"; S.ollama_model = lmodel.text().strip() or "llama3.2"; S.save()
        for f in (key, gmodel, lurl, lmodel): f.editingFinished.connect(commit)
        gem_card = card([row("API key", "Free from aistudio.google.com. Stored only on this computer.", key),
                         row("Model", "If you see a quota or not-found error, try another model name.", gmodel)])
        loc_card = card([row("Address", "Where Ollama is running.", lurl), row("Model", "Install it first, for example: ollama pull llama3.2", lmodel)])
        def show_provider(i):
            S.provider = "gemini" if i == 0 else "local"; S.save(); gem_card.setVisible(i == 0); loc_card.setVisible(i == 1)
        prov.currentIndexChanged.connect(show_provider); gem_card.setVisible(S.provider == "gemini"); loc_card.setVisible(S.provider == "local")
        self.ai_result = lab("Not tested yet"); self.vb.ai_status.connect(self.ai_result.setText)
        def run_test():
            commit(); self.ai_result.setText("Testing...")
            threading.Thread(target=lambda: self.vb.ai_status.emit(ai_helper.test_connection(S)[1]), daemon=True).start()
        test = QPushButton("Test connection"); test.setObjectName("btn"); test.setCursor(Qt.PointingHandCursor); test.clicked.connect(run_test)
        gap = lambda: (lambda w: (w.setFixedHeight(10), w)[1])(QWidget())
        self.ai_last, self.ai_usage = lab("Nothing yet"), lab(""); self.routine_host, self.taught_host = QWidget(), QWidget()
        for host in (self.routine_host, self.taught_host): QVBoxLayout(host).setContentsMargins(0, 0, 0, 0)
        self.vb.ai_changed.connect(self.refresh_ai)
        pg = page(*intro("AI", "Optional. Lets Jarvis understand everyday phrases and answer questions."),
                  label("Connection", "h2"),
                  card([row("Use AI", "Off by default. When on, the words you say after the wake word can be sent to the service you choose.", use),
                        row("Service", "Gemini runs online and has a free tier. Local runs on this computer through Ollama.", prov)]),
                  gap(), gem_card, loc_card, gap(),
                  card([row("Check", "Tests the key and the model.", test), row("Result", None, self.ai_result)]),
                  label("How to use it", "h2"),
                  card([row("Do something", "Say: “Jarvis, do it is way too loud in here.”", QLabel("")),
                        row("Ask something", "Say: “Jarvis, ask what is a thread?”", QLabel("")),
                        row("Anything else", "Phrases Jarvis does not know are sent to the AI too.", QLabel(""))]),
                  label("What is sent", "h2"),
                  card([row("Sent", "Only the words you said, the names of your favourites, and the list of commands.", QLabel("")),
                        row("Never sent", "Audio, camera images, or your saved links.", QLabel("")),
                        row("Last sent", None, self.ai_last)]),
                  label("Routines", "h2"), self.routine_host,
                  label("Taught gestures", "h2"), self.taught_host,
                  label("Usage", "h2"), card([row("This session", "A small local limit stops runaway requests.", self.ai_usage)]))
        self.refresh_ai(); return pg

    def refresh_ai(self):
        S = ai_helper.SETTINGS
        def clear(host):
            lay = host.layout()
            while lay.count():
                it = lay.takeAt(0); w = it.widget()
                if w: w.setParent(None); w.deleteLater()
        def buttons(*pairs):
            box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(8)
            for text, fn in pairs:
                b = QPushButton(text); b.setObjectName("btn"); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _=False, f=fn: f()); h.addWidget(b)
            return box
        def drop(name): S.routines.pop(name, None); S.save(); QTimer.singleShot(0, self.refresh_ai)
        def run(name): threading.Thread(target=lambda: ai_helper.run_routine(name, self.eng), daemon=True).start()
        def reset(key): S.taught.pop(key, None); S.save(); ai_helper.install_taught(self.eng); QTimer.singleShot(0, self.refresh_ai)
        clear(self.routine_host); clear(self.taught_host)
        rows = [row(n.title(), "  →  ".join(st), buttons(("Run", lambda n=n: run(n)), ("Delete", lambda n=n: drop(n)))) for n, st in S.routines.items()]
        if not rows: rows = [row("No routines yet", "Try saying: “Jarvis, set up study mode: mute and open my notes.”", QLabel(""))]
        self.routine_host.layout().addWidget(card(rows))
        rows = []
        for key, label_ in ai_helper.TEACHABLE.items():
            cmd = S.taught.get(key)
            rows.append(row(label_, f"Runs: {cmd}" if cmd else ("Default action. Try saying: “Jarvis, make the ILY sign play my favourite music.”" if key == "ILY" else "Default action. Try saying: “Jarvis, make the peace sign open YouTube.”"),
                            buttons(("Reset", lambda k=key: reset(k))) if cmd else QLabel("")))
            t = getattr(self, "tiles", {}).get(key)
            if t: t.set_sub(f"Runs: {cmd}" if cmd else GINFO[key]["sub"])
        self.taught_host.layout().addWidget(card(rows))

    def open_gesture(self, key):
        tile = self.tiles[key]; info = dict(GINFO[key]); info["sub"] = tile.sub
        taught = ai_helper.SETTINGS.taught.get(key)
        if taught: info["what"] = f"Runs “{taught}”. You taught this by voice."; info["tip"] = "Reset it on the AI page to go back to the default."
        def changed(on): self.eng.enabled.__setitem__(key, on); tile.set_enabled(on)
        self.overlay.setGeometry(self.stack.geometry()); self.overlay.open_for(tile, info, tile.enabled, changed, key)

    def _blur(self, a):
        eff = getattr(self, "_blur_eff", None)
        if a > 0 and eff is None:
            eff = self._blur_eff = QGraphicsBlurEffect()                 # keep a reference, or PySide deletes it
            eff.setBlurHints(QGraphicsBlurEffect.PerformanceHint); self.stack.setGraphicsEffect(eff)
        if eff is not None:
            if a <= 0: self.stack.setGraphicsEffect(None); self._blur_eff = None
            else: eff.setBlurRadius(9 * a)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "splash"): self.splash.setGeometry(self.centralWidget().rect())
        if hasattr(self, "overlay"):
            self.overlay.setGeometry(self.stack.geometry())
            if self.overlay.state in ("opening", "open"): self.overlay.panel.setGeometry(self.overlay._target())

    def paint_page(self):
        e = self.eng
        glow = Switch(True); glow.toggled.connect(lambda v: setattr(e, "glow", v))
        bs = slider_control(2, 40, e.brush, lambda v: f"{v} px", lambda v: setattr(e, "brush", v))
        self.brush_sl, self.brush_lb = bs.findChild(QSlider), bs.findChild(QLabel)
        bg = SplitButton(["Camera", "Black", "White"])
        bg.currentIndexChanged.connect(lambda i: setattr(e, "canvas_bg", ("camera", "black", "white")[i]))
        clear = QPushButton("Clear canvas"); clear.setObjectName("btn"); clear.setCursor(Qt.PointingHandCursor); clear.clicked.connect(lambda: e.clear_canvas())
        save = QPushButton("Save image"); save.setObjectName("primary"); save.setCursor(Qt.PointingHandCursor); save.clicked.connect(lambda: e.save_image())
        actions = QWidget(); al = QHBoxLayout(actions); al.setContentsMargins(0, 0, 0, 0); al.setSpacing(10)
        al.addStretch(1); al.addWidget(clear); al.addWidget(save)
        howto = card([row("Draw", "Raise your index finger.", QLabel("")),
                      row("Erase", "Open your palm.", QLabel("")),
                      row("Pick a colour or change size", "Raise index and middle fingers, then touch a square at the top right of the camera view. Use - and + for size, or CLR to clear.", QLabel("")),
                      row("Two hands", "Both hands can paint together.", QLabel("")),
                      row("Switch modes", "Hold both fists for 1 second, or use the Mode box on the Camera page.", QLabel(""))])
        howto.setObjectName("cardQuiet")
        return page(*intro("Paint", "Draw in the air with your hand."),
                    label("How to paint", "h2"), howto,
                    label("Brush", "h2"),
                    card([row("Glow", "Soft glow around your lines.", glow), row("Size", "Also changes with the - and + squares.", bs)]),
                    label("Canvas", "h2"),
                    card([row("Background", "Draw over the camera, or on a plain board.", bg),
                          row("Canvas actions", "Clear everything, or save a picture to your Pictures folder.", actions)]))

    def voice_page(self):
        v = self.voice
        listen = Switch(False); listen.toggled.connect(lambda on: v.start() if on else v.stop())
        replies = Switch(True); replies.toggled.connect(lambda on: setattr(v, "replies", on))
        wake = QLineEdit("jarvis"); wake.editingFinished.connect(lambda: setattr(v, "wake", wake.text().strip().lower() or "jarvis"))
        title = QLineEdit("sir"); title.editingFinished.connect(lambda: setattr(v, "title", title.text().strip()))
        model = SplitButton(["Accurate", "Fast"])
        def set_model(i):
            v.model_name = "base.en" if i == 0 else "tiny.en"
            if listen.isChecked(): v.stop(); v.start()
        model.currentIndexChanged.connect(set_model)
        mic = QComboBox(); mic.addItem("System default"); self.mic_ids = [None]
        try:
            import sounddevice as sd
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0: mic.addItem(d["name"][:42]); self.mic_ids.append(i)
        except Exception: pass
        def set_mic(i):
            v.device = self.mic_ids[i]
            if listen.isChecked(): v.stop(); v.start()
        mic.currentIndexChanged.connect(set_mic)
        def lab(text="-"):
            l = QLabel(text); l.setObjectName("sub"); l.setWordWrap(True); l.setMaximumWidth(420); l.setAlignment(Qt.AlignRight | Qt.AlignVCenter); return l
        self.v_state, self.v_heard, self.v_said = lab("Voice is off"), lab(), lab()
        self.tts_state = lab(vc.piper_ready()[1]); self.vb.tts.connect(self.tts_state.setText)
        style = SplitButton(["Natural", "Robotic"], 0 if vc.PERSONAL.tts_piper else 1)
        style.currentIndexChanged.connect(lambda i: (setattr(vc.PERSONAL, "tts_piper", i == 0), vc.PERSONAL.save()))
        P = vc.PERSONAL
        names = [n for n, _, _ in vc.VOICES]
        voice_pick = SplitButton([lbl for _, lbl, _ in vc.VOICES], names.index(P.tts_voice) if P.tts_voice in names else 0)
        self.lic_label = lab(vc.voice_info(P.tts_voice)[1])
        def set_voice(i):
            P.tts_voice = vc.VOICES[i][0]; P.save()
            self.tts_state.setText(vc.piper_ready()[1]); self.lic_label.setText(vc.voice_info(P.tts_voice)[1])
        voice_pick.currentIndexChanged.connect(set_voice)
        def save(attr): return lambda v: (setattr(P, attr, int(v)), P.save())
        speed_w = slider_control(70, 130, P.tts_speed, lambda v: f"{v}%", save("tts_speed"))
        pitch_w = slider_control(-4, 4, P.tts_pitch, lambda v: "0" if v == 0 else f"{v:+d}", save("tts_pitch"))
        robot_w = slider_control(0, 100, P.tts_robot, lambda v: f"{v}%", save("tts_robot"))
        for w, nm in ((speed_w, "Speaking speed"), (pitch_w, "Voice pitch in semitones"), (robot_w, "Robot amount")): w.findChild(QSlider).setAccessibleName(nm)
        def preset(key):
            vc.apply_preset(key)
            for w, val in ((speed_w, P.tts_speed), (pitch_w, P.tts_pitch), (robot_w, P.tts_robot)): w.findChild(QSlider).setValue(val)
            voice_pick.setCurrentIndex(names.index(P.tts_voice)); set_voice(voice_pick.currentIndex())
        self._dl_busy = False
        def get_voice():
            if self._dl_busy: return
            label_ = vc.voice_info(P.tts_voice)[0]; self._dl_busy = True; self.vb.tts.emit(f"Downloading {label_}... please wait")
            def work():
                try: vc.download_voice(); self.vb.tts.emit(f"Ready - {label_} is installed.")
                except Exception as e: self.vb.tts.emit(f"Download failed: {str(e)[:90]}")
                self._dl_busy = False
            threading.Thread(target=work, daemon=True).start()
        def test_voice():
            threading.Thread(target=lambda: vc.speak("At your service, sir."), daemon=True).start()
        def buttons(*pairs):
            box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(8)
            for text, fn in pairs:
                b = QPushButton(text); b.setObjectName("btn"); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _=False, f=fn: f()); h.addWidget(b)
            return box
        vbtns = buttons(("Download voice", get_voice), ("Test voice", test_voice))
        presets = buttons(("Calm and formal", lambda: preset("calm")), ("Reset voice", lambda: preset("default")))
        self.v_level = QProgressBar(); self.v_level.setRange(0, 100); self.v_level.setTextVisible(False)
        self.vb.state.connect(self.v_state.setText); self.vb.heard.connect(self.v_heard.setText); self.vb.said.connect(self.v_said.setText)
        self.vb.level.connect(lambda x: self.v_level.setValue(int(x)))
        can = lambda t: QLabel("")
        return page(*intro("Voice", "Say “Jarvis” and a command. Jarvis answers out loud."), label("Voice control", "h2"),
                    card([row("Listen for the wake word", "Say \"Jarvis\" and then a command. The first time it downloads a speech model (about 150 MB), then it works offline.", listen),
                          row("Voice replies", "Jarvis answers out loud.", replies),
                          row("Wake word", "The name it listens for.", wake),
                          row("Call me", "How Jarvis addresses you. Leave empty for no title.", title),
                          row("Recognition model", "Accurate (base.en) understands better; Fast (tiny.en) uses less processor.", model),
                          row("Microphone", None, mic)]),
                    label("Jarvis's voice", "h2"),
                    card([row("Voice type", "Natural sounds like a person. Robotic is the basic system voice (needs espeak-ng).", style),
                          row("Voice", "Pick the speaking voice. Download it once, then it works offline.", voice_pick),
                          row("Speed", "How fast Jarvis speaks.", speed_w),
                          row("Pitch", "Deeper or higher, in steps.", pitch_w),
                          row("Robot amount", "0 is a natural voice. Higher adds a metallic edge.", robot_w),
                          row("Presets", "A starting point. Fine-tune by ear.", presets),
                          row("Voice file", "One-time download.", vbtns),
                          row("Voice status", "Needs: pip install piper-tts", self.tts_state),
                          row("Voice licence", "What the voice's model card says.", self.lic_label)]),
                    label("Status", "h2"),
                    card([row("Status", None, self.v_state), row("I heard", None, self.v_heard), row("I said", None, self.v_said),
                          row("Microphone level", "The bar should move when you talk.", self.v_level)]),
                    label("What you can say", "h2"),
                    card([row("Apps and websites", "\"Jarvis, open YouTube\" / \"open Spotify\" / \"open the terminal\" / \"open Firefox\"  (any installed app works)", can(1)),
                          row("Sound", "\"volume up\" / \"lower the volume\" / \"set the volume to 40 percent\" / \"mute\" / \"unmute\"", can(1)),
                          row("Screen", "\"brightness up\" / \"dim the screen\" / \"set brightness to 60 percent\" / \"lock the screen\"", can(1)),
                          row("Music", "\"pause the music\" / \"next song\" / \"previous track\"", can(1)),
                          row("Painting", "\"paint mode\" / \"control mode\" / \"clear the canvas\" / \"save the drawing\"", can(1)),
                          row("Search and extras", "\"search for lo-fi beats\" / \"play jazz on YouTube\" / \"what time is it\" / \"hello\"", can(1)),
                          row("My favourites", "\"my favourite music\" / \"play my favourite video\" / \"open my favourite news site\"  (set them up on the Favourites page)", can(1)),
                          row("Welcome home", "Say your special phrase (no wake word needed) and Jarvis greets you. Change it on the Favourites page.", can(1))]))

    def favs_page(self):
        P = vc.PERSONAL
        self.fav_host = QWidget(); self.fav_lay = QVBoxLayout(self.fav_host); self.fav_lay.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit(); name.setPlaceholderText("music"); name.setMinimumWidth(220)
        link = QLineEdit(); link.setPlaceholderText("https://www.youtube.com/watch?v=..."); link.setMinimumWidth(320)
        msg = QLabel(""); msg.setObjectName("sub"); msg.setWordWrap(True); msg.setMaximumWidth(420); msg.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        def add():
            n, l = name.text().strip(), link.text().strip()
            if not n or not l: msg.setText("Type both a name and a link first."); return
            P.set_fav(n, l); name.clear(); link.clear()
            msg.setText(f"Saved. Now say: \"Jarvis, my favourite {n}\"."); self.refresh_favs()
        btn = QPushButton("Save favourite"); btn.setObjectName("btn"); btn.setCursor(Qt.PointingHandCursor); btn.clicked.connect(add)
        link.returnPressed.connect(add); name.returnPressed.connect(add)

        gs = Switch(P.greet_on); gs.toggled.connect(lambda v: (setattr(P, "greet_on", v), P.save()))
        gp = QLineEdit(P.greet_phrase); gp.setMinimumWidth(260)
        gp.editingFinished.connect(lambda: (setattr(P, "greet_phrase", gp.text().strip() or "wake up daddy's home"), P.save()))
        gr = QLineEdit(P.greet_reply); gr.setMinimumWidth(260)
        gr.editingFinished.connect(lambda: (setattr(P, "greet_reply", gr.text().strip() or "Welcome, sir."), P.save()))
        self.refresh_favs()
        return page(*intro("Favourites", "Save links and open them with your voice."), label("My favourites", "h2"), self.fav_host,
                    label("Add or change a favourite", "h2"),
                    card([row("Name", "What you say after \"my favourite\", e.g. music.", name),
                          row("Link", "Website, YouTube / Spotify link, or a file. Same name again = replace.", link),
                          row("Save", None, btn), row("Status", None, msg)]),
                    label("Welcome home", "h2"),
                    card([row("Special greeting", "Needs Voice turned on. You do not have to say the wake word first.", gs),
                          row("When I say", "Your phrase. It still works if it is slightly misheard.", gp),
                          row("Jarvis replies", "Said out loud and shown on the camera view.", gr)]))

    def refresh_favs(self):
        while self.fav_lay.count():
            it = self.fav_lay.takeAt(0); w = it.widget()
            if w: w.setParent(None); w.deleteLater()
        rows = [row(f["name"], f["link"], self.fav_buttons(f["name"])) for f in vc.PERSONAL.favs]
        if not rows: rows = [row("Nothing saved yet", "Add one below, then say \"Jarvis, my favourite ...\".", QLabel(""))]
        self.fav_lay.addWidget(card(rows))

    def fav_buttons(self, fav_name):
        box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0)
        def test(): self.eng.say(vc.play_favourite(fav_name), time.time(), 2.0)
        def remove(): vc.PERSONAL.remove_fav(fav_name); QTimer.singleShot(0, self.refresh_favs)
        for text, fn in (("Test", test), ("Remove", remove)):
            b = QPushButton(text); b.setObjectName("btn"); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _=False, f=fn: f()); h.addWidget(b)
        return box

    def actions_page(self):
        c = SplitButton(["Tracks", "Tabs", "Screens"], {"media": 0, "tabs": 1, "screens": 2}.get(self.eng.swipe_mode, 1))
        def set_swipe(i):
            self.eng.swipe_mode = ("media", "tabs", "screens")[i]
            t = getattr(self, "tiles", {}).get("SWIPE")
            if t: t.set_sub(("Next / previous track", "Next / previous tab", "Next / previous screen")[i])
        c.currentIndexChanged.connect(set_swipe); set_swipe(c.currentIndex())
        dry = Switch(False); dry.toggled.connect(ga.set_dry)
        return page(*intro("Actions", "What your gestures and swipes do."), label("Swipe", "h2"), card([row("Swiping does", "What a left / right swipe of your open palm triggers.", c)]),
                    label("Safety", "h2"),
                    card([row("Test mode (dry run)", "Only prints what would happen. Nothing on this PC changes. Turn this OFF to really open YouTube, change volume and so on.", dry)]))

    def sens_page(self):
        e = self.eng
        return page(*intro("Sensitivity", "How precisely and how quickly gestures respond."), label("Timing", "h2"), card([
            row("Hold time: YouTube and Terminal", "How long to keep the gesture before it fires.",
                slider_control(3, 15, 7, lambda v: f"{v / 10:.1f} s", lambda v: setattr(e, "hold_once", v / 10))),
            row("Repeat speed: volume and brightness", "Time between steps while you hold the gesture.",
                slider_control(15, 80, 30, lambda v: f"{v / 100:.2f} s", lambda v: setattr(e, "rep_every", v / 100)))]),
            label("Motion", "h2"), card([
            row("Swipe length", "How far your hand must travel (percent of the picture width).",
                slider_control(10, 40, 22, lambda v: f"{v} %", lambda v: setattr(e, "swipe_dist", v / 100))),
            row("Shakes for a wave", "Direction changes needed before it counts as a wave.",
                slider_control(2, 6, 3, lambda v: str(v), lambda v: setattr(e, "wave_rev", v)))]),
            label("Window drag (fist)", "h2"), card([
            row("Smoothness", "Higher = steadier window that ignores hand shake, but follows a little slower.",
                slider_control(1, 10, 8, lambda v: str(v), self.set_smooth))]))

    def system_page(self):
        def tool_row(title, names, pkg):
            found = next((n for n in names if shutil.which(n)), None)
            l = label(f"Found: {found}" if found else f"Missing - sudo apt install {pkg}", "good" if found else "bad")
            return row(title, None, l)
        plat = QGuiApplication.platformName()
        ok = plat != "wayland"
        mode = label("X11 mode: the fist can move this window" if ok else "Wayland: windows can't move themselves", "good" if ok else "bad")
        sp = QSpinBox(); sp.setRange(0, 9); sp.valueChanged.connect(self.set_cam)
        q = SplitButton(["Low", "Medium", "High"], self.size_i); q.currentIndexChanged.connect(self.set_quality)
        return page(*intro("System", "What this computer can and cannot do."), label("Camera", "h2"), card([row("Camera quality", "Low 640x360 is fastest, Medium 960x540, High 1280x720 is sharpest. Lower quality gives more frames per second.", q),
                          row("Camera number", "Try 1 if the wrong camera opens.", sp)]),
                    label("Window", "h2"),
                    card([row("Display mode", None if ok else "For the fist gesture install:  sudo apt install libxcb-cursor0  and restart the app (it then starts in X11 mode by itself)", mode)]),
                    label("Tools on this computer", "h2"),
                    card([tool_row("Volume", ("wpctl", "pactl", "amixer"), "pipewire-bin or pulseaudio-utils"),
                          tool_row("Brightness", ("brightnessctl", "xbacklight"), "brightnessctl"),
                          tool_row("Music control", ("playerctl",), "playerctl"),
                          tool_row("Keys and zoom", ("xdotool", "wtype"), "xdotool"),
                          row("Keys on Wayland (uinput)", "Needed for swipe tabs / screens and zoom on GNOME Wayland. One-time: sh setup_uinput.sh",
                              label(ga.uinput_status()[1], "good" if ga.uinput_status()[0] else "bad")),
                          tool_row("Voice replies (speech)", ("espeak-ng", "espeak", "spd-say"), "espeak-ng"),
                          row("Microphone library", None, label("Ready" if vc.mic_ready()[0] else vc.mic_ready()[1], "good" if vc.mic_ready()[0] else "bad"))]))

    # ---------- camera control ----------
    def toggle_cam(self, on):
        if self.worker: self.worker.stop(); self.worker = None
        if on:
            self.video.set_msg("Starting camera...")
            self.worker = Worker(self.eng, self.cam, self.sizes[self.size_i]); self.worker.frame.connect(self.video.set_image)
            self.worker.error.connect(self.cam_error); self.worker.fist.connect(self.on_fist); self.worker.start()
        else: self.video.set_msg("Camera is off")
    def cam_error(self, m): self.video.set_msg(m); self.cam_sw.blockSignals(True); self.cam_sw.setChecked(False); self.cam_sw.blockSignals(False)
    def set_quality(self, i):
        self.size_i = i
        if self.cam_sw.isChecked(): self.toggle_cam(True)
    def set_cam(self, n):
        self.cam = n
        if self.cam_sw.isChecked(): self.toggle_cam(True)
    def refresh(self):
        e = self.eng
        self.st_g.setText(e.status_text())
        want = 1 if e.mode == "paint" else 0
        if self.mode_cb.currentIndex() != want:
            self.mode_cb.blockSignals(True); self.mode_cb.setCurrentIndex(want); self.mode_cb.blockSignals(False)
        if self.brush_sl.value() != e.brush:
            self.brush_sl.blockSignals(True); self.brush_sl.setValue(e.brush); self.brush_sl.blockSignals(False)
            self.brush_lb.setText(f"{e.brush} px")
        if hasattr(self, "ai_usage"):
            self.ai_usage.setText(f"{ai_helper.ASSISTANT.requests} request(s). {ai_helper.ASSISTANT.last_status}"); self.ai_last.setText(f"“{ai_helper.ASSISTANT.last_sent}”" if ai_helper.ASSISTANT.last_sent else "Nothing yet")
        self.st_f.setText(f"{e.fps:.0f} frames per second"); self.st_h.setText(f"{e.nh} hand(s), light {e.bright}/255")
        if not self.cam_sw.isChecked(): self.hello.setText("Camera is off. Flip the Camera switch below to begin.")
        elif not e.armed: self.hello.setText("Paused. Turn Gesture actions back on to use your hands.")
        elif e.mode == "paint": self.hello.setText("Paint mode: point with one finger to draw")
        elif e.nh == 0: self.hello.setText("Show your hand to the camera")
        else: self.hello.setText(f"I can see {'your hand' if e.nh == 1 else 'both hands'}. Try a gesture!")
    def closeEvent(self, ev):
        self.voice.stop(wait=True)
        if self.worker: self.worker.stop()
        super().closeEvent(ev)

if __name__ == "__main__":
    if (sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
            and "QT_QPA_PLATFORM" not in os.environ and ctypes.util.find_library("xcb-cursor")):
        os.environ["QT_QPA_PLATFORM"] = "xcb"        # Wayland windows cannot move themselves; X11 mode lets the fist drag work
    app = QApplication(sys.argv); app.setStyleSheet(STYLE)
    w = Window(); w.show(); sys.exit(app.exec())
