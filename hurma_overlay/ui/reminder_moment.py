"""Minute-precision local reminder input; no second/end datetime on the form."""
from PyQt6.QtCore import QDate, QDateTime, QLocale, QPointF, QSignalBlocker, QTime, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPolygonF, QTextCharFormat
from PyQt6.QtWidgets import (QAbstractSpinBox, QCalendarWidget, QDateEdit, QHBoxLayout,
                             QLabel, QPushButton, QTimeEdit, QToolButton, QVBoxLayout, QWidget)


class SectionInput:
    """Qt section editors otherwise reject a new number after Ctrl+A selects the separators too."""
    def keyPressEvent(self, event):
        if event.text().isdecimal() and self.lineEdit().selectedText() == self.text():
            self.setSelectedSection(self.sectionAt(0))
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
            self.setSelectedSection(self.sectionAt(0))


class TimeField(SectionInput, QTimeEdit):
    pass


class DateField(SectionInput, QDateEdit):
    def paintEvent(self, event):
        super().paintEvent(event)
        # Keep the native calendar-popup hit target; draw a legible chevron on dark glass.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#bdc3da"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x, y = self.width()-16, self.height()/2
        painter.drawPolyline(QPolygonF([QPointF(x-4,y-2), QPointF(x,y+2), QPointF(x+4,y-2)]))


class ReminderMoment(QWidget):
    chosenDay = pyqtSignal(QDate)

    def __init__(self):
        super().__init__()
        self._all_day = False
        self._anchor = QDateTime.currentDateTime().addSecs(600)
        self.setAccessibleName("Когда напомнить")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        label = QLabel("Когда напомнить", objectName="muted")
        layout.addWidget(label)
        fields = QHBoxLayout()
        fields.setSpacing(7)
        self.date_edit = DateField()
        self.time_edit = TimeField()
        label.setBuddy(self.date_edit)
        for editor, name, fmt in ((self.date_edit, "Дата напоминания", "dd.MM.yyyy"),
                                  (self.time_edit, "Время напоминания", "HH:mm")):
            editor.setAccessibleName(name)
            editor.setToolTip(name + " · местное время")
            editor.setLocale(QLocale("ru_RU"))
            editor.setKeyboardTracking(False)
            editor.setDisplayFormat(fmt)
            editor.setFixedHeight(37)
        self.time_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.time_edit.setMinimumWidth(74)
        self.time_edit.setMaximumWidth(145)
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setMinimumDate(QDate(1,1,1))
        popup = self.date_edit.calendarWidget()
        popup.setLocale(QLocale("ru_RU"))
        popup.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        popup.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        popup.setStyleSheet("""
            QCalendarWidget, QCalendarWidget QWidget, QCalendarWidget QMenu {background:#212536; color:#e9edf7;}
            QCalendarWidget QToolButton {background:#2c3146; color:#eff2fb; border:0; padding:4px 6px;}
            QCalendarWidget QToolButton:hover, QCalendarWidget QMenu::item:selected {background:#454a68;}
            QCalendarWidget QAbstractItemView {selection-background-color:#7572c0; selection-color:white; outline:0;}
            QCalendarWidget QAbstractItemView:disabled {color:#737b93;}
        """)
        popup.setMinimumSize(276, 218)
        header = QTextCharFormat()
        header.setBackground(QColor("#2b3042"))
        header.setForeground(QColor("#cdd3e6"))
        popup.setHeaderTextFormat(header)
        weekend = QTextCharFormat()
        weekend.setForeground(QColor("#f1a8b9"))
        for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            popup.setWeekdayTextFormat(day, weekend)
        for child, label in (("qt_calendar_prevmonth", "‹"), ("qt_calendar_nextmonth", "›")):
            arrow = popup.findChild(QToolButton, child)
            if arrow is not None:
                arrow.setIcon(QIcon())
                arrow.setArrowType(Qt.ArrowType.NoArrow)
                arrow.setText(label)
                arrow.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                arrow.setStyleSheet("QToolButton {color:#e9edff; font-size:19px; padding:0 8px;}")
        self.setStyleSheet("""
            QDateEdit, QTimeEdit {background:#181b26; color:#f0f1fc; font-size:14px;
                border:1px solid #454b61; border-radius:8px; padding:3px 10px;}
            QDateEdit:focus, QTimeEdit:focus {border:1px solid #a59fff;}
            QDateEdit {padding-right:32px;}
            QDateEdit::drop-down {width:28px; border:0; border-left:1px solid #3e4358; background:#292d41;
                border-top-right-radius:7px; border-bottom-right-radius:7px;}
            QDateEdit::down-arrow {image:none;}
            QPushButton#momentPreset {background:#25293b; color:#c9cee3; border:1px solid #41465c;
                border-radius:7px; padding:2px 8px; font-size:12px;}
            QPushButton#momentPreset:hover {color:white; background:#373c52;}
        """)
        fields.addWidget(self.date_edit, 2)
        fields.addWidget(self.time_edit, 1)
        self.day_only = QLabel("Весь день", objectName="muted")
        self.day_only.hide()
        fields.addWidget(self.day_only)
        layout.addLayout(fields)
        self.preset_row = QWidget()
        presets = QHBoxLayout(self.preset_row)
        presets.setContentsMargins(0,0,0,0)
        presets.setSpacing(4)
        self.presets = []
        for label, kind in (("Через 15 мин", 15), ("Через 1 час", 60), ("Завтра в 10:00", 0)):
            btn = QPushButton(label, objectName="momentPreset")
            btn.setMinimumHeight(23)
            btn.clicked.connect(lambda _=False, k=kind: self.apply_preset(k))
            presets.addWidget(btn)
            self.presets.append(btn)
        presets.addStretch()
        layout.addWidget(self.preset_row)
        self.date_edit.dateChanged.connect(self.chosenDay)
        self.setDateTime(self._anchor)

    def set_all_day(self, value):
        self._all_day = value
        self.time_edit.setVisible(not value)
        self.preset_row.setVisible(not value)
        self.day_only.setVisible(value)

    def date(self):
        return self.date_edit.date()

    def setDate(self, date):
        with QSignalBlocker(self.date_edit):
            self.date_edit.setDate(date)

    def setDateTime(self, value):
        self._anchor = QDateTime(value)
        self.setDate(value.date())
        self.time_edit.setTime(QTime(value.time().hour(), value.time().minute()))

    def dateTime(self):
        day, t = self.date(), self.time_edit.time()
        zone = self._anchor.timeZone()
        if self._all_day:
            return day.startOfDay(zone)
        if day == self._anchor.date() and t.hour() == self._anchor.time().hour() and t.minute() == self._anchor.time().minute():
            # Keep the original seconds and the actual occurrence of a repeated local hour.
            return QDateTime(self._anchor)
        wall = QTime(t.hour(), t.minute())
        proposed = QDateTime(day, wall, zone, QDateTime.TransitionResolution.PreferBefore)
        # Never silently convert a nonexistent spring-forward time into a different hour.
        return proposed if proposed.date() == day and proposed.time() == wall else QDateTime()

    def apply_preset(self, minutes, now=None):
        if not self.isEnabled() or self._all_day:
            return
        now = now if now is not None else QDateTime.currentDateTime()
        value = (now.addSecs(minutes*60) if minutes else
                 QDateTime(now.date().addDays(1), QTime(10, 0), now.timeZone()))
        self.setDateTime(value)
        self.chosenDay.emit(value.date())
