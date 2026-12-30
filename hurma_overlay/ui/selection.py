"""Short-lived actions anchored to the selection in logical screen coordinates."""
from PyQt6.QtCore import Qt, QUrl, QPropertyAnimation
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLineEdit, QPushButton, QFrame


class SelectionDialog(QDialog):
    def __init__(self, box, accent, result=None, hint=""):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("""
            QFrame#capsule { background:#10111d; border:1px solid #484670; border-radius:24px; }
            QLineEdit { background:transparent; color:white; border:none; font:14px 'Segoe UI'; }
            QPushButton { border:none; border-radius:15px; background:#282b40;
                          color:white; padding:7px 12px; font:13px 'Segoe UI'; }
            QPushButton#go { background:%s; color:#10111d; }
            QPushButton:hover { background:#62669a; color:white; }
            QPushButton:disabled { background:#292b39; color:#9699aa; }
        """ % accent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName="capsule")
        layout.addWidget(frame)
        row = QHBoxLayout(frame)
        row.setContentsMargins(18, 8, 9, 8)
        self.field = QLineEdit()
        self.field.setPlaceholderText(hint or "Что спросить о скриншоте?")
        row.addWidget(self.field, 1)
        self.go = QPushButton("Отправить", objectName="go")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        self.url = QUrl()
        if result is None:
            self.go.setEnabled(False)
            self.field.textChanged.connect(lambda s: self.go.setEnabled(bool(s.strip())))
        else:
            self.field.setReadOnly(True)
            self.field.setText(result or "QR-код не найден")
            self.field.setCursorPosition(0)
            url = QUrl(result, QUrl.ParsingMode.StrictMode)
            if not result:
                self.go.setText("Выделить снова")
            elif url.isValid() and url.scheme() in ("http", "https") and url.host() and not url.userInfo():
                self.go.setText("Открыть в браузере")
                self.url = url
            else:
                self.go.setText("Копировать")
        row.addWidget(self.go)
        cancel = QPushButton("Отмена")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        screen = QApplication.screenAt(box.center()) or QApplication.primaryScreen()
        r = screen.availableGeometry()
        self.setFixedSize(min(540, r.width()), 52)
        y = box.bottom()+10
        if y+self.height() > r.bottom():
            y = box.top()-self.height()-10
        self.move(max(r.left(), min(box.left(), r.right()-self.width())), max(r.top(), y))
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(150)
        self.fade.setStartValue(0.)
        self.fade.setEndValue(1.)

    def present(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus()
        self.fade.start()

    def open_result(self):
        if self.url.isEmpty():
            QApplication.clipboard().setText(self.field.text())
            return True
        return QDesktopServices.openUrl(self.url)

