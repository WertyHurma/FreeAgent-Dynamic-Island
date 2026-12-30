"""Non-activating keyboard status island for Windows."""
import ctypes
from PyQt6.QtCore import Qt, QTimer, QEasingCurve, QVariantAnimation, QPropertyAnimation
from PyQt6.QtWidgets import QLabel

user = ctypes.windll.user32


class KeyboardPill(QLabel):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus |
                         Qt.WindowType.WindowTransparentForInput)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caps = self.layout_id = None
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.finished.connect(self.finish)
        self.pop = QVariantAnimation(self)
        self.pop.setDuration(260)
        self.pop.setStartValue(.85)
        self.pop.setEndValue(1.)
        self.pop.setEasingCurve(QEasingCurve.Type.OutBack)
        self.pop.valueChanged.connect(self.place)
        self.expire = QTimer(self)
        self.expire.setSingleShot(True)
        self.expire.timeout.connect(self.dismiss)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.check)
        self.poll.start(120)

    def check(self):
        caps = bool(user.GetKeyState(0x14) & 1)
        hwnd = user.GetForegroundWindow()
        thread = user.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
        layout = user.GetKeyboardLayout(thread) & 65535 if thread else 0
        if self.caps is not None and caps != self.caps:
            self.notice("⇪   Caps Lock   " + ("Вкл" if caps else "Выкл"), caps)
        elif layout and self.layout_id and layout != self.layout_id:
            buf = ctypes.create_unicode_buffer(96)
            def locale(kind):
                return buf.value if ctypes.windll.kernel32.GetLocaleInfoW(layout, kind, buf, len(buf)) else ""
            code = locale(0x59).upper() or f"{layout:04X}"
            self.notice(f"{code}   ·   {locale(4).capitalize() or 'Клавиатура'}")
        self.caps = caps
        self.layout_id = layout or self.layout_id
        if self.isVisible():
            if self.owner.isHidden():
                self.hide()
            else:
                self.place(self.pop.currentValue() or 1.)

    def notice(self, text, enabled=False):
        if self.owner.isHidden() or self.owner.sound_page.until:
            return
        color = "#FFAD49" if enabled else self.owner.settings.accent
        self.color = color
        self.setStyleSheet("font:600 12px 'Segoe UI';")
        self.setText(text)
        self.full_width = self.fontMetrics().horizontalAdvance(text) + 32
        self.fade.stop()
        self.pop.stop()
        self.place(.85)
        self.setWindowOpacity(0.)
        self.show()
        self.fade.setDuration(140)
        self.fade.setStartValue(0.)
        self.fade.setEndValue(1.)
        self.fade.start()
        self.pop.start()
        self.expire.start(1300)

    def place(self, fraction):
        r = self.owner.frameGeometry()
        width = round(self.full_width * fraction)
        screen = self.owner.screen().availableGeometry()
        if self.owner._expanded or r.right()+width+12 > screen.right():
            x, y = r.center().x()-width//2, r.bottom()+8
            if y+34 > screen.bottom():
                y = r.top()-42
        else:
            x, y = r.right()+9, r.center().y()-16
        self.setGeometry(x, max(y, screen.top()), width, 34)

    def paintEvent(self, event):
        from PyQt6.QtGui import QPainter, QColor, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(1,1,-1,-1)
        edge = QColor(self.color)
        edge.setAlpha(110)
        p.setPen(QPen(edge, 1))
        p.setBrush(QColor("#08090C"))
        p.drawRoundedRect(r, 16, 16)
        p.setPen(QColor("#F6F7FF"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()

    def dismiss(self):
        self.fade.stop()
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setDuration(220)
        self.fade.setEndValue(0.)
        self.fade.start()

    def finish(self):
        if self.fade.endValue() == 0.:
            self.hide()
