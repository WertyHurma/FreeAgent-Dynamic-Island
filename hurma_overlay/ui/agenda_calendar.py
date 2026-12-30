"""A keyboard-accessible QCalendarWidget with source dots in each real date cell."""
from PyQt6.QtCore import QDate, QLocale, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QTextCharFormat
from PyQt6.QtWidgets import QCalendarWidget, QTableView


class AgendaCalendar(QCalendarWidget):
    COLORS = {"local": "#73B6FF", "google": "#74DFC2", "ics": "#BB9AFF"}

    def __init__(self, accent):
        super().__init__()
        self.accent = accent
        self.sources = {}
        self.setLocale(QLocale("ru_RU"))
        self.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.setNavigationBarVisible(False)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
        self.setMinimumWidth(196)
        self.setMinimumHeight(210)
        self.setMaximumHeight(324)
        self.setStyleSheet("""
            QCalendarWidget, QCalendarWidget QTableView { background: #1b1e2b; color: #b2b9cf;
                border: none; outline: 0; selection-background-color: transparent; }
        """)
        self.view = self.findChild(QTableView)
        self.view.setShowGrid(False)
        base = QTextCharFormat()
        base.setBackground(QColor("#1b1e2b"))
        base.setForeground(QColor("#a6adc2"))
        self.setHeaderTextFormat(base)
        weekend = QTextCharFormat(base)
        weekend.setForeground(QColor("#e99fad"))
        for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            self.setWeekdayTextFormat(day, weekend)

    def set_sources(self, sources):
        self.sources = sources
        self.updateCells()

    def paintCell(self, painter, rect, day):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = day == self.selectedDate()
        current = day == QDate.currentDate()
        same_month = day.month() == self.monthShown() and day.year() == self.yearShown()
        available = min(rect.width() - 4, rect.height() - 4, 36)
        size = max(12, available)
        box = QRectF(rect.center().x() - size / 2, rect.center().y() - size / 2, size, size)
        accent = QColor(self.accent)
        if selected or current:
            color = QColor(accent)
            color.setAlpha(76 if selected else 18)
            painter.setBrush(color)
            edge = QColor(accent)
            edge.setAlpha(230 if current else 112)
            painter.setPen(QPen(edge, 1.5 if current else 1))
            painter.drawRoundedRect(box, 8, 8)
        ink = ("#ffffff" if selected else "#6f758b" if not same_month else
               "#e9a4af" if day.dayOfWeek() in (6, 7) else "#e6e8f1")
        painter.setPen(QColor(ink))
        font = self.font()
        font.setBold(selected or current)
        font.setPixelSize(13)
        painter.setFont(font)
        kinds = [k for k in self.COLORS if k in self.sources.get(day.toJulianDay(), ())]
        painter.drawText(box.adjusted(0, -2 if kinds else 0, 0, -2 if kinds else 0),
                         Qt.AlignmentFlag.AlignCenter, str(day.day()))
        if kinds:
            painter.setPen(Qt.PenStyle.NoPen)
            for i, kind in enumerate(kinds):
                painter.setBrush(QColor(self.COLORS[kind]))
                painter.drawEllipse(QPointF(box.center().x() + (i - (len(kinds)-1)/2)*6,
                                            box.bottom()-3.5), 2.1, 2.1)
        painter.restore()
