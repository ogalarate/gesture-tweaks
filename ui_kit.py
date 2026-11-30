"""
Friendly look for Gesture Tweaks, plus the animated widgets:
  - Switch         : the on/off toggle
  - SplitButton    : a pill that springs open into a few choices (replaces small drop-down boxes)
  - GestureTile    : a colourful card for one gesture (hover lift, On/Off pill)
  - GestureOverlay : the card that grows into a detail panel when you tap a tile
"""
from PySide6.QtCore import (Qt, Signal, QRectF, QPointF, QPoint, QRect, QVariantAnimation, QPropertyAnimation,
                            QEasingCurve, QParallelAnimationGroup, QSequentialAnimationGroup, QPauseAnimation)
import numpy as np
from PySide6.QtGui import (QPainter, QColor, QFont, QFontMetrics, QPainterPath, QLinearGradient, QRadialGradient, QPen,
                           QImage, QPixmap, QIcon)
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QAbstractButton,
                               QGraphicsOpacityEffect, QSizePolicy, QGridLayout)

# ------------------------------------------------------------------ palette: three colours, white text, tints of black + lavender
def _mixhex(c1, c2, t):
    a, b = QColor(c1), QColor(c2)
    return QColor(*(int(round(x + (y - x) * t)) for x, y in ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue())))).name()

BG, SIDE, SURFACE, SURFACE2, LINE = "#1c1c22", "#18181e", "#25252d", "#2e2e38", "#3a3a46"    # charcoal, sidebar, cards, fields, borders
LAV, ORANGE, WHITE = "#7022FC", "#FD8F32", "#F2F2F6"                                             # purple accent, warning orange, text
BLACK = BG                                       # older code imports this name; it now means the charcoal base
C = dict(bg=BG, side=SIDE, card=SURFACE, card2=SURFACE2, line=LINE, pill=SURFACE2, pill_hi="#3a3a46",
         off="#4a4a57", off_hi="#5a5a68", text=WHITE, muted="#a4a4b3", faint="#8a8a99",
         lav=LAV, lav_hi=_mixhex(LAV, "#ffffff", .30), lav_hover="#7d3dff", lav_tint=_mixhex(BG, LAV, .24),
         lav_lo=_mixhex(LAV, BG, .45), accent=LAV, accent_hi="#7d3dff", on_accent="#ffffff",
         good=_mixhex(LAV, "#ffffff", .45), warn=ORANGE, lav_text="#c3adff")   # light purple for text on dark surfaces (7.8:1 on cards)
FAMILY = ["Inter", "Cantarell", "Noto Sans", "DejaVu Sans"]

_STYLE = """
* { font-family: "Inter", "Cantarell", "Noto Sans", "DejaVu Sans", sans-serif; color: @text; font-size: 14px; }
QMainWindow, #root, #headerR { background: @bg; }
#sidebar, #headerL { background: @side; }
#sidebar { border-right: 1px solid #25252d; }
#title { font-weight: 700; font-size: 15px; }
QPushButton#tool { background: transparent; border: 2px solid transparent; font-size: 17px; padding: 2px 8px; border-radius: 10px; }
QPushButton#tool:hover { background: @card2; }
QPushButton#btn, QPushButton#primary { border: 2px solid transparent; border-radius: 18px; min-height: 36px; padding: 0 18px; font-weight: 600; }
QPushButton#btn { background: @pill; }
QPushButton#btn:hover { background: @pill_hi; }
QPushButton#primary { background: @accent; color: #ffffff; font-weight: 700; }
QPushButton#primary:hover { background: @accent_hi; }
QPushButton#tool:focus, QPushButton#btn:focus, QPushButton#primary:focus { border: 2px solid @lav_hi; }
QListWidget { background: transparent; border: none; outline: none; padding: 10px; }
QListWidget::item { padding: 11px 14px; margin: 2px 0; border-radius: 12px; color: @muted; font-weight: 600; }
QListWidget::item:hover:!selected { background: @card; color: @text; }
QListWidget::item:selected { background: @lav_tint; color: @text; }
QScrollArea { border: none; background: transparent; }
#page { background: transparent; }
#hero { font-weight: 800; font-size: 24px; margin-top: 4px; }
#h2 { font-weight: 700; font-size: 15px; margin-top: 22px; margin-bottom: 2px; }
#sub { color: @muted; font-size: 13px; }
#card { background: @card; border-radius: 16px; border: 1px solid @line; }
#cardQuiet { background: transparent; border-radius: 16px; border: 1px solid @line; }
#sep { background: @line; max-height: 1px; min-height: 1px; }
#good { color: @lav_text; } #bad { color: @warn; }
QComboBox { background: @pill; border: 2px solid transparent; border-radius: 16px; padding: 7px 16px; min-width: 170px; font-weight: 600; }
QComboBox:focus { border: 2px solid @lav_hi; }
QComboBox QAbstractItemView { background: @card2; border: 1px solid @line; selection-background-color: @lav; selection-color: #ffffff; }
QLineEdit { background: @bg; border: 1px solid @line; border-radius: 13px; padding: 8px 12px; min-width: 150px; }
QLineEdit:focus { border: 1px solid @lav_hi; }
QSpinBox { background: @pill; border: none; border-radius: 13px; padding: 8px 12px; min-width: 70px; }
QProgressBar { background: @line; border: none; border-radius: 4px; min-height: 8px; max-height: 8px; min-width: 200px; }
QProgressBar::chunk { background: @lav; border-radius: 4px; }
QSlider::groove:horizontal { height: 6px; background: @off; border-radius: 3px; }
QSlider::sub-page:horizontal { background: @lav; border-radius: 3px; }
QSlider::handle:horizontal { background: #ffffff; width: 20px; height: 20px; margin: -7px 0; border-radius: 10px; }
QSlider:focus { outline: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @line; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: @off_hi; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; height: 0; }
QMenu { background: @card2; border: 1px solid @line; padding: 6px; border-radius: 12px; } QMenu::item { padding: 8px 20px; border-radius: 8px; }
QMenu::item:selected { background: @lav; color: #ffffff; }
QFrame#tile { background: @card; border: 1px solid @line; border-radius: 16px; }
QFrame#tile:hover { background: @card2; border: 1px solid #4a4a58; }
QFrame#tile[active="true"] { border: 1px solid @lav_lo; }
QFrame#tile[active="true"]:hover { border: 1px solid @lav; }
QFrame#tile:focus { border: 2px solid @lav_hi; }
QLabel#badge { background: @card2; border-radius: 12px; }
QLabel#badge[active="true"] { background: @lav_tint; }
QLabel#tileTitle { font-size: 16px; font-weight: 700; }
QLabel#tileSub { color: @muted; font-size: 13px; }
QLabel#tileStatus { color: @muted; font-size: 12px; font-weight: 600; }
QFrame#tile[active="true"] QLabel#tileStatus { color: @lav_text; }
#expPanel { background: @card; border: 1px solid @line; border-radius: 22px; }
#expSub { color: @lav_text; font-weight: 700; font-size: 12px; }
#expTitle { font-size: 28px; font-weight: 800; }
#expHead { color: @muted; font-weight: 700; font-size: 12px; }
#expText { font-size: 15px; color: @text; }
QPushButton#closeBtn { background: rgba(28,28,34,0.7); border: none; border-radius: 17px; min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; font-size: 14px; }
QPushButton#closeBtn:hover { background: rgba(28,28,34,0.95); }
"""
STYLE = _STYLE
for _k in sorted(C, key=len, reverse=True): STYLE = STYLE.replace("@" + _k, C[_k])


def _font(px=14, weight=QFont.DemiBold):
    f = QFont(); f.setFamilies(FAMILY); f.setPixelSize(px); f.setWeight(weight); return f


# ================================================================== Switch
def _mix(c1, c2, t):
    """Blend two colours: t = 0 gives c1, t = 1 gives c2."""
    a, b = QColor(c1), QColor(c2); t = max(0.0, min(1.0, t))
    return QColor(*(int(x + (y - x) * t) for x, y in ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue()), (a.alpha(), b.alpha()))))


class Switch(QAbstractButton):
    """On/off toggle. Glides between states; lightens on hover; shows a purple ring when focused with the keyboard."""
    W, H = 48, 28

    def __init__(self, on=False):
        super().__init__(); self.setCheckable(True); self.setChecked(on)
        self.setFixedSize(self.W, self.H); self.setCursor(Qt.PointingHandCursor); self.setFocusPolicy(Qt.StrongFocus)
        self.p = 1.0 if on else 0.0; self._target = self.p; self.press = 0.0; self.hov = False
        self.a_move = QVariantAnimation(self); self.a_move.setDuration(260); self.a_move.setEasingCurve(QEasingCurve.OutCubic)
        self.a_move.valueChanged.connect(self._set_p)
        self.a_press = QVariantAnimation(self); self.a_press.setDuration(140); self.a_press.setEasingCurve(QEasingCurve.OutCubic)
        self.a_press.valueChanged.connect(self._set_press)

    def _set_p(self, v): self.p = float(v); self.update()
    def _set_press(self, v): self.press = float(v); self.update()
    @staticmethod
    def _go(anim, cur, to): anim.stop(); anim.setStartValue(float(cur)); anim.setEndValue(float(to)); anim.start()

    def showEvent(self, e):
        self.a_move.stop(); self.p = self._target = 1.0 if self.isChecked() else 0.0; super().showEvent(e)
    def enterEvent(self, e): self.hov = True; self.update(); super().enterEvent(e)
    def leaveEvent(self, e):
        self.hov = False
        if self.press > 0: self._go(self.a_press, self.press, 0)
        self.update(); super().leaveEvent(e)
    def focusInEvent(self, e): self.update(); super().focusInEvent(e)
    def focusOutEvent(self, e): self.update(); super().focusOutEvent(e)
    def mousePressEvent(self, e): self._go(self.a_press, self.press, 1); super().mousePressEvent(e)
    def mouseReleaseEvent(self, e): self._go(self.a_press, self.press, 0); super().mouseReleaseEvent(e)

    def paintEvent(self, _):
        want = 1.0 if self.isChecked() else 0.0
        if want != self._target: self._target = want; self._go(self.a_move, self.p, want)
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
        off = C["off_hi"] if self.hov else C["off"]
        p.setBrush(_mix(off, WHITE, self.p)); p.drawRoundedRect(QRectF(0, 0, self.W, self.H), self.H / 2, self.H / 2)
        kw = 22 + 6 * self.press; x = 3 + self.p * ((self.W - 3 - kw) - 3)
        p.setBrush(QColor(0, 0, 0, 45)); p.drawRoundedRect(QRectF(x, 4.2, kw, 22), 11, 11)
        p.setBrush(_mix("#ffffff", BG, min(1.0, self.p * 2))); p.drawRoundedRect(QRectF(x, 3, kw, 22), 11, 11)
        if self.hasFocus():                                             # keyboard focus ring
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(C["lav_hi"]), 2))
            p.drawRoundedRect(QRectF(-3, -3, self.W + 6, self.H + 6), (self.H + 6) / 2, (self.H + 6) / 2)


# ================================================================== SplitButton
class SplitButton(QWidget):
    """One pill. Tap it and it springs open into the choices, with a back arrow. Same API as a small QComboBox."""
    currentIndexChanged = Signal(int)
    H, GAP, PADX, MARG = 44, 8, 22, 6

    def __init__(self, options, index=0, parent=None):
        super().__init__(parent)
        self.options = list(options); self.idx = max(0, min(index, len(self.options) - 1))
        self.t = 0.0; self._open = False; self.hover = None; self.down = None
        self.fnt = _font(14, QFont.DemiBold)
        self.setMouseTracking(True); self.setCursor(Qt.PointingHandCursor); self.setFocusPolicy(Qt.StrongFocus)
        self.anim = QVariantAnimation(self); self.anim.setDuration(650); self.anim.valueChanged.connect(self._tick)
        fm = QFontMetrics(self.fnt); tw = [fm.horizontalAdvance(o) for o in self.options]
        self.main_w = max(tw) + 2 * self.PADX + 22
        self.opt_w = [w + 2 * self.PADX for w in tw]
        self.row_w = self.H + sum(self.opt_w) + self.GAP * len(self.options)
        self.setFixedSize(int(max(self.row_w, self.main_w) + 2 * self.MARG), self.H + 2 * self.MARG)

    # -- combo-like API --
    def currentIndex(self): return self.idx
    def setCurrentIndex(self, i):
        i = max(0, min(int(i), len(self.options) - 1))
        if i != self.idx: self.idx = i; self.update(); self.currentIndexChanged.emit(i)
    def isOpen(self): return self._open

    # -- open / close with a spring --
    def _go(self, to, bounce=2.0):
        self._open = bool(to); self.anim.stop(); self.anim.setStartValue(float(self.t)); self.anim.setEndValue(float(to))
        c = QEasingCurve(QEasingCurve.OutBack); c.setOvershoot(bounce); self.anim.setEasingCurve(c); self.anim.start()
    def open(self): self._go(1)
    def close_(self): self._go(0)
    def _tick(self, v): self.t = float(v); self.update()

    def _rects(self):
        M, H, W = self.MARG, self.H, self.width()
        main = QRectF(W - M - self.main_w, M, self.main_w, H)
        x0 = W - M - self.row_w; back = QRectF(x0, M, H, H); rs = []; x = x0 + H
        for w in self.opt_w: x += self.GAP; rs.append(QRectF(x, M, w, H)); x += w
        return main, back, rs

    def _hit(self, pos):
        main, back, rs = self._rects(); pos = QPointF(pos)
        if self.t < .35: return "main" if main.contains(pos) else None
        if self.t > .6:
            if back.contains(pos): return "back"
            for i, r in enumerate(rs):
                if r.contains(pos): return i
        return None

    def _pill(self, p, r, text, hover=False, down=False, selected=False, chevron=False):
        p.save()
        if down: c = r.center(); p.translate(c); p.scale(1.06, 1.06); p.translate(-c)
        bg = C["lav"] if selected else (C["pill_hi"] if hover else C["pill"])
        p.setPen(Qt.NoPen); p.setBrush(QColor(bg)); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QColor("#ffffff" if selected else C["text"]))
        p.drawText(r.adjusted(0, 0, -(22 if chevron else 0), 0), Qt.AlignCenter, text)
        if chevron:
            p.setPen(QPen(QColor(C["muted"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); cx, cy = r.right() - 24, r.center().y()
            p.drawPolyline([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2)])
        p.restore()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.TextAntialiasing); p.setFont(self.fnt)
        main, back, rs = self._rects(); t = self.t; cx, cy = main.center().x(), main.center().y()
        mo = max(0.0, min(1.0, 1 - t * 1.5))                       # main pill stretches and vanishes
        if mo > .01:
            p.save(); p.setOpacity(mo); p.translate(cx, cy); p.scale(1 + .5 * max(0, t), 1 - .1 * max(0, t)); p.translate(-cx, -cy)
            self._pill(p, main, self.options[self.idx], self.hover == "main", self.down == "main", chevron=True); p.restore()
        ro = max(0.0, min(1.0, t * 1.6 - .1))
        if ro > .01:                                               # the row grows out of the main pill
            p.save(); p.setOpacity(ro); p.translate(cx, cy); p.scale(max(.05, .2 + .8 * t), .9 + .1 * max(0.0, min(t, 1.2))); p.translate(-cx, -cy)
            self._pill(p, back, "", self.hover == "back", self.down == "back")
            c = back.center(); p.setPen(QPen(QColor(C["text"]), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(c.x() + 3, c.y() - 6), QPointF(c.x() - 3, c.y()), QPointF(c.x() + 3, c.y() + 6)])
            for i, r in enumerate(rs): self._pill(p, r, self.options[i], self.hover == i, self.down == i, selected=(i == self.idx))
            p.restore()

    # -- mouse / keyboard --
    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self.hover: self.hover = h; self.update()
        self.setCursor(Qt.PointingHandCursor if h is not None else Qt.ArrowCursor)
    def leaveEvent(self, _): self.hover = None; self.update()
    def mousePressEvent(self, e): self.down = self._hit(e.position()); self.update()
    def mouseReleaseEvent(self, e):
        h = self._hit(e.position()); d = self.down; self.down = None
        if h is not None and h == d: self._act(h)
        self.update()
    def _act(self, h):
        if h == "main": self.open()
        elif h == "back": self.close_()
        else: self.setCurrentIndex(h); self.close_()
    def focusOutEvent(self, e):
        if self._open: self.close_()
        super().focusOutEvent(e)
    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not self._open: self.open()
        elif k == Qt.Key_Escape and self._open: self.close_()
        elif self._open and k in (Qt.Key_Left, Qt.Key_Right):
            self.setCurrentIndex(self.idx + (1 if k == Qt.Key_Right else -1))
        elif self._open and k in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter): self.close_()
        else: super().keyPressEvent(e)


# ================================================================== gesture cards
GINFO = {
 "ILY": dict(emoji="🤟", title="ILY sign", sub="Opens YouTube",
             what="Opens YouTube in your browser, so your favourite videos are one gesture away.",
             how="Raise your thumb, index finger and little finger. Fold the other two fingers down. Hold the pose for about 0.7 seconds.",
             tip="Triggered it by accident? Switch this card off with the On / Off pill."),
 "THUMB_UP": dict(emoji="👍", title="Thumbs up", sub="Brightness up",
             what="Makes your screen brighter. Keep holding the pose to keep raising it.",
             how="Make a fist and point your thumb straight up.", tip="Hold it a little longer for bigger steps."),
 "THUMB_DOWN": dict(emoji="👎", title="Thumbs down", sub="Brightness down",
             what="Dims your screen. Keep holding the pose to keep lowering it.",
             how="Make a fist and point your thumb straight down.", tip="Handy for late-night use."),
 "POINT_UP": dict(emoji="👆", title="Point up", sub="Volume up",
             what="Raises the volume. Keep holding the pose to keep raising it.",
             how="Raise your index finger and fold the others.", tip="Keep your hand inside the camera view, with good light."),
 "POINT_DOWN": dict(emoji="👇", title="Point down", sub="Volume down",
             what="Lowers the volume. Keep holding the pose to keep lowering it.",
             how="Point your index finger down and fold the others.", tip="Hold it until the volume is where you like it."),
 "PEACE": dict(emoji="✌️", title="Peace sign", sub="Opens a terminal",
             what="Opens a terminal window.", how="Raise your index and middle fingers in a V. Hold for about 0.7 seconds.",
             tip="Turn it off if you never use the terminal."),
 "FIST": dict(emoji="✊", title="Fist", sub="Moves this window",
             what="The Gesture Tweaks window follows your hand while you hold a fist.",
             how="Close your hand into a steady fist and move it. The window glides after it.",
             tip="Needs X11 mode on Linux. The System page tells you if it is ready."),
 "WAVE": dict(emoji="👋", title="Wave", sub="Says hello",
             what="Shows a friendly hello message.", how="Open your palm and shake it from side to side.",
             tip="A quick flick sideways is a swipe instead. A wave goes back and forth."),
 "SWIPE": dict(emoji="👉", title="Swipe", sub="Next / previous tab",
             what="Jumps to the next or previous item, depending on what you chose on the Actions page.",
             how="Open your palm and flick it quickly left or right.", tip="Pick tracks, tabs or screens on the Actions page."),
 "MODE": dict(emoji="🙏", title="Two fists", sub="Switch mode",
             what="Switches between Control mode and Paint mode.", how="Hold both fists up for 1 second.",
             tip="You can also switch on the Camera page."),
 "ZOOM": dict(emoji="🙌", title="Two palms", sub="Zoom the live view",
             what="Zooms the live camera view, like pinch-zoom on a phone.",
             how="Show both palms. Spread them apart to zoom in, bring them together to zoom out.", tip="Reset the zoom on the Camera page."),
}
ONE_HAND = ["ILY", "THUMB_UP", "THUMB_DOWN", "POINT_UP", "POINT_DOWN", "PEACE", "FIST"]
MOTION = ["WAVE", "SWIPE", "MODE", "ZOOM"]


GLOW = {"ILY": (1.0, 1.02), "THUMB_UP": (1.06, 0.30), "THUMB_DOWN": (0.95, -0.02), "POINT_UP": (0.80, 1.10), "POINT_DOWN": (1.10, 0.70),
        "PEACE": (0.70, -0.10), "FIST": (1.05, 1.05), "WAVE": (1.06, 0.55), "SWIPE": (0.90, 1.06), "MODE": (1.0, 0.0), "ZOOM": (0.72, 1.10)}


def _card_bg(p, r, key, on):
    """on: black fading into lavender, with a soft orange glow in one corner (like the brand reference). off: calm dark."""
    g = QLinearGradient(r.bottomLeft(), r.topRight())
    if not on:
        g.setColorAt(0, QColor(C["card"])); g.setColorAt(1, QColor(C["card2"])); p.fillRect(r, g); return
    g.setColorAt(0, QColor(C["bg"])); g.setColorAt(.5, QColor(_mixhex(BLACK, LAV, .38))); g.setColorAt(1, QColor(_mixhex(BLACK, LAV, .88)))
    p.fillRect(r, g)
    ax, ay = GLOW.get(key, (1.0, 1.0)); rg = QRadialGradient(QPointF(r.left() + r.width() * ax, r.top() + r.height() * ay), r.width() * .85)
    o = QColor(C["accent"]); o.setAlpha(245); rg.setColorAt(0, o); o.setAlpha(150); rg.setColorAt(.30, o); o.setAlpha(40); rg.setColorAt(.65, o); o.setAlpha(0); rg.setColorAt(1, o); p.fillRect(r, rg)


_DUO = {}
def duotone(emoji, px, dpr=2):
    """The emoji redrawn in white and lavender only, so no stray yellow or green breaks the palette."""
    k = (emoji, px)
    if k in _DUO: return _DUO[k]
    n = int(px * dpr); img = QImage(n, n, QImage.Format_ARGB32); img.fill(Qt.transparent)
    q = QPainter(img); q.setRenderHint(QPainter.TextAntialiasing); q.setFont(_font(int(n * .78), QFont.Normal))
    q.drawText(QRectF(0, 0, n, n), Qt.AlignCenter, emoji); q.end()
    arr = np.frombuffer(img.constBits(), np.uint8).reshape(n, img.bytesPerLine() // 4, 4)[:, :n].astype(np.float32)      # B G R A
    lum = (arr[..., 0] * .114 + arr[..., 1] * .587 + arr[..., 2] * .299) / 255.0
    t = (np.clip((lum - .10) / .80, 0, 1) ** .85)[..., None]
    lo, hi = QColor(_mixhex(BLACK, LAV, .62)), QColor(WHITE)       # dark lavender shadows keep the details (a camera lens, finger edges)
    lo, hi = np.array([lo.blue(), lo.green(), lo.red()], np.float32), np.array([hi.blue(), hi.green(), hi.red()], np.float32)
    out = np.ascontiguousarray(np.dstack([lo + (hi - lo) * t, arr[..., 3:4]]).astype(np.uint8))
    res = QImage(out.data, n, n, n * 4, QImage.Format_ARGB32).copy(); res.setDevicePixelRatio(dpr)
    _DUO[k] = QPixmap.fromImage(res); return _DUO[k]

def nav_icon(emoji, px=22): return QIcon(duotone(emoji, px))


class GestureTile(QFrame):
    """One gesture as a flat, fixed-size card: icon, name, what it does, and an On/Off switch.
    Click (or Enter / Space when focused) opens the detail panel. The switch is a real control, so it is keyboard-reachable."""
    clicked = Signal(str); toggled = Signal(str, bool)
    H = 124

    def __init__(self, key, info, enabled=True):
        super().__init__(); self.setObjectName("tile")
        self.key, self.info, self.enabled, self.sub = key, info, bool(enabled), info["sub"]
        self.setFixedHeight(self.H); self.setMinimumWidth(190); self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus); self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(info["title"]); self.setAccessibleDescription(f'{info["sub"]}. Press Enter for details.')
        self.setToolTip(f'{info["title"]}: {info["sub"]}. Click for details.')
        v = QVBoxLayout(self); v.setContentsMargins(16, 14, 16, 14); v.setSpacing(6)
        top = QHBoxLayout(); top.setSpacing(10)
        self.badge = QLabel(); self.badge.setObjectName("badge"); self.badge.setFixedSize(40, 40); self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setPixmap(duotone(info["emoji"], 22))
        self.status = QLabel(); self.status.setObjectName("tileStatus")
        self.sw = Switch(self.enabled); self.sw.setAccessibleName(f'Enable {info["title"]}')
        self.sw.setToolTip(f'Turn {info["title"]} on or off'); self.sw.toggled.connect(self._switched)
        top.addWidget(self.badge); top.addStretch(1); top.addWidget(self.status); top.addWidget(self.sw)
        self.t_title = QLabel(info["title"]); self.t_title.setObjectName("tileTitle")
        self.t_sub = QLabel(self.sub); self.t_sub.setObjectName("tileSub"); self.t_sub.setWordWrap(True)
        for w in (self.badge, self.status, self.t_title, self.t_sub): w.setAttribute(Qt.WA_TransparentForMouseEvents)   # hover and clicks stay on the card
        v.addLayout(top); v.addStretch(1); v.addWidget(self.t_title); v.addWidget(self.t_sub)
        self._style()

    def _style(self):
        for w in (self, self.badge):
            w.setProperty("active", self.enabled); w.style().unpolish(w); w.style().polish(w)
        self.status.setText("On" if self.enabled else "Off"); self.update()

    def _switched(self, on): self.set_enabled(on); self.toggled.emit(self.key, on)
    def set_enabled(self, on):
        self.enabled = bool(on)
        if self.sw.isChecked() != self.enabled:
            self.sw.blockSignals(True); self.sw.setChecked(self.enabled); self.sw.blockSignals(False)
        self._style()
    def set_sub(self, s): self.sub = s; self.t_sub.setText(s); self.setToolTip(f'{self.info["title"]}: {s}. Click for details.')

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()): self.clicked.emit(self.key)
        super().mouseReleaseEvent(e)
    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space): self.clicked.emit(self.key)
        else: super().keyPressEvent(e)


class FlowGrid(QWidget):
    """Lays out equal-size tiles in 3 columns on wide windows, 2 on medium, 1 on narrow."""
    def __init__(self, tiles, gap=12):
        super().__init__(); self.tiles = list(tiles); self.cols = 0
        self.grid = QGridLayout(self); self.grid.setContentsMargins(0, 0, 0, 0); self.grid.setSpacing(gap)
        self._reflow(3)
    @staticmethod
    def _want(w): return 3 if w >= 640 else (2 if w >= 400 else 1)
    def resizeEvent(self, e):
        super().resizeEvent(e); c = self._want(self.width())
        if c != self.cols: self._reflow(c)
    def _reflow(self, cols):
        for t in self.tiles: self.grid.removeWidget(t)
        for c in range(max(self.cols, cols) + 1): self.grid.setColumnStretch(c, 0)
        for i, t in enumerate(self.tiles): self.grid.addWidget(t, i // cols, i % cols)
        for c in range(cols): self.grid.setColumnStretch(c, 1)
        self.cols = cols


class _Art(QWidget):
    def __init__(self):
        super().__init__(); self.info = None; self.key = ""; self.on = True; self.en = 1.0
        self.anim = QVariantAnimation(self); self.anim.setDuration(260); self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(lambda v: (setattr(self, "en", float(v)), self.update()))
    def snap(self, on): self.anim.stop(); self.on = on; self.en = 1.0 if on else 0.0; self.update()
    def set_on(self, on): self.on = on; self.anim.stop(); self.anim.setStartValue(self.en); self.anim.setEndValue(1.0 if on else 0.0); self.anim.start()
    def paintEvent(self, _):
        if not self.info: return
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); r = QRectF(self.rect())
        path = QPainterPath(); path.addRoundedRect(r.adjusted(0, 0, 40, 0), 25, 25); p.setClipPath(path)   # only the left corners are round
        _card_bg(p, r, self.key, False); p.setOpacity(self.en); _card_bg(p, r, self.key, True); p.setOpacity(.45 + .55 * self.en)
        px = int(min(r.width(), r.height()) * .46); p.drawPixmap(QPointF(r.center().x() - px / 2, r.center().y() - px / 2), duotone(self.info["emoji"], px))


class _Panel(QFrame):
    def __init__(self, parent): super().__init__(parent); self.setObjectName("expPanel"); self.close_btn = None
    def resizeEvent(self, e):
        if self.close_btn: self.close_btn.move(self.width() - 50, 16)


class GestureOverlay(QWidget):
    """Dims the page and grows the tapped card into a detail panel (the card morphs, content fades in after)."""
    alpha_changed = Signal(float); opened = Signal(); closed = Signal()

    def __init__(self, parent):
        super().__init__(parent); self.hide(); self.setFocusPolicy(Qt.StrongFocus)
        self.a = 0.0; self.tile = None; self.state = "closed"; self.toggle_cb = None
        self.panel = _Panel(self); lay = QHBoxLayout(self.panel); lay.setContentsMargins(1, 1, 1, 1); lay.setSpacing(0)
        self.art = _Art(); lay.addWidget(self.art, 42)
        self.content = QWidget(); cl = QVBoxLayout(self.content); cl.setContentsMargins(34, 34, 34, 26); cl.setSpacing(6); lay.addWidget(self.content, 58)
        self.l_sub, self.l_title = QLabel(), QLabel(); self.l_sub.setObjectName("expSub"); self.l_title.setObjectName("expTitle")
        cl.addWidget(self.l_sub); cl.addWidget(self.l_title)
        sep = QFrame(); sep.setObjectName("sep"); cl.addSpacing(8); cl.addWidget(sep); cl.addSpacing(8)
        self.blocks = []
        for head in ("WHAT IT DOES", "HOW TO DO IT", "GOOD TO KNOW"):
            h = QLabel(head); h.setObjectName("expHead"); t = QLabel(); t.setObjectName("expText"); t.setWordWrap(True)
            cl.addWidget(h); cl.addWidget(t); cl.addSpacing(8); self.blocks.append(t)
        cl.addStretch(1)
        bar = QHBoxLayout(); self.sw = Switch(True); self.sw_label = QLabel("Enabled"); done = QPushButton("Got it"); done.setObjectName("primary")
        done.setCursor(Qt.PointingHandCursor); done.clicked.connect(self.close_panel)
        bar.addWidget(self.sw); bar.addWidget(self.sw_label); bar.addStretch(1); bar.addWidget(done); cl.addLayout(bar)
        self.sw.toggled.connect(self._sw_toggled)
        self.close_btn = QPushButton("✕", self.panel); self.close_btn.setObjectName("closeBtn"); self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_panel); self.panel.close_btn = self.close_btn
        self.fx = QGraphicsOpacityEffect(self.content); self.content.setGraphicsEffect(self.fx); self.fx.setOpacity(0)
        self.group = None

    def _sw_toggled(self, on):
        self.sw_label.setText("Enabled" if on else "Turned off"); self.art.set_on(on)
        if self.toggle_cb: self.toggle_cb(on)

    def paintEvent(self, _):
        p = QPainter(self); p.fillRect(self.rect(), QColor(8, 8, 12, int(185 * max(0.0, min(1.0, self.a)))))
    def _set_a(self, v): self.a = float(v); self.alpha_changed.emit(self.a); self.update()
    def mousePressEvent(self, e):
        if not self.panel.geometry().contains(e.position().toPoint()): self.close_panel()
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape: self.close_panel()
        else: super().keyPressEvent(e)

    def _tile_rect(self):
        if not self.tile: return QRect(self.width() // 2, self.height() // 2, 2, 2)
        top_left = self.tile.mapTo(self.parentWidget(), QPoint(0, 0)) - self.geometry().topLeft()   # the overlay sits beside the page, not above it
        return QRect(top_left, self.tile.size())
    def _target(self):
        w, h = min(800, self.width() - 60), min(440, self.height() - 60)
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h)

    def open_for(self, tile, info, enabled, toggle_cb, key=""):
        if self.state in ("opening", "open"): return
        self.tile, self.toggle_cb = tile, None
        self.art.info = info; self.art.key = key; self.art.snap(enabled)
        self.l_sub.setText(info["sub"].upper()); self.l_title.setText(info["title"])
        for t, k in zip(self.blocks, ("what", "how", "tip")): t.setText(info[k])
        self.sw.blockSignals(True); self.sw.setChecked(enabled); self.sw.blockSignals(False); self.sw_label.setText("Enabled" if enabled else "Turned off")
        self.toggle_cb = toggle_cb
        self.setGeometry(self.parentWidget().rect() if self.geometry().isEmpty() else self.geometry())
        self.show(); self.raise_(); self.setFocus(); self.fx.setOpacity(0)
        self.state = "opening"; self.panel.setGeometry(self._tile_rect()); self.panel.show(); self.opened.emit()
        g = QParallelAnimationGroup(self)
        a = QPropertyAnimation(self.panel, b"geometry"); a.setDuration(520); a.setStartValue(self._tile_rect()); a.setEndValue(self._target())
        a.setEasingCurve(QEasingCurve.OutCubic); g.addAnimation(a)
        b = QVariantAnimation(self); b.setDuration(320); b.setStartValue(0.0); b.setEndValue(1.0); b.valueChanged.connect(self._set_a); g.addAnimation(b)
        seq = QSequentialAnimationGroup(); seq.addAnimation(QPauseAnimation(200))
        c = QPropertyAnimation(self.fx, b"opacity"); c.setDuration(320); c.setStartValue(0.0); c.setEndValue(1.0); seq.addAnimation(c); g.addAnimation(seq)
        g.finished.connect(lambda: setattr(self, "state", "open")); self.group = g; g.start()

    def close_panel(self, instant=False):
        if self.state in ("closed", "closing"): return
        if self.group: self.group.stop()
        if instant: self._finish(); return
        self.state = "closing"; g = QParallelAnimationGroup(self)
        a = QPropertyAnimation(self.panel, b"geometry"); a.setDuration(380); a.setStartValue(self.panel.geometry()); a.setEndValue(self._tile_rect())
        a.setEasingCurve(QEasingCurve.InOutCubic); g.addAnimation(a)
        b = QVariantAnimation(self); b.setDuration(320); b.setStartValue(self.a); b.setEndValue(0.0); b.valueChanged.connect(self._set_a); g.addAnimation(b)
        c = QPropertyAnimation(self.fx, b"opacity"); c.setDuration(160); c.setStartValue(self.fx.opacity()); c.setEndValue(0.0); g.addAnimation(c)
        g.finished.connect(self._finish); self.group = g; g.start()

    def _finish(self):
        self.state = "closed"; self.a = 0.0; self.hide(); self.alpha_changed.emit(0.0); self.closed.emit()
