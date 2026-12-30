"""Embedded web chats. Web content never enters the system agent's command loop."""
# Browser storage follows the same user-data root as the rest of the app.
from dataclasses import dataclass
from typing import Callable
from PyQt6.QtGui import QImage, QKeyEvent
from ..storage import data_root

from PyQt6.QtCore import QEvent, QPoint, QRect, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ..config import save_settings
from .widgets import ChoiceTabs

SITES = {
    "alice": ("Алиса", "https://alice.yandex.ru"),
    "deepseek": ("DeepSeek", "https://chat.deepseek.com"),
    "giga": ("GigaChat", "https://giga.chat"),
    "gemini": ("Gemini (нужен VPN)", "https://gemini.google.com/app"),
    "chatgpt": ("ChatGPT (нужен VPN)", "https://chatgpt.com"),
    "custom": ("Свой URL...", ""),
}


def web_url(text):
    text = text.strip()
    url = QUrl(text if "://" in text else "https://" + text)
    if (url.isValid() and url.scheme() in ("https", "http") and url.host()
            and not url.userInfo()):
        return url
    return QUrl()


def origin(url):
    return url.scheme(), url.host(), url.port(443 if url.scheme() == "https" else 80)


@dataclass
class Delivery:
    text: str
    image: QImage | None
    target: tuple
    done: Callable | None
    stage: str = "focus"
    keyboard: bool = False


class WebChat(QWidget):
    deactivated = pyqtSignal()

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.satellite = None
        self._restore = QTimer(self)
        self._restore.setSingleShot(True)
        self._restore.timeout.connect(self.restore_browser)
        self.view = None
        self.pending = None
        self.ready = False
        self.retry = QTimer(self, singleShot=True)
        self.retry.timeout.connect(self.try_delivery)
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(lambda: self.cancel_delivery(
            "Поле чата не найдено. Проверьте вход в сервис и повторите запрос."))
        self.started = False
        self.panel_ready = False
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.site = ChoiceTabs("Выбор веб-чата")
        for key, (title, url) in SITES.items():
            index = self.site.addTab(title)
            self.site.setTabData(index, key)
            self.site.setTabToolTip(index, url or "Открыть свой адрес")
            if key == settings.web_chat_site:
                self.site.setCurrentIndex(index)
        bar.addWidget(self.site, 1)
        self.reload = QPushButton("Обновить")
        self.reload.clicked.connect(self.refresh)
        bar.addWidget(self.reload)
        home = QPushButton("Новый чат")
        home.clicked.connect(self.new_chat)
        bar.addWidget(home)
        self.box.addLayout(bar)
        self.custom = QWidget()
        row = QHBoxLayout(self.custom)
        row.setContentsMargins(0, 0, 0, 0)
        self.address = QLineEdit(settings.web_chat_url)
        self.address.setPlaceholderText("https://…")
        self.address.returnPressed.connect(self.open_custom)
        row.addWidget(self.address, 1)
        go = QPushButton("Открыть")
        go.clicked.connect(self.open_custom)
        row.addWidget(go)
        self.box.addWidget(self.custom)
        self.custom.setVisible(self.site.currentData() == "custom")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.box.addWidget(self.notice)
        self.notice.hide()
        self.site.currentChanged.connect(self.select_site)
        self.placeholder = QWidget()
        self.placeholder.setStyleSheet("background-color:#10141e; border-radius:12px;")
        self.box.addWidget(self.placeholder, 1)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_browser()

    def hideEvent(self, event):
        self.cancel_delivery()
        self.hide_browser()
        super().hideEvent(event)

    def hide_browser(self):
        self._restore.stop()
        from PyQt6 import sip
        if self.satellite and not sip.isdeleted(self.satellite) and self.satellite.isVisible():
            restore_focus = self.satellite.isActiveWindow() and self.window().isVisible()
            self.satellite.hide()
            if restore_focus:
                self.window().activateWindow()

    def set_panel_ready(self, ready):
        self.panel_ready = ready
        self.sync_browser()

    def can_show(self):
        return (self.panel_ready and self.isVisible() and self.window().isVisible()
                and not self.window().isMinimized() and self.base().isValid())

    def position_browser(self):
        if self.satellite and self.can_show():
            rect = QRect(self.placeholder.mapToGlobal(QPoint()), self.placeholder.size())
            if rect.isValid() and self.satellite.geometry() != rect:
                self.satellite.setGeometry(rect)

    def sync_level(self):
        if self.satellite and QApplication.platformName() == "windows":
            from ..system import sync_web_window
            sync_web_window(int(self.window().winId()), int(self.satellite.winId()),
                            self.settings.always_on_top)

    def restore_browser(self):
        if not self.satellite or not self.can_show():
            self.hide_browser()
            return
        self.position_browser()
        if not self.satellite.isVisible():
            self.satellite.show()
        self.sync_level()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.WindowActivate, QEvent.Type.Show, QEvent.Type.WindowStateChange,
                    QEvent.Type.LayoutRequest, QEvent.Type.ZOrderChange):
            if self.panel_ready and self.isVisible():
                self._restore.start(0)
        if obj is self.satellite:
            if kind == QEvent.Type.WindowDeactivate:
                self.deactivated.emit()
            elif kind == QEvent.Type.Close:
                event.ignore()
                self.hide_browser()
                if hasattr(self.window(), "collapse"):
                    self.window().collapse()
                return True
        elif kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.DevicePixelRatioChange):
            if self.panel_ready and self.isVisible():
                self.position_browser()
                self._restore.start(0)
        elif kind == QEvent.Type.Hide:
            self.hide_browser()
        return super().eventFilter(obj, event)

    def create_satellite(self):
        # Native transient ownership keeps z-order without sharing the overlay's backing store.
        owner = self.window()
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        self.satellite = QWidget(None, flags)
        self.satellite.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.satellite.setStyleSheet("background-color:#10141e")
        self.satellite.winId()
        owner.winId()
        self.satellite.windowHandle().setTransientParent(owner.windowHandle())
        self.destroyed.connect(self.satellite.deleteLater)
        self.satellite.installEventFilter(self)
        self.placeholder.installEventFilter(self)
        owner.installEventFilter(self)
        layout = QVBoxLayout(self.satellite)
        layout.setContentsMargins(0, 0, 0, 0)

    def sync_browser(self):
        if not self.can_show():
            self.hide_browser()
            return
        if not self.started:
            self.started = True
            try:
                self.create_browser()
            except (ImportError, OSError, RuntimeError):
                self.cancel_delivery()
                self.message("Веб-чат недоступен. Установите pip install PyQt6-WebEngine "
                             "и перезапустите FreeAgent. Для EXE нужна сборка с WebEngine.")
                return
            self.open_home()
        elif self.view:
            self.restore_browser()
            if self.pending and self.ready:
                self.retry.start(250)

    def create_browser(self):
        from PyQt6.QtWebEngineCore import (QWebEngineProfile, QWebEngineSettings,
                                          qWebEngineChromiumVersion)
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        root = data_root() / "web_profile"
        root.mkdir(parents=True, exist_ok=True)
        profile = QWebEngineProfile("FreeAgent", self)
        profile.setPersistentStoragePath(str(root))
        profile.setCachePath(str(root / "cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        profile.setHttpUserAgent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                 f"(KHTML, like Gecko) Chrome/{qWebEngineChromiumVersion()} Safari/537.36")
        self.create_satellite()
        self.view = QWebEngineView(profile, self.satellite)
        # Destroy the page before its profile when the widget is released.
        profile.setParent(self.view.page())
        self.satellite.layout().addWidget(self.view)
        attrs = QWebEngineSettings.WebAttribute
        self.view.settings().setAttribute(attrs.ForceDarkMode, True)
        self.view.urlChanged.connect(self.update_permissions)
        self.view.page().permissionRequested.connect(self.permission)
        self.view.loadStarted.connect(self.loading)
        self.view.loadFinished.connect(self.loaded)
        self.update_permissions(QUrl())

    def update_permissions(self, url):
        from PyQt6.QtWebEngineCore import QWebEngineSettings
        attrs = QWebEngineSettings.WebAttribute
        trusted = url.scheme() == "https" and origin(url) == origin(self.base())
        for attr in (attrs.JavascriptCanAccessClipboard, attrs.JavascriptCanPaste):
            self.view.settings().setAttribute(attr, trusted and self.site.currentData() != "custom")

    def permission(self, request):
        from PyQt6.QtWebEngineCore import QWebEnginePermission
        kinds = QWebEnginePermission.PermissionType
        device = {kinds.MediaAudioCapture: "микрофону",
                  kinds.ClipboardReadWrite: "буферу обмена"}.get(request.permissionType())
        url = request.origin()
        if (device and self.isVisible() and url.scheme() == "https"
                and origin(url) == origin(self.view.url())
                and QMessageBox.question(self.satellite, "Разрешение сайта",
                    f"Разрешить {url.host()} доступ к {device}?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes):
            request.grant()
        else:
            request.deny()

    def message(self, text):
        self.notice.setText(text)
        self.notice.show()

    def base(self):
        return web_url(SITES[self.site.currentData()][1] or self.settings.web_chat_url)

    def select_default(self):
        key = self.settings.default_web_ai
        index = next((i for i in range(self.site.count()) if self.site.tabData(i) == key), 0)
        if self.site.currentIndex() != index:
            self.site.setCurrentIndex(index)
        elif self.view and not self.view.page().isLoading() and (
                not self.ready or origin(self.view.url()) != origin(self.base())):
            self.open_home()

    def select_site(self):
        self.cancel_delivery()
        self.settings.web_chat_site = self.site.currentData()
        self.custom.setVisible(self.settings.web_chat_site == "custom")
        save_settings(self.settings)
        self.open_home()

    def open_custom(self):
        self.cancel_delivery()
        url = web_url(self.address.text())
        if not url.isValid():
            self.message("Укажите адрес сайта с http:// или https://")
            return
        self.settings.web_chat_url = url.toString()
        save_settings(self.settings)
        self.open_home()

    def open_home(self):
        if self.view:
            self.notice.hide()
            url = self.base()
            self.ready = False
            self.view.setUrl(url if url.isValid() else QUrl("about:blank"))
        self.sync_browser()

    def new_chat(self):
        self.cancel_delivery()
        self.open_home()

    def refresh(self):
        self.cancel_delivery()
        if self.view:
            self.notice.hide()
            self.view.reload()

    def loading(self):
        self.ready = False
        self.retry.stop()
        if self.pending and self.pending.stage != "focus":
            self.cancel_delivery("Страница изменилась. Проверьте черновик чата.")

    def loaded(self, ok):
        self.ready = ok
        if not ok:
            self.cancel_delivery()
            self.message("Не удалось открыть сайт. Проверьте подключение и нажмите «Обновить».")
        elif self.pending:
            self.retry.start(250)

    def busy(self):
        return self.pending is not None and (bool(self.pending.text) or self.pending.image is not None)

    def focus_chat(self):
        if not self.pending:
            self.deliver("")

    def deliver(self, text, image=None, transferred=None):
        if self.pending and not self.pending.text and self.pending.image is None:
            self.cancel_delivery()
        if self.pending:
            return False
        if not self.base().isValid():
            self.message("Сначала выберите веб-чат или укажите его адрес.")
            return False
        if self.started and not self.view:
            return False
        self.notice.hide()
        self.pending = Delivery(text, image, origin(self.base()), transferred)
        self.deadline.start(30000)
        self.sync_browser()
        if self.ready:
            self.retry.start(250 if image is not None else 0)
        return True

    def cancel_delivery(self, error=""):
        self.retry.stop()
        self.deadline.stop()
        self.pending = None
        if error:
            self.message(error)

    def current(self, job):
        return (self.pending is job and self.ready and self.view and self.can_show()
                and self.satellite.isVisible() and self.view.isVisible() and not self.view.page().isLoading()
                and job.target == origin(self.base()) == origin(self.view.url()))

    def try_delivery(self):
        job = self.pending
        if not job or not self.view or not self.ready or not self.can_show():
            return
        if origin(self.view.url()) != job.target:
            self.cancel_delivery("Открыт другой сайт. Войдите в чат и повторите запрос.")
            return
        if not self.current(job) or job.stage == "waiting":
            return
        if job.stage == "focus":
            self.satellite.raise_()
            self.satellite.activateWindow()
            self.view.setFocus(Qt.FocusReason.OtherFocusReason)
        stage, job.stage = job.stage, "waiting"
        from .composer import script
        from PyQt6.QtWebEngineCore import QWebEngineScript
        source = script(stage, job.text, job.image is not None, self.view.url())
        self.view.page().runJavaScript(source, QWebEngineScript.ScriptWorldId.ApplicationWorld.value,
            lambda result: self.advance(job, stage, result))

    def advance(self, job, stage, result):
        if self.pending is not job:
            return
        if not self.current(job):
            self.cancel_delivery()
            return
        if result == "retry":
            job.stage = stage
            self.retry.start(250)
            return
        if result in ("prepared", "refocus"):
            job.stage = "confirm" if result == "prepared" else "focus"
            self.retry.start(100)
            return
        if result in ("paste", "missing"):
            from PyQt6.QtWebEngineCore import QWebEnginePage
            if result == "missing":
                if job.keyboard:
                    self.cancel_delivery("Сайт не принял снимок. Попробуйте вставить его вручную.")
                    return
                job.keyboard = True
                job.stage = "confirm"
                self.retry.start(100)
                return
            clip = QApplication.clipboard().image()
            fmt = QImage.Format.Format_ARGB32
            if clip.isNull() or clip.convertToFormat(fmt) != job.image.convertToFormat(fmt):
                self.cancel_delivery("Буфер обмена изменился. Повторите захват экрана.")
                return
            proxy = self.view.focusProxy() or self.view
            if not self.satellite.isActiveWindow() or not (proxy.hasFocus() or self.view.hasFocus()):
                job.stage = "focus"
                self.retry.start(150)
                return
            if job.keyboard:
                for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                    QApplication.sendEvent(proxy, QKeyEvent(kind, Qt.Key.Key_V,
                        Qt.KeyboardModifier.ControlModifier))
            else:
                self.view.page().triggerAction(QWebEnginePage.WebAction.Paste)
            job.stage = "checkPaste"
            self.retry.start(350)
            return
        if result == "pasted":
            job.stage = "caption"
            self.retry.start(100)
            return
        if result == "filled":
            job.stage = "submit"
            self.retry.start(160)
            return
        if result == "enter":
            proxy = self.view.focusProxy() or self.view
            if not (proxy.hasFocus() or self.view.hasFocus()):
                self.cancel_delivery("Фокус изменился. Отправьте текст в чате вручную.")
                return
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.sendEvent(proxy, QKeyEvent(kind, Qt.Key.Key_Return,
                    Qt.KeyboardModifier.NoModifier, "\r"))
        elif result not in ("sent", "draft", "focused"):
            self.cancel_delivery("Проверьте поле чата. Существующий черновик не отправлен.")
            return
        self.cancel_delivery()
        if job.done:
            job.done(job.text)
