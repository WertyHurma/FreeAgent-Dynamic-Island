"""FreeAgent's hand-drawn 24-unit interface symbols."""
from functools import lru_cache

from PyQt6.QtCore import Qt, QRectF, QSize
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QPushButton

PATHS = {
    "monitor": "M5 4H19Q22 4 22 7V14Q22 17 19 17H5Q2 17 2 14V7Q2 4 5 4ZM5 11H8L10 8L13 14L15 10H19M12 17V21M8 21H16",
    "launcher": "M4 3H8Q10 3 10 5V8Q10 10 8 10H5Q3 10 3 8V5Q3 3 4 3ZM16 3H19Q21 3 21 5V8Q21 10 19 10H16Q14 10 14 8V5Q14 3 16 3ZM5 14H8Q10 14 10 16V19Q10 21 8 21H5Q3 21 3 19V16Q3 14 5 14ZM17.5 14V21M14 17.5H21",
    "reminders": "M4 16Q6 14 6 10V9A6 6 0 0 1 18 9V10Q18 14 20 16Q21 18 18 18H6Q3 18 4 16ZM10 21Q12 23 14 21M12 2V3",
    "notes": "M7 3H17Q21 3 21 7V15L15 21H7Q3 21 3 17V7Q3 3 7 3ZM15 21V17Q15 15 17 15H21M7 8H16M7 12H13",
    "clipboard": "M8 5H6Q4 5 4 8V19Q4 22 7 22H17Q20 22 20 19V8Q20 5 17 5H16M10 2H14Q16 2 16 4V6H8V4Q8 2 10 2ZM8 11H16M8 15H13",
    "sound": "M3 10V14M7.5 6V18M12 2.5V21.5M16.5 8V16M21 5V19",
    "translate": "M2 5H14M8 2V5M12 5Q10 13 3 16M5 9Q7 13 11 14M12 21L17 9L22 21M14 17H20",
    "ai": "M10 4Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4ZM19 2V8M16 5H22",
    "settings": "M3 7H6M12 7H21M3 17H12M18 17H21M6 7A3 3 0 1 0 12 7A3 3 0 1 0 6 7M12 17A3 3 0 1 0 18 17A3 3 0 1 0 12 17",
    "previous": "M5 5V19M19 5L9 12L19 19Z",
    "next": "M19 5V19M5 5L15 12L5 19Z",
    "play": "M7 4L20 12L7 20Z",
    "pause": "M8 5V19M16 5V19",
    "mic": "M9 5A3 3 0 0 1 15 5V11A3 3 0 0 1 9 11ZM5 10V11A7 7 0 0 0 19 11V10M12 18V22M9 22H15",
    "phones": "M3 14V11A9 9 0 0 1 21 11V14M3 13Q3 12 5 12H7V20H5Q3 20 3 18ZM21 13Q21 12 19 12H17V20H19Q21 20 21 18Z",
    "screen": "M3 8V5Q3 3 5 3H8M16 3H19Q21 3 21 5V8M21 16V19Q21 21 19 21H16M8 21H5Q3 21 3 19V16M8 12A4 4 0 1 0 16 12A4 4 0 1 0 8 12",
    "send": "M12 20V4M5 11L12 4L19 11",
    "music": "M9 17V6L20 3V14M9 17A3.5 3 0 1 1 2 17A3.5 3 0 1 1 9 17M20 14A3.5 3 0 1 1 13 14A3.5 3 0 1 1 20 14",
    "file": "M9 13L15 7A2 2 0 1 1 18 10L10 18A4 4 0 0 1 4 12L13 3A6 6 0 0 1 22 11L12 21",
    "cpu": "M5 5H19V19H5ZM9 9H15V15H9ZM9 2V5M15 2V5M9 19V22M15 19V22M2 9H5M2 15H5M19 9H22M19 15H22",
    "gpu": "M2 5H22V18H2ZM6 18V21H16V18M5 11.5A3.5 3.5 0 1 0 12 11.5A3.5 3.5 0 1 0 5 11.5M16 10H19M16 13H19",
    "ram": "M2 6H22V17H2ZM6 10V13M10 10V13M14 10V13M18 10V13M5 17V20M10 17V20M15 17V20M20 17V20",
    "network": "M2 8Q12 -1 22 8M5 12Q12 5 19 12M8 16Q12 12 16 16M12 20V19",
    "restart": "M4 4V10H10M4 10A8.5 8.5 0 1 1 5 17",
}


@lru_cache(maxsize=160)
def glyph(name, color="#e5e9f9", size=18, crossed=False):
    slash = '<path d="M3 3L21 21" stroke-width="2.6"/>' if crossed else ""
    weight = 3 if name == "pause" else 1.8
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="{weight}" stroke-linecap="round" stroke-linejoin="round">'
           f'<path d="{PATHS[name]}"/>{slash}</svg>')
    pm = QPixmap(size*2,size*2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg.encode()).render(p, QRectF(pm.rect()))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


class IconButton(QPushButton):
    def __init__(self, symbol, hint, side=32, primary=False):
        super().__init__()
        self.setFixedSize(side, side)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(18,18))
        self.set_symbol(symbol, hint)
        bg = "#6665c9" if primary else "transparent"
        hover = "#807fe2" if primary else "rgba(255,255,255,25)"
        self.setStyleSheet(f"""
            QPushButton {{background:{bg};border:none;padding:0;border-radius:{side//2}px}}
            QPushButton:hover, QPushButton:focus {{background:{hover}}}
            QPushButton:pressed {{background:#484871}}
            QPushButton:disabled {{background:transparent}}
        """)

    def set_symbol(self, name, hint, muted=False, unknown=False):
        self.setToolTip(hint)
        self.setAccessibleName(hint)
        color = "#ff8294" if muted else "#9399ad" if unknown else "#f0f1ff"
        self.setIcon(QIcon(glyph(name,color,18,muted)))

