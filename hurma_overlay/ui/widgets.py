"""Reusable animated UI primitives."""

from __future__ import annotations

import math
from functools import lru_cache

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtProperty,
)
from PyQt6.QtGui import (
    QColor,
    QConicalGradient,
    QEnterEvent,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PyQt6.QtWidgets import QTabBar, QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme import (
    MUTED,
    TEXT,
    inner_gradient,
    iridescent_gradient,
    mix,
    resolve_palette,
)


def _rgba(color: QColor, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


@lru_cache(maxsize=12)
def _rounded_path(x, y, width, height, radius):
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, width, height), radius, radius)
    return path


def rounded_path(rect, radius):
    # Local coordinates only. Moving a window or changing the gradient reuses the path.
    return _rounded_path(rect.x(), rect.y(), rect.width(), rect.height(), radius)


def paint_glass(
    p: QPainter,
    rect: QRectF | QRect,
    accent: str,
    phase: float = 0.0,
    rainbow: bool = True,
    radius: float = 24.0,
    alpha: int = 234,
    glow: bool = True,
    palette: dict[str, str] | list[str] | None = None,
) -> None:
    rect = QRectF(rect)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pal = resolve_palette(accent, palette)

    bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
    bg.setColorAt(0.0, QColor(20, 22, 30, alpha))
    bg.setColorAt(0.5, QColor(14, 15, 22, min(255, alpha + 8)))
    bg.setColorAt(1.0, QColor(11, 12, 18, min(255, alpha + 12)))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawPath(rounded_path(rect, radius))

    if rainbow and glow:
        if isinstance(palette, dict) and len(palette) >= 2:
            vals = list(palette.values())
            c1, c2 = QColor(vals[0]), QColor(vals[1])
        elif isinstance(palette, list) and len(palette) >= 2:
            c1, c2 = QColor(palette[0]), QColor(palette[1])
        else:
            c1 = QColor(accent)
            c2 = QColor(accent).lighter(145)

        grad = QConicalGradient(rect.center(), phase * 360.0)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(0.5, c2)
        grad.setColorAt(1.0, c1)

        halo = QPen(grad, 7.0)
        halo.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setOpacity(0.24)
        p.setPen(halo)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(rounded_path(rect.adjusted(1, 1, -1, -1), max(1, radius - 1)))
        p.setOpacity(1.0)

        border = QPen(grad, 2.2)
        border.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

    else:
        border = QPen(QColor(accent if not rainbow else "#FFFFFF"), 1.6)
        p.setOpacity(0.45)
    p.setPen(border)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(rounded_path(rect, radius))
    p.setOpacity(1.0)
    p.restore()



class ToggleSwitch(QAbstractButton):
    """Smooth animated iOS-style toggle."""

    def __init__(self, accent: str, palette: dict[str, str] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self._palette = dict(palette) if palette else None
        self._accent = QColor(accent)
        self._progress = 0.0
        self._anim = QPropertyAnimation(self, b"progress", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._on_click)

    def _get_progress(self) -> float:
        return self._progress

    def _set_progress(self, value: float) -> None:
        self._progress = value
        self.update()

    progress = pyqtProperty(float, _get_progress, _set_progress)

    def set_accent(self, accent: str, palette: dict[str, str] | None = None) -> None:
        self._accent = QColor(accent)
        if palette is not None:
            self._palette = dict(palette)
        self.update()

    def setChecked(self, checked: bool) -> None:  # noqa: N802 (Qt API)
        super().setChecked(checked)
        self._anim.stop()
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def _on_click(self, _checked: bool = False) -> None:
        self.setChecked(self.isChecked())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(46, 26)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(46, 26)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        track = QRectF(1, 1, w - 2, h - 2)
        pal = resolve_palette(self._accent.name(), self._palette)
        off = QColor("#3A4052")
        on = QColor(pal["border_a"])
        t = max(0.0, min(1.0, self._progress))
        color = mix(off, on, t)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(track, h / 2, h / 2)

        r = (h - 6) / 2
        x = 3 + t * (w - 6 - 2 * r)
        p.setBrush(QColor("#F4F6FB"))
        p.drawEllipse(QRectF(x, 3, 2 * r, 2 * r))
        p.end()


class AnimatedBar(QWidget):
    """Minimal progress bar whose fill level animates smoothly."""

    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(6)
        self._accent = QColor(accent)
        self._value = 0.0
        self._anim = QPropertyAnimation(self, b"value", self)
        self._anim.setDuration(420)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_value(self) -> float:
        return self._value

    def _set_value(self, value: float) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        self.update()

    value = pyqtProperty(float, _get_value, _set_value)

    def set_accent(self, accent: str) -> None:
        self._accent = QColor(accent)
        self.update()

    def set_value(self, value: float | None) -> None:
        target = 0.0 if value is None else max(0.0, min(100.0, float(value)))
        self._anim.stop()
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.start()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 24))
        p.drawRoundedRect(QRectF(0, 0, self.width(), h), h / 2, h / 2)
        fill_w = self.width() * (self._value / 100.0)
        if fill_w > 1:
            c = self._accent
            if self._value > 85:
                c = QColor("#FF6B7A")
            p.setBrush(c)
            p.drawRoundedRect(QRectF(0, 0, fill_w, h), h / 2, h / 2)
        p.end()


class NavButton(QPushButton):
    """Tab button with animated hover tint and accent underline."""

    def __init__(self, text: str, accent: str, parent=None) -> None:
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent = QColor(accent)
        self._hover = 0.0
        self._anim = QPropertyAnimation(self, b"hoverLevel", self)
        self._anim.setDuration(150)
        self.setFixedHeight(36)
        self.symbol = "monitor"
        self.mode = "both"
        self.setAccessibleName(text)
        self.setToolTip(text)

    def set_mode(self, mode):
        self.mode = mode
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        caption = self.fontMetrics().horizontalAdvance(self.text())
        if self.mode == "icons":
            return QSize(52,36)
        return QSize(caption + (34 if self.mode == "both" else 23),36)

    def minimumSizeHint(self):
        return QSize(self.sizeHint().width()-6,36)

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = value
        self.update()

    hoverLevel = pyqtProperty(float, _get_hover, _set_hover)

    def set_accent(self, accent: str) -> None:
        self._accent = QColor(accent)
        self.update()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._animate_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate_to(0.0)
        super().leaveEvent(event)

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(target)
        self._anim.start()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = self.isChecked()
        from .symbols import glyph
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_rgba(self._accent, 43 + int(self._hover*15)) if checked
                   else QColor(255,255,255,int(self._hover*20)))
        p.drawRoundedRect(QRectF(self.rect()),12,12)
        if checked:
            p.setBrush(self._accent)
            p.drawRoundedRect(QRectF(self.width()/2-11, self.height()-3,22,2.4),1.2,1.2)
        ink = QColor(TEXT if checked or self._hover>.3 else "#acb2c7")
        w = 0 if self.mode=="icons" else p.fontMetrics().horizontalAdvance(self.text())
        size = 20 if self.mode=="icons" else 16
        gap = size + (5 if w else 0) if self.mode!="text" else 0
        x = (self.width()-w-gap)//2
        if gap:
            color = self._accent.lighter(125) if checked else ink
            p.drawPixmap(x,(self.height()-size)//2,glyph(self.symbol,color.name(),size))
        if w:
            p.setPen(ink)
            p.drawText(QRectF(x+gap-1,0,w+2,self.height()-1),Qt.AlignmentFlag.AlignCenter,self.text())
        if self.hasFocus() and self.focusPolicy() != Qt.FocusPolicy.NoFocus:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_rgba(self._accent,110),1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1,1,-1,-1),11,11)
        p.end()


class History(QWidget):
    """Render the most recent 36 samples with no additional polling."""
    def __init__(self, accent):
        super().__init__()
        from collections import deque
        self.values = deque(maxlen=36)
        self.accent = accent
        self.setFixedSize(102,32)

    def paintEvent(self, event):
        if len(self.values)<2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        line = QPainterPath()
        for i, value in enumerate(self.values):
            x = 1 + i*(self.width()-2)/(len(self.values)-1)
            y = self.height()-3 - max(0,min(value,100))*(self.height()-6)/100
            (line.lineTo if i else line.moveTo)(x,y)
        color = QColor(self.accent).lighter(122)
        p.setPen(QPen(color,1.6))
        p.drawPath(line)
        line.lineTo(self.width(),self.height())
        line.lineTo(0,self.height())
        gradient = QLinearGradient(0,0,0,self.height())
        gradient.setColorAt(0,_rgba(color,105))
        gradient.setColorAt(1,_rgba(color,2))
        p.fillPath(line,gradient)
        p.end()


class MetricCard(QFrame):
    """Glass card with label, big live value and animated progress bar."""

    def __init__(self, title: str, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("metricCard")
        self.setStyleSheet(
            f"""
            #metricCard {{
                background: rgba(255,255,255,0.035);
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 16px;
            }}
            """
        )
        self.setMinimumHeight(104)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 13, 16, 14)
        lay.setSpacing(7)

        row = QHBoxLayout()
        row.setSpacing(6)
        from .symbols import glyph
        self.badge = QLabel()
        self.symbol, self.tint = {"Процессор": ("cpu","#b6a6ff"), "Видеокарта": ("gpu","#77dcce"),
                                  "Оперативная память": ("ram","#8ebfff")}.get(title, ("monitor",accent))
        self.badge.setPixmap(glyph(self.symbol,self.tint,17))
        row.addWidget(self.badge)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("muted")
        self.sub_label = QLabel("")
        self.sub_label.setObjectName("muted")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        row.addWidget(self.title_label)
        row.addStretch()
        row.addWidget(self.sub_label)
        lay.addLayout(row)

        self.value_label = QLabel("—")
        self.value_label.setStyleSheet(f"color: {TEXT}; font-size: 25px; font-weight: 700;")
        values = QHBoxLayout()
        values.addWidget(self.value_label)
        values.addStretch()
        self.history = History(self.tint)
        values.addWidget(self.history)
        lay.addLayout(values)

        self.bar = AnimatedBar(accent)
        lay.addWidget(self.bar)

    def set_accent(self, accent: str) -> None:
        self.bar.set_accent(accent)

    def update_metric(self, value: float | None, suffix: str = "%", sub: str = "") -> None:
        self.value_label.setText(f"{value:.0f}{suffix}" if value is not None else "—")
        self.value_label.setStyleSheet(
            f"color: {TEXT if (value is None or value < 85) else '#FF6B7A'}; "
            "font-size: 25px; font-weight: 700;"
        )
        if value is not None:
            self.history.values.append(value)
            self.history.update()
        self.sub_label.setText(sub)
        self.bar.set_value(value)


class HoverCard(QFrame):
    """Card that gently lifts on hover using QPropertyAnimation."""

    def __init__(self, parent=None, radius: int = 16) -> None:
        super().__init__(parent)
        self._base_pos = QPointF()
        self._lift = 0.0
        self._anim = QPropertyAnimation(self, b"lift", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.radius = radius
        self._set_style(False)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def _get_lift(self) -> float:
        return self._lift

    def _set_lift(self, value: float) -> None:
        self._lift = value
        if not self.pos().isNull():
            self.move(int(self._base_pos.x()), int(self._base_pos.y() - value))
        self._set_style(value > 0.2)

    lift = pyqtProperty(float, _get_lift, _set_lift)

    def _set_style(self, hovered: bool) -> None:
        border = "rgba(255,255,255,0.18)" if hovered else "rgba(255,255,255,0.08)"
        bg = "rgba(255,255,255,0.075)" if hovered else "rgba(255,255,255,0.04)"
        self.setStyleSheet(
            f"HoverCard, #hoverCard {{ background: {bg}; border: 1px solid {border}; "
            f"border-radius: {self.radius}px; }}"
        )

    def set_geometry(self, x: int, y: int, w: int, h: int) -> None:
        self._base_pos = QPointF(x, y)
        self.setGeometry(x, y, w, h)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._base_pos = QPointF(self.x(), self.y() + self._lift)
        self._anim.stop()
        self._anim.setStartValue(self._lift)
        self._anim.setEndValue(3.0)
        self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()
        self._anim.setStartValue(self._lift)
        self._anim.setEndValue(0.0)
        self._anim.start()
        super().leaveEvent(event)


class LyricLine(QLabel):
    """Scroll static titles only. Timed lines fade in within the available width."""
    progress = None

    def __init__(self, text=""):
        super().__init__(text)
        from PyQt6.QtCore import QVariantAnimation
        from PyQt6.QtWidgets import QSizePolicy
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.timed = False
        self.fade = QVariantAnimation(self)
        self.fade.setDuration(190)
        self.fade.setStartValue(0.)
        self.fade.setEndValue(1.)
        self.fade.valueChanged.connect(lambda _: self.update())
        self.scroll = QVariantAnimation(self)
        self.scroll.setLoopCount(-1)
        self.scroll.valueChanged.connect(lambda _: self.update())

    def setText(self, text):
        text = " ".join(text.splitlines())
        if text != self.text() or self.timed != (self.progress is not None):
            self.timed = self.progress is not None
            self.fade.stop()
            if self.timed and self.isVisible():
                self.fade.start()
            super().setText(text)
            self._sync_scroll()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_scroll()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_scroll()

    def hideEvent(self, event):
        self.scroll.stop()
        super().hideEvent(event)

    def _sync_scroll(self):
        self.scroll.stop()
        width = self.fontMetrics().horizontalAdvance(self.text())
        if not self.timed and self.isVisible() and self.width() > 0 and width > self.width():
            distance = width + 36
            duration = 800 + int(distance * 1000 / 42)
            self.scroll.setDuration(duration)
            self.scroll.setKeyValues([(0., 0.), (800 / duration, 0.), (1., float(distance))])
            self.scroll.start()

    def paintEvent(self, event):
        scrolling = self.scroll.state() == self.scroll.State.Running
        if not scrolling and self.progress is None:
            return super().paintEvent(event)
        painter = QPainter(self)
        metrics = self.fontMetrics()
        text = self.text() if scrolling else metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        if self.fade.state() == self.fade.State.Running:
            painter.setOpacity(self.fade.currentValue())
        width = metrics.horizontalAdvance(text)
        y = (self.height() + metrics.ascent() - metrics.descent()) / 2
        x = -float(self.scroll.currentValue() or 0) if scrolling else (self.width()-width)/2
        for left in ((x, x+width+36) if scrolling else (x,)):
            if self.progress is not None:
                edge = left + self.progress * width
                fill = QLinearGradient(edge - 35, 0, edge + 12, 0)
                fill.setColorAt(0, QColor("#FFFFFF"))
                fill.setColorAt(.58, self.accent.lighter(145))
                fill.setColorAt(.78, self.accent)
                fill.setColorAt(1, QColor("#A2A2A7"))
                painter.setPen(QPen(fill, 1))
            else:
                painter.setPen(self.palette().windowText().color())
            painter.drawText(QPointF(left, y), text)
        painter.end()


class Equalizer(QWidget):
    """Tiny animated 3-bar music indicator."""

    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(18, 14)
        self._accent = QColor(accent)
        self._phase = 0.0
        self._anim = QPropertyAnimation(self, b"phase", self)
        self._anim.setDuration(900)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(6.28)
        self._anim.setLoopCount(-1)
        self._anim.start()

    def _get_phase(self) -> float:
        return self._phase

    def _set_phase(self, value: float) -> None:
        self._phase = value
        self.update()

    phase = pyqtProperty(float, _get_phase, _set_phase)

    def set_accent(self, accent: str) -> None:
        self._accent = QColor(accent)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        for i in range(3):
            h = 4 + 9 * abs(math.sin(self._phase + i * 1.1))
            x = i * 6
            p.drawRoundedRect(QRectF(x, 14 - h, 4, h), 2, 2)
        p.end()


class SystemStatus(QWidget):
    """One measured line for an embedded system message or a detached popup."""
    MAX_WIDTH, SIDE_SPACE = 536, 48
    MAX_MS = 30_000

    def __init__(self, owner, *, popup=False):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                 Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                 if popup else Qt.WindowType.Widget)
        super().__init__(owner, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if popup:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)
        self.message = ""
        self.text_px = 0
        self.target_width = 0
        self.held_ms = None
        self.scroll = QVariantAnimation(self)
        self.scroll.valueChanged.connect(lambda _: self.update())
        self.timeout = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)

    def load(self, text, accent):
        from html import escape
        self.scroll.stop()
        self.timeout.stop()
        self.held_ms = None
        self.target_width = 0
        self.message = " ".join(str(text).split())
        self.accent = QColor(accent)
        self.text_px = self.fontMetrics().horizontalAdvance(self.message)
        self.setAccessibleName(self.message)
        self.setToolTip("<qt>" + escape(self.message) + "</qt>" if self.message else "")
        self.update()

    def wanted_width(self, base=176):
        return min(self.MAX_WIDTH, max(base, self.text_px + self.SIDE_SPACE))

    def fit(self, width):
        # The host's geometry animates over several frames. Time the scroll on
        # the final usable width; never restart it on each intermediate resize.
        if width == self.target_width or not self.message:
            return
        self.target_width = width
        self.scroll.stop()
        self.held_ms = None
        overflow = max(0, self.text_px - max(1, width - self.SIDE_SPACE))
        dwell = min(self.MAX_MS, max(2500, len(self.message) * 60))
        if len(self.message) >= 45:
            dwell = max(dwell, 5500)
        if overflow:
            start, finish = 800, 1000
            travel = min(self.MAX_MS - start - finish, math.ceil(overflow * 1000 / 46))
            duration = start + travel
            self.scroll.setKeyValues([(0., 0.), (start / duration, 0.), (1., 1.)])
            self.scroll.setDuration(duration)
            self.scroll.start()
            dwell = max(5500, dwell, duration + finish)
        self.timeout.start(dwell)
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.timeout.isActive():
            self.held_ms = min(self.MAX_MS, max(1000, self.timeout.remainingTime()))
            self.timeout.stop()
            if self.scroll.state() == self.scroll.State.Running:
                self.scroll.pause()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.held_ms is not None and self.message:
            self.timeout.start(self.held_ms)
            self.held_ms = None
            if self.scroll.state() == self.scroll.State.Paused:
                self.scroll.resume()

    def clear(self):
        self.timeout.stop()
        self.scroll.stop()
        self.held_ms = None
        self.target_width = 0
        self.message = ""
        self.setAccessibleName("")
        self.setToolTip("")
        self.hide()

    def paintEvent(self, event):
        if not self.message:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        edge = QColor(self.accent)
        edge.setAlpha(135)
        p.setPen(QPen(edge, 1))
        p.setBrush(QColor(15, 16, 25, 250))
        p.drawRoundedRect(r, r.height()/2, r.height()/2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.drawEllipse(QPointF(18, self.height()/2), 3, 3)
        width = max(0, self.width() - self.SIDE_SPACE)
        p.setClipRect(QRectF(31, 0, width, self.height()))
        overflow = max(0, self.text_px - width)
        progress = (self.scroll.currentValue() or 0.) if self.text_px > self.target_width - self.SIDE_SPACE else 0.
        p.setPen(QColor("#F7F7FF"))
        baseline = (self.height() + self.fontMetrics().ascent() - self.fontMetrics().descent()) / 2
        p.drawText(QPointF(31 - overflow * progress, baseline), self.message)


class Toast(SystemStatus):
    """Detached fallback when the pill is hidden, expanded or showing a messenger."""
    def __init__(self, owner, *, top=False):
        super().__init__(owner, popup=True)
        self.owner = owner
        self.top = top
        self.timeout.timeout.connect(self.clear)

    def display(self, text):
        if getattr(getattr(self.owner, "sound_page", None), "until", 0):
            return
        if self.owner._show_status(text):
            self.clear()
        else:
            self.detached(text)

    def detached(self, text):
        self.load(text, self.owner.settings.accent)
        if not self.message:
            self.clear()
            return
        area = self.owner.screen().availableGeometry()
        width, height = min(self.wanted_width(), area.width()), min(42, area.height())
        left = area.left() + (area.width()-width)//2
        y = area.top() + 60 if self.top else area.bottom()+1 - height - 24
        self.setGeometry(left, max(area.top(), min(y, area.bottom()+1-height)), width, height)
        self.fit(width)
        self.show()
        self.raise_()


class ChoiceTabs(QTabBar):
    """Compact, keyboard-accessible choices for assistant modes and web chats."""
    def __init__(self, label):
        super().__init__()
        self.setAccessibleName(label)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setStyleSheet("""
            QTabBar::tab { background:transparent; color:#afb4cc; padding:8px 10px;
                border-radius:11px; font:600 12px 'Segoe UI'; }
            QTabBar::tab:hover { background:#272937; color:white; }
            QTabBar::tab:selected { background:#383853; color:#e4e3ff; }
        """)

    def currentData(self):
        return self.tabData(self.currentIndex())
