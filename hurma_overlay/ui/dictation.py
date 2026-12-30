"""Dictation controls for the chat composer."""
import math
import time

from PyQt6.QtCore import Qt, QTimer, QRectF
from PyQt6.QtGui import QColor, QPainter, QPen, QTextCursor
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from ..native import BIN, call


class Microphone(QPushButton):
    pulse = None

    def __init__(self):
        super().__init__()
        self.setFixedSize(38, 38)
        self.setToolTip("Голосовой ввод")
        self.setAccessibleName(self.toolTip())
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.pulse is not None
        ink = QColor("#ef4444" if active else "#edf1fc")
        bg = QColor("#333b50" if self.underMouse() else "#272d3d")
        p.setPen(Qt.PenStyle.NoPen)
        if active:
            bg = QColor(239, 68, 68, int(35 + self.pulse * 42))
            p.setPen(QPen(ink, 1.4))
        elif self.hasFocus():
            p.setPen(QPen(ink, 1))
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(1, 1, 36, 36), 10, 10)
        p.setPen(QPen(ink, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(15.5, 8, 7, 13), 3.5, 3.5)
        p.drawArc(QRectF(12, 11, 14, 14), 180 * 16, 180 * 16)
        p.drawLine(19, 25, 19, 29)
        p.drawLine(15, 29, 23, 29)


class Dictation:
    def __init__(self, page, row, layout, *, quick=False):
        self.page = page
        self.active = False
        self.quick = quick
        self.mic = Microphone()
        self.mic.clicked.connect(self.toggle)
        row.addWidget(self.mic)
        self.bar = QWidget()
        status = QHBoxLayout(self.bar)
        status.setContentsMargins(4, 0, 0, 0)
        self.dot = QLabel("●")
        self.clock = QLabel()
        cancel = QPushButton("Отмена")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.cancel)
        status.addWidget(self.dot)
        status.addWidget(self.clock)
        status.addStretch()
        status.addWidget(cancel)
        layout.addWidget(self.bar)
        self.bar.hide()
        self.timer = QTimer(page)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.poll)
        QApplication.instance().aboutToQuit.connect(self.cancel)

    def toggle(self):
        if self.active:
            self.finish()
            return
        if self.quick:
            if self.page.window().ai_page.dictation.active:
                self.error("Завершите диктовку в помощнике")
                return
            self.page.field.setFocus()
        elif self.page._worker:
            return
        self.draft = self.page.field.text() if self.quick else self.page.input.toPlainText()
        self.pending = None
        self.started = time.monotonic()
        try:
            from PyQt6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
            device = QMediaDevices.defaultAudioInput()
            fmt = QAudioFormat()
            fmt.setSampleRate(16000)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if device.isNull() or not device.isFormatSupported(fmt):
                raise RuntimeError("Нужен доступный микрофон с поддержкой 16 кГц, моно, PCM.")
            self.audio = QAudioSource(device, fmt)
            self.audio.setBufferSize(32000)
            self.stream = self.audio.start()
            if self.stream is None or not self.stream.isOpen():
                self.audio.stop()
                raise RuntimeError("Проверьте доступ FreeAgent к микрофону в параметрах Windows.")
            call("speech_start", str(BIN / "speech"))
        except (RuntimeError, ImportError) as err:
            self.stop_audio()
            self.error(str(err))
            return
        self.active = True
        (self.page.field if self.quick else self.page.input).setReadOnly(True)
        self.bar.show()
        self.timer.start()
        self.poll()

    def stop_audio(self):
        if getattr(self, "audio", None) is not None:
            self.audio.stop()
            self.audio = self.stream = None

    def cancel(self):
        if self.active:
            self.pending = "cancel"
            self.stop_audio()
            call("speech_cancel")
            self.reset(None)

    def finish(self, action="keep"):
        if not self.active or self.pending is not None:
            return
        self.pending = action
        self.mic.setEnabled(False)
        self.poll()

    def read_audio(self):
        if self.audio is None:
            return b""
        from PyQt6.QtMultimedia import QtAudio
        if self.audio.error() != QtAudio.Error.NoError:
            raise RuntimeError("Потерян доступ к микрофону. Проверьте устройство ввода.")
        return bytes(self.stream.readAll())

    def render(self, text):
        space = " " if self.draft and text and not self.draft[-1].isspace() else ""
        value = self.draft + space + text
        if self.quick:
            self.page.field.setText(value)
            return
        edit = self.page.input
        if edit.toPlainText() != value:
            edit.setPlainText(value)
            edit.moveCursor(QTextCursor.MoveOperation.End)
            edit.ensureCursorVisible()

    def poll(self):
        try:
            data = self.read_audio()
            stopping = self.pending and self.audio is not None
            if stopping:
                self.stop_audio()
            state = call("speech_stop" if stopping else "speech_poll", data=data)
        except RuntimeError as err:
            call("speech_cancel")
            self.reset(str(err))
            return
        self.render(state["text"])
        if state["done"]:
            self.reset(state.get("message"))
            return
        now = time.monotonic()
        ticks = int((now - self.started) * 10)
        self.clock.setText("Завершение…" if self.pending
                           else f"{ticks//600:02}:{ticks//10%60:02}.{ticks%10}")
        pulse = (1 + math.sin(now * 5)) / 2
        self.dot.setStyleSheet(f"color:rgba(239,68,68,{int(115+140*pulse)});")
        self.mic.pulse = pulse
        self.mic.update()

    def reset(self, message):
        self.timer.stop()
        self.stop_audio()
        self.active = False
        self.bar.hide()
        self.mic.pulse = None
        self.mic.setEnabled(True)
        self.mic.update()
        (self.page.field if self.quick else self.page.input).setReadOnly(False)
        if self.pending == "cancel":
            self.render("")
        elif message:
            self.error(message)
        elif self.pending == "send":
            if self.quick:
                self.page.submit()
            else:
                self.page.send()

    def error(self, message):
        if self.quick:
            self.page.window().toast(message)
        else:
            self.page._append("Система", message)
