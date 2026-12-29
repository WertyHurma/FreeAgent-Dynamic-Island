"""Capsule display preferences, local lyrics and application-only fonts."""
import hashlib
import re
from pathlib import Path
from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QFontDatabase, QPainter, QPainterPath, QPixmap
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PyQt6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout
from ..config import ROOT, save_settings
from .pages import glass_row, muted, section_title

FONTS = ROOT / "fonts"
MODES = ["Название трека", "Часы", "Исполнитель", "Позиция трека", "Текст", "Альбом"]


def cover(pixmap):
    image = pixmap.scaled(60, 60, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    result = QPixmap(60, 60)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0., 0., 60., 60., 23., 23.)
    painter.setClipPath(path)
    painter.drawPixmap((60-image.width())//2, (60-image.height())//2, image)
    painter.end()
    result.setDevicePixelRatio(2)
    return result


def read_lrc(path):
    if Path(path).stat().st_size > 1024*1024:
        raise ValueError()
    return parse_lrc(Path(path).read_text(encoding="utf-8-sig"))


def parse_lrc(text):
    lines = []
    offset = re.search(r"\[offset:([+-]?\d+)\]", text, re.I)
    shift = int(offset[1]) / 1000 if offset else 0
    for line in text.splitlines():
        for m, s in re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\]", line):
            lines.append((int(m)*60+float(s)-shift, line.rsplit("]", 1)[-1].strip()))
    return sorted(lines)


def lookup_lyrics(artist, title, duration):
    import json
    import urllib.parse
    import urllib.request
    if not artist:
        parts = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
        if len(parts) != 2:
            return []
        artist, title = parts
    query = urllib.parse.urlencode(dict(artist_name=artist.strip(), track_name=title.strip()))
    request = urllib.request.Request("https://lrclib.net/api/search?" + query,
                                     headers={"User-Agent": "FreeAgentOverlay/1.0"})
    with urllib.request.urlopen(request, timeout=7) as response:
        matches = json.loads(response.read(2*1024*1024))
    candidates = []
    for item in matches:
        if not item.get("syncedLyrics"):
            continue
        delta = abs(item["duration"] - duration) if duration and item.get("duration") else 0
        if delta > 8:
            continue
        exact = item["trackName"].strip().casefold() == title.strip().casefold()
        if exact or (duration and delta <= 2):
            candidates.append((not exact, delta, item["syncedLyrics"]))
    return parse_lrc(min(candidates)[2]) if candidates else []


class Preferences:
    def __init__(self, owner, settings, layout, refresh):
        self.owner, self.settings, self.refresh = owner, settings, refresh
        self.network = QNetworkAccessManager(owner)
        card = glass_row()
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        box.addWidget(section_title("Капсула"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Вне игры без музыки"))
        self.idle = QComboBox()
        self.idle.addItems(["Часы", "Часы с секундами", "Дата и время", "Время и погода"])
        self.idle.setCurrentIndex(settings.idle_mode)
        self.idle.currentIndexChanged.connect(self.save)
        row.addWidget(self.idle)
        from PyQt6.QtWidgets import QCheckBox
        self.discord_timer = QCheckBox("Таймер Discord")
        self.discord_timer.setToolTip("Показывать время в голосовом канале во всех режимах капсулы")
        self.discord_timer.setChecked(settings.discord_timer)
        self.discord_timer.toggled.connect(self.save)
        row.addWidget(self.discord_timer)
        row.addStretch()
        box.addLayout(row)
        row = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.setToolTip("Текст автоматически ищется по исполнителю и названию в LRCLIB. Локальный LRC имеет приоритет.")
        self.mode.setCurrentIndex(settings.music_mode)
        self.mode.currentIndexChanged.connect(self.save)
        row.addWidget(QLabel("При воспроизведении"))
        row.addWidget(self.mode)
        link = QPushButton("Добавить текст · LRC")
        link.clicked.connect(self.lyrics)
        row.addWidget(link)
        row.addStretch()
        box.addLayout(row)
        row = QHBoxLayout()
        self.font = QComboBox()
        self.font.addItems(["Segoe UI Variable", "Segoe UI", "Bahnschrift", "Arial", "Consolas", "Trebuchet MS"])
        for path in FONTS.glob("*.[ot]tf"):
            self.register(QFontDatabase.addApplicationFont(str(path)))
        self.font.setCurrentText(settings.timer_font)
        self.font.currentTextChanged.connect(self.save)
        row.addWidget(QLabel("Шрифт таймера Discord"))
        row.addWidget(self.font)
        button = QPushButton("Открыть TTF / OTF")
        button.clicked.connect(self.local)
        row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("Прямая HTTPS-ссылка на файл шрифта")
        row.addWidget(self.url)
        self.download = QPushButton("Скачать шрифт")
        self.download.clicked.connect(self.fetch)
        row.addWidget(self.download)
        box.addLayout(row)
        self.message = muted("Шрифты доступны только в FreeAgent. Выбирайте проверенные источники.")
        box.addWidget(self.message)
        layout.addWidget(card)

    def save(self, *_):
        self.settings.idle_mode = self.idle.currentIndex()
        self.settings.discord_timer = self.discord_timer.isChecked()
        self.settings.music_mode = self.mode.currentIndex()
        self.settings.timer_font = self.font.currentText()
        save_settings(self.settings)
        self.refresh()

    def register(self, index):
        names = QFontDatabase.applicationFontFamilies(index) if index >= 0 else []
        for name in names:
            if self.font.findText(name) < 0:
                self.font.addItem(name)
        return names

    def install(self, data):
        if len(data) > 10*1024**2 or data[:4] not in (b"OTTO", b"\x00\x01\x00\x00"):
            self.message.setText("Нужен файл TTF или OTF до 10 МБ.")
            return
        names = self.register(QFontDatabase.addApplicationFontFromData(data))
        if not names:
            self.message.setText("Не удалось прочитать шрифт.")
            return
        try:
            FONTS.mkdir(exist_ok=True)
            extension = ".otf" if data.startswith(b"OTTO") else ".ttf"
            (FONTS / (hashlib.sha256(data).hexdigest()+extension)).write_bytes(data)
        except OSError:
            self.message.setText("Не удалось сохранить файл шрифта.")
            return
        self.font.setCurrentText(names[0])
        self.message.setText("Добавлен шрифт " + names[0])

    def local(self):
        with self.owner.dialog_owner() as parent:
            path, _ = QFileDialog.getOpenFileName(parent, "Шрифт", "", "Шрифты (*.ttf *.otf)")
        if path:
            try:
                with open(path, "rb") as file:
                    self.install(file.read(10*1024**2+1))
            except OSError:
                self.message.setText("Ошибка чтения файла.")

    def fetch(self):
        url = QUrl(self.url.text().strip())
        if not url.isValid() or url.scheme() != "https" or not url.host() or url.userInfo():
            self.message.setText("Введите прямую HTTPS-ссылку на шрифт.")
            return
        self.download.setEnabled(False)
        request = QNetworkRequest(url)
        request.setTransferTimeout(20000)
        reply = self.network.get(request)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > 10*1024**2 else None)
        def done():
            self.download.setEnabled(True)
            reply.deleteLater()
            if reply.error().value:
                self.message.setText("Не удалось скачать шрифт. Проверьте ссылку и размер файла.")
            else:
                self.install(bytes(reply.readAll()))
        reply.finished.connect(done)

    def lyrics(self):
        track = self.owner.window().track_key()
        if not track.strip():
            self.message.setText("Сначала запустите трек.")
            return
        with self.owner.dialog_owner() as parent:
            path, _ = QFileDialog.getOpenFileName(parent, "Синхронный текст", "", "LRC (*.lrc)")
        if path:
            try:
                if not read_lrc(path):
                    raise ValueError()
            except (OSError, ValueError):
                self.message.setText("Нужен файл LRC в UTF-8 с метками времени.")
                return
            self.settings.lyric_files[track] = path
            self.mode.setCurrentIndex(4)
            self.save()
            self.message.setText("Файл привязан к треку.")

