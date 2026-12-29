"""Reusable animated UI primitives."""

from __future__ import annotations

import math

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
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
from PyQt6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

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
    p.drawRoundedRect(rect, radius, radius)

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
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), max(1, radius - 1), max(1, radius - 1))
        p.setOpacity(1.0)

        border = QPen(grad, 2.2)
        border.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

    else:
        border = QPen(QColor(accent if not rainbow else "#FFFFFF"), 1.6)
        p.setOpacity(0.45)
    p.setPen(border)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect, radius, radius)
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
        self.setFont(QFont("Segoe UI", 12, QFont.Weight.Medium))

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
        alpha = int(34 + self._hover * 30) if checked else int(self._hover * 28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, alpha))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 10, 10)
        if checked:
            p.setBrush(self._accent)
            p.drawRoundedRect(QRectF(12, self.height() - 3, self.width() - 24, 2.5), 1.25, 1.25)
        p.setPen(QColor(TEXT if checked or self._hover > 0.2 else MUTED))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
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
        lay.addWidget(self.value_label)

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
    progress = None

    def paintEvent(self, event):
        if self.progress is None:
            return super().paintEvent(event)
        from PyQt6.QtGui import QLinearGradient
        painter = QPainter(self)
        rect = self.rect()
        width = self.fontMetrics().horizontalAdvance(self.text())
        edge = (rect.width() - width) / 2 + self.progress * width
        fill = QLinearGradient(edge - 35, 0, edge + 12, 0)
        fill.setColorAt(0, QColor("#FFFFFF"))
        fill.setColorAt(.58, self.accent.lighter(145))
        fill.setColorAt(.78, self.accent)
        fill.setColorAt(1, QColor("#A2A2A7"))
        painter.setPen(QPen(fill, 1))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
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


class Toast(QWidget):
    """Small fading notification popup."""

    def __init__(self, text: str, accent: str, palette: dict[str, str] | None = None) -> None:
        self._accent = accent
        self._palette = dict(palette) if palette else None
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(240, 46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 8)
        pal = resolve_palette(accent, self._palette)
        dot = QLabel("✓")
        dot.setStyleSheet(f"color: {pal['border_a']}; font-size: 17px; font-weight: 700;")
        label = QLabel(text)
        label.setStyleSheet(f"color: {TEXT}; font-size: 13px; font-weight: 500;")
        lay.addWidget(dot)
        lay.addWidget(label)
        lay.addStretch()

        self.setWindowOpacity(0.0)
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(180)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        self.show()
        QTimer.singleShot(1400, self._fade_out)

    def _fade_out(self) -> None:
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.setDuration(240)
        self._anim.finished.connect(self.deleteLater)
        self._anim.start()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        paint_glass(
            p, QRectF(1, 1, self.width() - 2, self.height() - 2),
            self._accent, 0.0, False, 14, 245, palette=self._palette, glow=False,
        )
        p.end()
