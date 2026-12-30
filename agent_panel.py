"""GUI-thread actions and per-operation consent for the assistant."""
import ctypes
from ..agent import Declined
from PyQt6.QtCore import QBuffer, QIODevice, Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)


class AgentPanel(QWidget):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.pending = None
        self.power = QTimer(self)
        self.power.setSingleShot(True)
        self.power.timeout.connect(self.power_now)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.heading)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(100)
        layout.addWidget(self.preview)
        self.image = QLabel()
        layout.addWidget(self.image)
        buttons = QHBoxLayout()
        for name, allow in (("Разрешить", True), ("Отмена", False)):
            button = QPushButton(name)
            button.setObjectName("primary" if allow else "ghost")
            button.clicked.connect(lambda _, yes=allow: self.resolve(yes))
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.hide()

    def resolve(self, allowed=False):
        if self.pending is not None:
            self.pending.put(True if allowed else Declined("Отменено"))
            self.pending = None
        self.preview.clear()
        self.image.clear()
        self.hide()

    def handle(self, worker, title, payload, reply):
        if self.page._worker is not worker or worker.request.stopped.is_set():
            reply.put(Declined())
            return
        try:
            if title.startswith("@"):
                reply.put(self.perform(title[1:], payload))
                return
            self.heading.setText(title)
            picture = title.startswith("Отправить") and payload.startswith("data:image/jpeg;base64,")
            self.image.setVisible(picture)
            self.preview.setVisible(not picture)
            if picture:
                import base64
                pix = QPixmap()
                if not pix.loadFromData(base64.b64decode(payload.split(",", 1)[1])):
                    raise ValueError("Не удалось показать снимок")
                self.image.setPixmap(pix.scaled(max(120, self.page.width() - 32), 135, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            else:
                self.preview.setPlainText(payload)
            self.pending = reply
            self.show()
        except Exception as exc:
            reply.put(exc)

    def power_now(self):
        if self.power_action == "LOCK":
            ok = ctypes.windll.user32.LockWorkStation()
        else:
            ok = ctypes.windll.powrprof.SetSuspendState(False, False, False)
        if not ok:
            self.page.window().toast("Windows отклонила команду питания")

    def perform(self, op, arg):
        if op == "screen":
            pix = QApplication.primaryScreen().grabWindow(0)
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            if pix.isNull() or not pix.save(buf, "JPEG", 92):
                raise RuntimeError("Не удалось снять экран")
            return "data:image/jpeg;base64," + bytes(buf.data().toBase64()).decode("ascii")
        if op == "power":
            self.power_action, delay = arg
            self.power.start(delay * 1000)
            return f"{self.power_action} через {delay} с"
        if op == "cancel_power":
            self.power.stop()
            return True
        if op == "VOL":
            from pycaw.pycaw import AudioUtilities
            speakers = AudioUtilities.GetSpeakers()
            volume = speakers.EndpointVolume
            if arg == "MUTE":
                volume.SetMute(not volume.GetMute(), None)
                return "Звук выключен" if volume.GetMute() else "Звук включён"
            if arg in ("UP", "DOWN"):
                level = round(volume.GetMasterVolumeLevelScalar() * 100)
                level = max(0, min(100, level + (5 if arg == "UP" else -5)))
            else:
                level = int(arg)
                if not 0 <= level <= 100:
                    raise ValueError("Громкость от 0 до 100")
            volume.SetMasterVolumeLevelScalar(level / 100, None)
            volume.SetMute(False, None)
            return f"{level}%"
        if op == "MEDIA":
            from .actions import send_keys
            vk = {"NEXT": 0xB0, "PREV": 0xB1, "PLAY_PAUSE": 0xB3}[arg]
            if not send_keys([(vk, 0), (vk, 2)]):
                raise RuntimeError("Команда не принята")
            return arg
        if op == "CLIPBOARD":
            QApplication.clipboard().setText(arg)
            return "Скопировано"
        if op == "NOTE":
            notes = self.page.window().notes_page
            note = notes._new_note_data(arg.splitlines()[0][:48] or "Заметка", arg)
            notes.search.clear()
            notes.notes.insert(0, note)
            notes._save_now(note)
            notes._render_list()
            notes.note_list.setCurrentRow(0)
            notes._select_note(0)
            return note["title"]
        if op == "TIMER":
            seconds, _, name = arg.partition(":")
            if not 1 <= int(seconds) <= 2147483:
                raise ValueError("Недопустимая длительность таймера")
            label = name.strip() or "Таймер"
            QTimer.singleShot(int(seconds) * 1000, lambda: self.page.window().toast("⏰ " + label))
            return f"{label} · {seconds} с"
        raise ValueError("Неизвестная команда")
