"""Compact playback and assistant controls shared with the main overlay."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QSizePolicy, QVBoxLayout
from .symbols import glyph, IconButton


class ElidedLabel(QLabel):
    def __init__(self, value):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(value)

    def setText(self, value):
        self.full = " ".join(value.split())
        from html import escape
        self.setToolTip("<qt>"+escape(self.full)+"</qt>")
        self.fit()

    def fit(self):
        super().setText(self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class Transport(QFrame):
    requested = pyqtSignal(str,str)

    def __init__(self):
        super().__init__()
        self.source = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(0,0,0,0)
        row.setSpacing(2)
        self.back = IconButton("previous","С начала после 3 секунд, иначе предыдущий трек. Правый клик — выбор.")
        self.toggle = IconButton("play","Воспроизвести",36,True)
        self.next = IconButton("next","Следующий трек")
        for button, action in ((self.back,"back"),(self.toggle,"toggle"),(self.next,"next")):
            button.clicked.connect(lambda _, cmd=action: self.issue(cmd))
            row.addWidget(button)
        self.back.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.back.customContextMenuRequested.connect(self.choose)
        self.setEnabled(False)

    def choose(self, point):
        menu = QMenu(self)
        for key,title in (("restart","С начала"),("previous","Предыдущий трек")):
            action = menu.addAction(QIcon(glyph(key)),title)
            action.triggered.connect(lambda _, command=key: self.issue(command))
        menu.exec(self.back.mapToGlobal(point))

    def issue(self, command):
        if self.source:
            self.requested.emit(command,self.source)

    def sync(self, data):
        self.source = data.get("app","")
        self.setEnabled(bool(self.source))
        if data.get("playing"):
            self.toggle.set_symbol("pause","Пауза")
        else:
            self.toggle.set_symbol("play","Воспроизвести")


class QuickAsk(QFrame):
    def __init__(self, accent):
        super().__init__()
        self.setObjectName("quickAsk")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(13,6,9,6)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setSpacing(6)
        self.spark = IconButton("ai","Открыть помощника")
        self.spark.clicked.connect(lambda: self.window().open_assistant())
        row.addWidget(self.spark)
        self.field = QLineEdit()
        self.field.setPlaceholderText("Спросить FreeAgent…")
        self.field.setAccessibleName("Вопрос помощнику")
        self.field.setClearButtonEnabled(True)
        self.field.returnPressed.connect(self.submit)
        row.addWidget(self.field,1)
        screen = IconButton("screen","Задать вопрос об области экрана",34)
        screen.clicked.connect(lambda: self.window().actions.capture(False))
        row.addWidget(screen)
        from .dictation import Dictation
        self.dictation = Dictation(self, row, layout, quick=True)
        self.dictation.mic.setToolTip("Диктовать в быструю строку")
        send = IconButton("send","Отправить вопрос",34,True)
        send.clicked.connect(self.submit)
        row.addWidget(send)
        self.set_accent(accent)

    def set_accent(self, accent):
        self.spark.setIcon(QIcon(glyph("ai",accent,20)))
        self.setStyleSheet("""
            QFrame#quickAsk {border-radius:18px;border:1px solid #393951;
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #24243c,stop:0.6 #1a1b29,stop:1 #202331)}
            QFrame#quickAsk QLineEdit {border:none;background:transparent;color:#f5f5ff;
                padding:4px 2px;font:14px 'Segoe UI'}
        """)

    def hideEvent(self, event):
        if self.dictation.active:
            self.dictation.finish()
        super().hideEvent(event)

    def transferred(self, text):
        if self.field.text().strip() == text:
            self.field.clear()

    def submit(self):
        if self.dictation.active:
            self.dictation.finish("send")
            return
        w = self.window()
        prompt = self.field.text().strip()
        if not prompt:
            w.open_assistant()
        elif w.ai_page.dictation.active:
            w.toast("Завершите текущий запрос или диктовку")
        else:
            w.actions.ask(prompt, transferred=self.transferred)
