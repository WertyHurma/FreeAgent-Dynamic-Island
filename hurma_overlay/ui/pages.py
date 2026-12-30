"""Overlay pages: Monitoring, Launcher, Notes, AI, Settings."""

from __future__ import annotations

from ..assistant_api import ENDPOINT, MODEL, KEY_HINT, Request, provider_endpoint
from ..credentials import load_key, save_key
import base64
import re
import json
import os
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QByteArray, QBuffer, QIODevice, QThread, Qt, QSize, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QComboBox,
    QColorDialog,
    QDialog,
    QDoubleSpinBox,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import system, workers
from ..config import ACCENTS, LAUNCHER_FILE, NOTES_DIR, NOTES_FILE, load_json, save_json
from .theme import MUTED, TEXT
from .widgets import ChoiceTabs, HoverCard, MetricCard, ToggleSwitch



def glass_row() -> QFrame:
    frame = QFrame()
    frame.setObjectName("glassRow")
    frame.setStyleSheet(
        "QFrame#glassRow { background: rgba(255,255,255,0.035); "
        "border: 1px solid rgba(255,255,255,0.08); border-radius: 16px; }"
    )
    return frame


def section_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"color: {TEXT}; font-size: 17px; font-weight: 700;")
    return label


def muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("muted")
    return label


def icon_to_b64(pixmap: QPixmap | None) -> str:
    if pixmap is None or pixmap.isNull():
        return ""
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buf, format="PNG")
    buf.close()
    return base64.b64encode(bytes(ba)).decode("ascii")


def b64_to_pixmap(data: str, size: int = 40) -> QPixmap | None:
    if not data:
        return None
    try:
        pm = QPixmap()
        pm.loadFromData(QByteArray(base64.b64decode(data)), "PNG")
        return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    except Exception:
        return None


def letter_pixmap(text: str, accent: str, size: int = 40) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    from PyQt6.QtGui import QPainter

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(accent)
    c.setAlpha(48)
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(0, 0, size, size, 10, 10)
    p.setPen(QColor(accent))
    p.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, (text[:1] or "?").upper())
    p.end()
    return pm


class BasePage(QWidget):
    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.accent = accent
        self.setObjectName("page")

    def set_accent(self, accent: str) -> None:
        self.accent = accent

    @contextmanager
    def dialog_owner(self):
        owner = self.window()
        top = getattr(getattr(owner, 'settings', None), 'always_on_top', False)
        if top:
            system.set_topmost(int(owner.winId()), False)
        try:
            owner._dialog_open = True
            yield owner
        finally:
            owner._dialog_open = False
            if top:
                system.set_topmost(int(owner.winId()), True)


# ---------- Monitoring ----------

class MonitoringPage(BasePage):
    """Live metrics + weather + now playing."""

    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(accent, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 0, 4, 4)
        outer.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(2, 0, 8, 4)
        lay.setSpacing(12)
        scroll.setWidget(host)
        host.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(scroll)

        top = QHBoxLayout()
        top.addWidget(section_title("Мониторинг ПК"))
        top.addStretch()
        self.discord = muted("")
        top.addWidget(self.discord)
        live = QLabel("● LIVE")
        live.setObjectName("liveLabel")
        live.setStyleSheet(f"color: {accent}; font-size: 11px; font-weight: 700;")
        top.addWidget(live)
        lay.addLayout(top)

        from .dashboard import ElidedLabel, QuickAsk, Transport
        from .symbols import glyph
        self.quick = QuickAsk(accent)
        lay.addWidget(self.quick)
        # Weather + music cards
        duo = QHBoxLayout()
        duo.setSpacing(12)
        self.weather_card = glass_row()
        wc = QHBoxLayout(self.weather_card)
        wc.setContentsMargins(14, 10, 14, 10)
        self.weather_icon = QLabel("🌤")
        self.weather_icon.setStyleSheet("font-size: 28px;")
        wc.addWidget(self.weather_icon)
        winfo = QVBoxLayout()
        winfo.setSpacing(1)
        self.weather_temp = QLabel("—°")
        self.weather_temp.setStyleSheet(f"color: {TEXT}; font-size: 18px; font-weight: 700;")
        self.weather_desc = ElidedLabel("Загрузка погоды…")
        self.weather_desc.setObjectName("muted")
        winfo.addWidget(self.weather_temp)
        winfo.addWidget(self.weather_desc)
        wc.addLayout(winfo,1)
        duo.addWidget(self.weather_card, 1)

        self.music_card = glass_row()
        mc = QHBoxLayout(self.music_card)
        mc.setContentsMargins(10, 8, 14, 8)
        mc.setSpacing(10)
        self.music_art = QLabel()
        self.music_art.setFixedSize(42, 42)
        self.music_art.setStyleSheet("border-radius: 21px; background: rgba(255,255,255,0.06);")
        mc.addWidget(self.music_art)
        minfo = QVBoxLayout()
        minfo.setSpacing(1)
        self.music_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.music_art.setPixmap(glyph("music","#aaaee8",22))
        self.music_title = ElidedLabel("Музыка не играет")
        self.music_title.setStyleSheet(f"color: {TEXT}; font-size: 13px; font-weight: 600;")
        self.music_artist = ElidedLabel("Откройте плеер")
        self.music_artist.setObjectName("muted")
        minfo.addWidget(self.music_title)
        minfo.addWidget(self.music_artist)
        mc.addLayout(minfo, 1)
        self.transport = Transport()
        mc.addWidget(self.transport)
        self.music_card.setStyleSheet("""
            QFrame#glassRow {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                stop:0 #232433,stop:1 #191a24);border:1px solid #333548;border-radius:18px}
        """)
        duo.addWidget(self.music_card, 1)
        lay.addLayout(duo)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {
            key: MetricCard(title, accent)
            for key, title in (
                ("cpu_load", "Процессор"),
                ("gpu_load", "Видеокарта"),
                ("ram_percent", "Оперативная память"),
            )
        }
        for i, key in enumerate(self.cards):
            grid.addWidget(self.cards[key], 0, i)
            grid.setColumnStretch(i,1)
        lay.addLayout(grid)
        network = glass_row()
        net = QHBoxLayout(network)
        net.setContentsMargins(15,9,16,9)
        signal = QLabel()
        signal.setPixmap(glyph("network","#90caff",18))
        net.addWidget(signal)
        net.addWidget(QLabel("Сеть"))
        net.addStretch()
        self.traffic = QLabel("↓ —    ↑ —")
        self.traffic.setStyleSheet("color:#c1cbe4; font: 600 12px 'Segoe UI';")
        net.addWidget(self.traffic)
        lay.addWidget(network)
        from .inbox import Inbox
        self.inbox = Inbox()
        lay.addWidget(self.inbox)
        lay.addStretch()


    def set_accent(self, accent: str) -> None:
        super().set_accent(accent)
        self.quick.set_accent(accent)
        for card in self.cards.values():
            card.set_accent(accent)
        live = self.findChild(QLabel, "liveLabel")
        if live:
            live.setStyleSheet(f"color: {accent}; font-size: 11px; font-weight: 700;")

    def update_data(self, data: dict) -> None:
        self.traffic.setText(f"↓  Приём   {data.get('down',0):.2f} Мбит/с         ↑  Передача   {data.get('up',0):.2f} Мбит/с")
        for device, label in (("cpu", "Процессор"), ("gpu", "Видеокарта")):
            card = self.cards[device + "_load"]
            name = data.get(device + "_name")
            card.setToolTip(str(name or label))
        self.cards["cpu_load"].update_metric(data.get("cpu_load"))
        temp = data.get("gpu_temp")
        self.cards["gpu_load"].update_metric(data.get("gpu_load"), "%", f"{temp:g} °C" if temp is not None else "— °C")
        self.cards["ram_percent"].update_metric(
            data.get("ram_percent"), "%", f"{data.get('ram_used') or '—'} / {data.get('ram_total') or '—'} ГБ"
        )
    def set_weather(self, data: dict) -> None:
        self.weather_icon.setText(data.get("icon", "🌤"))
        self.weather_temp.setText(f"{data.get('temp', '—')}°")
        self.weather_desc.setText(f"{data.get('city', '')} • {data.get('description', '')} • {data.get('min', '—')}°/{data.get('max', '—')}°")

    def set_media(self, data: dict) -> None:
        title = data.get("title", "")
        artist = data.get("artist", "")
        self.transport.sync(data)
        self.music_title.setText(title or "Музыка не играет")
        self.music_artist.setText(
            "  ·  ".join(filter(None,(artist,data.get("album")))) or ("Без исполнителя" if title else "Откройте плеер")
        )
        art = data.get("art", b"")
        if getattr(self, "_last_art", None) is art:
            return
        self._last_art = art
        pm = QPixmap()
        if art and pm.loadFromData(art):
            from .capsule import cover
            self.music_art.setPixmap(cover(pm, 42))
        else:
            from .symbols import glyph
            self.music_art.setPixmap(glyph("music","#aaaee8",22))


# ---------- Launcher ----------

class AddAppDialog(QDialog):
    def __init__(self, accent: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Добавить приложение")
        self.setMinimumWidth(410)
        self.setStyleSheet(f"QDialog {{ background: #161920; color: {TEXT}; }}")
        self.accent = accent

        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.addWidget(section_title("Новая карточка"))

        self.icon_preview = QLabel()
        self.icon_preview.setFixedSize(48, 48)
        self.icon_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.icon_preview)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Название (например, Cyberpunk 2077)")
        lay.addWidget(muted("Название"))
        lay.addWidget(self.name_edit)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(r"C:\Games\game.exe или ярлык .lnk")
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.browse)
        path_row.addWidget(self.path_edit)
        path_row.addWidget(browse)
        lay.addWidget(muted("Путь к .exe или ярлыку"))
        lay.addLayout(path_row)
        self.path_edit.textChanged.connect(self._preview_icon)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите приложение или ярлык", "",
            "Исполняемые и ярлыки (*.exe *.lnk);;Все файлы (*.*)",
        )
        if path:
            self.path_edit.setText(path)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(path).stem)

    def _preview_icon(self, path: str) -> None:
        pm = system.extract_file_icon(path, 48) if path else None
        self.icon_preview.setPixmap(pm or letter_pixmap(self.name_edit.text() or "?", self.accent, 48))

    def result_data(self) -> dict[str, str] | None:
        path = self.path_edit.text().strip().strip('"')
        name = self.name_edit.text().strip() or (Path(path).stem if path else "")
        if not path or not (Path(path).exists() or Path(system.resolve_shortcut(path)).exists()):
            return None
        return {"name": name, "path": path, "icon": icon_to_b64(system.extract_file_icon(path, 64))}


class LauncherPage(BasePage):
    """Grid of app/game cards + prominent Add card."""

    def __init__(self, accent: str, toast: Callable[[str], None], parent=None) -> None:
        super().__init__(accent, parent)
        self.toast = toast
        self.entries: list[dict[str, str]] = load_json(LAUNCHER_FILE, [])
        if not isinstance(self.entries, list):
            self.entries = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 4)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(section_title("Приложения"))
        top.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск…")
        self.search.setFixedWidth(180)
        self.search.textChanged.connect(lambda _: self.render_cards())
        add = QPushButton("＋  Добавить приложение")
        add.setObjectName("addApp")
        add.setCursor(Qt.CursorShape.PointingHandCursor)
        add.setFixedHeight(38)
        self.add_button = add
        self.style_add_button()
        add.clicked.connect(self.add_app)
        top.addWidget(self.search)
        top.addWidget(add)
        lay.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(2, 4, 8, 8)
        self.grid.setSpacing(12)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        for column in range(3):
            self.grid.setColumnStretch(column, 1)
        self.scroll.setWidget(self.container)
        self.container.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        lay.addWidget(self.scroll)
        self._grid_width = -1
        self._grid_cols = -1
        self.render_cards()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        width = max(280, self.container.width() - 10)
        cols = 3
        if abs(width - self._grid_width) < 30 and cols == self._grid_cols:
            return
        self._grid_width, self._grid_cols = width, cols
        self.render_cards()

    def set_accent(self, accent: str) -> None:
        super().set_accent(accent)
        self._grid_width = -1
        self.style_add_button()
        self.render_cards()

    def style_add_button(self):
        color = QColor(self.accent)
        rgb = f"{color.red()},{color.green()},{color.blue()}"
        self.add_button.setStyleSheet(
            f"QPushButton#addApp {{ background:rgba({rgb},42); color:#F7F8FF; border:1px solid rgba({rgb},160);"
            "border-radius:12px; font-size:13px; font-weight:600; padding:0 15px; }"
            f"QPushButton#addApp:hover {{ background:rgba({rgb},88); border-color:{self.accent}; }}"
            f"QPushButton#addApp:pressed {{ background:rgba({rgb},130); }}")

    def add_app(self) -> None:
        with self.dialog_owner() as owner:
            path, _ = QFileDialog.getOpenFileName(owner, "Добавить программу", "", "Программы и ярлыки (*.exe *.lnk)")
        if not path:
            return
        if not Path(path).is_file() or Path(path).suffix.lower() not in (".exe", ".lnk"):
            self.toast("Укажите существующий .exe или ярлык")
            return
        self.entries.insert(0, {"path": path, "name": Path(path).stem, "icon": icon_to_b64(system.extract_file_icon(path, 64))})
        self.search.clear()
        save_json(LAUNCHER_FILE, self.entries)
        self.render_cards()
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(0))
        self.toast("Приложение добавлено")

    def _remove(self, index: int) -> None:
        self.entries.pop(index)
        save_json(LAUNCHER_FILE, self.entries)
        self.render_cards()
        self.toast("Удалено")

    def render_cards(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

        query = self.search.text().strip().lower()
        visible = [
            (i, e) for i, e in enumerate(self.entries)
            if query in e.get("name", "").lower() or query in e.get("path", "").lower()
        ]
        width = max(280, self.container.width() - 10)
        cols = 3
        self._grid_width, self._grid_cols = width, cols

        if not self.entries and not query:
            add_card = QPushButton("＋  Добавить игру / программу")
            add_card.setObjectName("ghost")
            add_card.setStyleSheet(
                f"QPushButton#ghost {{ border: 2px dashed {self.accent}; border-radius: 16px; "
                f"color: {self.accent}; font-size: 15px; font-weight: 600; padding: 26px 40px; }}"
                f"QPushButton#ghost:hover {{ background: rgba(255, 255, 255, 16); }}"
            )

            add_card.setCursor(Qt.CursorShape.PointingHandCursor)
            add_card.clicked.connect(self.add_app)
            self.grid.addWidget(add_card, 0, 0, 1, cols, Qt.AlignmentFlag.AlignCenter)
            return

        for pos, (index, entry) in enumerate(visible):
            row, col = divmod(pos, cols)
            card = HoverCard(self.container, 14)
            card.setObjectName("hoverCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setFixedHeight(82)


            inner = QHBoxLayout(card)
            inner.setContentsMargins(12, 10, 10, 10)
            inner.setSpacing(10)

            icon_label = QLabel()
            pm = b64_to_pixmap(entry.get("icon", ""), 44) or letter_pixmap(entry.get("name", "?"), self.accent, 44)
            icon_label.setPixmap(pm)
            icon_label.setFixedSize(44, 44)
            inner.addWidget(icon_label)

            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            name = QLabel(entry.get("name", "Без названия"))
            name.setStyleSheet(f"color: {TEXT}; font-size: 13px; font-weight: 600;")
            name.setWordWrap(True)
            path_lbl = QLabel(Path(entry.get("path", "")).name)
            path_lbl.setObjectName("muted")
            path_lbl.setStyleSheet(f"color: {MUTED}; font-size: 11px;")
            text_col.addWidget(name)
            text_col.addWidget(path_lbl)
            inner.addLayout(text_col, 1)

            remove = QPushButton("⋯")
            remove.setObjectName("ghost")
            remove.setFixedSize(30, 30)
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.setStyleSheet("QPushButton {padding:0; border-radius:9px; font-size:16px; background:#21242F; color:white;}"
                                "QPushButton:hover {background:#393E52;} QPushButton::menu-indicator {image:none;width:0;}")
            remove.setToolTip("Управление программой")
            menu = QMenu(remove)
            menu.addAction("Открыть", lambda p=entry['path']: self._launch(p))
            menu.addAction("Закрыть окна", lambda p=entry['path']: self._control(p, False))
            menu.addAction("Выключить / включить звук", lambda p=entry['path']: self._control(p, True))
            menu.addSeparator()
            menu.addAction("Убрать из приложений", lambda _=False, i=index: QTimer.singleShot(0, lambda: self._remove(i)))
            remove.setMenu(menu)
            inner.addWidget(remove, 0, Qt.AlignmentFlag.AlignTop)

            card.mousePressEvent = lambda _e, p=entry["path"]: self._launch(p)
            self.grid.addWidget(card, row, col)

        if not visible and query:
            empty = muted("Ничего не найдено")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.grid.addWidget(empty, 0, 0, 1, cols)

    def _control(self, path: str, sound: bool) -> None:
        try:
            self.toast(system.control_app(path, sound))
        except Exception as exc:
            self.toast(f"Не удалось: {exc}")

    def _launch(self, path: str) -> None:
        try:
            system.open_path(path)
            self.toast("Запускается…")
        except Exception as exc:
            self.toast(f"Ошибка запуска: {exc}")


# ---------- Multiple notes ----------

class PhotoEditor(QPlainTextEdit):
    photos = pyqtSignal(list)

    def canInsertFromMimeData(self, source):
        return source.hasImage() or source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
        if paths:
            self.photos.emit(paths)
        elif source.hasImage():
            self.photos.emit([source.imageData()])
        else:
            super().insertFromMimeData(source)


class NotesPage(BasePage):
    """Sidebar of separate note windows + editor with autosave."""

    def __init__(self, accent: str, toast: Callable[[str], None] | None = None, parent=None) -> None:
        super().__init__(accent, parent)
        self.toast = toast or (lambda _text: None)
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
        self.notes: list[dict[str, str]] = self._load_notes()
        if not self.notes:
            legacy = ""
            if NOTES_FILE.exists():
                try:
                    legacy = NOTES_FILE.read_text(encoding="utf-8")
                except OSError:
                    pass
            self.notes = [self._new_note_data("Моя заметка", legacy)]
            self._save_all()

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 0, 4, 4)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(section_title("Быстрые заметки"))
        head.addStretch()
        self.status = muted("Автосохранение включено")
        head.addWidget(self.status)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(10)

        # Sidebar
        side = glass_row()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(8, 8, 8, 8)
        sl.setSpacing(6)
        new_btn = QPushButton("+ Новая заметка")
        new_btn.setObjectName("primary")
        new_btn.clicked.connect(self.new_note)
        sl.addWidget(new_btn)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по заметкам")
        self.search.textChanged.connect(self._filter_notes)
        sl.addWidget(self.search)
        self.empty = muted("Ничего не найдено")
        sl.addWidget(self.empty)
        self.note_list = QListWidget()
        self.note_list.setSpacing(4)
        self.note_list.currentRowChanged.connect(self._select_note)
        sl.addWidget(self.note_list, 1)
        del_btn = QPushButton("Удалить заметку")
        del_btn.setObjectName("ghost")
        del_btn.clicked.connect(self.delete_note)
        sl.addWidget(del_btn)
        body.addWidget(side, 0)

        # Editor
        editor_card = self.editor_card = glass_row()
        self.delete_button = del_btn
        el = QVBoxLayout(editor_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(10)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Название заметки")
        self.title_edit.setStyleSheet(f"color: {TEXT}; font-size: 16px; font-weight: 700; padding: 8px;")
        el.addWidget(self.title_edit)
        self.editor = PhotoEditor()
        self.editor.photos.connect(self._attach)
        self.editor.setPlaceholderText("Пишите здесь или перетащите фото…")
        el.addWidget(self.editor, 1)
        photo_bar = QHBoxLayout()
        attach = QPushButton("+ Прикрепить фото")
        attach.clicked.connect(self._pick_photos)
        del_photo = QPushButton("Удалить фото")
        del_photo.setObjectName("ghost")
        del_photo.clicked.connect(self._remove_selected_photo)
        photo_bar.addWidget(attach)
        photo_bar.addWidget(del_photo)
        photo_bar.addStretch()
        el.addLayout(photo_bar)

        self.photos = QListWidget()
        self.photos.setViewMode(QListWidget.ViewMode.IconMode)
        self.photos.setIconSize(QSize(88, 66))
        self.photos.setFixedHeight(94)
        self.photos.itemDoubleClicked.connect(self._view_photo)
        self.photos.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.photos.customContextMenuRequested.connect(self._photo_context_menu)
        el.addWidget(self.photos)

        body.addWidget(editor_card, 1)
        root.addLayout(body, 1)

        self._loading = True
        self._render_list()
        self.note_list.setCurrentRow(0)
        self._select_note(0)
        self._loading = False
        self.title_edit.textChanged.connect(self._on_edited)
        self.editor.textChanged.connect(self._on_edited)

    @staticmethod
    def _photo_path(key):
        return NOTES_DIR / 'photos' / (Path(key).name + '.png')

    def _pick_photos(self):
        with self.dialog_owner() as owner:
            paths, _ = QFileDialog.getOpenFileNames(owner, "Прикрепить фото", "", "Фото (*.png *.jpg *.jpeg *.bmp *.webp *.gif)")
        self._attach(paths)

    def _attach(self, sources):
        note = self._current()
        if not note:
            return
        for source in sources:
            image = source.toImage() if isinstance(source, QPixmap) else QImage(source)
            key = os.urandom(12).hex()
            path = self._photo_path(key)
            try:
                path.parent.mkdir(exist_ok=True)
                if image.isNull() or not image.save(str(path), 'PNG'):
                    raise OSError('Не удалось сохранить фото')
            except OSError as exc:
                self.toast(str(exc))
                continue
            note.setdefault('photos', []).append(key)
        self._save_now()
        self._show_photos(note)

    def _show_photos(self, note):
        self.photos.clear()
        for key in note.get('photos', []):
            item = QListWidgetItem(QIcon(str(self._photo_path(key))), '', self.photos)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip('Открыть двойным щелчком')
        self.photos.setVisible(self.photos.count() > 0)

    def _view_photo(self, item):
        try:
            os.startfile(self._photo_path(item.data(Qt.ItemDataRole.UserRole)))
        except OSError as exc:
            self.toast(str(exc))
    def _photo_context_menu(self, pos) -> None:
        item = self.photos.itemAt(pos)
        if not item:
            return
        self.photos.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("Открыть фото", lambda: self._view_photo(item))
        menu.addAction("Спросить AI о фото", lambda: self.window().actions.ask(
            "Опиши фотографию из заметки.", QImage(str(self._photo_path(item.data(Qt.ItemDataRole.UserRole))))))
        menu.addAction("Удалить фото", lambda: QTimer.singleShot(0, self._remove_selected_photo))
        menu.exec(self.photos.mapToGlobal(pos))

    def _remove_selected_photo(self) -> None:
        note = self._current()
        item = self.photos.currentItem()
        if not note or not item:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        photos = note.get("photos", [])
        if key in photos:
            photos.remove(key)
        try:
            self._photo_path(key).unlink(missing_ok=True)
        except OSError:
            pass
        row = self.photos.row(item)
        self.photos.takeItem(row)
        self.photos.setVisible(self.photos.count() > 0)
        self._save_all()
        self.toast("Фото удалено")

    @staticmethod
    def _new_note_data(title: str, body: str = "") -> dict[str, str]:
        return {
            "id": os.urandom(6).hex(),
            "title": title,
            "body": body,
            "updated": time.strftime("%H:%M"),
        }

    def _load_notes(self) -> list[dict[str, str]]:
        out = []
        for p in sorted(NOTES_DIR.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("id"):
                    out.append(data)
            except Exception:
                continue
        return out

    def _save_all(self) -> None:
        for note in self.notes:
            try:
                (NOTES_DIR / f"{note['id']}.json").write_text(
                    json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                pass

    def _current(self) -> dict[str, str] | None:
        row = self.note_list.currentRow()
        return self.notes[row] if 0 <= row < len(self.notes) else None

    def _render_list(self) -> None:
        row = self.note_list.currentRow()
        self.note_list.blockSignals(True)
        self.note_list.clear()
        for note in self.notes:
            preview = note.get("body", "").replace("\n", " ")[:34] or "Пустая заметка"
            item = QListWidgetItem(f"{note.get('title') or 'Без названия'}\n{preview}")
            item.setToolTip(note.get("title", ""))
            self.note_list.addItem(item)
        self.note_list.setCurrentRow(min(max(0, row), len(self.notes) - 1))
        self.note_list.blockSignals(False)
        self._filter_notes()

    def _filter_notes(self, *_):
        query = self.search.text().strip().casefold()
        matches = []
        for i, note in enumerate(self.notes):
            found = query in (note.get("title", "") + " " + note.get("body", "")).casefold()
            self.note_list.item(i).setHidden(not found)
            if found:
                matches.append(i)
        self.empty.setVisible(not matches)
        self.editor_card.setEnabled(bool(matches))
        self.delete_button.setEnabled(bool(matches))
        if self.note_list.currentRow() not in matches:
            self.note_list.setCurrentRow(matches[0] if matches else -1)
        if not matches:
            self._loading = True
            self.title_edit.clear()
            self.editor.clear()
            self.photos.clear()
            self._loading = False

    def _select_note(self, row: int) -> None:
        note = self._current()
        if not note:
            return
        self._loading = True
        self.title_edit.setText(note.get("title", ""))
        self.editor.setPlainText(note.get("body", ""))
        self._show_photos(note)
        self._loading = False

    def new_note(self) -> None:
        self.search.clear()
        note = self._new_note_data(f"Заметка {len(self.notes) + 1}")
        self.notes.insert(0, note)
        self._save_all()
        self._render_list()
        self.note_list.setCurrentRow(0)
        self._select_note(0)
        self.title_edit.setFocus()
        self.toast("Новая заметка")

    def delete_note(self) -> None:
        note = self._current()
        if not note:
            return
        self.search.clear()
        (NOTES_DIR / f"{note['id']}.json").unlink(missing_ok=True)
        for key in note.get('photos', []):
            self._photo_path(key).unlink(missing_ok=True)
        self.notes = [n for n in self.notes if n["id"] != note["id"]]
        if not self.notes:
            self.notes = [self._new_note_data("Моя заметка")]
        self._save_all()
        self._render_list()
        self.note_list.setCurrentRow(0)
        self._select_note(0)
        self.toast("Заметка удалена")

    def _on_edited(self) -> None:
        if self._loading:
            return
        note = self._current()
        if not note:
            return
        note["title"] = self.title_edit.text()
        note["body"] = self.editor.toPlainText()
        note["updated"] = time.strftime("%H:%M")
        item = self.note_list.currentItem()
        item.setText((note["title"] or "Без названия") + "\n" + (note["body"].replace("\n", " ")[:34] or "Пустая заметка"))
        item.setToolTip(note["title"])
        self.status.setText("Сохранение…")
        from PyQt6.QtCore import QTimer

        QTimer.singleShot(500, lambda: self._save_now(note) if note in self.notes else None)

    def _save_now(self, note=None) -> None:
        note = note or self._current()
        if note:
            try:
                (NOTES_DIR / f"{note['id']}.json").write_text(
                    json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                self.status.setText("Не удалось сохранить заметку")
                return
            self.status.setText(f"Сохранено • {note['updated']}")


class ClipboardPage(BasePage):
    def __init__(self, accent, toast):
        super().__init__(accent)
        self.entries = []
        self.toast = toast
        self.clip = QApplication.clipboard()
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(section_title("Буфер обмена"))
        header.addStretch()
        header.addWidget(muted("Автоматически · последние 20 элементов"))
        root.addLayout(header)
        root.addWidget(muted("Текст и снимки Win+Shift+S хранятся в памяти до выхода или очистки истории."))
        self.listing = QListWidget()
        self.listing.setIconSize(QSize(72, 48))
        self.listing.setSpacing(3)
        split = QHBoxLayout()
        split.addWidget(self.listing, 2)
        self.preview = QLabel("Выберите снимок для просмотра")
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.setWordWrap(True)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background: #101117; border: 1px solid #363746; border-radius: 14px; padding: 8px;")
        self.preview.setMinimumSize(250, 140)
        from PyQt6.QtWidgets import QSizePolicy
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        split.addWidget(self.preview, 3)
        root.addLayout(split, 1)
        self.listing.currentRowChanged.connect(self._preview)
        self.info = muted("Скопируйте текст или сделайте скриншот.")
        root.addWidget(self.info)
        buttons = QHBoxLayout()
        for title, action in (("Добавить из буфера", self.capture), ("Скопировать", self.restore),
                              ("Удалить", self.remove), ("Очистить историю", self.clear)):
            button = QPushButton(title)
            if title == "Скопировать":
                button.setObjectName("primary")
            button.clicked.connect(action)
            buttons.addWidget(button)
        root.addLayout(buttons)
        self.listing.itemDoubleClicked.connect(self.restore)
        self.clip.dataChanged.connect(self.capture)


    def _preview(self, index):
        self.preview.clear()
        if 0 <= index < len(self.entries):
            value = self.entries[index]
            if isinstance(value, QImage):
                self.preview.setPixmap(QPixmap.fromImage(value).scaled(
                    max(200, self.preview.width()-20), max(100, self.preview.height()-20),
                    Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            else:
                self.preview.setText(value[:450])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._preview(self.listing.currentRow())


    def capture(self, *_):
        mime = self.clip.mimeData()
        if not mime or any("ExcludeClipboardContentFromMonitorProcessing" in f for f in mime.formats()):
            return
        if mime.hasImage():
            value = self.clip.image()
            if value.isNull() or value.sizeInBytes() > 32 * 1024**2:
                self.info.setText("Изображение недоступно или больше 32 МБ.")
                return
            item = QListWidgetItem(f"{time.strftime('%H:%M:%S')}   ·   {value.width()} × {value.height()}")
            item.setIcon(QIcon(QPixmap.fromImage(value.scaled(72, 48, Qt.AspectRatioMode.KeepAspectRatio))))
        elif mime.hasText() and mime.text():
            value = mime.text()
            if len(value) > 500000:
                self.info.setText("Слишком длинный текст для истории.")
                return
            item = QListWidgetItem(" ".join(value[:190].split()))
        else:
            self.info.setText("Поддерживаются текст и изображения.")
            return
        if self.entries and self.entries[0] == value:
            return
        self.entries.insert(0, value)
        self.listing.insertItem(0, item)
        while len(self.entries) > 20 or sum(x.sizeInBytes() for x in self.entries if isinstance(x, QImage)) > 64 * 1024**2:
            self.entries.pop()
            self.listing.takeItem(self.listing.count()-1)
        self.listing.setCurrentRow(0)
        self._preview(0)
        self.info.setText("Двойной щелчок копирует элемент в системный буфер.")

    def restore(self, *_):
        i = self.listing.currentRow()
        if i >= 0:
            value = self.entries[i]
            if isinstance(value, QImage):
                self.clip.setImage(value)
            else:
                self.clip.setText(value)
            self.toast("Скопировано")

    def remove(self):
        i = self.listing.currentRow()
        if i >= 0:
            self.entries.pop(i)
            self.listing.takeItem(i)
            self._preview(self.listing.currentRow())

    def clear(self):
        self.entries.clear()
        self.listing.clear()
        self.preview.clear()
        self.info.setText("История пуста")


class PromptEdit(PhotoEditor):
    submitted = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.submitted.emit()
        else:
            super().keyPressEvent(event)



# ---------- AI chat ----------

def clean_reply(text):
    return re.sub(r"<think\b[^>]*>.*?(?:</think>|$)", "", text or "", flags=re.I | re.S).strip()


_requests = set()


class AiRequestWorker(QThread):
    operation = pyqtSignal(object, str, object, object)
    entries = None
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, endpoint: str, model: str, api_key: str, messages: list[dict[str, str]]) -> None:
        super().__init__()
        self.endpoint, self.model, self.api_key, self.messages = endpoint, model, api_key, messages

        self.request = Request()

    def cancel(self):
        self.request.cancel()
        if self.entries is not None:
            from ..native import call
            call("agent_cancel")

    def interact(self, title, payload):
        import queue
        self.request.check()
        reply = queue.Queue()
        self.operation.emit(self, title, payload, reply)
        while True:
            self.request.check()
            try:
                result = reply.get(timeout=0.1)
            except queue.Empty:
                continue
            if isinstance(result, Exception):
                raise result
            return result

    def run(self):
        try:
            def complete(messages):
                return clean_reply(self.request.complete(self.endpoint, self.model, self.api_key, messages))
            if self.entries is not None:
                from ..agent import loop
                answer = loop(self, complete, self.interact)
            else:
                answer = complete(self.messages)
            if not self.request.stopped.is_set():
                self.finished_ok.emit(clean_reply(answer) or "(пустой ответ)")
        except Exception as exc:
            if not self.request.stopped.is_set():
                self.failed.emit(str(exc))


class AiPage(BasePage):
    def __init__(self, accent: str, settings, parent=None) -> None:
        super().__init__(accent, parent)
        self.settings = settings
        self.history: list[dict[str, str]] = []
        self._chat_log: list[tuple[str, str]] = []
        self._worker: AiRequestWorker | None = None
        self._attached_file: tuple[str, str] | None = None

        from PyQt6.QtWidgets import QStackedWidget
        from .web_chat import WebChat
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 0, 4, 4)
        top = QHBoxLayout()
        self.mode = ChoiceTabs("Режим помощника")
        self.mode.addTab("Веб-чат ИИ")
        self.mode.addTab("Системный агент (ПК)")
        top.addWidget(self.mode)
        outer.addLayout(top)
        self.views = QStackedWidget()
        outer.addWidget(self.views, 1)
        self.web = WebChat(settings)
        self.views.addWidget(self.web)
        agent_view = QWidget()
        self.views.addWidget(agent_view)
        self.mode.currentChanged.connect(self.views.setCurrentIndex)
        lay = QVBoxLayout(agent_view)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.status = QLabel()
        self.status.setStyleSheet("color:#a7b5cf;font-size:12px")
        top.addWidget(self.status, 1)
        from .actions import AssistantTools
        self.chat_controls = QWidget()
        controls = QHBoxLayout(self.chat_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        self.tools = AssistantTools(self, controls)
        clear = QPushButton("Новый чат", objectName="ghost")
        clear.setToolTip("Очистить историю, черновик и вложение")
        clear.clicked.connect(self.clear)
        controls.addWidget(clear)
        top.addWidget(self.chat_controls)
        for control in (self.status, self.chat_controls):
            control.hide()
            self.mode.currentChanged.connect(lambda index, widget=control: widget.setVisible(index == 1))

        from PyQt6.QtWidgets import QTextEdit, QButtonGroup, QSizePolicy
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.retry = QPushButton("Вернуть запрос")
        self.retry.clicked.connect(self.restore_request)
        self.retry.hide()
        self.last_request = None
        self.chat = QTextEdit()
        self.chat.setMinimumHeight(0)
        self.chat.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.chat.setReadOnly(True)
        self.chat.setUndoRedoEnabled(False)
        self.chat.setStyleSheet("QTextEdit { background:#10141e;color:#eef3ff;border:1px solid #293348;border-radius:16px;padding:12px 16px;font:14px 'Segoe UI'; }")
        self.chat.viewport().setStyleSheet("background-color:#10141e;")
        self.chat.viewport().installEventFilter(self)
        from PyQt6.QtWidgets import QStackedWidget
        self.workspace = QStackedWidget()
        self.workspace.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        home = QFrame()
        home.setObjectName("assistantHome")
        home.setStyleSheet("""
            QFrame#assistantHome {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                stop:0 #292644,stop:.53 #191b2e,stop:1 #14282f);
                border:1px solid #303e59;border-radius:18px}
            QLabel {background:transparent;color:#bccbe2}
            QPushButton {background:#232e44;border:1px solid #3c4d6c;
                border-radius:12px;padding:9px 16px;color:#ebf1ff}
            QPushButton:hover {background:#334566;border-color:#95b9ff}
        """)
        start = QVBoxLayout(home)
        start.setSpacing(10)
        start.addStretch()
        logo = QLabel()
        from .symbols import glyph
        logo.setPixmap(glyph("ai","#c0baff",50))
        self.headline = QLabel()
        self.headline.setStyleSheet("font:600 23px 'Segoe UI';color:#f4f7ff")
        self.hint = QLabel()
        for item in (logo, self.headline, self.hint):
            start.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)
        quick = QHBoxLayout()
        quick.addStretch()
        for symbol,title,action in (("screen","Экран",lambda: self.window().actions.capture(False, agent=True)),
                              ("mic","Диктовать", lambda: self.dictation.toggle()),
                              ("file","Файл", self._attach_file),
                              ("settings","Настроить ИИ", lambda: self.window().open_ai_settings())):
            button = QPushButton(QIcon(glyph(symbol,"#c6caff")),title)
            button.clicked.connect(action)
            quick.addWidget(button)
        quick.addStretch()
        start.addSpacing(6)
        start.addLayout(quick)
        start.addStretch()
        self.workspace.addWidget(home)
        self.workspace.addWidget(self.chat)
        lay.addWidget(self.workspace, 1)
        from .agent_panel import AgentPanel
        self.agent_panel = AgentPanel(self)
        lay.addWidget(self.agent_panel)

        modes = QHBoxLayout()
        modes.setSpacing(5)
        self.tasks = QButtonGroup(self)
        self.instructions = [
            None, "Сделай краткую выжимку. Выдели главное и следующие шаги, если они есть.",
            "Исправь ошибки, сохраняя смысл и тон. Верни только исправленный текст.",
            "Объясни материал простыми словами и приведи короткий пример.",
        ]
        for index, title in enumerate(("Диалог", "Сократить", "Исправить", "Объяснить")):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setToolTip(self.instructions[index] or "Обычный чат и действия на компьютере")
            button.setStyleSheet("""
                QPushButton {background:#1b2130;color:#b8c5da;padding:5px 10px;
                    border:1px solid #303a50;border-radius:11px;font-size:12px}
                QPushButton:hover {background:#293348}
                QPushButton:checked {background:#b4c5ff;color:#101729;border-color:#b4c5ff}
            """)
            self.tasks.addButton(button, index)
            modes.addWidget(button)
        modes.addStretch()
        modes.addWidget(self.retry)
        self.copy_btn = QPushButton("Копировать ответ")
        self.copy_btn.setObjectName("ghost")
        self.copy_btn.clicked.connect(self.copy_answer)
        self.copy_btn.hide()
        modes.addWidget(self.copy_btn)
        lay.addLayout(modes)
        self.file_bar = QHBoxLayout()
        self.file_label = QLabel("")
        self.file_label.setObjectName("muted")
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        self.file_label.setWordWrap(True)
        self.file_clear_btn = QPushButton("Убрать")
        self.file_clear_btn.setObjectName("ghost")
        self.file_clear_btn.clicked.connect(self._clear_attachment)
        self.file_label.setMaximumHeight(40)
        self.file_bar.addWidget(self.file_label)
        self.file_bar.addWidget(self.file_clear_btn)

        self.file_label.hide()
        self.file_clear_btn.hide()
        lay.addLayout(self.file_bar)

        row = QHBoxLayout()
        row.setSpacing(8)
        attach_btn = QPushButton(QIcon(glyph("file")), "")
        attach_btn.setObjectName("ghost")
        attach_btn.setFixedWidth(38)
        attach_btn.setToolTip("Прикрепить файл для анализа")
        attach_btn.clicked.connect(self._attach_file)
        self.input = PromptEdit()
        self.input.setToolTip("Enter — отправить, Shift + Enter — новая строка")
        self.input.setFixedHeight(66)
        self.input.setStyleSheet("""
            QPlainTextEdit {background:#171d29;color:#f4f6ff;border:1px solid #36435b;
                border-radius:14px;padding:8px 12px;font-size:14px}
            QPlainTextEdit:focus {border-color:#9bb3ff}
        """)
        self.input.setPlaceholderText("Сообщение или фото из буфера (Ctrl+V) · Enter для отправки")
        self.input.photos.connect(self._paste_image)
        self.input.submitted.connect(self.send)
        self.send_btn = QPushButton(QIcon(glyph("send","#141622")), "Отправить")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.submit_or_stop)
        row.addWidget(attach_btn)
        row.addWidget(self.input)
        from .dictation import Dictation
        lay.addLayout(row)
        self.dictation = Dictation(self, row, lay)
        row.addWidget(self.send_btn)
        self.tasks.idClicked.connect(self.mode_changed)
        self.tasks.button(0).setChecked(True)
        self.mode_changed(0)
        self.provider = self.settings.ai_endpoint
        self.refresh_status()

    def mode_changed(self, index):
        self.input.setPlaceholderText(("Задайте вопрос или опишите задачу…",
            "Вставьте длинный текст или прикрепите файл…",
            "Введите текст для проверки…", "Что нужно объяснить?")[index])
        self.headline.setText(("Чем помочь?", "Оставим главное", "Проверим текст", "Разберём по шагам")[index])
        self.hint.setText(("Задайте вопрос, опишите задачу или вставьте фото через Ctrl + V.",
            "Получите короткое резюме и список следующих шагов.",
            "Сохраните смысл и тон исходного текста без опечаток.",
            "Получите понятное объяснение с примером.")[index])
        self.input.setFocus()

    def refresh_status(self):
        from ..agent import enabled
        model = self.settings.ai_model.strip() or MODEL
        self.status.setText(model)
        hint = model
        if self._worker:
            hint += " · Выполняю запрос…"
        elif enabled(self.settings.ai_endpoint, self.settings.ai_provider) and not self.settings.ai_api_key:
            hint += " · Добавьте ключ в настройках"
        self.status.setToolTip(hint)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_status()

    def copy_answer(self):
        answer = next((msg for who, msg in reversed(self._chat_log) if who == "Ассистент"), "")
        if answer:
            QApplication.clipboard().setText(answer)
            self.copy_btn.setText("Скопировано")
            QTimer.singleShot(1400, self.reset_copy)

    def reset_copy(self):
        self.copy_btn.setText("Копировать ответ")

    def restore_request(self):
        if not self.last_request or self._worker or self.dictation.active:
            return
        if self.input.toPlainText() or self._attached_file:
            self._append("Система", "Сначала сохраните черновик")
            return
        text, attachment, label, mode = self.last_request
        self.tasks.button(mode).click()
        self.input.setPlainText(text)
        if attachment:
            self._attached_file = attachment
            self.file_label.setText(label)
            self.file_label.show()
            self.file_clear_btn.show()
        self.retry.hide()
        self.refresh_status()

    def hideEvent(self, event):
        if self.dictation.active and self.dictation.pending is None:
            self.dictation.finish()
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if obj is self.chat.viewport() and event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and not self.chat.textCursor().hasSelection():
                self.input.setFocus()
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.input.setFocus()
            event.accept()
        else:
            super().mousePressEvent(event)

    def _paste_image(self, sources):
        if not sources:
            return
        src = sources[0]
        img = src.toImage() if isinstance(src, QPixmap) else QImage(src)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if img.isNull() or not img.save(buf, "JPEG", 92):
            self._append("Система", "Не удалось вставить изображение.")
            return
        data = bytes(buf.data().toBase64()).decode("ascii")
        self._attached_file = ("clipboard.jpg", "data:image/jpeg;base64," + data)
        self.file_label.setText(f"Фото из буфера · {img.width()} × {img.height()} · нужна модель с поддержкой изображений")
        self.file_label.show()
        self.file_clear_btn.show()


    def _attach_file(self) -> None:
        with self.dialog_owner() as owner:
            path, _ = QFileDialog.getOpenFileName(
                owner,
                "Выберите файл или картинку",
                "",
                "Все поддерживаемые (*.png *.jpg *.jpeg *.webp *.gif *.txt *.md *.py *.js *.ts *.json *.csv *.log *.html *.css *.xml *.yaml *.yml *.ini *.cfg *.bat *.ps1 *.sql);;Картинки (*.png *.jpg *.jpeg *.webp *.gif);;Текст и код (*.txt *.md *.py *.js *.ts *.json *.csv *.log);;Все файлы (*.*)",
            )
        if not path:
            return
        p = Path(path)
        ext = p.suffix.lower()
        img_exts = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
        try:
            if ext in img_exts:
                if p.stat().st_size > 20 * 1024 * 1024:
                    self._append("Система", "Выберите изображение до 20 МБ.")
                    return
                raw = p.read_bytes()
                b64 = base64.b64encode(raw).decode("ascii")
                self._attached_file = (p.name, f"data:{img_exts[ext]};base64,{b64}")
                self.file_label.setText(f"🖼 Картинка: {p.name}")
            else:
                with p.open(encoding="utf-8", errors="replace") as stream:
                    content = stream.read(60001)
                if len(content) > 60000:
                    content = content[:60000] + "\n\n[...файл обрезан до 60 000 символов...]"
                self._attached_file = (p.name, content)
                self.file_label.setText(f"📎 Файл: {p.name}")
        except OSError as exc:
            self._append("Система", f"Не удалось прочитать файл: {exc}")
            return
        self.file_label.show()
        self.file_clear_btn.show()

    def _clear_attachment(self) -> None:
        self._attached_file = None
        self.file_label.hide()
        self.file_clear_btn.hide()

    def _append(self, who: str, text: str) -> None:
        if who == "Система":
            self._chat_log.append((who, text))
        self._render(who, text)

    def _render(self, who, text):
        self.workspace.setCurrentWidget(self.chat)
        from html import escape
        color = {"Вы":"#C4A5FF", "Система":"#ffc584"}.get(who, "#75E6BE")
        who = "FreeAgent" if who == "Ассистент" else who
        body = escape(text).replace("\n", "<br>")
        self.chat.append(f'<p style="margin-top:14px;color:{color}"><b>{escape(who)}</b></p>'
                         f'<p style="margin-top:4px;margin-bottom:12px;color:#F1F1F7">{body}</p>')

    def submit_or_stop(self):
        worker = self._worker
        if worker is None:
            self.send()
        elif self.history and self.history[-1]["role"] == "user":
            worker.cancel()
            self.agent_panel.resolve()
            self._worker = None
            self.send_btn.setText("Отправить")
            self.history.pop()
            self.refresh_status()
            self.dictation.mic.setEnabled(True)
            self.retry.setVisible(self.last_request is not None)
            self._chat_log.append(("Система", "Запрос остановлен"))
            self._rewrite()

    @property
    def web_mode(self):
        return self.mode.currentIndex() == 0

    def needs_agent_key(self):
        if self.settings.ai_provider == "gigachat" and not self.settings.ai_api_key.strip():
            self._append("Ассистент", KEY_HINT)
            return True
        return False

    def send(self, checked=False, *, instruction=None, shortcut=False) -> None:
        if self.dictation.active:
            self.dictation.finish("send")
            return
        text = self.input.toPlainText().strip()
        if (not text and not self._attached_file) or self._worker is not None:
            return
        if not instruction and (shortcut or not self.tasks.checkedId()) and not self._attached_file and self.tools.command(text):
            self.input.clear()
            return
        if self.needs_agent_key():
            return
        if self.provider != self.settings.ai_endpoint:
            self.history.clear()
            self.provider = self.settings.ai_endpoint
            self._append("Система", "Провайдер изменён. Предыдущие сообщения не отправляются.")
        mode = 0 if shortcut else self.tasks.checkedId()
        self.last_request = None if shortcut or instruction else (text, self._attached_file, self.file_label.text(), mode)
        self.retry.hide()
        instruction = instruction or self.instructions[mode]
        self.isolated = bool(instruction)
        self.input.clear()
        if self._attached_file:
            fname, fdata = self._attached_file
            self._clear_attachment()
            if fdata.startswith("data:image/"):
                display_text = f"[Картинка: {fname}] {text}".strip()
                prompt_content = [{"type": "image_url", "image_url": {"url": fdata}}]
                if text:
                    prompt_content.insert(0, {"type": "text", "text": text})

            else:
                display_text = f"[Файл: {fname}] {text}" if text else f"[Файл: {fname}] Проанализируй этот файл."
                prompt_content = f"{text or 'Проанализируй содержимое этого файла:'}\n\n--- Файл: {fname} ---\n{fdata}"
        else:
            display_text = text
            prompt_content = text
        if mode:
            display_text = self.tasks.button(mode).text() + "  ·  " + display_text
        self._append("Вы", display_text)
        self.history.append({"role": "user", "content": prompt_content})
        self._chat_log.append(("Вы", display_text))
        self.dictation.mic.setEnabled(False)
        worker = AiRequestWorker(
            self.settings.ai_endpoint,
            self.settings.ai_model,
            self.settings.ai_api_key,
            ([{"role": "system", "content": instruction}, self.history[-1]]
             if instruction else list(self.history)),
        )
        from ..agent import enabled
        if not instruction and enabled(worker.endpoint, self.settings.ai_provider):
            launcher = getattr(self.window(), "launcher_page", None)
            worker.entries = list(getattr(launcher, "entries", []))
            worker.auto_accept = self.settings.ai_auto_accept is True
            worker.operation.connect(self.agent_panel.handle)
        self._worker = worker
        self.refresh_status()
        self.send_btn.setText("Остановить")
        def finished():
            if self._worker is worker:
                self._worker = None
                self.dictation.mic.setEnabled(True)
                self.refresh_status()
                self.send_btn.setText("Отправить")
            _requests.discard(worker)
        _requests.add(worker)
        worker.finished_ok.connect(lambda text: self._on_reply(
            text, getattr(worker, "api_reply", None)) if self._worker is worker else None)
        worker.failed.connect(lambda err: self._on_error(err) if self._worker is worker else None)
        worker.finished.connect(finished)
        worker.start()

    def _on_reply(self, text: str, api_reply=None) -> None:
        text = clean_reply(text) or "(пустой ответ)"
        if self.isolated:
            self.history.pop()
        else:
            self.history.append({"role": "assistant", "content": api_reply or text})
        self.last_request = None
        self._chat_log.append(("Ассистент", text))
        self._render("Ассистент", text)
        self.copy_btn.show()

    def _on_error(self, err: str) -> None:
        if self.history and self.history[-1]["role"] == "user":
            self.history.pop()
        message = f"Ошибка помощника: {err}"
        self._append("Система", message)
        self.retry.setVisible(self.last_request is not None)

    def _rewrite(self) -> None:
        self.chat.clear()
        for who, message in self._chat_log:
            self._render(who, message)

    def clear(self) -> None:
        if self._worker:
            self.submit_or_stop()
        self.dictation.cancel()
        self.input.clear()
        self.last_request = None
        self.retry.hide()
        self.copy_btn.hide()
        self.tasks.button(0).click()
        self.history.clear()
        self._chat_log.clear()
        self.chat.clear()
        self.workspace.setCurrentIndex(0)
        self.refresh_status()
        self._clear_attachment()



# ---------- Hotkey conversion ----------

class HotkeyEdit(QLineEdit):
    chosen = pyqtSignal(str)

    def __init__(self, combo, recording):
        super().__init__(combo.upper())
        self.recording = recording
        self.setReadOnly(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setPlaceholderText("Нажмите для записи")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.recording(True)
        self.previous = self.text()
        self.clear()
        self.setPlaceholderText("Нажмите сочетание · Esc для отмены")

    def focusOutEvent(self, event):
        self.setText(self.previous)
        self.setPlaceholderText("Нажмите для записи")
        self.recording(False)
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            return
        mods = event.modifiers()
        flags = Qt.KeyboardModifier
        parts = [name for flag, name in (
            (flags.ControlModifier, "ctrl"), (flags.AltModifier, "alt"),
            (flags.ShiftModifier, "shift"), (flags.MetaModifier, "win")
        ) if mods & flag]
        vk = event.nativeVirtualKey()
        if event.key() == Qt.Key.Key_Escape and not parts:
            self.clearFocus()
            return
        if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            self.setText(" + ".join(parts).upper())
            return
        if 65 <= vk <= 90 or 48 <= vk <= 57:
            key = chr(vk).lower()
        elif 112 <= vk <= 135:
            key = f"f{vk - 111}"
        else:
            key = next((k for k, v in workers.SPECIAL_VK.items() if v == vk), "")
            if not vk:
                key = QKeySequence(event.key()).toString().lower()
        combo = "+".join(parts + [key])
        if not key or not workers.hotkey_to_vk(combo):
            self.setText("Выберите другую клавишу")
            return
        self.clearFocus()
        self.chosen.emit(combo)



class SettingsPage(BasePage):
    def __init__(
        self,
        accent: str,
        opacity: int,
        always_on_top: bool,
        hotkey: str,
        collapse_hotkey: str,
        autostart: bool,
        tray_messages: bool,
        rainbow: bool,
        settings,
        callbacks: dict[str, Callable],
        parent=None,
    ) -> None:
        super().__init__(accent, parent)
        self.cb = callbacks
        self.settings = settings

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 0, 4, 4)
        outer.setSpacing(8)
        outer.addWidget(section_title("Настройки"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(2, 0, 10, 12)
        lay.setSpacing(12)
        scroll.setWidget(host)
        host.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(scroll, 1)

        # System
        sys_row = glass_row()
        s = QVBoxLayout(sys_row)
        s.setContentsMargins(18, 12, 18, 12)
        s.setSpacing(10)
        self.autostart_toggle = self._toggle_row(s, "Запускать вместе с Windows", autostart, self.cb["autostart"])
        self.topmost_toggle = self._toggle_row(s, "Поверх всех окон", always_on_top, self.cb["topmost"])
        self.tray_msg_toggle = self._toggle_row(s, "Уведомления при сворачивании в трей", tray_messages, self.cb["tray_messages"])
        lay.addWidget(sys_row)
        from .updates import UpdatePanel
        self.updates = UpdatePanel(settings, self)
        lay.addWidget(self.updates)

        # Appearance + full palette & custom gradient
        view_row = glass_row()
        v = QVBoxLayout(view_row)
        v.setContentsMargins(18, 12, 18, 12)
        v.setSpacing(10)
        op = QHBoxLayout()
        op.addWidget(QLabel("Прозрачность окна"))
        op.addStretch()
        self.opacity_value = QLabel(f"{opacity}%")
        self.opacity_value.setObjectName("muted")
        op.addWidget(self.opacity_value)
        v.addLayout(op)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(50, 100)
        self.opacity_slider.setValue(opacity)
        self.opacity_slider.valueChanged.connect(self._opacity_changed)
        v.addWidget(self.opacity_slider)

        self.rainbow_toggle = self._toggle_row(v, "Переливающийся градиент (анимация)", rainbow, self.cb["rainbow"])

        v.addWidget(muted("Цвет интерфейса"))
        self.swatch_buttons: list[tuple[QPushButton, str]] = []
        colors = QHBoxLayout()
        palette = QGridLayout()
        palette.setSpacing(5)
        colors.addLayout(palette)
        for i, (name, color) in enumerate(ACCENTS.items()):
            btn = QPushButton()
            btn.setFixedSize(28, 28)
            btn.setToolTip(name)
            btn.clicked.connect(lambda _=False, c=color: self._accent_clicked(c))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            palette.addWidget(btn, 0, i)
            self.swatch_buttons.append((btn, color))
        self.custom_color = QPushButton()
        self.custom_color.clicked.connect(self._choose_color)
        colors.addSpacing(12)
        colors.addWidget(self.custom_color)
        colors.addStretch()
        v.addLayout(colors)
        self._paint_swatches(accent)
        lay.addWidget(view_row)
        from .capsule import Preferences
        self.preferences = Preferences(self, self.settings, lay, self.cb["refresh"])


        # Hotkeys
        hot_row = glass_row()
        h = QVBoxLayout(hot_row)
        h.setContentsMargins(18, 12, 18, 12)
        h.setSpacing(8)
        h.addWidget(QLabel("Горячие клавиши"))
        h.addWidget(muted("Щёлкните по полю и нажмите сочетание. Esc отменяет запись."))
        from .actions import HOTKEYS
        self.fields = {}
        from ..config import Settings
        defaults = Settings()
        for name, label in HOTKEYS:
            reset = getattr(defaults, name)
            field = HotkeyEdit(getattr(settings, name), self.cb["recording"])
            self.fields[name] = field
            h.addWidget(QLabel(label))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            field.chosen.connect(lambda combo, edit=field: self._apply_hotkeys(edit, combo))
            button = QPushButton("Сбросить")
            button.setFixedWidth(106)
            button.setToolTip(f"Вернуть {reset.upper()}")
            button.clicked.connect(lambda _, edit=field, value=reset: self._apply_hotkeys(edit, value))
            row.addWidget(button)
            h.addLayout(row)
        self.key_edit, self.collapse_edit, self.translate_edit = list(self.fields.values())[:3]
        lay.addWidget(hot_row)
        extra = glass_row()
        opts = QVBoxLayout(extra)
        opts.setContentsMargins(18, 12, 18, 12)
        opts.addWidget(section_title("Игровой оверлей"))
        self.ping_host = QLineEdit(settings.ping_host)
        self.game_processes = QLineEdit(settings.game_processes)
        self.game_processes.setPlaceholderText("Например, game.exe, mygame.exe")
        self.alert_filter = QLineEdit(settings.alert_filter)
        for label, field in (("Пинг · имя сервера или IPv4", self.ping_host),
                             ("Дополнительные игры · имена .exe через запятую", self.game_processes),
                             ("Фильтр уведомлений · имена и чаты через запятую", self.alert_filter)):
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            row.addWidget(field, 1)
            opts.addLayout(row)
        self.fps_switch = self._toggle_row(opts, "Показывать FPS только в играх", settings.show_fps, self._fps)
        self.alert_switch = self._toggle_row(opts, "Показывать уведомления Discord и Telegram", settings.show_alerts, self._alerts)
        opts.addWidget(muted("Telegram → Уведомления и звуки → Использовать уведомления Windows"))
        duration = QHBoxLayout()
        duration.addWidget(QLabel("Минимальное время показа уведомлений"))
        duration.addStretch()
        self.notice_duration = QDoubleSpinBox()
        self.notice_duration.setRange(1, 30)
        self.notice_duration.setDecimals(1)
        self.notice_duration.setSingleStep(.5)
        self.notice_duration.setSuffix(" сек")
        self.notice_duration.setToolTip("Длинные сообщения остаются до конца прокрутки.")
        self.notice_duration.setMinimumWidth(118)
        self.notice_duration.setValue(settings.notice_seconds)
        self.notice_duration.setKeyboardTracking(False)
        self.notice_duration.valueChanged.connect(self._notice_duration)
        duration.addWidget(self.notice_duration)
        opts.addLayout(duration)
        save_game = QPushButton("Сохранить параметры оверлея")
        save_game.clicked.connect(self._save_game)
        opts.addWidget(save_game)
        lay.addWidget(extra)

        # Weather
        w_row = glass_row()
        w = QHBoxLayout(w_row)
        w.setContentsMargins(18, 12, 18, 12)
        w.addWidget(muted("Город для погоды"))
        self.city_edit = QLineEdit(settings.weather_city)
        self.city_edit.setFixedWidth(170)
        find_city = QPushButton("Найти")
        find_city.clicked.connect(self._find_city)
        w.addWidget(self.city_edit)
        w.addWidget(find_city)
        w.addStretch()
        lay.addWidget(w_row)

        # AI
        self.settings_scroll = scroll
        self.ai_row = ai_row = glass_row()
        a = QVBoxLayout(ai_row)
        a.setContentsMargins(18, 12, 18, 12)
        a.setSpacing(8)
        from .web_chat import SITES
        a.addWidget(section_title("Веб-чат ИИ"))
        web_row = QHBoxLayout()
        web_row.addWidget(QLabel("Веб-ИИ по умолчанию"))
        self.default_web_ai = QComboBox()
        for key, (title, _) in SITES.items():
            if key != "custom":
                self.default_web_ai.addItem(title, key)
        self.default_web_ai.setCurrentIndex(max(0, self.default_web_ai.findData(settings.default_web_ai)))
        self.default_web_ai.currentIndexChanged.connect(self._default_web_ai)
        self.default_web_ai.setAccessibleName("Веб-ИИ по умолчанию")
        web_row.addWidget(self.default_web_ai, 1)
        a.addLayout(web_row)
        a.addWidget(muted("Используется для быстрой строки, снимков экрана и горячих клавиш ИИ."))
        a.addSpacing(6)
        a.addWidget(section_title("Системный агент (ПК)"))
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("GigaChat (Бесплатно)", "gigachat")
        self.provider_combo.addItem("OpenAI-совместимый API (ChatGPT, Claude, DeepSeek и др.)", "custom")
        self.provider_combo.setCurrentIndex(int(settings.ai_provider == "custom"))
        a.addWidget(self.provider_combo)
        self._profile = settings.ai_provider
        self._drafts = {}
        other = "custom" if self._profile == "gigachat" else "gigachat"
        address = settings.ai_other_endpoint or (ENDPOINT if other == "gigachat" else "")
        model = settings.ai_other_model or (MODEL if other == "gigachat" else "")
        self._drafts[other] = (address, model, load_key(address) if address else "")
        self._key_sources = {self._profile: (settings.ai_endpoint, settings.ai_api_key),
                             other: (address, self._drafts[other][2])}
        a2 = QHBoxLayout()
        self.apikey_edit = QLineEdit(settings.ai_api_key)
        self.apikey_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.save_ai = save_ai = QPushButton("Сохранить")
        save_ai.clicked.connect(self._save_ai)
        a2.addWidget(muted("Ключ"))
        a2.addWidget(self.apikey_edit, 1)
        self.key_help = QPushButton("Как получить бесплатный ключ?")
        self.key_help.clicked.connect(self._key_help)
        a2.addWidget(self.key_help)
        a2.addWidget(save_ai)
        a.addLayout(a2)
        self.custom_api = QWidget()
        fields = QHBoxLayout(self.custom_api)
        fields.setContentsMargins(0, 0, 0, 0)
        self.endpoint_edit = QLineEdit(settings.ai_endpoint)
        self.endpoint_edit.setPlaceholderText("https://openrouter.ai/api/v1")
        self.model_edit = QLineEdit(settings.ai_model)
        self.model_edit.setPlaceholderText("Model")
        fields.addWidget(muted("Endpoint"))
        fields.addWidget(self.endpoint_edit, 2)
        fields.addWidget(muted("Модель"))
        fields.addWidget(self.model_edit, 1)
        a.addWidget(self.custom_api)
        self.auto_accept = self._toggle_row(a, "Автопринятие обычных действий", settings.ai_auto_accept,
                                            self._auto_accept)
        hint = muted("Разрешает обычные действия без запроса. Для PowerShell, закрытия программ, "
                     "управления питанием и передачи данных потребуется подтверждение.")
        hint.setWordWrap(True)
        a.addWidget(hint)
        self.ai_status = muted("")
        self.ai_status.setWordWrap(True)
        self.ai_status.hide()
        a.addWidget(self.ai_status)
        self.provider_combo.currentIndexChanged.connect(self._switch_provider)
        self._profile_labels()
        lay.addWidget(ai_row)

        # Tray
        tray_row = glass_row()
        t = QHBoxLayout(tray_row)
        t.setContentsMargins(18, 12, 18, 12)
        col = QVBoxLayout()
        col.addWidget(QLabel("Сворачивание в трей"))
        col.addWidget(muted("При закрытии окна приложение остаётся рядом с часами."))
        t.addLayout(col, 1)
        hide_btn = QPushButton("Скрыть в трей")
        hide_btn.clicked.connect(self.cb["hide_to_tray"])
        t.addWidget(hide_btn)
        lay.addWidget(tray_row)
        lay.addStretch()
        for label in self.findChildren(QLabel):
            if len(label.text()) > 22 or "\n" in label.text():
                label.setWordWrap(True)
                label.setMinimumWidth(0)

    def _toggle_row(self, lay: QVBoxLayout, text: str, checked: bool, callback: Callable) -> ToggleSwitch:
        row = QHBoxLayout()
        row.addWidget(QLabel(text))
        row.addStretch()
        sw = ToggleSwitch(self.accent)
        sw.setChecked(checked)
        sw.toggled.connect(callback)
        row.addWidget(sw)
        lay.addLayout(row)
        return sw

    def sync(self, *, opacity: int | None = None, always_on_top: bool | None = None) -> None:
        if opacity is not None:
            self.opacity_slider.blockSignals(True)
            self.opacity_slider.setValue(opacity)
            self.opacity_value.setText(f"{opacity}%")
            self.opacity_slider.blockSignals(False)
        if always_on_top is not None:
            self.topmost_toggle.blockSignals(True)
            self.topmost_toggle.setChecked(always_on_top)
            self.topmost_toggle.blockSignals(False)

    def set_accent(self, accent: str) -> None:
        super().set_accent(accent)
        for sw in (self.autostart_toggle, self.topmost_toggle, self.tray_msg_toggle, self.rainbow_toggle):
            sw.set_accent(accent)
        self._paint_swatches(accent)

    def _opacity_changed(self, value: int) -> None:
        self.opacity_value.setText(f"{value}%")
        self.cb["opacity"](value)



    def _paint_swatches(self, active: str) -> None:
        self.custom_color.setText(f"Свой цвет   {active.upper()}")
        for btn, color in self.swatch_buttons:
            selected = color.lower() == active.lower()
            btn.setText("✓" if selected else "")
            border = "white" if selected else "#333643"
            btn.setStyleSheet(
                f"QPushButton {{ background: {color}; color: #141622; padding: 0; font-weight: 900; border: 2px solid {border}; border-radius: 14px; }}"
                "QPushButton:hover { border-color: white; }"
            )

    def _choose_color(self):
        with self.dialog_owner() as owner:
            color = QColorDialog.getColor(QColor(self.accent), owner, "Цвет интерфейса")
        if color.isValid():
            self._accent_clicked(color.name())

    def _accent_clicked(self, color: str) -> None:
        self.settings.palette = {}
        self.cb["accent"](color.upper())

    def _apply_hotkeys(self, field, combo):
        # A focused editor is blank while recording. It is not the saved value.
        for edit in self.fields.values():
            if edit.hasFocus():
                edit.clearFocus()
        values = {name: combo if edit is field else getattr(self.settings, name)
                  for name, edit in self.fields.items()}
        keys = [workers.hotkey_to_vk(k) for k in values.values() if k]
        if len(set(keys)) != len(keys):
            self.cb["toast"]("Это сочетание уже назначено другому действию")
            return
        if self.cb["hotkeys"](values):
            field.previous = combo.upper()
            field.setText(field.previous)
            self.cb["toast"]("Сохранено · " + combo.upper() if combo else "Сочетание удалено")
        else:
            self.cb["toast"]("Сочетание недоступно. Выберите другое.")


    def _find_city(self) -> None:
        name = self.city_edit.text().strip()
        if not name:
            return
        found = workers.geocode_city(name)
        if not found:
            self.cb["toast"]("Город не найден")
            return
        city, lat, lon = found
        self.city_edit.setText(city)
        self.cb["city"](lat, lon, city)

    def _save_game(self):
        from ..config import save_settings
        self.settings.ping_host = self.ping_host.text().strip() or "8.8.8.8"
        self.settings.game_processes = self.game_processes.text().strip()
        self.settings.alert_filter = self.alert_filter.text().strip()
        save_settings(self.settings)
        self.cb["toast"]("Параметры сохранены")

    def _fps(self, enabled):
        self.settings.show_fps = enabled
        self.window().actions.set_frames(enabled)
        self.window()._sync_pill_size()
        self._save_game()

    def _default_web_ai(self):
        from ..config import save_settings
        self.settings.default_web_ai = self.default_web_ai.currentData()
        save_settings(self.settings)

    def _auto_accept(self, enabled):
        from ..config import save_settings
        self.settings.ai_auto_accept = bool(enabled)
        save_settings(self.settings)

    def _notice_duration(self, seconds):
        from ..config import save_settings
        self.settings.notice_seconds = seconds
        save_settings(self.settings)

    def _alerts(self, enabled):
        self.settings.show_alerts = enabled
        self.window().actions.toggle_alerts(enabled)
        self._save_game()

    def scroll_to_assistant(self):
        bar = self.settings_scroll.verticalScrollBar()
        bar.setValue(max(0, self.ai_row.y() - 8))

    def _key_help(self):
        with self.dialog_owner() as owner:
            dialog = QDialog(owner)
            dialog.setWindowTitle("Бесплатный ключ GigaChat")
            dialog.setFixedWidth(440)
            dialog.setStyleSheet("""
                QDialog { background: #161922; }
                QLabel { color: #eef2ff; background: transparent; font: 14px 'Segoe UI'; }
                QPushButton { background: #354369; color: white; border-radius: 9px; padding: 8px 18px; }
                QPushButton:hover { background: #465989; }
            """)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(22, 20, 22, 18)
            layout.setSpacing(14)
            for text in (
                '1. Откройте портал разработчиков Сбера<br>'
                '<a style="color:#a7c7ff" href="https://developers.sber.ru/studio">https://developers.sber.ru/studio</a>',
                '2. Войдите по Сбер ID и создайте проект «GigaChat API». Выберите бесплатный тариф Freemium.',
                '3. В настройках проекта нажмите «Получить ключ». Скопируйте Authorization key, '
                'вставьте его в поле «Ключ» в FreeAgent и нажмите «Сохранить».',
            ):
                label = QLabel(text)
                label.setWordWrap(True)
                label.setOpenExternalLinks(True)
                layout.addWidget(label)
            close = QPushButton("Понятно")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
            dialog.exec()
            dialog.deleteLater()

    def _switch_provider(self):
        self._drafts[self._profile] = (self.endpoint_edit.text(), self.model_edit.text(), self.apikey_edit.text())
        self._profile = self.provider_combo.currentData()
        endpoint, model, key = self._drafts[self._profile]
        self.endpoint_edit.setText(endpoint)
        self.model_edit.setText(model)
        self.apikey_edit.setText(key)
        self._confirm_ai = None
        self.ai_status.hide()
        self._profile_labels()

    def _profile_labels(self):
        giga = self._profile == "gigachat"
        self.key_help.setVisible(giga)
        self.custom_api.setVisible(not giga)
        self.apikey_edit.setPlaceholderText("Authorization key" if giga else "API Key")

    def _save_ai(self) -> None:
        from urllib.parse import urlsplit
        try:
            giga = self._profile == "gigachat"
            endpoint = ENDPOINT if giga else provider_endpoint(self.endpoint_edit.text())
            url = urlsplit(endpoint)
            if not url.hostname or url.username or url.query or url.fragment or not (
                url.scheme == "https" or (not giga and url.scheme=="http" and url.hostname in ("localhost","127.0.0.1","::1"))):
                raise ValueError()
        except ValueError:
            self.cb["toast"]("Укажите HTTPS-адрес API провайдера")
            return
        if not self.save_ai.isEnabled():
            return
        if self.window().ai_page._worker:
            self.cb["toast"]("Остановите запрос или дождитесь ответа")
            return
        key = self.apikey_edit.text().strip()
        model = MODEL if giga else self.model_edit.text().strip()
        if not model:
            self.cb["toast"]("Укажите модель API")
            return
        old, saved_key = self._key_sources[self._profile]
        old_host = urlsplit(old).hostname
        self.ai_status.show()
        if key and old_host and old_host != url.hostname and key == saved_key:
            # Never forward a saved token to a different provider without approval.
            if getattr(self, "_confirm_ai", None) != (old_host, endpoint):
                self._confirm_ai = (old_host, endpoint)
                self.ai_status.setText(f"Использовать ключ от {old_host} для {url.hostname}? "
                                       "Для подтверждения нажмите «Сохранить» ещё раз или замените ключ.")
                return
        self._confirm_ai = None
        from dataclasses import replace
        from ..config import write_settings
        from .actions import run
        if self._profile == self.settings.ai_provider:
            other_endpoint, other_model = self.settings.ai_other_endpoint, self.settings.ai_other_model
        else:
            other_endpoint, other_model = self.settings.ai_endpoint, self.settings.ai_model
        snapshot = replace(self.settings, ai_provider=self._profile, ai_endpoint=endpoint,
                           ai_model=model, ai_api_key="", ai_other_endpoint=other_endpoint,
                           ai_other_model=other_model)
        controls = (self.provider_combo, self.save_ai, self.endpoint_edit, self.model_edit, self.apikey_edit)
        for control in controls:
            control.setEnabled(False)
        self.ai_status.setText("Сохраняю настройки…")

        def persist():
            save_key(endpoint, key)
            write_settings(snapshot)

        def finish(error=None):
            for control in controls:
                control.setEnabled(True)
            if error is not None:
                self.ai_status.setText("Не удалось сохранить ключ или настройки. Проверьте доступ к профилю и папке приложения.")
                return
            if self.settings.ai_endpoint != endpoint:
                self.window().ai_page.history.clear()
            self._key_sources[self._profile] = (endpoint, key)
            self.settings.ai_provider = snapshot.ai_provider
            self.settings.ai_other_endpoint = other_endpoint
            self.settings.ai_other_model = other_model
            self.settings.ai_endpoint, self.settings.ai_model, self.settings.ai_api_key = endpoint, model, key
            self.endpoint_edit.setText(endpoint)
            self.model_edit.setText(model)
            self.ai_status.setText("Настройки помощника сохранены")

        run(persist, finish, finish)
