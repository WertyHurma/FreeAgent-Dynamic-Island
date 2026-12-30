"""Local reminders, read-only iCalendar feeds and optional Google Calendar sync."""
import os
import time
import winreg
import winsound
from datetime import datetime, time as midnight
from uuid import uuid4
from pathlib import Path
from PyQt6.QtCore import Qt, QDate, QDateTime, QPointF, QRectF, QTimer, QUrl, QLocale
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PyQt6.QtWidgets import (QAbstractItemView, QBoxLayout, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QScrollArea, QSizePolicy, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QToolButton, QWidget,
    QCheckBox, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout)
from .agenda_calendar import AgendaCalendar
from .reminder_moment import ReminderMoment
from .pages import BasePage, glass_row, section_title, muted
from .actions import run
from ..config import write_settings
from ..calendar_feed import parse_calendar, feed_url
from ..google_calendar import GoogleCalendar, CalendarError

LIMIT = 4*1024*1024


def event_stamp(value):
    if not isinstance(value, datetime):
        value = datetime.combine(value, midnight.min)
    return int(value.timestamp())


def reminder_link(r):
    return (r.get("google_account_id"), r.get("google_event_id") or r.get("google_pending_id"))


def sync_reminder(r, event):
    """Apply a verified remote event to its local alarm without ringing it again."""
    stamp = event_stamp(event["start"])
    if stamp != r["at"]:
        r["done"] = stamp <= time.time()
    r.update(at=stamp, text=event["summary"], description=event["description"],
             google_event_id=event["id"], google_account_id=event["account_id"])
    r.pop("google_pending_id", None)
    r.pop("google_pending_end", None)
    r.pop("google_cancelled", None)


def system_sound():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"AppEvents\Schemes\Apps\.Default\Notification.Default\.Current") as key:
            path = winreg.QueryValueEx(key, "")[0]
            if path:
                return os.path.expandvars(path)
    except OSError:
        pass
    return os.path.expandvars(r"%WINDIR%\Media\Windows Notify System Generic.wav")


def button(layout, label, slot, primary=False):
    btn = QPushButton(label, objectName="primary" if primary else "ghost")
    btn.clicked.connect(lambda: slot())
    layout.addWidget(btn)
    return btn


def action_icon(kind):
    # No font dependency for the two compact controls, including on stripped-down Windows.
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor("#e6e9fa")
    painter.setBrush(ink)
    if kind == "play":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(9, 5), QPointF(27, 16), QPointF(9, 27)]))
    else:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ink, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(5, 6, 21, 21), 55*16, 285*16)
        painter.setBrush(ink)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(26, 2), QPointF(26, 12), QPointF(17, 11)]))
    painter.end()
    return QIcon(pix)


class CheckDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.data(Qt.ItemDataRole.CheckStateRole) != Qt.CheckState.Checked.value:
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        rect = opt.widget.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, opt.widget)
        x, y = rect.center().x(), rect.center().y()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#17192b"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPolyline(QPolygonF([QPointF(x-4, y), QPointF(x-1, y+3), QPointF(x+4, y-3)]))
        painter.restore()


def card():
    frame = glass_row()
    frame.setStyleSheet("QFrame#glassRow {background:#1b1e2b; border:1px solid #343849; border-radius:12px;}")
    contents = QVBoxLayout(frame)
    contents.setContentsMargins(11, 8, 11, 9)
    contents.setSpacing(5)
    return frame, contents


class RemindersPage(BasePage):
    def __init__(self, settings):
        super().__init__(settings.accent)
        self.settings = settings
        self.events = []
        self.editing = None
        self.player = self.reply = None
        self.network = QNetworkAccessManager(self)
        self.busy = False
        self.active_url = settings.calendar_url
        self.google = GoogleCalendar()
        self.google_enabled = self.google.has_token()
        self.google_account = None
        self.google_events = {}
        self.google_job = None
        self.google_epoch = 0
        self.google_cursor = 0
        self.remote_edit = None
        self.remote_changed = False
        self.form_selected = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 1, 4, 4)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea {border:0; background:transparent;}")
        self.scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self.scroll)
        host = QWidget()
        self.scroll.setWidget(host)
        host.setAutoFillBackground(False)
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, host)
        self.columns.setContentsMargins(0, 0, 4, 0)
        self.columns.setSpacing(9)
        self.columns.addWidget(self.build_calendar(), 4)
        right = QWidget()
        self.columns.addWidget(right, 6)
        cards = QVBoxLayout(right)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(8)
        cards.addWidget(self.build_event_card(), 1)
        cards.addWidget(self.build_form_card())
        cards.addWidget(self.build_sound_card())
        self.filtered, self.all_dates = self.calendar.selectedDate(), False
        self.refresh_style()
        self.redraw()
        self.calendar.selectionChanged.connect(lambda: self.day(self.calendar.selectedDate()))
        self.change_volume(self.volume.value())
        self.commit_timer = QTimer(self, singleShot=True)
        self.commit_timer.timeout.connect(self.persist)
        self.volume.valueChanged.connect(lambda: self.commit_timer.start(300))
        self.update_sound()
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.clock.start(1000)
        self.refresh = QTimer(self, timerType=Qt.TimerType.PreciseTimer)
        self.refresh.timeout.connect(self.sync)
        self.refresh.timeout.connect(self.google_sync)
        self.calendar.currentPageChanged.connect(self.month_changed)
        self.refresh.start(60000)
        if self.active_url:
            self.sync()
        self.google_controls()
        if self.google_enabled:
            self.google_sync()

    def build_calendar(self):
        frame, dates = card()
        row = QHBoxLayout()
        row.addWidget(section_title("Календарь"), 1)
        self.today_btn = button(row, "Сегодня", self.go_today)
        dates.addLayout(row)
        self.calendar = AgendaCalendar(self.settings.accent)
        nav = QHBoxLayout()
        prev = button(nav, "‹", lambda: self.browse_month(-1))
        self.month_title = QLabel()
        self.month_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.month_title.setStyleSheet("font-size:16px; font-weight:600; color:#edf0fa;")
        nav.addWidget(self.month_title, 1)
        nxt = button(nav, "›", lambda: self.browse_month(1))
        for arrow, name in ((prev, "Предыдущий месяц"), (nxt, "Следующий месяц")):
            arrow.setAccessibleName(name)
            arrow.setToolTip(name)
            arrow.setFixedSize(32, 28)
            arrow.setStyleSheet("font-size:21px; padding:0;")
        dates.addLayout(nav)
        dates.addWidget(self.calendar, 1)
        legend = QLabel('<span style="color:#73b6ff">●</span> Напоминание'
                        '&nbsp;&nbsp;<span style="color:#74dfc2">●</span> Google'
                        '&nbsp;&nbsp;<span style="color:#bb9aff">●</span> ICS')
        legend.setStyleSheet("font-size:11px; color:#bbc2d5;")
        legend.setWordWrap(True)
        dates.addWidget(legend)
        dates.addSpacing(6)
        dates.addWidget(section_title("Google Календарь"))
        self.google_status = muted("Google Календарь не подключён")
        self.google_status.setTextFormat(Qt.TextFormat.PlainText)
        self.google_status.setWordWrap(True)
        self.google_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.google_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dates.addWidget(self.google_status)
        row = QHBoxLayout()
        self.google_login = button(row, "Войти через Google Календарь", self.google_toggle)
        self.google_refresh_btn = button(row, "", self.google_sync)
        self.google_refresh_btn.setIcon(action_icon("refresh"))
        self.google_refresh_btn.setFixedWidth(30)
        self.google_refresh_btn.setAccessibleName("Обновить Google Календарь")
        self.google_refresh_btn.setToolTip("Обновить Google Календарь")
        dates.addLayout(row)
        self.ics_toggle = QToolButton()
        self.ics_toggle.setText("Подписка iCalendar / webcal")
        self.ics_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.ics_toggle.setCheckable(True)
        self.ics_toggle.setStyleSheet("QToolButton {color:#abb2c7; padding:5px 0; border:0; background:transparent;}")
        dates.addWidget(self.ics_toggle)
        self.ics_panel = QWidget()
        feed = QVBoxLayout(self.ics_panel)
        feed.setContentsMargins(0, 0, 0, 0)
        self.url = QLineEdit(self.settings.calendar_url)
        self.url.setPlaceholderText("Ссылка ICS / webcal")
        self.url.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        row = QHBoxLayout()
        row.addWidget(self.url, 1)
        button(row, "Применить", self.subscribe)
        feed.addLayout(row)
        self.status = muted("Подписка не подключена")
        self.status.setWordWrap(True)
        feed.addWidget(self.status)
        dates.addWidget(self.ics_panel)
        self.ics_toggle.toggled.connect(self.expand_ics)
        self.ics_toggle.setChecked(bool(self.active_url))
        self.expand_ics(bool(self.active_url))
        dates.addStretch()
        self.update_month_title()
        return frame

    def build_event_card(self):
        frame, agenda = card()
        row = QHBoxLayout()
        self.heading = section_title("События")
        row.addWidget(self.heading, 1)
        self.day_filter = button(row, "День", lambda: self.show_items(self.calendar.selectedDate()))
        self.upcoming_filter = button(row, "Ближайшие", lambda: self.show_items(None))
        self.all_filter = button(row, "Все", lambda: self.show_items(None, True))
        for btn in (self.day_filter, self.upcoming_filter, self.all_filter):
            btn.setCheckable(True)
        agenda.addLayout(row)
        batch = QHBoxLayout()
        self.select_all = button(batch, "Выбрать все", self.toggle_all)
        batch.addStretch()
        self.remove_selected = button(batch, "Удалить выбранные", self.delete_selected)
        agenda.addLayout(batch)
        self.list = QListWidget()
        self.list.setMinimumHeight(84)
        self.list.setAlternatingRowColors(False)
        self.list.setStyleSheet("""
            QListWidget {background:#181b26; color:#e7eaf3; border:0; border-radius:8px; padding:2px;}
            QListWidget::item {padding:4px 6px; border-radius:6px;}
            QListWidget::item:selected {background:#353952; color:white;}
            QListWidget::indicator {width:15px; height:15px; border:1px solid #727b98; border-radius:4px;}
            QListWidget::indicator:checked {background:#a8a3ff; border:2px solid #dedbff;}
        """)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setItemDelegate(CheckDelegate(self.list))
        self.list.itemChanged.connect(self.sync_selection)
        self.list.itemClicked.connect(self.select)
        agenda.addWidget(self.list, 1)
        commands = QHBoxLayout()
        self.edit_btn = button(commands, "Изменить", self.focus_editor)
        self.remove_btn = button(commands, "Удалить", self.remove)
        commands.addStretch()
        self.clear_btn = button(commands, "Новая запись", self.reset)
        self.clear_btn.setToolTip("Закрыть выбранное событие и очистить форму")
        agenda.addLayout(commands)
        return frame

    def build_form_card(self):
        frame, form = card()
        self.form_title = section_title("Новое напоминание")
        form.addWidget(self.form_title)
        self.text = QLineEdit()
        self.text.setPlaceholderText("Название напоминания")
        self.text.setAccessibleName("Название напоминания")
        self.text.setMaxLength(500)
        self.text.setFixedHeight(36)
        self.text.setStyleSheet("padding:4px 9px;")
        form.addWidget(self.text)
        self.desc_label = muted("Описание (необязательно)")
        form.addWidget(self.desc_label)
        self.description = QPlainTextEdit()
        self.description.setAccessibleName("Описание события (необязательно)")
        self.description.setPlaceholderText("Что подготовить или о чём не забыть?")
        self.description.setStyleSheet("QPlainTextEdit {background:#181b26; color:#eef1fb; padding:4px 8px;"
                                      " border:1px solid #41465a; border-radius:8px; font-size:13px;}")
        self.description.setMinimumHeight(60)
        self.description.setMaximumHeight(76)
        form.addWidget(self.description)
        self.when = ReminderMoment()
        self.when.chosenDay.connect(self.form_day_chosen)
        form.addWidget(self.when)
        self.to_google = QCheckBox("Также добавить в Google Календарь")
        self.to_google.setStyleSheet("QCheckBox {color:#e8eafa; background:transparent; padding:1px 0;}"
                                   "QCheckBox:disabled {color:#959bb0;}")
        action = self.form_actions = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        action.addWidget(self.to_google)
        self.save_btn = button(action, "Добавить напоминание", self.save, True)
        action.setStretch(1, 1)
        self.save_btn.setMinimumHeight(34)
        self.to_google.toggled.connect(self.google_controls)
        form.addLayout(action)
        return frame

    def build_sound_card(self):
        frame, sound = card()
        sound.addWidget(section_title("Звук напоминания"))
        row = QHBoxLayout()
        row.setSpacing(5)
        button(row, "Выбрать звук", self.choose).setToolTip("Выбрать аудиофайл")
        self.audio_label = muted("")
        self.audio_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.audio_label.setMinimumWidth(38)
        row.addWidget(self.audio_label, 1)
        self.reset_sound = button(row, "Сброс", lambda: self.set_sound(""))
        self.reset_sound.setToolTip("Использовать стандартный звук Windows")
        listen = button(row, "", self.play)
        listen.setIcon(action_icon("play"))
        listen.setAccessibleName("Проверить звук")
        listen.setToolTip("Проверить звук")
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setAccessibleName("Громкость напоминаний")
        self.volume.setRange(0, 100)
        self.volume.setValue(self.settings.reminder_volume)
        self.volume.setMinimumWidth(54)
        self.volume.setMaximumWidth(95)
        self.level = muted("")
        self.level.setMinimumWidth(33)
        row.addWidget(self.volume)
        row.addWidget(self.level)
        self.volume.valueChanged.connect(self.change_volume)
        sound.addLayout(row)
        return frame

    def refresh_style(self):
        self.remove_selected.setStyleSheet(f"""
            QPushButton {{background:{self.accent}; color:#101320; font-weight:600;
                border:0; border-radius:7px; padding:5px 9px;}}
            QPushButton:disabled {{background:#272a37; color:#9299ae;}}
        """)
        for btn in (self.day_filter, self.upcoming_filter, self.all_filter):
            btn.setStyleSheet(f"QPushButton {{background:transparent; color:#aab1c6; border:0;"
                              "border-radius:6px; padding:3px 7px;}"
                              f"QPushButton:checked {{background:#37394f; color:{self.accent};}}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "columns"):
            direction = QBoxLayout.Direction.TopToBottom if self.width() < 690 else QBoxLayout.Direction.LeftToRight
            if self.columns.direction() != direction:
                self.columns.setDirection(direction)
                self.columns.activate()
                self.scroll.widget().updateGeometry()
            if hasattr(self, "form_actions"):
                wide = self.width() >= 1000 or 520 <= self.width() < 690
                action_dir = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
                if self.form_actions.direction() != action_dir:
                    self.form_actions.setDirection(action_dir)
                    self.form_actions.activate()
                    self.scroll.widget().updateGeometry()
            if hasattr(self, "audio_label"):
                self.update_sound()

    def expand_ics(self, opened):
        self.ics_panel.setVisible(opened)
        self.ics_toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)

    def update_month_title(self):
        month = self.calendar.locale().standaloneMonthName(self.calendar.monthShown()).capitalize()
        self.month_title.setText(f"{month} {self.calendar.yearShown()}")

    def go_today(self):
        today = QDate.currentDate()
        self.calendar.setSelectedDate(today)
        self.calendar.showSelectedDate()
        self.day(today)

    def browse_month(self, delta):
        month = QDate(self.calendar.yearShown(), self.calendar.monthShown(), 1).addMonths(delta)
        self.calendar.setSelectedDate(month.addDays(min(self.calendar.selectedDate().day(), month.daysInMonth())-1))
        self.calendar.showSelectedDate()

    def set_accent(self, accent):
        super().set_accent(accent)
        self.calendar.accent = accent
        self.refresh_style()
        self.redraw()

    def persist(self):
        try:
            write_settings(self.settings)
            return True
        except OSError:
            self.window().toast("Не удалось сохранить настройки на диск")
            return False

    def change_volume(self, value):
        self.settings.reminder_volume = value
        self.level.setText(f"{value}%")
        if self.player:
            self.output.setVolume(value/100)

    def update_sound(self):
        self.reset_sound.setEnabled(bool(self.settings.reminder_sound))
        name = Path(self.settings.reminder_sound).name or "По умолчанию"
        self.audio_label.setToolTip(name)
        self.audio_label.setText(self.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, max(58, self.audio_label.width())))

    def set_sound(self, path):
        if self.player:
            self.player.stop()
        self.settings.reminder_sound = path
        self.update_sound()
        self.persist()

    def choose(self):
        with self.dialog_owner() as owner:
            path, _ = QFileDialog.getOpenFileName(owner, "Звук", "", "Аудио (*.wav *.mp3 *.ogg *.flac *.m4a)")
        if path:
            self.set_sound(path)

    def play(self):
        if not self.settings.reminder_volume:
            return
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        if not self.player:
            self.output = QAudioOutput(self)
            self.player = QMediaPlayer(self)
            self.player.setAudioOutput(self.output)
            self.player.errorOccurred.connect(self.audio_error)
        self.output.setVolume(self.settings.reminder_volume/100)
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(self.settings.reminder_sound or system_sound()))
        self.player.play()

    def audio_error(self, *_):
        self.window().toast("Звук недоступен. Используется сигнал Windows")
        winsound.MessageBeep()

    def google_controls(self):
        work = self.google_job
        remote = self.remote_edit
        link = reminder_link(self.editing or {})
        pending = bool((self.editing or {}).get("google_pending_id"))
        correct_account = bool(self.google_account and link[0] == self.google_account)
        writing = work == "write"
        connected = bool(self.google_account and self.google_enabled)
        self.google_login.setText("Отключить Google" if self.google_enabled else "Войти через Google Календарь")
        self.google_login.setEnabled(work not in ("login", "disconnect", "write"))
        self.google_refresh_btn.setEnabled(self.google_enabled and not work)
        self.to_google.setEnabled(connected and not link[1] and remote is None and not writing)
        self.to_google.setVisible(True)
        self.to_google.setToolTip("Войдите в Google, чтобы добавить событие" if not connected else "")
        cloud_write = bool(remote or link[1] or self.to_google.isChecked())
        can_edit = not writing and not self.remote_changed
        if link[1]:
            can_edit = can_edit and correct_account and (pending or remote is not None)
        self.save_btn.setEnabled(can_edit and (not cloud_write or (connected and not work)))
        self.remove_btn.setEnabled(not writing and not self.remote_changed and (
            (self.editing is not None and remote is None) or
            (connected and not work and remote is not None)))
        self.remove_btn.setText("Убрать здесь" if self.editing is not None and link[1] and not remote else "Удалить")
        self.edit_btn.setVisible(bool(remote or self.editing is not None))
        self.remove_btn.setVisible(bool(remote or self.editing is not None))
        self.clear_btn.setVisible(self.form_selected or self.editing is not None)
        self.edit_btn.setText("Изменить здесь" if link[1] and not remote else "Изменить")
        self.edit_btn.setToolTip("Редактировать выбранное событие" if remote else
                                 "Отвязать копию от Google и редактировать только локально")
        self.edit_btn.setEnabled(not writing and not self.remote_changed)
        self.remove_btn.setToolTip("Удалить событие в Google" if remote else "Удалить локальное напоминание")
        for field in (self.text, self.description, self.when):
            field.setEnabled(not writing and not pending and not (link[1] and not remote))
        self.clear_btn.setEnabled(not writing)
        self.list.setEnabled(not writing)
        self.sync_selection()

    def focus_editor(self):
        if self.google_job == "write" or self.remote_changed:
            return
        if self.editing is not None and reminder_link(self.editing)[1] and not self.remote_edit:
            with self.dialog_owner() as owner:
                if QMessageBox.question(owner, "Локальная копия",
                        "Отвязать это напоминание от Google и редактировать только на этом компьютере? "
                        "Событие в Google не изменится.", QMessageBox.StandardButton.Yes |
                        QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
            for key in ("google_event_id", "google_account_id", "google_pending_id", "google_pending_end"):
                self.editing.pop(key, None)
            self.to_google.setChecked(False)
            self.save_btn.setText("Сохранить")
            self.persist()
            self.redraw()
            self.google_controls()
        self.text.setFocus()
        self.text.selectAll()

    def google_work(self, kind, action, finished):
        epoch = self.google_epoch
        self.google_job = kind
        self.google_controls()

        def work():
            try:
                return action()
            except CalendarError as exc:
                # Backend CalendarError contains a user-facing error, not HTTP bodies or credentials.
                raise RuntimeError(str(exc)) from None
            except Exception:
                raise RuntimeError("Не удалось выполнить запрос. Проверьте подключение и повторите.") from None

        def done(value):
            if epoch != self.google_epoch:
                return
            self.google_job = None
            finished(value)
            self.google_controls()

        def failed(reason):
            if epoch != self.google_epoch:
                return
            self.google_job = None
            self.google_status.setText(reason + (" · повторите сохранение" if kind == "write" else ""))
            self.google_controls()

        run(work, done, failed)

    def google_toggle(self):
        if self.google_job in ("login", "disconnect", "write"):
            return
        self.google_epoch += 1  # Drop a read result arriving after a disconnect request.
        if self.google_enabled:
            self.google_status.setText("Отключение Google…")

            def detached(_):
                self.google_enabled = False
                self.google_account = None
                self.google_events.clear()
                self.reset()
                self.redraw()
                self.google_status.setText("Google отключён. Локальные напоминания сохранены.")

            self.google_work("disconnect", self.google.disconnect, detached)
        else:
            self.google_status.setText("Завершите вход в Google в браузере…")

            def connected(account):
                self.google_enabled = True
                self.google_account = account
                if self.editing is None and not self.text.text():
                    self.to_google.setChecked(True)
                self.google_sync()

            self.google_work("login", self.google.login, connected)

    def month_changed(self, *_):
        self.update_month_title()
        self.redraw()
        self.google_sync()

    def google_window(self):
        first = QDate(self.calendar.yearShown(), self.calendar.monthShown(), 1)
        # Cover the visible grid, including the spill-over days in adjacent months.
        return tuple(datetime.combine(day.toPyDate(), midnight.min).astimezone()
                     for day in (first.addDays(-7), first.addMonths(1).addDays(7)))

    def google_sync(self):
        if not self.google_enabled or self.google_job:
            return
        window = self.google_window()
        links = [(r["google_account_id"], r["google_event_id"]) for r in self.settings.reminders
                 if isinstance(r.get("google_account_id"), str) and isinstance(r.get("google_event_id"), str)]
        selected = (self.remote_edit["account_id"], self.remote_edit["id"]) if self.remote_edit else None
        cursor = self.google_cursor

        def read():
            account = self.google.account_id()
            events = {e["id"]: e for e in self.google.list_events(*window) if e["account_id"] == account}
            # A bounded list may omit an event that moved, not just one that was deleted.
            missing = list(dict.fromkeys(i for a, i in links if a == account and i not in events))
            offset = cursor % len(missing) if missing else 0
            recheck = (missing[offset:] + missing[:offset])[:8]
            # Moving a selected Google-only event to a different month changes the visible
            # range before Save. Absence from the new month is not a deletion/conflict.
            if selected and selected[0] == account and selected[1] not in events:
                recheck.insert(0, selected[1])
            confirmed_gone = set()
            for event_id in dict.fromkeys(recheck):
                event = self.google.get(event_id, account_id=account)
                if event is None:
                    confirmed_gone.add(event_id)
                elif event["account_id"] == account:
                    events[event_id] = event
            return account, events, confirmed_gone

        def received(result):
            if window != self.google_window():
                self.google_sync()
                return
            account, events, gone = result
            first_connection = self.google_account is None
            self.google_account = account
            self.google_cursor += 8
            self.google_events = events
            if first_connection and not self.text.text() and self.editing is None:
                self.to_google.setChecked(True)
            dirty = False
            for r in self.settings.reminders:
                event_id = r.get("google_event_id")
                if not event_id or r.get("google_account_id") != account:
                    continue
                if event_id in gone:
                    r.pop("google_event_id", None)
                    r.pop("google_account_id", None)
                    r.update(done=True, google_cancelled=True)
                    dirty = True
                elif event_id in events:
                    previous = r.copy()
                    sync_reminder(r, events[event_id])
                    dirty |= previous != r
            if dirty:
                self.persist()
            self.google_status.setText(f"Подключён: {account}\n" + time.strftime("Обновлено в %H:%M"))
            if self.remote_edit:
                old = self.remote_edit
                new = events.get(old["id"])
                if old["account_id"] != account or old["id"] in gone or (new is not None and new != old):
                    self.remote_changed = True
                    self.google_status.setText("Событие изменилось в Google. Выберите его снова перед сохранением.")
            self.redraw()

        self.google_status.setText("Обновление Google Календаря…")
        self.google_work("sync", read, received)

    def reset(self):
        if self.google_job == "write":
            return
        self.editing = self.remote_edit = None
        self.remote_changed = False
        self.form_selected = False
        self.form_title.setText("Новое напоминание")
        self.save_btn.setText("Добавить напоминание")
        self.text.clear()
        self.description.clear()
        self.to_google.setChecked(bool(self.google_account and self.google_enabled))
        self.list.clearSelection()
        self.when.set_all_day(False)
        self.when.setDateTime(QDateTime.currentDateTime().addSecs(600))
        if self.filtered:
            self.when.setDate(self.filtered)
        self.google_controls()

    def day(self, date):
        if self.google_job == "write":
            return
        self.show_items(date)
        if self.when.isEnabled():
            self.when.setDate(date)

    def form_day_chosen(self, date):
        if self.google_job == "write":
            return
        self.calendar.setSelectedDate(date)
        self.calendar.showSelectedDate()
        self.show_items(date)

    def select(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        if data is None or self.google_job == "write":
            return
        stamp, title, index = data
        self.form_selected = True
        self.editing = self.settings.reminders[index] if index >= 0 else None
        self.remote_edit = getattr(item, "google_event", None)
        self.remote_changed = False
        link = reminder_link(self.editing or {})
        self.to_google.setChecked(bool(self.remote_edit or link[1]))
        self.save_btn.setText("Повторить в Google" if (self.editing or {}).get("google_pending_id")
                              else "Сохранить" if self.editing is not None or self.remote_edit else "Добавить напоминание")
        self.form_title.setText("Редактирование события" if self.remote_edit else
                                "Редактирование напоминания" if self.editing is not None else "Новое напоминание")
        self.text.setText(title)
        self.description.setPlainText((self.remote_edit or self.editing or {}).get("description", ""))
        self.when.set_all_day(bool((self.remote_edit or {}).get("all_day")))
        self.when.setDateTime(QDateTime.fromSecsSinceEpoch(stamp))
        if self.remote_edit and self.remote_edit["all_day"]:
            self.when.setDate(QDate(self.remote_edit["start"]))
        self.google_controls()

    def save(self):
        if not self.save_btn.isEnabled():
            return
        linked, remote = self.editing, self.remote_edit
        pending = (linked or {}).get("google_pending_id")
        moment = self.when.dateTime()
        if not pending and not moment.isValid() and not (remote or {}).get("all_day"):
            self.window().toast("Такого времени нет при переводе часов. Выберите другое время.")
            return
        # A retry replays the persisted request, not the visible editor or today's default duration.
        stamp = linked["at"] if pending else moment.toSecsSinceEpoch()
        end_stamp = linked.get("google_pending_end", stamp + 1800) if pending else stamp + 1800
        title = linked["text"] if pending else self.text.text().strip()
        desc = linked.get("description", "") if pending else self.description.toPlainText()
        account = self.google_account
        if not title or (not remote and stamp <= time.time() and not pending):
            self.window().toast("Введите название и выберите время в будущем")
            return
        if remote:
            if self.google_job or remote["account_id"] != account or self.remote_changed:
                return
            changes = {}
            if title != remote["summary"][:self.text.maxLength()]:
                changes["summary"] = title
            if desc != remote["description"]:
                changes["description"] = desc
            # Only send a changed start. Backend computes the new exclusive end
            # from the latest event's actual elapsed time (or its original count of whole days).
            if remote["all_day"]:
                if self.when.date().toPyDate() != remote["start"]:
                    changes["start"] = self.when.date().toPyDate()
            elif stamp != event_stamp(remote["start"]):
                changes["start"] = datetime.fromtimestamp(stamp).astimezone()
            if not changes:
                self.reset()
                return
            self.google_status.setText("Сохранение события в Google…")
            self.google_work("write",
                lambda: self.google.update(remote["id"], account_id=account, **changes),
                lambda event: self.google_saved(event, linked))
            return

        if linked is not None and linked.get("google_event_id"):
            return  # no matching account or remote record available
        data = dict(at=stamp, text=title, done=bool((linked or {}).get("google_pending_id") and linked["done"]))
        if desc or (linked is not None and "description" in linked):
            data["description"] = desc
        if self.to_google.isChecked() and (not account or self.google_job):
            return
        if linked is None:
            linked = data
            self.settings.reminders.append(linked)
        else:
            linked.update(data)
        linked.pop("google_cancelled", None)
        if self.to_google.isChecked():
            # Persist a stable ID before network I/O: a lost insert response must not duplicate events.
            event_id = linked.setdefault("google_pending_id", uuid4().hex)
            linked["google_account_id"] = account
            linked["google_pending_end"] = end_stamp
            self.editing = linked
            self.save_btn.setText("Повторить в Google")
            if not self.persist():
                self.google_status.setText("Не удалось сохранить локальную копию. Запрос в Google не отправлен.")
                self.redraw()
                return
            self.redraw()
            start = datetime.fromtimestamp(stamp).astimezone()
            self.google_status.setText("Напоминание сохранено здесь. Отправка в Google…")
            self.google_work("write",
                lambda: self.google.insert(title, start, datetime.fromtimestamp(end_stamp).astimezone(), desc,
                                           client_id=event_id, account_id=account),
                lambda event: self.google_saved(event, linked))
        else:
            self.persist()
            self.filtered, self.all_dates = self.when.date(), False
            self.calendar.setSelectedDate(self.filtered)
            self.reset()
            self.redraw()

    def google_saved(self, event, local):
        if event["account_id"] != self.google_account:
            self.google_status.setText("Аккаунт Google изменился. Проверьте подключение.")
            return
        self.google_events[event["id"]] = event
        if local is not None:
            sync_reminder(local, event)
            self.persist()
        self.reset()
        self.redraw()
        self.google_status.setText("Сохранено в Google Календаре")

    def confirm_google_delete(self, event):
        with self.dialog_owner() as owner:
            return QMessageBox.question(owner, "Удаление из Google",
                "Удалить это событие из Google Календаря?\n" + event["summary"],
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def remove(self):
        if not self.remove_btn.isEnabled():
            return
        local = self.editing
        remote = self.remote_edit
        if remote:
            if self.google_job or self.remote_changed or remote["account_id"] != self.google_account:
                return
            if not self.confirm_google_delete(remote):
                return
            def removed(_):
                self.google_events.pop(remote["id"], None)
                self.settings.reminders[:] = [r for r in self.settings.reminders
                    if reminder_link(r) != (remote["account_id"], remote["id"])]
                self.persist()
                self.reset()
                self.redraw()
                self.google_status.setText("Событие удалено из Google")
            self.google_status.setText("Удаление из Google…")
            self.google_work("write", lambda: self.google.delete(remote["id"], account_id=remote["account_id"]), removed)
        elif local is not None:
            if reminder_link(local)[1]:
                with self.dialog_owner() as owner:
                    if QMessageBox.question(owner, "Локальная копия", "Убрать только локальное напоминание? "
                            "Это не удалит событие из Google.", QMessageBox.StandardButton.Yes |
                            QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                        return
            self.settings.reminders[:] = [r for r in self.settings.reminders if r is not local]
            self.persist()
            self.reset()
            self.redraw()

    def sync_selection(self, *_):
        count = len(self.checked)
        writing = self.google_job == "write"
        self.select_all.setEnabled(bool(self.local_items) and not writing)
        self.select_all.setText("Снять выбор" if count and count == len(self.local_items) else "Выбрать все")
        self.remove_selected.setEnabled(bool(count) and not writing)
        self.remove_selected.setText(f"Удалить выбранные ({count})")

    @property
    def checked(self):
        return {id(item.reminder) for item in self.local_items if item.checkState() == Qt.CheckState.Checked}

    def toggle_all(self):
        if self.google_job == "write":
            return
        state = Qt.CheckState.Unchecked if len(self.checked) == len(self.local_items) else Qt.CheckState.Checked
        self.list.blockSignals(True)
        try:
            for item in self.local_items:
                item.setCheckState(state)
        finally:
            self.list.blockSignals(False)
        self.sync_selection()

    def confirm_batch(self, total, remote_count, detached):
        lines = [f"Убрать выбранные напоминания из FreeAgent: {total}?"]
        if remote_count:
            lines.append(f"Из Google Календаря ({self.google_account}) также будут удалены события: {remote_count}.")
        if detached:
            lines.append(f"Только локальные копии, без изменений в Google: {detached}.")
        with self.dialog_owner() as owner:
            dialog = QMessageBox(owner)
            dialog.setWindowTitle("Удалить выбранные напоминания")
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText("\n\n".join(lines))
            dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            dialog.setDefaultButton(QMessageBox.StandardButton.No)
            return dialog.exec() == QMessageBox.StandardButton.Yes

    def delete_selected(self):
        checked = self.checked
        if not checked or self.google_job in ("write", "disconnect", "login"):
            return
        rows = [r for r in self.settings.reminders if id(r) in checked]
        account = self.google_account if self.google_enabled else None
        # Unconfirmed inserts, orphaned links and other accounts can be detached locally only.
        links = {id(r): reminder_link(r) for r in rows}
        remote = {id(r): r["google_event_id"] for r in rows if account and r.get("google_account_id") == account
                  and r.get("google_event_id")}
        targets = tuple(dict.fromkeys(remote.values()))
        detached = sum(bool(links[id(r)][1]) and id(r) not in remote for r in rows)
        if (targets or detached) and not self.confirm_batch(len(rows), len(targets), detached):
            return
        if (self.google_account if self.google_enabled else None) != account or any(
                reminder_link(r) != links[id(r)] for r in rows):
            self.google_status.setText("Список изменился. Проверьте выбранные напоминания.")
            return

        def finish(outcome):
            deleted, failed = outcome
            remove_ids = {id(r) for r in rows if id(r) not in remote or remote[id(r)] in deleted}
            self.settings.reminders[:] = [r for r in self.settings.reminders if id(r) not in remove_ids]
            for eid in deleted:
                self.google_events.pop(eid, None)
            if id(self.editing) in remove_ids:
                self.reset()
            if remove_ids:
                self.persist()
            self.redraw()
            note = f"Удалено напоминаний: {len(remove_ids)}."
            if failed:
                note += f" Не удалось удалить из Google: {len(failed)}. Эти напоминания сохранены; повторите удаление."
            self.google_status.setText(note)

        if not targets:
            finish((set(), set()))
            return
        # Ignore a delayed read, so it cannot redraw already-confirmed deletions.
        if self.google_job == "sync":
            self.google_epoch += 1
        def erase():
            deleted, failed = set(), set()
            for eid in targets:
                try:
                    self.google.delete(eid, account_id=account)
                except Exception:
                    failed.add(eid)
                else:
                    deleted.add(eid)
            return deleted, failed
        self.google_status.setText("Удаление выбранных событий из Google…")
        self.google_work("write", erase, finish)

    def tick(self):
        now = time.time()
        if not self.settings.reminders:
            return
        from ..native import optional
        times = [None if r["done"] else r["at"] for r in self.settings.reminders]
        indices = optional("due", times=times, now=int(now))
        if indices is None:
            indices = [i for i, t in enumerate(times) if t is not None and t <= now]
        due = [self.settings.reminders[i] for i in indices]
        if due:
            for r in sorted(due,key=lambda r:r["at"]):
                r["done"] = True
                self.window().actions.remind(r["text"])
            self.persist()
            self.redraw()

    def redraw(self):
        self.entries = [(stamp, title, -1, None) for stamp, title in self.events]
        links = {reminder_link(r) for r in self.settings.reminders}
        self.entries.extend((event_stamp(e["start"]), e["summary"], -2, e)
                            for e in self.google_events.values() if (e["account_id"], e["id"]) not in links)
        for index, r in enumerate(self.settings.reminders):
            account, event_id = reminder_link(r)
            event = self.google_events.get(event_id) if self.google_account == account and r.get("google_event_id") else None
            self.entries.append((r["at"], r["text"], index, event))
        self.entries.sort(key=lambda row: (row[0], row[1], row[2]))
        first = QDate(self.calendar.yearShown(), self.calendar.monthShown(), 1)
        low, high = first.addDays(-7), first.addMonths(1).addDays(6)
        sources = {}
        for stamp, _, index, remote in self.entries:
            start = QDateTime.fromSecsSinceEpoch(stamp).date()
            end = QDateTime.fromSecsSinceEpoch(event_stamp(remote["end"])-1).date() if remote else start
            day = max(low, start)
            while day <= min(high, end):
                kinds = sources.setdefault(day.toJulianDay(), set())
                if index >= 0:
                    kinds.add("local")
                if remote:
                    kinds.add("google")
                elif index < 0:
                    kinds.add("ics")
                day = day.addDays(1)
        self.calendar.set_sources(sources)
        self.show_items(self.filtered, self.all_dates)

    def show_items(self, date, all_dates=False):
        keep = self.checked if hasattr(self, "local_items") and (date, all_dates) == (self.filtered, self.all_dates) else set()
        self.local_items = []
        self.list.blockSignals(True)
        self.filtered, self.all_dates = date, all_dates
        self.heading.setText("События · "+date.toString("dd.MM.yyyy") if date else ("Все события" if all_dates else "На очереди"))
        self.day_filter.setChecked(date is not None)
        self.upcoming_filter.setChecked(date is None and not all_dates)
        self.all_filter.setChecked(all_dates)
        self.list.clear()
        now = time.time()
        for stamp, title, index, remote in self.entries:
            dt = QDateTime.fromSecsSinceEpoch(stamp)
            end = event_stamp(remote["end"]) if remote else stamp + 1
            if ((date and not dt.date() <= date <= QDateTime.fromSecsSinceEpoch(end - 1).date())
                    or (not date and not all_dates and end <= now)):
                continue
            reminder = self.settings.reminders[index] if index >= 0 else {}
            if remote:
                kind = "Google · напоминание" if reminder else "Google Календарь"
            elif reminder.get("google_pending_id"):
                kind = "Локально · Google не подтвердил"
            elif reminder.get("google_event_id"):
                kind = "Напоминание · Google (локальная копия)"
            elif reminder.get("google_cancelled"):
                kind = "Отменено в Google · локальная копия"
            else:
                kind = "iCalendar" if index < 0 else ("Выполнено" if reminder["done"] else "Напоминание")
            when = dt.toString("dd.MM.yyyy '· весь день'" if remote and remote["all_day"] else "dd.MM.yyyy   HH:mm")
            item = QListWidgetItem(when + "    ·    " + kind + "\n" + title, self.list)
            item.setData(Qt.ItemDataRole.UserRole, (stamp, title, index))
            item.google_event = remote
            if reminder:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.reminder = reminder
                item.setCheckState(Qt.CheckState.Checked if id(reminder) in keep else Qt.CheckState.Unchecked)
                self.local_items.append(item)
            if not date and not all_dates and self.list.count() >= 50:
                break
        if not self.list.count():
            self.list.addItem("Событий нет")
        self.list.blockSignals(False)
        self.sync_selection()

    def subscribe(self):
        value = self.url.text().strip()
        if value:
            try:
                feed_url(value)
            except ValueError as exc:
                self.status.setText(str(exc))
                return
        if self.reply:
            self.reply.abort()
        self.settings.calendar_url = self.active_url = value
        self.persist()
        self.events = []
        self.redraw()
        self.status.setText("Внешний календарь не подключён")
        self.sync()

    def sync(self):
        if self.busy or not self.active_url:
            return
        try:
            req = QNetworkRequest(feed_url(self.active_url))
        except ValueError:
            self.status.setText("Проверьте ссылку ICS")
            return
        self.busy = True
        self.status.setText("Обновление…")
        req.setTransferTimeout(15000)
        reply = self.reply = self.network.get(req)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable()>LIMIT else None)
        url = self.active_url
        def finish(result=None):
            self.busy = False
            if url != self.active_url:
                self.sync()
            elif result is None:
                self.status.setText("Ошибка ICS · повтор через минуту")
            else:
                events, skipped = result
                self.status.setText(time.strftime("Обновлено в %H:%M") + (f" · пропущено {skipped}" if skipped else ""))
                if events != self.events:
                    self.events = events
                    self.redraw()
                elif not self.filtered and not self.all_dates:
                    self.show_items(None)
        def received():
            self.reply = None
            reply.deleteLater()
            if reply.error()!=QNetworkReply.NetworkError.NoError or reply.bytesAvailable()>LIMIT:
                finish()
                return
            data = bytes(reply.readAll())
            run(lambda: parse_calendar(data,int(time.time())), finish, lambda _: finish())
        reply.finished.connect(received)

