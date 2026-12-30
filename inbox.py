"""Session inbox. Reading a message keeps the original activation target."""
import time
from html import escape
from PyQt6.QtCore import QEvent, QRect, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)
from .notice import draw_icon
from .pages import section_title, glass_row, muted
from .symbols import glyph
from .widgets import ChoiceTabs


class NoticeRows(QStyledItemDelegate):
    """Paint visible rows only. Buttons and hit testing share the same rectangles."""
    def __init__(self, inbox):
        super().__init__(inbox.items)
        self.inbox = inbox
        self.icons = {}

    def icon(self, app):
        if app not in self.icons:
            pm = QPixmap(80, 80)
            pm.setDevicePixelRatio(2)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(-10, -9)
            draw_icon(p, app)
            p.end()
            self.icons[app] = pm
        return self.icons[app]

    def sizeHint(self, option, index):
        return QSize(1, 56)

    @staticmethod
    def buttons(rect):
        y = rect.center().y() - 13
        return QRect(rect.right()-140, y, 98, 28), QRect(rect.right()-36, y, 28, 28)

    def paint(self, p, opt, index):
        item = self.inbox.items.item(index.row())
        app, sender, _, message = item.notice
        alarm = app == "Напоминание"
        r = opt.rect.adjusted(0, 2, -3, -2)
        p.save()
        p.setClipRect(r)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = opt.state & QStyle.StateFlag.State_MouseOver
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#272a3b" if hover else "#1c1e2d" if item.unread else "#161823"))
        p.drawRoundedRect(r, 12, 12)
        if item.unread:
            p.setBrush(QColor("#a59aff"))
            p.drawEllipse(r.left()+8, r.center().y()-3, 6, 6)
        p.drawPixmap(r.left()+18, r.top()+6, self.icon(app))
        left = r.left()+66
        open_rect, read_rect = self.buttons(opt.rect)
        width = max(0, open_rect.left()-left-12)
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor("#f1f2fc" if item.unread else "#b1b8cd"))
        metrics = QFontMetrics(font)
        title = metrics.elidedText(app if alarm else sender, Qt.TextElideMode.ElideRight, max(0, width-54))
        p.drawText(QRect(left, r.top()+5, width, 20), align, title)
        font.setWeight(QFont.Weight.Normal)
        font.setPixelSize(12)
        p.setFont(font)
        p.setPen(QColor("#939ab4"))
        p.drawText(QRect(left+metrics.horizontalAdvance(title)+10, r.top()+5, 44, 20), align, item.clock)
        preview = sender if alarm else (message or app)
        p.setPen(QColor("#b7bfd6"))
        p.drawText(QRect(left, r.top()+25, width, 21), align,
                   QFontMetrics(font).elidedText(preview, Qt.TextElideMode.ElideRight, width))
        for box, label in ((open_rect, "Открыть" if alarm else "Открыть чат"), (read_rect, "✓")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#363957" if hover else "#292c40"))
            p.drawRoundedRect(box, 9, 9)
            p.setPen(QColor("#cfd0ff" if item.unread or box == open_rect else "#737990"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        p.restore()

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            item = self.inbox.items.item(index.row())
            pos = event.position().toPoint()
            open_rect, read_rect = self.buttons(option.rect)
            if open_rect.contains(pos):
                self.inbox.open(item)
                return True
            if read_rect.contains(pos):
                self.inbox.read(item)
                return True
        return False

    def helpEvent(self, event, view, option, index):
        from PyQt6.QtWidgets import QToolTip
        if self.buttons(option.rect)[1].contains(event.pos()):
            QToolTip.showText(event.globalPos(), "Отметить прочитанным", view)
            return True
        return super().helpEvent(event, view, option, index)


class Inbox(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        row = QHBoxLayout()
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(7)
        self.title = section_title("Уведомления")
        row.addWidget(self.title)
        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setStyleSheet("color:#dedbff;background:#383858;border-radius:10px;padding:2px 7px;font:600 12px 'Segoe UI'")
        self.badge.setFixedHeight(21)
        self.badge.setMinimumWidth(22)
        row.addWidget(self.badge)
        row.addSpacing(5)
        self.filters = ChoiceTabs("Фильтр уведомлений")
        self.filters.addTab("Все")
        self.filters.addTab("Непрочитанные")
        row.addWidget(self.filters)
        row.addStretch()
        self.read_all = QPushButton("Прочитать все", objectName="ghost")
        self.clear_btn = QPushButton("Очистить", objectName="ghost")
        for button in (self.read_all, self.clear_btn):
            button.setStyleSheet("padding:5px 9px;font-size:12px;border-radius:9px")
            row.addWidget(button)
        self.read_all.clicked.connect(self.mark_all)
        self.clear_btn.clicked.connect(self.clear)
        layout.addLayout(row)
        self.empty = glass_row()
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(8, 12, 8, 12)
        symbol = QLabel()
        symbol.setPixmap(glyph("reminders", "#858da8", 24))
        empty.addWidget(symbol, 0, Qt.AlignmentFlag.AlignCenter)
        self.empty_text = muted("Нет уведомлений")
        empty.addWidget(self.empty_text, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.items = QListWidget()
        self.items.setItemDelegate(NoticeRows(self))
        self.items.setUniformItemSizes(True)
        self.items.setMouseTracking(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.items.itemDoubleClicked.connect(self.open)
        self.items.installEventFilter(self)
        layout.addWidget(self.items)
        self.filters.currentChanged.connect(self.filter_items)
        self.unread = 0
        self.update_count()

    def eventFilter(self, obj, event):
        if obj is self.items and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.open()
                return True
            if event.key() == Qt.Key.Key_Space:
                self.read()
                return True
        return super().eventFilter(obj, event)

    def rows(self):
        for i in range(self.items.count()):
            yield self.items.item(i)

    def filter_items(self):
        for item in self.rows():
            item.setHidden(bool(self.filters.currentIndex() and not item.unread))
        self.update_count()

    def update_count(self):
        count = self.items.count()
        visible = self.unread if self.filters.currentIndex() else count
        self.badge.setText(str(self.unread))
        self.badge.setAccessibleName(f"Непрочитанные: {self.unread}")
        self.read_all.setEnabled(bool(self.unread))
        self.clear_btn.setEnabled(bool(count))
        self.empty_text.setText("Нет непрочитанных уведомлений" if count else "Нет уведомлений")
        self.empty.setVisible(not visible)
        self.items.setVisible(bool(visible))
        self.items.setFixedHeight(min(3, visible)*56)
        self.items.viewport().update()

    def add(self, notice):
        app, sender, _, message = notice
        item = QListWidgetItem()
        item.notice = notice
        item.clock = time.strftime("%H:%M")
        item.unread = True
        label = " · ".join(filter(None, (app, sender, message)))
        item.setToolTip("<qt>"+escape(label)+"</qt>")
        item.setData(Qt.ItemDataRole.AccessibleTextRole, label)
        self.items.insertItem(0, item)
        self.unread += 1
        if self.items.count() == 1:
            self.items.setCurrentRow(0)
        self.update_count()

    def upgrade(self, old, notice):
        for item in self.rows():
            if item.notice is old:
                item.notice = notice
                self.items.viewport().update()
                return True
        return False

    def open(self, item=None):
        item = item or self.items.currentItem()
        if item and not item.isHidden():
            self.window().actions.open_item(item.notice)

    def read(self, item=None):
        item = item or self.items.currentItem()
        if item and item.unread:
            item.unread = False
            self.unread -= 1
            item.setHidden(bool(self.filters.currentIndex()))
            self.update_count()

    def mark_read(self, notice):
        for item in self.rows():
            if item.notice is notice:
                self.read(item)
                break

    def mark_all(self):
        for item in self.rows():
            item.unread = False
        self.unread = 0
        self.filter_items()

    def clear(self):
        notices = [item.notice for item in self.rows()]
        self.items.clear()
        self.unread = 0
        self.update_count()
        for notice in notices:
            self.window().actions.release_notice(notice)
