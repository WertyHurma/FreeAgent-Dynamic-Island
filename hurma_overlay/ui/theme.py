"""Dark glass theme, QSS generator and smooth iridescent gradient helpers."""

from __future__ import annotations

import math
from typing import Iterable

from PyQt6.QtGui import QColor, QLinearGradient

TEXT = "#ECEEF6"
MUTED = "#8C93A8"

# Default palette for the overlay "glass" (background, inner tint, iridescent border).
DEFAULT_PALETTE: dict[str, str] = {
    "bg": "#101218",
    "inner_a": "#FF7B8A",
    "inner_b": "#8B8CFF",
    "border_a": "#FF7B8A",
    "border_b": "#66C6FF",
    "border_c": "#A97BFF",
}

# Tolerance: a scene needs at least this many ~10px frames without repaint to be healthy.
# (Used only by tests / diagnostics; the visible behaviour is driven by QTimer.)
_PHASE_FRAME_MS = 33.0


def normalize_hex(value: str, fallback: str = "#8B8CFF") -> str:
    c = QColor(str(value or "").strip())
    if not c.isValid():
        c = QColor(fallback)
    return c.name().upper()


def _alpha(hex_color: str, alpha: int) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha / 255:.3f})"


def mix(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * t)),
        int(round(c1.green() + (c2.green() - c1.green()) * t)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * t)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * t)),
    )


def shifted_hue(hex_color: str, degrees: float, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    h, s, v, _a = c.getHsvF()
    h = (h + degrees / 360.0) % 1.0
    s = max(0.42, min(0.95, s))
    v = max(0.65, min(1.0, v))
    return QColor.fromHsvF(h, s, v, alpha / 255.0)


def resolve_palette(accent: str, palette: dict[str, str] | None = None) -> dict[str, str]:
    """Merge the user palette with defaults; missing keys fall back to the accent."""
    accent = normalize_hex(accent)
    out = dict(DEFAULT_PALETTE)
    for key in ("bg", "inner_a", "inner_b", "border_a", "border_b", "border_c"):
        if palette and palette.get(key):
            out[key] = normalize_hex(palette[key], out[key])
    # A legacy palette only carries the accent — keep the border in the accent family.
    if not (palette and (palette.get("border_a") or palette.get("border_b"))):
        out["border_a"] = accent
        out["border_b"] = shifted_hue(accent, 90, 255).name().upper()
        out["border_c"] = shifted_hue(accent, 200, 255).name().upper()
        if not (palette and palette.get("inner_a")):
            out["inner_a"] = accent
            out["inner_b"] = shifted_hue(accent, 120, 255).name().upper()
    return out


def _gradient_colors(palette: dict[str, str], phase: float, spread: float = 1.0) -> list[tuple[float, QColor]]:
    """Smooth cyclic palette: an endless loop of the three border colors.

    The colours are blended linearly around the loop and the loop is rotated by
    ``phase`` (0..1).  Because the loop is cyclic, rotating it never jumps.
    """
    colors = [QColor(palette["border_a"]), QColor(palette["border_b"]), QColor(palette["border_c"])]
    n = len(colors)
    t = (phase % 1.0) * n
    idx = int(math.floor(t)) % n
    frac = t - math.floor(t)
    # For a rotating loop, sample n+2 stops so the gradient covers the whole period.
    stops: list[tuple[float, QColor]] = []
    steps = 6
    for i in range(steps + 1):
        pos = i / steps
        u = (pos * n * spread + t) % n
        k = int(math.floor(u)) % n
        f = u - math.floor(u)
        stops.append((pos, mix(colors[k], colors[(k + 1) % n], f)))
    # Make sure the caller gets a clean index based list.
    _ = idx, frac
    return stops


def iridescent_gradient(
    accent: str,
    phase: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    palette: dict[str, str] | None = None,
    spread: float = 1.0,
) -> QLinearGradient:
    """Smooth flowing border/glow gradient derived from the palette.

    ``phase`` is in 0..1 and the colour loop is cyclic, so any wrap-around is
    invisible — the border glides instead of jumping.
    """
    pal = resolve_palette(accent, palette)
    g = QLinearGradient(x1, y1, x2, y2)
    for pos, color in _gradient_colors(pal, phase, spread):
        g.setColorAt(pos, color)
    return g


def inner_gradient(
    accent: str,
    phase: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    palette: dict[str, str] | None = None,
    spread: float = 1.0,
) -> QLinearGradient:
    """Two-colour inner wash (glass tint) that also glides with ``phase``."""
    pal = resolve_palette(accent, palette)
    a = QColor(pal["inner_a"])
    b = QColor(pal["inner_b"])
    g = QLinearGradient(x1, y1, x2, y2)
    # Cyclic two-colour loop: a -> b -> a.
    n = 2
    steps = 8
    t = (phase % 1.0) * n
    for i in range(steps + 1):
        pos = i / steps
        u = (pos * n * spread + t) % n
        k = int(math.floor(u)) % n
        f = u - math.floor(u)
        c1 = a if k == 0 else b
        c2 = b if k == 0 else a
        g.setColorAt(pos, mix(c1, c2, f))
    return g


def make_accent_ramp(accent: str, palette: dict[str, str] | None = None) -> tuple[str, str, str]:
    """Derive widget colours (strong, soft, hover) from the palette border."""
    pal = resolve_palette(accent, palette)
    base = pal["border_a"] or accent
    soft = shifted_hue(base, 12, 255).name().upper()
    deep = shifted_hue(base, -12, 255).name().upper()
    return base, soft, deep


SCROLLBARS = """
QScrollBar { background: transparent; margin: 0; border: none; padding: 0; }
QScrollBar:vertical { width: 6px; }
QScrollBar:horizontal { height: 6px; }
QScrollBar::handle { border-radius: 3px; background: rgba(255,255,255,0.16); }
QScrollBar::handle:vertical { min-height: 22px; }
QScrollBar::handle:horizontal { min-width: 22px; }
QScrollBar::handle:hover { background: rgba(255,255,255,0.32); }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; border: none; background: transparent; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollBar::left-arrow, QScrollBar::right-arrow, QScrollBar::up-arrow, QScrollBar::down-arrow {
    width: 0; height: 0; background: transparent; border: none;
}
"""


def stylesheet(accent: str, palette: dict[str, str] | None = None) -> str:
    pal = resolve_palette(accent, palette)
    color = QColor(accent)
    ink = "#10121A" if color.toHsl().lightnessF() > .68 or color.green() > 150 else "#FFFFFF"
    a = _alpha(accent, 220)
    a_soft = _alpha(accent, 38)
    a_hover = _alpha(accent, 68)
    glass = _alpha(pal["bg"], 210)
    inner_a = pal["inner_a"]
    inner_soft = _alpha(inner_a, 46)
    inner_hover = _alpha(inner_a, 82)
    return f"""
    QWidget#root {{ background: transparent; }}
    QLabel {{
        color: #ECEEF6;
        font-family: 'Segoe UI', 'Inter', sans-serif;
        background: transparent;
    }}
    QLabel#muted {{ color: #8C93A8; font-size: 12px; }}
    QLabel#title {{ color: #ECEEF6; font-size: 15px; font-weight: 600; }}
    QLabel#big {{ color: #ECEEF6; font-size: 26px; font-weight: 700; }}

    QPushButton {{
        background: #303749;
        color: #ECEEF6;
        border: 1px solid #69748D;
        border-radius: 10px;
        padding: 8px 14px;
        font-size: 13px;
        font-family: 'Segoe UI', 'Inter', sans-serif;
    }}
    QPushButton:hover {{ background: {inner_soft}; border-color: {inner_a}; }}
    QPushButton:pressed {{ background: {inner_hover}; }}
    QPushButton:disabled {{ color: #6A7085; border-color: rgba(255,255,255,0.06); }}
    QPushButton#primary {{
        background: {accent};
        color: {ink};
        font-weight: 700;
        border: 1px solid {_alpha(accent, 255)};
    }}
    QPushButton#primary:hover {{ background: {accent}; color: {ink}; border-color: white; }}
    QPushButton#windowControl {{
        padding: 0px; background: #384258; color: white; font-size: 19px;
        font-weight: 700; border: 1px solid #919FBE; border-radius: 9px;
    }}
    QPushButton#windowControl:hover {{ background: #536482; border-color: white; }}
    QPushButton#windowControl:pressed {{ background: #222939; }}
    QPushButton#addCard {{
        background: {a_soft};
        color: {accent};
        border: 2px dashed {_alpha(accent, 130)};
        border-radius: 16px;
        font-size: 15px;
        font-weight: 600;
    }}
    QPushButton#addCard:hover {{ background: {a_hover}; border-color: {accent}; }}
    QPushButton#ghost {{
        background: #303749; border: 1px solid #69748D; color: white; padding: 6px 9px;
    }}
    QPushButton#ghost:hover {{ color: #ECEEF6; background: rgba(255,255,255,0.08); border-color: rgba(255,255,255,0.12); }}
    QPushButton#ghost:pressed {{ background: {inner_soft}; }}
    QPushButton#iconBtn {{
        background: rgba(255,255,255,0.07);
        border: 1px solid rgba(255,255,255,0.12);
        border-radius: 8px; padding: 5px; font-size: 14px;
    }}
    QPushButton#iconBtn:hover {{ background: {a_hover}; border-color: {a}; }}

    QLineEdit, QTextEdit, QPlainTextEdit, QKeySequenceEdit, QSpinBox, QComboBox {{
        background: rgba(12, 14, 19, 0.86);
        color: #ECEEF6;
        border: 1px solid rgba(255, 255, 255, 0.14);
        border-radius: 10px;
        padding: 9px 12px;
        font-size: 13px;
        font-family: 'Segoe UI', 'Inter', sans-serif;
        selection-background-color: {a_soft};
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QKeySequenceEdit:focus,
    QSpinBox:focus, QComboBox:focus {{ border-color: {inner_a}; }}
    QTextEdit, QPlainTextEdit {{ padding: 14px; font-size: 14px; }}
    QComboBox::drop-down {{ border: none; width: 20px; }}
    QComboBox QAbstractItemView {{
        background: #181B23; color: #ECEEF6;
        border: 1px solid rgba(255,255,255,0.12);
        selection-background-color: {a_soft};
    }}

    QSlider::groove:vertical {{ width: 9px; border-radius: 4px; background: #373947; }}
    QSlider::add-page:vertical {{ background: {accent}; border-radius: 4px; }}
    QSlider::handle:vertical {{ height: 16px; margin: 0 -4px; background: #FFFFFF; border-radius: 8px; }}
    QComboBox QAbstractItemView {{ background-color: #222432; color: white; }}

    QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: rgba(255,255,255,0.16); }}
    QSlider::sub-page:horizontal {{ height: 4px; border-radius: 2px; background: {inner_a}; }}
    QSlider::handle:horizontal {{
        width: 14px; height: 14px; margin: -5px 0;
        border-radius: 7px; background: #F4F6FB; border: 2px solid {inner_a};
    }}
    {SCROLLBARS}
    QListWidget, QScrollArea, QListWidget::item {{ background: transparent; border: none; }}
    QListWidget, QListWidget::item {{ color: #E8EAF5; font-size: 13px; }}
    QListWidget::item {{ padding: 6px; }}
    QListWidget::item:selected {{ background: {a_soft}; border-radius: 10px; }}
    QToolTip {{
        background: #1B1E27; color: #ECEEF6;
        border: 1px solid rgba(255,255,255,0.12); border-radius: 8px; padding: 6px;
    }}
    QMenu {{
    background-color: #161821;
    color: #ECEEF6;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 10px;
    padding: 5px;
}}
QMenu::item {{
    background-color: transparent;
    color: #ECEEF6;
    padding: 6px 18px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: {a_soft};
    color: #FFFFFF;
}}

    """


def palette_swatch_css(color: str, active: bool = False) -> str:
    border = "#FFFFFF" if active else "rgba(255,255,255,0.18)"
    return (
        f"QPushButton {{ background: {color}; border: 2px solid {border}; border-radius: 13px; "
        "margin: 0; padding: 0; }"
        f"QPushButton:hover {{ border: 2px solid {color}; }}"
    )
