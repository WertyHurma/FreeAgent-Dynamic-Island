"""Windows per-application mixer and timed notification silence."""
import time
from pathlib import Path
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QSlider, QSpinBox, QVBoxLayout, QWidget)
from .pages import BasePage, glass_row, section_title, muted
from ..native import call


def sessions():
    from pycaw.pycaw import AudioUtilities
    groups = {}
    for session in AudioUtilities.GetAllSessions():
        try:
            if session.State == 2:
                continue
            if session.ProcessId:
                if session.Process is None:
                    continue
                name = Path(session.Process.name()).stem
            else:
                name = "Система"
            groups.setdefault(name, {})[session.InstanceIdentifier] = session.SimpleAudioVolume
        except Exception:
            continue
    return groups


class SoundPage(BasePage):
    def __init__(self, accent, toast):
        super().__init__(accent)
        self.toast = toast
        self.until = 0
        self.silence_epoch = 0
        self.changed = {}
        self.groups = {}
        self.controls = {}
        root = QVBoxLayout(self)
        root.setSpacing(12)
        card = glass_row()
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        top = QHBoxLayout()
        top.addWidget(section_title("Не беспокоить"))
        top.addStretch()
        self.status = QLabel("Выключено")
        self.status.setMinimumWidth(196)
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.status)
        box.addLayout(top)
        box.addWidget(muted("Пока FreeAgent работает, Windows показывает только будильники. Режим скрывает карточки и отключает звук системы, Telegram и Discord, включая звонки."))
        tip = 'Telegram → Настройки → Уведомления и звуки → Использовать уведомления Windows.'
        card.setToolTip(tip)
        row = QHBoxLayout()
        for label, minutes in [("15 мин", 15), ("30 мин", 30), ("1 ч", 60), ("2 ч", 120)]:
            button = QPushButton(label)
            button.clicked.connect(lambda _, m=minutes: self.start(m))
            row.addWidget(button)
        row.addStretch()
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 1440)
        self.minutes.setToolTip("Свой интервал от 1 до 1440 минут")
        self.minutes.setValue(45)
        self.minutes.setSuffix(" мин")
        self.minutes.setFixedWidth(122)
        row.addWidget(self.minutes)
        start = QPushButton("Включить")
        start.setToolTip(tip)
        start.setObjectName("primary")
        start.clicked.connect(lambda: self.start(self.minutes.value()))
        row.addWidget(start)
        end = QPushButton("Выключить")
        end.clicked.connect(self.stop)
        row.addWidget(end)
        box.addLayout(row)
        root.addWidget(card)
        root.addWidget(section_title("Громкость приложений"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setStyleSheet("QScrollBar:horizontal { height: 10px; background:#161925; } QScrollBar::handle:horizontal { background:#707992; border-radius:4px; min-width:30px; }")
        root.addWidget(self.scroll, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.counter = 0

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def start(self, minutes):
        self.silence_epoch += 1
        self.until = time.time() + minutes * 60
        self.window().actions.silence()
        try:
            call("dnd", enabled=True)
        except RuntimeError as exc:
            self.toast(f"Не удалось остановить обработку уведомлений · {exc}")
        self.tick()

    def stop(self):
        if self.until:
            self.silence_epoch += 1
            try:
                call("dnd", enabled=False)
            except RuntimeError as exc:
                self.toast(f"Не удалось возобновить уведомления · {exc}")
        self.until = 0
        for volume in self.changed.values():
            try:
                if volume.GetMute():
                    volume.SetMute(0, None)
            except Exception:
                pass
        self.changed.clear()
        self.status.setText("Выключено")
        if self.isVisible():
            self.refresh()

    def tick(self):
        self.counter += 1
        if self.until:
            remaining = int(self.until - time.time() + .99)
            if remaining <= 0:
                self.stop()
                return
            self.status.setText(f"Осталось   {remaining//3600:02}:{remaining//60%60:02}:{remaining%60:02}")
        if self.until or (self.isVisible() and self.counter % 2 == 0):
            self.refresh()

    def refresh(self):
        try:
            self.groups = sessions()
        except Exception:
            self.groups = {}
        if self.until:
            from ..notifications import MESSENGERS
            quiet = [group for name, group in self.groups.items() if name == "Система" or name.lower()+".exe" in MESSENGERS]
            for key, volume in ((k,v) for group in quiet for k,v in group.items()):
                try:
                    if not volume.GetMute():
                        volume.SetMute(1, None)
                        self.changed[key] = volume
                except Exception:
                    continue
        if not self.isVisible():
            return
        if set(self.controls) != set(self.groups) or not self.scroll.widget():
            self.rebuild()
        for name, (slider, label, mute) in self.controls.items():
            try:
                channels = list(self.groups[name].values())
                if not slider.isSliderDown():
                    slider.blockSignals(True)
                    value = round(max(v.GetMasterVolume() for v in channels)*100)
                    slider.setValue(value)
                    slider.blockSignals(False)
                    label.setText(f"{value}%")
                mute.setText("Вкл. звук" if all(v.GetMute() for v in channels) else "Без звука")
                mute.setEnabled(not (self.until and (name == "Система" or name.lower()+".exe" in MESSENGERS)))
            except Exception:
                continue

    def rebuild(self):
        self.controls = {}
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 4)
        if not self.groups:
            row.addWidget(muted("Нет доступных аудиосеансов. Запустите воспроизведение."))
        for name in sorted(self.groups, key=lambda x: (x != "Система", x.lower())):
            card = glass_row()
            card.setFixedWidth(116)
            col = QVBoxLayout(card)
            title = QLabel()
            title.setToolTip(name)
            title.setText(title.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 90))
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(title)
            label = QLabel("—")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(label)
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(0, 100)
            slider.setMinimumHeight(110)
            slider.valueChanged.connect(lambda val, n=name: self.adjust(n, val))
            col.addWidget(slider, 1, Qt.AlignmentFlag.AlignHCenter)
            mute = QPushButton("Без звука")
            mute.setObjectName("ghost")
            mute.clicked.connect(lambda _, n=name: self.adjust(n, None))
            col.addWidget(mute)
            row.addWidget(card)
            self.controls[name] = (slider, label, mute)
        row.addStretch()
        self.scroll.setWidget(host)
        host.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)

    def adjust(self, name, value):
        try:
            channels = list(self.groups[name].values())
            if value is None:
                mute = not all(v.GetMute() for v in channels)
                for v in channels:
                    v.SetMute(int(mute), None)
                self.controls[name][2].setText("Вкл. звук" if mute else "Без звука")
            else:
                for v in channels:
                    v.SetMasterVolume(value/100, None)
                self.controls[name][1].setText(f"{value}%")
        except Exception:
            self.toast("Аудиосеанс завершён")

