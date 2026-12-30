"""Main Dynamic Island frameless overlay window."""

from __future__ import annotations

import os
import time

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
)
from PyQt6.QtGui import QRegion, QPen, QColor, QEnterEvent, QPainter, QPaintEvent, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QLayout,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QStackedLayout,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import system, workers
from ..workers import HotkeyWorker, MediaWorker, MonitorWorker, WeatherWorker
from ..config import load_settings, save_settings
from .pages import (
    AiPage,
    BasePage,
    LauncherPage,
    MonitoringPage,
    NotesPage, ClipboardPage,
    SettingsPage,
)
from .theme import MUTED, TEXT, stylesheet
from .widgets import LyricLine, Equalizer, NavButton, SystemStatus, Toast, ToggleSwitch, paint_glass, rounded_path

TABS = [
    ("monitor", "Мониторинг"),
    ("launcher", "Приложения"),
    ("reminders", "Напоминания"),
    ("notes", "Заметки"),
    ("clipboard", "Буфер"),
    ("sound", "Звук"),
    ("ai", "Помощник"),
    ("settings", "Настройки"),
]

PILL_W, PILL_H = 176, 40
PILL_W_MUSIC = 284
TIMER_W = 114
MIN_PANEL_W, MIN_PANEL_H = 820, 480


class PanelGrip(QWidget):
    """Transparent mouse target along one edge or corner of the expanded panel."""
    def __init__(self, panel, sides):
        super().__init__(panel)
        self.sides = sides
        self.origin = None
        cursor = Qt.CursorShape
        self.setCursor(cursor.SizeFDiagCursor if sides in ("lt", "rb") else
                       cursor.SizeBDiagCursor if len(sides) == 2 else
                       cursor.SizeHorCursor if sides in ("l", "r") else cursor.SizeVerCursor)
        self.setStyleSheet("background:transparent")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.globalPosition().toPoint()
            self.initial = self.window().geometry()
            self.bounds = self.window().screen().availableGeometry()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.origin is None:
            return
        delta = event.globalPosition().toPoint() - self.origin
        rect = QRect(self.initial)
        area = self.bounds
        if "l" in self.sides:
            rect.setLeft(max(area.left(), min(rect.left()+delta.x(), rect.right()+1-MIN_PANEL_W)))
        if "r" in self.sides:
            rect.setRight(min(area.right(), max(rect.right()+delta.x(), rect.left()+MIN_PANEL_W-1)))
        if "t" in self.sides:
            rect.setTop(max(area.top(), min(rect.top()+delta.y(), rect.bottom()+1-MIN_PANEL_H)))
        if "b" in self.sides:
            rect.setBottom(min(area.bottom(), max(rect.bottom()+delta.y(), rect.top()+MIN_PANEL_H-1)))
        self.window().setGeometry(rect)

    def mouseReleaseEvent(self, event):
        if self.origin is not None:
            self.origin = None
            window = self.window()
            if window._expanded and window.size() != self.initial.size():
                window.settings.panel_width = window.width()
                window.settings.panel_height = window.height()
                save_settings(window.settings)
            event.accept()



class GeometryAnimation(QPropertyAnimation):
    """Bound layered-window updates on high refresh rate displays."""
    _frame = -1

    def updateCurrentTime(self, now):
        if 0 < now < self.duration() and now // 16 == self._frame:
            return
        self._frame = now // 16
        super().updateCurrentTime(now)


class IslandWindow(QWidget):
    """Movable tray overlay that morphs into a glass panel."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setObjectName("root")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)
        self.settings = load_settings()
        self.settings.palette = {}
        self._voice_active = False
        self._discord_exe = ""
        self._expanded = False
        self._force_quit = False
        self._drag_active = False
        self._drag_moved = False
        self._drag_offset = QPoint()
        self._phase = 0.0
        self._tab_anim: QPropertyAnimation | None = None
        self._tab_index = (
            [k for k, _ in TABS].index(self.settings.last_tab)
            if self.settings.last_tab in [k for k, _ in TABS] else 0
        )
        self._pill_has_music = False
        self.game_active = False
        self.game_fps = None
        self.media = {}
        self.lyric_key = None
        self.lyrics = []
        self.lyric_cache = {}
        self.lyric_requests = set()
        self.lyric_status = ""
        self.position_time = 0

        self._border_timer = QTimer(self)
        self._border_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._border_timer.setInterval(33)
        self._border_timer.timeout.connect(self._advance_border)

        self._build_ui()
        self.music_timer = QTimer(self)
        self.music_timer.timeout.connect(self._display_track)
        self.music_timer.start(65)
        QApplication.instance().aboutToQuit.connect(self.sound_page.stop)
        self.refresh_capsule()
        self._build_tray()
        self.apply_accent(self.settings.accent)
        self.set_opacity(self.settings.opacity)
        self.top_toggle.setChecked(self.settings.always_on_top)
        self.tray_topmost.setChecked(self.settings.always_on_top)
        system.set_topmost(int(self.winId()), self.settings.always_on_top)

        self._current_rect = self._pill_rect(self._pill_width(), PILL_H)
        self.setGeometry(self._current_rect)
        from ..voice import VoiceWorker
        self.voice_worker = VoiceWorker(self)
        self.voice_worker.changed.connect(self._voice_changed)
        self.voice_worker.start()

        self._geometry_anim = GeometryAnimation(self, b"geometry", self)
        self._geometry_anim.finished.connect(self._geometry_finished)

        self.monitor_worker = MonitorWorker(self)
        self.monitor_worker.data_ready.connect(self._on_monitor_data)
        self.monitor_worker.start()

        self.hotkey_worker = HotkeyWorker(self._hotkey_map(), self)
        self.hotkey_worker.triggered.connect(self._on_hotkey)
        self.hotkey_worker.unavailable.connect(self._hotkey_conflict)
        self.hotkey_worker.start()

        self.weather_worker = WeatherWorker(
            self.settings.weather_lat, self.settings.weather_lon,
            self.settings.weather_city, self.settings.weather_cache, self,
        )
        self.weather_worker.weather_ready.connect(self._on_weather_data)
        self.weather_worker.start()

        self.media_worker = MediaWorker(self)
        self.media_worker.media_ready.connect(self._on_media_data)
        self.media_worker.rejected.connect(self.toast)
        self.monitor_page.transport.requested.connect(self.media_worker.control)
        from .actions import Controller
        self.actions = Controller(self)
        from .keyboard_pill import KeyboardPill
        self.keyboard_pill = KeyboardPill(self)
        self.media_worker.start()
        self.settings_page.updates.quit_for_setup.connect(self.force_exit)
        self.settings_page.updates.start()


    # ---------- Animated iridescent glass ----------

    def _sync_border_timer(self):
        timer = getattr(self, "_border_timer", None)
        if timer is None:
            return
        if (self.isVisible() and self._expanded and self.settings.rainbow
                and self.panel_view.isVisible() and self._geometry_anim.state() == QPropertyAnimation.State.Stopped):
            timer.start()
        else:
            timer.stop()

    def _advance_border(self):
        self._phase = (time.monotonic() % 9) / 9
        # The inset excludes the static center but keeps the glow and rounded corners.
        self.update(QRegion(self.rect()) - QRegion(self.rect().adjusted(12, 12, -12, -12)))

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_border_timer()

    def hideEvent(self, event):
        self._clear_status(resize=False)
        super().hideEvent(event)
        self._sync_border_timer()

    def _pill_width(self):
        if getattr(self, "notice_active", False):
            return self.notice.preferred_width
        width = 208 if self.settings.music_mode in (1, 3) else PILL_W_MUSIC
        idle = PILL_W + {1: 26, 2: 72, 3: 80}.get(self.settings.idle_mode, 0)
        base = 360 if self.game_active else width if self._pill_has_music else idle
        base += TIMER_W + 8 if self._show_discord() else 0
        return self.status_line.wanted_width(base) if getattr(self, "_status_active", False) else base

    def _voice_changed(self, exe, elapsed):
        active = bool(exe)
        if active and self._discord_exe != exe:
            from PyQt6.QtWidgets import QFileIconProvider
            from PyQt6.QtCore import QFileInfo
            icon = system.extract_file_icon(exe, 24)
            if not icon or icon.isNull():
                icon = QFileIconProvider().icon(QFileInfo(exe)).pixmap(24, 24)
            self.discord_icon.setPixmap(icon)
            self._discord_exe = exe
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        duration = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"
        self.discord_time.setText(duration)
        self.monitor_page.discord.setText(f"Discord · в голосовом канале  {duration}    " if active else "")
        if self._voice_active != active:
            self._voice_active = active
            self.badge.setVisible(self._show_discord())
            self._sync_pill_size()
            self.update()

    def keyPressEvent(self, event):
        if self._expanded and event.key() == Qt.Key.Key_Escape:
            self.collapse()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event):
        from PyQt6.QtCore import QEvent
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            QTimer.singleShot(100, self._collapse_if_outside)

    def _collapse_if_outside(self):
        if not getattr(self, "_expanded", False) or not hasattr(self, "ai_page") or not self.isVisible():
            return
        satellite = self.ai_page.web.satellite
        if satellite and satellite.isActiveWindow():
            return
        if (self._expanded and self.isVisible() and not self.isActiveWindow()
                and not QApplication.activeModalWidget() and not QApplication.activePopupWidget()
                and not getattr(self, "_dialog_open", False)):
            self.collapse()


    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        transitioning = getattr(self, "_transitioning", False)
        if not transitioning and not self._expanded and (
                self.notice_active or getattr(self, "_status_active", False)):
            return
        p = QPainter(self)
        rect = self.rect().adjusted(1, 1, -1, -1)
        radius = min(27, rect.height() // 2)
        if not self._expanded:
            from PyQt6.QtGui import QRegion, QPen, QColor, QPen
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor(self.settings.accent)
            if self._pill_has_music or self.game_active:
                color = QColor(self.settings.accent if not self.game_active else "#FFFFFF")
                color.setAlpha(45)
            else:
                color.setAlpha(100)
            p.setPen(QPen(color, 1))
            p.setBrush(QColor(6, 6, 9, 250))
            parts = (rect,) if not self._show_discord() else (
                rect.adjusted(0, 0, -TIMER_W-8, 0), rect.adjusted(rect.width()-TIMER_W, 0, 0, 0))
            for i, part in enumerate(parts):
                if not i and self._pill_has_music and not self.game_active:
                    from PyQt6.QtGui import QLinearGradient
                    grad = QLinearGradient(0, 0, 0, rect.height())
                    grad.setColorAt(0, QColor(7, 10, 10, 250))
                    grad.setColorAt(.76, QColor(24, 27, 28, 240))
                    glow = QColor(self.settings.accent).darker(145)
                    glow.setAlpha(222)
                    grad.setColorAt(1, glow)
                    p.setBrush(grad)
                else:
                    p.setBrush(QColor(3, 3, 5, 252))
                p.drawPath(rounded_path(part, radius))
        else:
            paint_glass(p, rect, self.settings.accent, self._phase,
                        rainbow=self.settings.rainbow, radius=radius, alpha=242)
        p.end()

    # ---------- UI ----------

    def _build_ui(self) -> None:
        self.view_stack = QStackedLayout(self)
        self.view_stack.setContentsMargins(0, 0, 0, 0)
        self.view_stack.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.pill_view = self._build_pill()
        self.panel_view = self._build_panel()
        self.view_stack.addWidget(self.pill_view)
        self.view_stack.addWidget(self.panel_view)
        self.view_stack.setCurrentWidget(self.pill_view)

    def _build_pill(self) -> QWidget:
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        w.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pill_stack = QStackedLayout(w)
        self.pill_stack.setContentsMargins(0, 0, 0, 0)
        self.pill_stack.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.pill_content = QWidget()
        self.pill_stack.addWidget(self.pill_content)
        outer = QHBoxLayout(self.pill_content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        lay = QHBoxLayout()
        lay.setContentsMargins(15, 4, 15, 4)
        lay.setSpacing(7)
        outer.addLayout(lay, 1)

        self.pill_brand = QLabel()
        self.pill_brand.setStyleSheet("color:#F7F7FF;font:600 15px 'Segoe UI';")
        self._style_brand(self.settings.accent)
        lay.addWidget(self.pill_brand)
        self.pill_divider = QWidget()
        self.pill_divider.setFixedSize(1, 15)
        self.pill_divider.setStyleSheet("background:rgba(255,255,255,55);")
        lay.addWidget(self.pill_divider)
        self.pill_clock = QLabel()
        self.pill_clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pill_clock.setStyleSheet("color:#F7F7FF;font:600 16px 'Segoe UI';")
        lay.addWidget(self.pill_clock, 1)
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._tick_clock)
        self.clock_timer.start(1000)
        self._tick_clock()

        self.game_bar = QWidget()
        game = QHBoxLayout(self.game_bar)
        game.setContentsMargins(0, 0, 0, 0)
        game.setSpacing(10)
        icon = QLabel("◉")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(22, 22)
        icon.setStyleSheet("background:#1B1C20;color:white;border-radius:11px;font-size:14px;")
        game.addWidget(icon)
        self.game_label = LyricLine()
        self.game_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.game_label.setStyleSheet("color:white;font:600 12px 'Segoe UI';")
        game.addWidget(self.game_label, 1)
        self.game_eq = Equalizer("#A3E6FB")
        game.addWidget(self.game_eq)
        self.game_bar.hide()
        lay.addWidget(self.game_bar, 1)

        self.pill_weather = QLabel("")
        self.pill_weather.setStyleSheet(f"color: {TEXT}; font-size: 12px; font-weight: 600;")
        lay.addWidget(self.pill_weather)
        self.pill_weather.hide()

        self.pill_music = QWidget()
        pm = QHBoxLayout(self.pill_music)
        pm.setContentsMargins(0, 0, 0, 0)
        pm.setSpacing(6)
        self.pill_art = QLabel("♫")
        self.pill_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pill_art.setFixedSize(30, 30)
        self.pill_art.setStyleSheet("border-radius: 12px; background: rgba(255,255,255,0.06);")
        pm.addWidget(self.pill_art)
        self.pill_eq = Equalizer(self.settings.accent)
        self.pill_music_label = LyricLine("")
        self.pill_music_label.setStyleSheet(f"color: {TEXT}; font-size: 12px; font-weight: 600;")
        self.pill_music_label.setTextFormat(Qt.TextFormat.PlainText)
        self.pill_music_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pill_music_label.setMinimumWidth(0)
        pm.addWidget(self.pill_music_label, 1)
        pm.addWidget(self.pill_eq)
        self.pill_music.setVisible(False)
        lay.addWidget(self.pill_music, 1)

        badge = self.badge = QWidget()
        badge.hide()
        badge.setFixedWidth(TIMER_W)
        badge.setToolTip("Discord · текущий голосовой сеанс")
        timer = QHBoxLayout(badge)
        timer.setContentsMargins(9, 0, 9, 0)
        timer.setSpacing(5)
        self.discord_icon = QLabel()
        self.discord_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.discord_icon.setFixedSize(24, 24)
        self.discord_time = LyricLine("00:00")
        self.discord_time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        timer.addWidget(self.discord_icon)
        timer.addWidget(self.discord_time, 1)
        outer.addWidget(badge)
        self._status_active = False
        self.status_line = SystemStatus(w)
        self.status_line.timeout.timeout.connect(self._clear_status)
        self.pill_stack.addWidget(self.status_line)
        self.notice_active = False
        from .notice import Notice
        self.notice = Notice(w)
        self.pill_stack.addWidget(self.notice)
        self.notice.clicked.connect(lambda: self.actions.activate_notice())
        self.notice.hide()
        return w

    def _show_status(self, text):
        if self.isHidden() or self._expanded or self.notice_active or not hasattr(self, "_geometry_anim"):
            return False
        self.status_line.load(text, self.settings.accent)
        if not self.status_line.message:
            self._clear_status()
            return True
        self._status_active = True
        self.pill_stack.setCurrentWidget(self.status_line)
        self.status_line.show()
        self._sync_pill_size()
        return True

    def _clear_status(self, resize=True):
        if getattr(self, "_status_active", False):
            self._status_active = False
            self.status_line.clear()
            if not self.notice_active:
                self.pill_stack.setCurrentWidget(self.pill_content)
            if resize:
                self._sync_pill_size()

    def _toast_popup(self):
        if not hasattr(self, "_status_popup"):
            self._status_popup = Toast(self)
        return self._status_popup

    def show_notice(self, app, body, message=None):
        if app != "Напоминание" and (self.sound_page.until or not self.settings.show_alerts):
            return
        if getattr(self, "_status_active", False):
            # Messenger activation always belongs to its original card. A system
            # message already being read can finish on its own detached surface.
            self._toast_popup().detached(self.status_line.message)
            self._clear_status(resize=False)
        self.notice_active = True
        self.badge.hide()
        self.pill_stack.setCurrentWidget(self.notice)
        self.notice.display(app, body, message, self.settings.notice_seconds,
                            available_width=self._pill_rect(SystemStatus.MAX_WIDTH, PILL_H).width())
        self._sync_pill_size()

    def hide_notice(self):
        if self.notice_active:
            self.notice_active = False
            self.notice.clear()
            self.pill_stack.setCurrentWidget(self.pill_content)
            self._update_idle()
            self._sync_pill_size()

    def _build_panel(self) -> QWidget:
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        root = QVBoxLayout(w)
        root.setContentsMargins(12, 4, 12, 12)
        root.setSpacing(0)

        header = QWidget()
        header.setFixedHeight(52)
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(20, 8, 14, 8)
        hlay.setSpacing(12)
        self.header_dot = QLabel("●")
        self.header_dot.setStyleSheet(f"color: {self.settings.accent}; font-size: 13px;")
        hlay.addWidget(self.header_dot)
        title = QLabel("FreeAgent")
        title.setStyleSheet(f"color: {TEXT}; font-size: 16px; font-weight: 700;")
        hlay.addWidget(title)
        hlay.addSpacing(10)

        top_lbl = QLabel("Поверх всех окон")
        top_lbl.setObjectName("muted")
        hlay.addWidget(top_lbl)
        self.top_toggle = ToggleSwitch(self.settings.accent)
        self.top_toggle.setChecked(self.settings.always_on_top)
        self.top_toggle.toggled.connect(self.set_topmost)
        hlay.addWidget(self.top_toggle)
        hlay.addStretch()
        from .symbols import IconButton
        self.ai_shortcut = IconButton("ai","Спросить FreeAgent",32)
        self.ai_shortcut.clicked.connect(lambda: self.open_assistant())
        hlay.addWidget(self.ai_shortcut)

        op_lbl = QLabel("Прозрачность")
        op_lbl.setObjectName("muted")
        hlay.addWidget(op_lbl)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(50, 100)
        self.opacity_slider.setValue(self.settings.opacity)
        self.opacity_slider.setFixedWidth(92)
        self.opacity_slider.valueChanged.connect(self.set_opacity)
        hlay.addWidget(self.opacity_slider)

        root.addWidget(header)

        nav = QWidget()
        nav.setFixedHeight(48)
        nlay = QHBoxLayout(nav)
        nlay.setContentsMargins(8, 3, 8, 7)
        nlay.setSpacing(2)
        self.nav_buttons: dict[str, NavButton] = {}
        for key, label in TABS:
            btn = NavButton(label, self.settings.accent)
            btn.symbol = key
            btn.set_mode("both")
            btn.setStyleSheet("font: 600 12px 'Segoe UI'; padding: 0; border: none;")
            from PyQt6.QtWidgets import QSizePolicy
            btn.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _=False, k=key: self.switch_tab(k))
            self.nav_buttons[key] = btn
            nlay.addWidget(btn)
        self.hotkey_hint = QLabel(self.settings.hotkey.upper())
        self.hotkey_hint.setObjectName("muted")
        self.hotkey_hint.setStyleSheet(f"color: {MUTED}; font-size: 11px;")
        self.hotkey_hint.hide()
        root.addWidget(nav)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget { background: transparent; }")
        toast = self.toast
        from .reminders import RemindersPage
        self.reminders_page = RemindersPage(self.settings)
        self.monitor_page = MonitoringPage(self.settings.accent)
        self.launcher_page = LauncherPage(self.settings.accent, toast)
        self.notes_page = NotesPage(self.settings.accent, toast)
        self.ai_page = AiPage(self.settings.accent, self.settings)
        self.ai_page.web.deactivated.connect(lambda: QTimer.singleShot(100, self._collapse_if_outside))
        self.settings_page = SettingsPage(
            self.settings.accent,
            self.settings.opacity,
            self.settings.always_on_top,
            self.settings.hotkey,
            self.settings.collapse_hotkey,
            system.is_autostart_enabled(),
            self.settings.show_tray_message,
            self.settings.rainbow,
            self.settings,
            {
                "autostart": self._set_autostart,
                "topmost": self.set_topmost,
                "opacity": self.set_opacity,
                "accent": self.apply_accent,
                "rainbow": self.set_rainbow,
                "refresh": self.refresh_capsule,
                "hotkeys": self.set_hotkeys,
                "recording": lambda active: self.hotkey_worker.set_hotkeys(
                    {} if active else self._hotkey_map()
                ),
                "city": self.set_city,
                "tray_messages": self._set_tray_messages,
                "hide_to_tray": self.hide_to_tray,
                "toast": toast,
            },
        )
        from .sound import SoundPage
        from .translate import TranslatePage
        self.sound_page = SoundPage(self.settings.accent, toast)
        self.translate_page = TranslatePage(self.settings.accent, self.settings)
        self.pages: dict[str, BasePage] = {
            "sound": self.sound_page,
            "translate": self.translate_page,
            "monitor": self.monitor_page,
            "reminders": self.reminders_page,
            "launcher": self.launcher_page,
            "notes": self.notes_page,
            "clipboard": ClipboardPage(self.settings.accent, toast),
            "ai": self.ai_page,
            "settings": self.settings_page,
        }
        for key, _ in TABS:
            self.stack.addWidget(self.pages[key])
        self.stack.addWidget(self.translate_page)
        root.addWidget(self.stack, 1)
        self._select_tab(self._tab_index, animated=False)
        return w

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("FreeAgent")
        menu = self._make_menu()
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _make_menu(self) -> QMenu:
        menu = QMenu()
        menu.setStyleSheet(
            "QMenu { background: #181B23; color: #ECEEF6; border: 1px solid rgba(255,255,255,0.12); "
            "border-radius: 10px; padding: 6px; }"
            "QMenu::item { padding: 7px 24px; border-radius: 6px; }"
            "QMenu::item:selected { background: rgba(255,255,255,0.1); }"
        )
        menu.addAction("Показать / убрать в трей").triggered.connect(self.toggle_overlay)
        menu.addAction("Развернуть панель").triggered.connect(self.expand)
        menu.addAction("Свернуть в капсулу").triggered.connect(self.collapse)
        menu.addSeparator()
        self.tray_topmost = menu.addAction("Поверх всех окон")
        self.tray_topmost.setCheckable(True)
        self.tray_topmost.setChecked(self.settings.always_on_top)
        self.tray_topmost.toggled.connect(self.set_topmost)
        menu.addSeparator()
        menu.addAction("Выход").triggered.connect(self.force_exit)
        return menu

    # ---------- State transitions ----------

    def _centered_rect(self, width: int, height: int) -> QRect:
        monitor = QApplication.screenAt(self.geometry().center()) or self.screen()
        screen = monitor.availableGeometry()
        w = min(width, screen.width() - 24)
        h = min(height, screen.height() - 32)
        cx = self.geometry().center().x()
        x = max(screen.left() + 12, min(cx - w // 2, screen.right() - w - 11))
        y = max(screen.top() + 12, min(self.geometry().top(), screen.bottom() - h - 11))
        return QRect(x, y, w, h)

    def _pill_rect(self, width: int, height: int) -> QRect:
        cx, top = self.settings.pill_center_x, self.settings.pill_top_y
        if not all(type(v) is int and -(2**31) <= v < 2**31 for v in (cx, top)):
            area = QApplication.primaryScreen().availableGeometry()
            cx, top = area.center().x(), area.top() + 12
        else:
            monitor = QApplication.screenAt(QPoint(cx, top)) or QApplication.primaryScreen()
            area = monitor.availableGeometry()
        w, h = min(width, area.width()), min(height, area.height())
        x = max(area.left(), min(cx - w // 2, area.right() + 1 - w))
        y = max(area.top(), min(top, area.bottom() + 1 - h))
        return QRect(x, y, w, h)

    def _animate_to(self, rect: QRect) -> None:
        self._current_rect = rect
        self._geometry_anim.stop()
        self._geometry_anim.setDuration(170)
        self._geometry_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._geometry_anim.setStartValue(self.geometry())
        self._geometry_anim.setEndValue(rect)
        self._geometry_anim.start()

    def _hide_content_for_resize(self):
        # A hidden current page still gets geometry from QStackedLayout. Give the
        # layout an empty page until the final frame, including on reversals.
        if not hasattr(self, "_empty_view"):
            self._empty_view = QWidget(self)
            self._empty_view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.view_stack.addWidget(self._empty_view)
        self._transitioning = True
        self.view_stack.setCurrentWidget(self._empty_view)
        self._sync_border_timer()

    def expand(self) -> None:
        if self.isHidden():
            self.show()
        if self._expanded:
            return
        self._clear_status(resize=False)
        self.ai_page.web.set_panel_ready(False)
        self._hide_content_for_resize()
        self._expanded = True
        if self.notice_active:
            self.actions.restore_level()
        self._animate_to(self._centered_rect(max(MIN_PANEL_W, self.settings.panel_width),
                                             max(MIN_PANEL_H, self.settings.panel_height)))
        self.raise_()
        self.activateWindow()

    def collapse(self) -> None:
        self.ai_page.web.set_panel_ready(False)
        if self.isHidden():
            self.show()
        if not self._expanded:
            return
        for grip in getattr(self, "_grips", []):
            grip.hide()
            grip.origin = None
        self._hide_content_for_resize()
        self._expanded = False
        from .notice import HEIGHT
        self._animate_to(self._pill_rect(self._pill_width(), HEIGHT if self.notice_active else PILL_H))

    def _geometry_finished(self) -> None:
        if getattr(self, "_transitioning", False):
            self._transitioning = False
            self.view_stack.setCurrentWidget(self.panel_view if self._expanded else self.pill_view)
            self._sync_border_timer()
        if self._expanded:
            if not hasattr(self, "_grips"):
                self._grips = [PanelGrip(self, side) for side in ("l", "r", "t", "b", "lt", "rt", "lb", "rb")]
            self._place_grips()
            for grip in self._grips:
                grip.show()
                grip.raise_()
            self.ai_page.web.set_panel_ready(True)
        else:
            self._sync_pill_size()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_grips", None) and self._grips[0].isVisible():
            self._place_grips()

    def _place_grips(self):
        w, h = self.width(), self.height()
        for grip in self._grips:
            side = grip.sides
            edge = 16 if len(side) == 2 else 6
            grip.setGeometry(w-edge if "r" in side else 0, h-edge if "b" in side else 0,
                             w if side in ("t", "b") else edge, h if side in ("l", "r") else edge)

    def _sync_pill_size(self) -> None:
        if self._expanded or self.isHidden() or self._drag_active:
            return
        target_w = self._pill_width()
        from .notice import HEIGHT
        height = HEIGHT if self.notice_active else PILL_H
        target = self._pill_rect(target_w, height)
        if getattr(self, "_status_active", False):
            self.status_line.fit(target.width())
        if self._geometry_anim.state() == QPropertyAnimation.State.Running:
            if self._geometry_anim.endValue() != target:
                self._animate_to(target)
        elif self.geometry() != target:
            self._animate_to(target)

    def toggle_overlay(self) -> None:
        if self.isHidden() or not self._expanded:
            self.expand()
        else:
            self.hide_to_tray(notify=False)

    def hide_to_tray(self, notify: bool | None = None) -> None:
        self.hide()
        if (self.settings.show_tray_message if notify is None else notify) and self.tray.isVisible() and not self.sound_page.until:
            self.tray.showMessage(
                "FreeAgent",
                "Убрано в трей. Горячая клавиша вернёт оверлей.",
                QSystemTrayIcon.MessageIcon.Information,
                1800,
            )

    def force_exit(self) -> None:
        self.settings_page.updates.stop()
        self.monitor_page.quick.dictation.cancel()
        self.ai_page.dictation.cancel()
        self.actions.stop()
        from .pages import _requests
        for worker in list(_requests):
            worker.cancel()
        self.sound_page.stop()
        self._force_quit = True
        self.voice_worker.requestInterruption()
        self.voice_worker.wait(2000)
        self.monitor_worker.stop()
        self.hotkey_worker.stop()
        self.weather_worker.stop()
        self.media_worker.stop()
        save_settings(self.settings)
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._force_quit:
            event.accept()
            return
        event.ignore()
        self.hide_to_tray()

    # ---------- Settings ----------

    def set_opacity(self, value: int) -> None:
        value = max(50, min(100, int(value)))
        self.settings.opacity = value
        self.setWindowOpacity(value / 100.0)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(value)
        self.opacity_slider.blockSignals(False)
        self.settings_page.sync(opacity=value)
        save_settings(self.settings)

    def set_topmost(self, enabled: bool) -> None:
        self.settings.always_on_top = bool(enabled)
        for widget in (self.top_toggle, self.tray_topmost):
            widget.blockSignals(True)
            widget.setChecked(self.settings.always_on_top)
            widget.blockSignals(False)
        self.settings_page.sync(always_on_top=self.settings.always_on_top)
        system.set_topmost(int(self.winId()), self.settings.always_on_top)
        self.ai_page.web.sync_level()
        save_settings(self.settings)

    def set_rainbow(self, enabled: bool) -> None:
        self.settings.rainbow = bool(enabled)
        self._sync_border_timer()
        self.update()
        save_settings(self.settings)

    def _style_brand(self, accent):
        color = QColor(accent)
        if color.lightness() < 150:
            color.setHsl(color.hslHue(), color.hslSaturation(), 175)
        self.pill_brand.setText(f'Free<span style="color:{color.name()}">Agent</span>')

    def apply_accent(self, accent: str) -> None:
        self._style_brand(accent)
        self.settings.accent = accent
        self.setStyleSheet(stylesheet(accent))
        self.header_dot.setStyleSheet(f"color: {accent}; font-size: 13px;")
        self.pill_eq.set_accent(accent)
        self.pill_music_label.accent = QColor(accent)
        self.pill_music_label.update()
        self.top_toggle.set_accent(accent)
        for btn in self.nav_buttons.values():
            btn.set_accent(accent)
        for page in self.pages.values():
            page.set_accent(accent)
        self.update()
        save_settings(self.settings)

    def _hotkey_map(self) -> dict[int, str]:
        from .actions import HOTKEYS
        return {i: getattr(self.settings, name) for i, (name, _) in enumerate(HOTKEYS, 1)
                if getattr(self.settings, name)}

    def set_hotkeys(self, values) -> bool:
        for slot, combo in enumerate(values.values(), 1):
            if not combo:
                continue
            parsed = workers.hotkey_to_vk(combo)
            if not parsed:
                return False
            if parsed != workers.hotkey_to_vk(self._hotkey_map().get(slot, "")) and not workers.hotkey_available(*parsed):
                return False
        for name, value in values.items():
            setattr(self.settings, name, value)
        self.hotkey_hint.setText(self.settings.hotkey.upper())
        self.hotkey_worker.set_hotkeys(self._hotkey_map())
        save_settings(self.settings)
        return True

    def _hotkey_conflict(self, combo):
        for name, field in self.settings_page.fields.items():
            if getattr(self.settings, name) == combo:
                field.setToolTip("Сочетание занято в Windows. Выберите другое.")
                self.toast(f"{combo.upper()} занято в Windows. Проверьте горячие клавиши.")
                break

    def _on_hotkey(self, combo: str) -> None:
        if combo == self.settings.hotkey:
            self.toggle_overlay()
        elif combo == self.settings.collapse_hotkey:
            self.collapse()
        else:
            self.actions.hotkey(combo)

    def set_city(self, lat: float, lon: float, city: str) -> None:
        self.settings.weather_lat = lat
        self.settings.weather_lon = lon
        self.settings.weather_city = city
        self.weather_worker.set_location(lat, lon, city)
        save_settings(self.settings)
        self.toast(f"Погода: {city}")

    def _set_autostart(self, enabled: bool) -> None:
        try:
            system.set_autostart(enabled)
            self.settings.autostart = enabled
            save_settings(self.settings)
        except Exception as exc:
            self.toast(f"Ошибка автозагрузки: {exc}")

    def _set_tray_messages(self, enabled: bool) -> None:
        self.settings.show_tray_message = bool(enabled)
        save_settings(self.settings)

    def toast(self, text: str) -> None:
        self._toast_popup().display(text)

    # ---------- Navigation ----------

    def open_assistant(self):
        self.expand()
        self.ai_page.web.select_default()
        self.ai_page.mode.setCurrentIndex(0)
        self.switch_tab("ai")
        self.raise_()
        self.activateWindow()
        self.ai_page.web.focus_chat()

    def open_ai_settings(self):
        index = [key for key, _ in TABS].index("settings")
        self._select_tab(index, animated=False)
        QTimer.singleShot(0, self.settings_page.scroll_to_assistant)

    def show_translation(self):
        # The hotkey still opens the translator, without changing the saved navigation tab.
        if self._tab_anim and self._tab_anim.state() == QPropertyAnimation.State.Running:
            self._tab_anim.stop()
            self.stack.currentWidget().setGraphicsEffect(None)
        for button in self.nav_buttons.values():
            button.setChecked(False)
        self.stack.setCurrentWidget(self.translate_page)

    def switch_tab(self, key: str) -> None:
        self._select_tab([k for k, _ in TABS].index(key), animated=True)

    def _select_tab(self, index: int, animated: bool = True) -> None:
        current = self.stack.currentIndex()
        for i, (key, _) in enumerate(TABS):
            self.nav_buttons[key].setChecked(i == index)
        self.settings.last_tab = TABS[index][0]
        save_settings(self.settings)

        if self._tab_anim and self._tab_anim.state() == QPropertyAnimation.State.Running:
            self._tab_anim.stop()
            self.stack.currentWidget().setGraphicsEffect(None)
        if self.ai_page in (self.stack.currentWidget(), self.stack.widget(index)):
            # An opacity effect cannot fade the independent browser window.
            animated = False
        if not animated or current == index:
            self.stack.setCurrentIndex(index)
            return

        old = self.stack.currentWidget()
        new = self.stack.widget(index)
        eff_old = QGraphicsOpacityEffect(old)
        old.setGraphicsEffect(eff_old)
        self._tab_anim = QPropertyAnimation(eff_old, b"opacity", self)
        self._tab_anim.setDuration(110)
        self._tab_anim.setStartValue(1.0)
        self._tab_anim.setEndValue(0.0)

        def finish_out() -> None:
            old.setGraphicsEffect(None)
            self.stack.setCurrentIndex(index)
            eff_new = QGraphicsOpacityEffect(new)
            new.setGraphicsEffect(eff_new)
            anim_in = QPropertyAnimation(eff_new, b"opacity", self)
            anim_in.setDuration(170)
            anim_in.setStartValue(0.0)
            anim_in.setEndValue(1.0)
            anim_in.finished.connect(lambda: new.setGraphicsEffect(None))
            self._tab_anim = anim_in
            anim_in.start()

        self._tab_anim.finished.connect(finish_out)
        self._tab_anim.start()

    # ---------- Worker data ----------

    def _on_monitor_data(self, data: dict) -> None:
        self.monitor_page.update_data(data)
        self.game_cpu = f"{data.get('cpu_load') or 0:.0f}%"
        gpu = data.get("gpu_load")
        self.game_gpu = f"{gpu:.0f}%" if gpu is not None else "—"
        if self.game_active:
            self.render_game()
        self._sync_pill_size()

    def set_game_mode(self, enabled):
        self.game_active = enabled
        self.game_fps = None
        self.game_bar.setVisible(enabled)
        if enabled and self._expanded:
            self.collapse()
        self.pill_music.setVisible(self._pill_has_music and not enabled)
        self._update_idle()
        self.render_game()
        self._sync_pill_size()
        self.update()

    def set_game_fps(self, value, source):
        self.game_fps = value
        self.game_label.setToolTip(source)
        self.frame_missing = source.startswith("Нет кадров")
        self.render_game()

    def render_game(self):
        cpu = getattr(self, "game_cpu", "—")
        gpu = getattr(self, "game_gpu", "—")
        fps = f"{self.game_fps} FPS  ·  " if self.game_fps else ("FPS —  ·  " if getattr(self,"frame_missing", False) else "FPS …  ·  ")
        ping = getattr(self, "game_ping", None)
        suffix = f"  ·  {ping} мс" if ping is not None else ""
        self.game_label.setText(f"{fps}CPU {cpu}  ·  GPU {gpu}{suffix}")
        self.game_eq.setVisible(self._pill_has_music)

    def _on_weather_data(self, data: dict) -> None:
        self.settings.weather_cache = data
        self.monitor_page.set_weather(data)
        self.pill_weather.setText(f"{data.get('icon', '')} {data.get('temp', '—')}°")
        save_settings(self.settings)

    def _show_discord(self):
        return self._voice_active and self.settings.discord_timer and not self.notice_active

    def _tick_clock(self):
        fmt = {1: "%H:%M:%S", 2: "%d.%m  ·  %H:%M"}.get(self.settings.idle_mode, "%H:%M")
        self.pill_clock.setText(time.strftime(fmt))

    def _update_idle(self):
        idle = not self.game_active and not self._pill_has_music
        self.pill_brand.setVisible(idle)
        self.pill_divider.setVisible(idle)
        self.pill_clock.setVisible(idle)
        self.pill_weather.setVisible(idle and self.settings.idle_mode == 3)
        self.badge.setVisible(self._show_discord())

    def refresh_capsule(self):
        self._tick_clock()
        self._update_idle()
        font = self.settings.timer_font.replace("'", "").replace(";", "")
        self.discord_time.setStyleSheet(f"font-family: '{font}'; font-weight: 600; font-size: 14px; color: #F7F7FF;")
        self.lyric_key = None
        self._display_track()
        if hasattr(self, "_geometry_anim"):
            self._sync_pill_size()

    def track_key(self):
        return self.media.get("artist", "") + "\n" + self.media.get("title", "")

    def _lookup_lyrics(self, key):
        from .actions import run
        from .capsule import lookup_lyrics
        artist, title = key.split("\n", 1)
        duration = self.media.get("duration")
        if key in self.lyric_cache:
            self.lyrics = self.lyric_cache[key]
            return
        self.lyric_status = "Ищу текст в LRCLIB…"
        if key in self.lyric_requests:
            return
        self.lyric_requests.add(key)

        def finish(lines, failed=False):
            self.lyric_requests.discard(key)
            if lines:
                if len(self.lyric_cache) >= 50:
                    self.lyric_cache.pop(next(iter(self.lyric_cache)))
                self.lyric_cache[key] = lines
            if self.lyric_key == key and not self.lyrics:
                self.lyrics = lines
                self.lyric_status = "" if lines else ("LRCLIB недоступен" if failed else "Нет синхронного текста")
                self._display_track()
        run(lambda: lookup_lyrics(artist, title, duration), finish, lambda _: finish([], True))

    def _display_track(self):
        if not self._pill_has_music or self.game_active:
            return
        from .capsule import read_lrc
        data = self.media
        progress = None
        mode = self.settings.music_mode
        title = data.get("title") or data.get("app") or "Музыка"
        pos = data.get("position")
        if mode == 4 and (pos is None or (pos == 0 and not data.get("duration"))):
            pos = time.monotonic() - self.track_started
        elif pos is not None:
            pos = max(0, pos + (time.monotonic() - self.position_time) * (data.get("rate") or 1))
        if mode == 1:
            title = time.strftime("%H:%M")
        elif mode == 2:
            title = data.get("artist") or title
        elif mode == 3:
            title = f"{int(pos)//60}:{int(pos)%60:02}" if pos is not None else "—:—"
        elif mode == 4:
            key = self.track_key()
            if key != self.lyric_key:
                self.lyric_key = key
                self.lyric_status = ""
                try:
                    from pathlib import Path
                    from ..config import ROOT
                    mapping = self.settings.lyric_files
                    path = mapping.get(key) or next((v for k, v in mapping.items() if k.strip().casefold()==key.strip().casefold()), None)
                    if not path:
                        names = {title.casefold(), (data.get("artist","")+" - "+title).casefold()}
                        path = next((p for p in (ROOT/"lyrics").glob("*.lrc") if p.stem.casefold() in names), None)
                    self.lyrics = read_lrc(path) if path else []
                except (KeyError, OSError, ValueError):
                    self.lyrics = []
                if not self.lyrics and data.get("title"):
                    self._lookup_lyrics(key)
            from bisect import bisect_right
            i = bisect_right(self.lyrics, pos, key=lambda pair: pair[0]) - 1
            if i >= 0 and self.lyrics[i][1]:
                start, title = self.lyrics[i]
                end = self.lyrics[i+1][0] if i+1 < len(self.lyrics) else data.get("duration") or start+4
                progress = min(1., (pos-start)/max(.1, end-start))
        label = self.pill_music_label
        label.progress = progress
        label.setText(title)
        label.update()
        label.setToolTip(self.lyric_status if mode == 4 and self.lyric_status else title)

    def _on_media_data(self, data: dict) -> None:
        if not self._pill_has_music or (data.get("artist"),data.get("title")) != (self.media.get("artist"),self.media.get("title")):
            self.track_started = time.monotonic()
        self.media = data
        self.position_time = time.monotonic()
        self.monitor_page.set_media(data)
        playing = bool(data.get("playing"))
        if playing == self._pill_has_music and not playing:
            return
        self._pill_has_music = playing
        self._update_idle()
        self.pill_music.setVisible(playing and not self.game_active)
        self.game_eq.setVisible(playing)
        if playing:
            self._display_track()
            art = data.get("art", b"")
            if getattr(self, "_pill_cover", None) is not art:
                self._pill_cover = art
                pm = QPixmap()
                if art and pm.loadFromData(art):
                    from .capsule import cover
                    self.pill_art.setPixmap(cover(pm))
                else:
                    self.pill_art.setText("♫")
        self._sync_pill_size()

    # ---------- Dragging ----------

    def _is_interactive(self, pos: QPoint) -> bool:
        from PyQt6.QtWidgets import QAbstractButton, QAbstractSlider, QLineEdit, QPlainTextEdit, QAbstractItemView

        child = self.childAt(pos)
        while child is not None and child is not self:
            if isinstance(child, (QAbstractButton, QAbstractSlider, QLineEdit, QPlainTextEdit, QAbstractItemView)):
                return True
            child = child.parentWidget()
        return False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._is_interactive(event.position().toPoint()):
            self._drag_active = True
            self._drag_moved = False
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_active and event.buttons() & Qt.MouseButton.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if not self._drag_moved:
                if (new_pos - self.pos()).manhattanLength() <= 3:
                    return
                self._drag_moved = True
                if getattr(self, "_transitioning", False):
                    # Complete the swap even if dragging interrupts a collapse.
                    self._geometry_anim.setCurrentTime(self._geometry_anim.duration())
                else:
                    self._geometry_anim.stop()
            monitor = QApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
            screen = monitor.availableGeometry()
            new_pos.setX(max(screen.left(), min(new_pos.x(), screen.right() + 1 - self.width())))
            new_pos.setY(max(screen.top(), min(new_pos.y(), screen.bottom() + 1 - self.height())))
            self.move(new_pos)
            self._current_rect = QRect(new_pos, self.size())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        moved_pill = self._drag_active and self._drag_moved and not self._expanded
        was_click = self._drag_active and not self._drag_moved
        self._drag_active = False
        self._drag_moved = False
        if moved_pill:
            self.settings.pill_center_x = self.x() + self.width() // 2
            self.settings.pill_top_y = self.y()
            save_settings(self.settings)
            self._sync_pill_size()
        if was_click and not self._is_interactive(event.position().toPoint()):
            self.collapse() if self._expanded else self.expand()
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self._make_menu().exec(event.globalPos())

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_overlay()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.expand()
