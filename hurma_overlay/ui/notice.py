"""Messenger notification shared by the pill and detached banner."""
import os
from pathlib import Path
from functools import lru_cache
from math import ceil
from PyQt6.QtCore import Qt, QRectF, QRect, QPointF, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import QAbstractButton

WIDTH, HEIGHT = 300, 58
SCROLL_PX_PER_SECOND = 40
START_PAUSE_MS, END_PAUSE_MS = 650, 950


@lru_cache(maxsize=2)
def messenger_icon(app):
    from ..system import extract_file_icon
    from ..notifications import MESSENGERS
    import psutil
    roaming = Path(os.environ["APPDATA"])
    if app == "Telegram":
        paths = [roaming / "Telegram Desktop" / "Telegram.exe"]
    else:
        paths = sorted((roaming.parent / "Local" / "Discord").glob("app-*/Discord.exe"), reverse=True)
    for path in paths:
        if path.is_file():
            icon = extract_file_icon(str(path), 32)
            if icon and not icon.isNull():
                return icon
    for proc in psutil.process_iter(["name"]):
        if MESSENGERS.get((proc.info["name"] or "").lower()) == app:
            try:
                icon = extract_file_icon(proc.exe(), 32)
                if icon and not icon.isNull():
                    return icon
            except (psutil.Error, OSError):
                continue
    return None


def split_notice(value, message=None):
    if message is None:
        # Custom popups and earlier bridges combine the fields.
        value, _, message = value.strip().partition("\n" if "\n" in value.strip() else " · ")
    return " ".join(value.split()) or "Новое сообщение", " ".join(message.split())


class Notice(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if parent is None:
            self.setFixedSize(WIDTH, HEIGHT)
        self.logo = None
        self.app = self.body = self.message = ""
        self.message_font = QFont("Segoe UI")
        self.message_font.setPixelSize(12)
        self.scroll = QVariantAnimation(self)
        self.scroll.setStartValue(0.0)
        self.scroll.valueChanged.connect(lambda _: self.update())

    def display(self, app, body, message=None, seconds=5.5):
        self.scroll.stop()
        self.scroll.setCurrentTime(0)
        self.display_ms = round(seconds * 1000)
        body, self.message = split_notice(body, message)
        overflow = QFontMetricsF(self.message_font).horizontalAdvance(self.message) - (WIDTH - 76)
        if overflow > 0:
            travel_ms = ceil(overflow * 1000 / SCROLL_PX_PER_SECOND)
            duration = START_PAUSE_MS + travel_ms
            self.display_ms = max(self.display_ms, duration + END_PAUSE_MS)
            self.scroll.setKeyValues([(0., 0.), (START_PAUSE_MS / duration, 0.), (1., overflow)])
            self.scroll.setDuration(duration)
            self.scroll.start()
        self.app, self.body = app, body
        self.logo = messenger_icon(app)
        self.setText(body.replace("&", "&&"))
        self.setAccessibleName(f"{app} · {body}")
        from html import escape
        self.setToolTip("<qt>" + escape(body).replace("\n", "<br>") + "</qt>")
        self.update()
        self.show()
        self.raise_()

    def clear(self):
        self.scroll.stop()
        self.hide()
        self.setToolTip("")
        self.setText("")
        self.setAccessibleName("")
        self.app = self.body = self.message = ""

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#8581fe" if self.underMouse() else "#484670"), 1.2))
        p.setBrush(QColor("#161828" if self.underMouse() else "#10111d"))
        radius = (self.height() - 2) / 2
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)
        y = self.height() // 2
        logo_rect = QRect(13, y - 16, 32, 32)
        if self.logo:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(logo_rect, self.logo)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#229ED9" if self.app == "Telegram" else "#5865F2"))
            p.drawEllipse(logo_rect)
            p.setPen(QColor("white"))
            p.drawText(logo_rect, Qt.AlignmentFlag.AlignCenter, self.app[:1])
        font = QFont("Segoe UI")
        font.setPixelSize(15)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        width = max(0, self.width() - 76)
        p.drawText(56, y - 4 if self.message else y + 5,
                   p.fontMetrics().elidedText(self.body, Qt.TextElideMode.ElideRight, width))
        if self.message:
            p.setClipRect(QRect(56, y, width, 20))
            p.setFont(self.message_font)
            p.setPen(QColor("#c1c3d6"))
            offset = self.scroll.currentValue() or 0
            p.drawText(QPointF(56 - offset, y + 14), self.message)
