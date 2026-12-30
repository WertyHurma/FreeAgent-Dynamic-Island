"""Messenger notification shared by the pill and detached banner."""
import os
from pathlib import Path
from functools import lru_cache
from math import ceil
from PyQt6.QtCore import Qt, QRectF, QRect, QPointF, QVariantAnimation
from PyQt6.QtGui import QPolygonF, QColor, QFont, QFontMetricsF, QPainter, QPen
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
        self.preferred_width = WIDTH
        self.title_font = QFont("Segoe UI")
        self.title_font.setPixelSize(15)
        self.title_font.setWeight(QFont.Weight.DemiBold)
        self.app = self.body = self.message = ""
        self.message_font = QFont("Segoe UI")
        self.message_font.setPixelSize(12)
        self.scroll = QVariantAnimation(self)
        self.scroll.setStartValue(0.0)
        self.scroll.valueChanged.connect(lambda _: self.update())

    def display(self, app, body, message=None, seconds=5.5, *, available_width=None, area=None):
        self.scroll.stop()
        self.scroll.setCurrentTime(0)
        self.display_ms = round(seconds * 1000)
        body, self.message = split_notice(body, message)
        reminder = app == "Напоминание" and not self.message
        text_px = QFontMetricsF(self.title_font if reminder else self.message_font).horizontalAdvance(
            body if reminder else self.message)
        from .widgets import SystemStatus
        wanted = min(SystemStatus.MAX_WIDTH, max(WIDTH, ceil(text_px) + 76)) if reminder else WIDTH
        self.preferred_width = max(1, min(wanted, available_width or wanted))
        if self.isWindow():
            self.setFixedSize(self.preferred_width, HEIGHT)
            if area is not None:
                self.move(area.left() + (area.width()-self.width())//2,
                          max(area.top(), min(area.top()+12, area.bottom()+1-HEIGHT)))
        if reminder and len(body) >= 45:
            self.display_ms = max(self.display_ms, 5500)
        overflow = text_px - (self.preferred_width - 76)
        if overflow > 0:
            travel_ms = ceil(overflow * 1000 / SCROLL_PX_PER_SECOND)
            if reminder:
                travel_ms = min(travel_ms, SystemStatus.MAX_MS - START_PAUSE_MS - END_PAUSE_MS)
            duration = START_PAUSE_MS + travel_ms
            self.display_ms = max(self.display_ms, duration + END_PAUSE_MS)
            self.scroll.setKeyValues([(0., 0.), (START_PAUSE_MS / duration, 0.), (1., overflow)])
            self.scroll.setDuration(duration)
            self.scroll.start()
        self.app, self.body = app, body
        self.logo = None if app == "Напоминание" else messenger_icon(app)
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
            draw_icon(p, self.app)
        p.setFont(self.title_font)
        p.setPen(QColor("#ffffff"))
        width = max(0, self.width() - 76)
        if self.app == "Напоминание" and not self.message:
            p.setClipRect(QRect(56, 0, width, self.height()))
            p.drawText(QPointF(56 - (self.scroll.currentValue() or 0), y + 5), self.body)
        else:
            p.drawText(56, y - 4 if self.message else y + 5,
                       p.fontMetrics().elidedText(self.body, Qt.TextElideMode.ElideRight, width))
        if self.message:
            p.setClipRect(QRect(56, y, width, 20))
            p.setFont(self.message_font)
            p.setPen(QColor("#c1c3d6"))
            offset = self.scroll.currentValue() or 0
            p.drawText(QPointF(56 - offset, y + 14), self.message)


def draw_icon(p, app):
    telegram = app == "Telegram"
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0c3049" if telegram else "#31365f"))
    p.drawEllipse(QPointF(30, 29), 18, 18)
    if app == "Напоминание":
        p.setPen(QPen(QColor("#d1ceff"), 1.8))
        p.drawEllipse(QPointF(30,29), 11,11)
        p.drawLine(30,22,30,29)
        p.drawLine(30,29,35,32)
    elif telegram:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#49bcff"), 1.6))
        p.drawPolygon(QPolygonF([QPointF(x,y) for x,y in
                                 [(19,28),(41,19),(35,39),(28,32),(25,31)]]))
        p.drawLine(27, 31, 35, 25)
    else:
        p.setBrush(QColor("#aab4ff"))
        p.drawRoundedRect(QRectF(19, 21, 22, 16), 7, 7)
        p.setBrush(QColor("#31365f"))
        for x in (26, 34):
            p.drawEllipse(QPointF(x, 29), 2, 2)
