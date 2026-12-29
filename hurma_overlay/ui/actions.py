"""Overlay interactions. Captures and microphone buffers are memory-only."""
import re
import time
from PyQt6.QtCore import (QPoint, QRect, Qt, QTimer, QThread,
                          pyqtSignal, QPropertyAnimation, QEvent)
from PyQt6.QtGui import QCursor, QPainter, QColor, QPen, QImage
from PyQt6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton, QSlider,
                             QHBoxLayout, QMessageBox, QMenu)
from ..native import call, BIN

HOTKEYS = [
    ("hotkey", "Показать / скрыть оверлей"),
    ("collapse_hotkey", "Свернуть в капсулу"),
    ("translate_hotkey", "Перевод выделенного текста · сервис из вкладки «Перевод»"),
    ("capture_key", "Выделить область и сразу отправить помощнику"),
    ("ocr_key", "Распознать область и скопировать текст"),
    ("rewrite_key", "Исправить выделенный текст"),
    ("summary_key", "Сделать краткую выжимку"),
    ("english_key", "Перевести выделение на английский"),
    ("region_english_key", "Выделить область экрана и перевести на английский"),
    ("pin_key", "Закрепить / открепить окно под курсором"),
    ("prompt_key", "Показать / скрыть суфлёр"),
]


class Job(QThread):
    result = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, func):
        super().__init__()
        self.func = func

    def run(self):
        try:
            self.result.emit(self.func())
        except Exception as exc:
            self.error.emit(str(exc))


jobs = set()


def run(func, success, failure):
    job = Job(func)
    jobs.add(job)
    job.result.connect(success)
    job.error.connect(failure)
    job.finished.connect(lambda: jobs.discard(job))
    job.start()


class Region(QWidget):
    def __init__(self, screen, done):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.done = done
        self.image = screen.grabWindow(0)
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.anchor = None
        self.box = QRect()
        self.show()
        self.activateWindow()
        self.raise_()
        self.setFocus()

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.image)
        p.fillRect(self.rect(), QColor(0, 0, 10, 112))
        if self.box.isValid():
            p.save()
            p.setClipRect(self.box)
            p.drawPixmap(0, 0, self.image)
            p.restore()
            p.setPen(QPen(QColor("#ACADFF"), 2))
            p.drawRect(self.box)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(24, 34, "Выделите область мышью     ·     Esc для отмены")

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.finish(None)
        else:
            self.anchor = e.pos()

    def mouseMoveEvent(self, e):
        if self.anchor is not None:
            self.box = QRect(self.anchor, e.pos()).normalized().intersected(self.rect())
            self.update()

    def mouseReleaseEvent(self, e):
        if self.anchor is None:
            return
        self.mouseMoveEvent(e)
        if min(self.box.width(), self.box.height()) < 4:
            self.finish(None)
            return
        ratio = self.image.devicePixelRatio()
        rect = QRect(*(round(v*ratio) for v in self.box.getRect()))
        self.finish(self.image.copy(rect).toImage())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.finish(None)

    def finish(self, image):
        self.close()
        self.image = None
        self.done(image)
        self.deleteLater()


def recognize(image):
    if max(image.width(), image.height()) > 4000:
        image = image.scaled(4000, 4000, Qt.AspectRatioMode.KeepAspectRatio)
    if image.height() < 350 and image.width() < 1900:
        image = image.scaledToWidth(image.width()*2, Qt.TransformationMode.SmoothTransformation)
    img = image.convertToFormat(QImage.Format.Format_ARGB32)
    return call("ocr", data=img.constBits().asstring(img.sizeInBytes()), w=img.width(), h=img.height()).strip()


class Prompter(QLabel):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setStyleSheet("background:rgba(9,10,16,226);color:white;padding:18px;border-radius:16px;font:16px 'Segoe UI';")

        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._offset = None
        self._moved = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._offset)
            self._moved = True

    def mouseReleaseEvent(self, event):
        self._offset = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def display(self, text):
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        rect = screen.availableGeometry()
        width = min(520, rect.width()-40)
        self.setFixedWidth(width)
        self.setText(text)
        self.setFixedHeight(min(rect.height()-110, self.heightForWidth(width)+18))
        if not self._moved or not any(
                screen.availableGeometry().intersects(self.geometry()) for screen in QApplication.screens()):
            self.move(rect.right()-width-18, rect.top()+80)
        self.show()


class Banner(QLabel):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus |
                         Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("color:white;background:#101117;padding:10px;font:14px 'Segoe UI';")
        self.setFixedSize(490, 48)
        self.slide = QPropertyAnimation(self, b"pos", self)
        self.slide.setDuration(240)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.hide)

    def display(self, text):
        if self.blocked():
            return
        self.setText(self.fontMetrics().elidedText(" ".join(text.split()), Qt.TextElideMode.ElideRight, 460))
        r = QApplication.primaryScreen().availableGeometry()
        self.slide.stop()
        self.slide.setStartValue(QPoint(r.center().x()-245, r.top()-48))
        self.slide.setEndValue(QPoint(r.center().x()-245, r.top()+60))
        self.show()
        self.slide.start()
        self.timeout.start(5500)


class AssistantTools:
    def __init__(self, page, row):
        self.page = page
        self.prompt = Prompter()
        capture = QPushButton("Область")
        capture.clicked.connect(lambda: page.window().actions.capture(False))
        row.addWidget(capture)
        menu = QMenu(page)
        self.custom = ""
        menu.addAction("Ввести свой текст…", self.edit_prompt)
        menu.addAction("Последний ответ", lambda: self.show_prompt("answer"))
        menu.addAction("Текущая заметка", lambda: self.show_prompt("note"))
        menu.addAction("Скрыть", self.prompt.hide)
        button = QPushButton("Суфлёр")
        button.setMenu(menu)
        row.addWidget(button)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(15, 100)
        slider.setFixedWidth(78)
        slider.setToolTip("Прозрачность суфлёра")
        slider.valueChanged.connect(lambda value: self.prompt.setWindowOpacity(value/100))
        slider.setValue(82)
        row.addWidget(slider)
        self.slider = slider

    def edit_prompt(self):
        from PyQt6.QtWidgets import QInputDialog
        with self.page.dialog_owner() as owner:
            text, ok = QInputDialog.getMultiLineText(owner, "Суфлёр", "Ваш текст", self.custom)
        if ok:
            self.custom = text.strip()
            if self.custom:
                self.show_prompt("custom")
            else:
                self.prompt.hide()

    def show_prompt(self, source="toggle"):
        if source == "toggle" and self.prompt.isVisible():
            self.prompt.hide()
            return
        text = next((msg for who, msg in reversed(self.page._chat_log) if who == "Ассистент"), "")
        if source == "custom" or (source == "toggle" and self.custom):
            text = self.custom
        if source == "note" or (source=="toggle" and not text):
            text = self.page.window().notes_page.editor.toPlainText()
        if text:
            self.prompt.display(text)
            self.page.window().collapse()
        else:
            self.page.window().toast("Нет текста для суфлёра")

    def command(self, text):
        match = re.fullmatch(r"(?:выключи|выключить)\s+(?:пк|компьютер)\s+через\s+(\d{1,4})\s*(мин\w*|час\w*|ч)", text.strip(), re.I)
        cancel = text.strip().lower() in ("отмени выключение", "отменить выключение")
        if not match and not cancel:
            return False
        minutes = 0 if cancel else int(match[1])*(60 if match[2].lower().startswith("ч") else 1)
        if not cancel and not 1 <= minutes <= 1440:
            self.page._append("Система", "Укажите от 1 до 1440 минут.")
            return True
        question = "Отменить системный таймер выключения?" if cancel else f"Выключить ПК через {minutes} мин? Несохранённые изменения могут быть потеряны."
        with self.page.dialog_owner() as owner:
            if QMessageBox.question(owner, "FreeAgent", question, QMessageBox.StandardButton.Yes |
                                   QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                ok = call("shutdown", seconds=minutes*60)
                self.page._append("Система", ("Таймер отменён" if cancel else question.split("?")[0]) if ok else "Windows не выполнила команду.")
        return True



def send_keys(events):
    import ctypes as c
    from ctypes import wintypes as w

    class Key(c.Structure):
        _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                    ("time", w.DWORD), ("extra", c.c_size_t)]

    class Payload(c.Union):
        _fields_ = [("key", Key), ("mouse", c.c_byte * (32 if c.sizeof(c.c_void_p) == 8 else 24))]

    class Input(c.Structure):
        _fields_ = [("kind", w.DWORD), ("data", Payload)]

    seq = (Input * len(events))(*(Input(1, Payload(key=Key(vk, 0, flags, 0, 0)))
                                  for vk, flags in events))
    return c.windll.user32.SendInput(len(seq), seq, c.sizeof(Input)) == len(seq)


def get_selected(done):
    """Read UIA first, then copy only from the same foreground window."""
    import ctypes
    from PyQt6.QtCore import QMimeData
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    deadline = time.monotonic() + 2.5

    def release_modifiers():
        if not hwnd or hwnd != u.GetForegroundWindow():
            done("")
            return
        # KEYEVENTF_KEYUP, including both sides of Alt, Shift and Control.
        if not send_keys([(0xA4,2),(0xA5,3),(18,2),(0xA0,2),(0xA1,2),(16,2),
                          (0xA2,2),(0xA3,3),(17,2)]):
            done("")
            return
        QTimer.singleShot(50, copy)

    def copy():
        if not hwnd or hwnd != u.GetForegroundWindow() or time.monotonic() > deadline:
            done("")
            return
        if any(u.GetAsyncKeyState(key) & 0x8000 for key in (16, 17, 18, 91, 92)):
            QTimer.singleShot(35, copy)
            return
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, len(cls))
        if cls.value in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
            done("")
            return
        clip = QApplication.clipboard()
        old = clip.mimeData()
        saved = QMimeData()
        if old:
            for fmt in old.formats():
                saved.setData(fmt, old.data(fmt))
            if old.hasImage():
                saved.setImageData(old.imageData())
        if hwnd != u.GetForegroundWindow():
            done("")
            return
        seq = u.GetClipboardSequenceNumber()
        blocked = clip.blockSignals(True)
        if not send_keys([(17,0),(67,0),(67,2),(17,2)]):
            clip.blockSignals(blocked)
            done("")
            return
        end = time.monotonic() + .85

        def check():
            if seq == u.GetClipboardSequenceNumber() and time.monotonic() < end:
                QTimer.singleShot(30, check)
                return
            text = ""
            try:
                if seq != u.GetClipboardSequenceNumber() and hwnd == u.GetForegroundWindow():
                    text = clip.text()
                    clip.setMimeData(saved)
            finally:
                clip.blockSignals(blocked)
            done(text.strip())
        QTimer.singleShot(150, check)

    def read():
        try:
            return call("selection")
        except RuntimeError as err:
            if "Protected field" in str(err):
                return None
            return ""

    def finish(text):
        if text is None or hwnd != u.GetForegroundWindow():
            done("")
        elif text.strip():
            done(text.strip())
        else:
            release_modifiers()
    run(read, finish, lambda _: done(""))


class Controller:
    def __init__(self, window):
        self.w = window
        self.region = None
        self.selecting = False
        self.ping_busy = False
        self.ping_timer = QTimer(window)
        self.ping_timer.timeout.connect(self.poll_ping)
        self.banner = Banner()
        from .notice import Notice
        self.floating_notice = Notice()
        self.floating_notice.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
            Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.floating_notice.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.floating_notice.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.floating_notice.clicked.connect(self.activate_notice)
        self.current_notice = None
        self.banner.blocked = lambda: bool(window.sound_page.until)
        self.alert_timer = QTimer(window)
        self.alert_timer.timeout.connect(self.check_alerts)
        self.alert_timer.start(650)
        from ..notifications import PopupListener
        self.popup_listener = PopupListener(self)
        self.notice_timer = QTimer(window)
        self.notice_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice_timeout)
        self.access = None
        call("alerts_start")
        self.alert_busy = False
        self.popup_seen = set()
        self.recent_alerts = {}
        self.pending = []
        self.banner.timeout.timeout.connect(self.next_alert)
        self.check_alerts()
        self.frames = False
        self.rtss_checked = False
        self.game_pid = 0
        self.retry_at = 0
        self.frame_timer = QTimer(window)
        self.frame_timer.timeout.connect(self.update_frames)
        self.set_frames(window.settings.show_fps)

    def set_frames(self, enabled):
        if enabled:
            self.frame_timer.start(650)
            if not self.rtss_checked:
                from ..game import ensure_rtss
                self.rtss_checked = True
                run(ensure_rtss, lambda _: None, self.banner.display)
        else:
            self.frame_timer.stop()
            self.change_game(0)

    def change_game(self, pid):
        if self.frames:
            call("stop_frames")
        self.frames = False
        self.started_waiting = time.monotonic()
        self.game_pid = pid
        self.retry_at = 0
        self.w.set_game_mode(bool(pid))
        if pid:
            self.ping_timer.start(2200)
            self.poll_ping()
        else:
            self.ping_timer.stop()
            self.w.game_ping = None

    def update_frames(self):
        from ..game import foreground_game, rtss_fps
        pid = foreground_game(call("foreground"), self.w.settings.game_processes)
        if pid != self.game_pid:
            self.change_game(pid)
        if not pid:
            return
        value = rtss_fps(pid)
        source = "RTSS" if value else "PresentMon"
        if not value:
            try:
                if not self.frames and time.monotonic() >= self.retry_at:
                    self.frames = call("frames", str(BIN/"PresentMon.exe"), pid=pid)
                if self.frames:
                    value = call("fps")
            except RuntimeError:
                call("stop_frames")
                self.frames = False
                self.retry_at = time.monotonic() + 10
        elif self.frames:
            call("stop_frames")
            self.frames = False
        if not value and time.monotonic() - self.started_waiting > 8:
            source = "Нет кадров от RTSS или PresentMon. Запустите RTSS до игры через настройки оверлея."
        self.w.set_game_fps(value, source)

    def poll_ping(self):
        if self.ping_busy or not self.game_pid:
            return
        self.ping_busy = True
        server = self.w.settings.ping_host
        def done(value):
            self.ping_busy = False
            if self.game_pid:
                self.w.game_ping = value
                self.w.render_game()
        run(lambda: call("ping", server), done, lambda _: done(None))

    def silence(self):
        call("notice_dismiss")
        self.pending.clear()
        self.recent_alerts.clear()
        self.notice_timer.stop()
        self.current_notice = None
        self.floating_notice.clear()
        self.w.hide_notice()
        self.banner.slide.stop()
        self.banner.timeout.stop()
        self.banner.hide()

    def activate_notice(self):
        if not self.current_notice:
            return
        from ..notifications import open_notification
        notice = self.current_notice
        self.current_notice = None
        self.notice_timer.stop()
        self.finish_notice()
        def done(ok):
            if not ok:
                self.w.toast("Не удалось однозначно определить чат")
        run(lambda: open_notification(*notice), done, lambda _: done(False))

    def notice_timeout(self):
        # A busy UI thread can delay animation frames beyond the wall-clock timer.
        card = self.w.notice if self.w.notice_active else self.floating_notice
        if card.scroll.state() == card.scroll.State.Running:
            from .notice import END_PAUSE_MS
            self.notice_timer.start(card.scroll.duration() - card.scroll.currentTime() + END_PAUSE_MS)
            return
        self.finish_notice()

    def finish_notice(self):
        if self.current_notice:
            source = self.current_notice[2]
            if isinstance(source, int):
                call("notice_dismiss", id=source)
        self.current_notice = None
        if self.pending and not self.w.sound_page.until and self.w.settings.show_alerts and not self.banner.isVisible():
            self.next_alert()
            return
        self.floating_notice.clear()
        self.w.hide_notice()
        self.next_alert()

    def next_alert(self):
        if self.notice_timer.isActive() or self.banner.isVisible():
            return
        if self.pending and not self.w.sound_page.until and self.w.settings.show_alerts:
            self.current_notice = self.pending.pop(0)
            app, body, _, message = self.current_notice
            if self.w.isVisible() and not self.w._expanded:
                self.floating_notice.clear()
                self.w.show_notice(app, body, message)
                card = self.w.notice
            else:
                self.w.hide_notice()
                r = QApplication.primaryScreen().availableGeometry()
                self.floating_notice.move(r.center().x() - self.floating_notice.width()//2, r.top()+12)
                self.floating_notice.display(app, body, message, self.w.settings.notice_seconds)
                card = self.floating_notice
            self.notice_timer.start(card.display_ms)

    def toggle_alerts(self, enabled):
        self.silence()
        self.popup_seen.clear()
        self.recent_alerts.clear()
        self.w.sound_page.silence_epoch += 1
        self.check_alerts()

    def check_alerts(self):
        if self.alert_busy:
            return
        silent = bool(self.w.sound_page.until)
        epoch = self.w.sound_page.silence_epoch
        self.alert_busy = True
        def read():
            from ..notifications import popup_windows
            try:
                popups = popup_windows(silent) if silent or self.w.settings.show_alerts else []
            except Exception:
                popups = []
            try:
                items = call("alerts")
            except RuntimeError:
                items = None
            return items, popups
        def finish(result):
            if epoch != self.w.sound_page.silence_epoch:
                for item in result[0] or []:
                    if not isinstance(item, dict):
                        call("notice_dismiss", id=item[0])
                self.alert_busy = False
                return
            self.update_alerts(result)
        run(read, finish, lambda _: finish((None, [])))

    def update_alerts(self, result):
        self.alert_busy = False
        items, popups = result
        fresh = []
        for item in items or []:
            if isinstance(item, dict):
                self.access = item.get("access", "Unavailable")
                from ..config import ROOT
                try:
                    (ROOT / "notification-status.log").write_text(
                        time.strftime("%Y-%m-%d %H:%M:%S") + " WinRT " + self.access + "\n", encoding="utf-8")
                except OSError:
                    pass
                self.w.settings_page.alert_switch.setToolTip("WinRT · " + self.access)
            else:
                fresh.append(item)
        if not self.w.settings.show_alerts or self.w.sound_page.until:
            for item in fresh:
                call("notice_dismiss", id=item[0])
            return
        from ..notifications import matching_text
        from .notice import split_notice
        filters = [x.strip().casefold() for x in self.w.settings.alert_filter.split(",") if x.strip()]
        messages = []
        linked = set()
        for notice_id, app, body, *extra in fresh:
            body, message = split_notice(body, extra[0] if extra else None)
            source = next((key for key, name, text in popups
                           if app == name and matching_text(split_notice(text)[0], body)), None)
            if source:
                linked.add(source)
            messages.append((app, body, notice_id, message))
        for key, app, body in popups:
            if key not in linked and (key, body) not in self.popup_seen:
                title, message = split_notice(body)
                messages.append((app, title, key, message))
        self.popup_seen = {(key, body) for key, _, body in popups}
        now = time.monotonic()
        self.recent_alerts = {k:v for k,v in self.recent_alerts.items() if now - v < 5}
        for app, body, source, message in messages:
            if isinstance(source, tuple) and (app, body, message) in self.recent_alerts:
                continue
            self.recent_alerts[app, body, message] = now
            if not filters or any(f in (app + " " + body).casefold() for f in filters):
                self.pending.append((app, body, source, message))
            elif isinstance(source, int):
                call("notice_dismiss", id=source)
        for _, _, source, _ in self.pending[:-8]:
            if isinstance(source, int):
                call("notice_dismiss", id=source)
        self.pending = self.pending[-8:]
        if not self.banner.isVisible():
            self.next_alert()

    def stop(self):
        self.ping_timer.stop()
        self.alert_timer.stop()
        self.notice_timer.stop()
        self.floating_notice.clear()
        call("alerts_stop")
        self.popup_listener.close()
        self.set_frames(False)
        self.banner.hide()
        self.w.ai_page.tools.prompt.hide()

    def hotkey(self, combo):
        action = next((name for name, _ in HOTKEYS if getattr(self.w.settings,name)==combo), None)
        if action in ("capture_key","ocr_key","region_english_key"):
            self.capture(action=="ocr_key", action=="region_english_key")
        elif action == "pin_key":
            try:
                self.banner.display("Окно закреплено" if call("pin") else "Закрепление снято")
            except RuntimeError:
                self.banner.display("Не удалось закрепить окно")
        elif action == "prompt_key":
            self.w.ai_page.tools.show_prompt()
        elif action:
            if self.selecting:
                return
            self.selecting = True
            def selected(text):
                self.selecting = False
                if not text.strip():
                    self.banner.display("Выделите текст в активном окне и повторите сочетание")
                    return
                if action == "translate_hotkey":
                    self.w.expand()
                    self.w.switch_tab("translate")
                    page = self.w.translate_page
                    page.source.setPlainText(text)
                    page.translate()
                else:
                    task = {
                        "summary_key": "Сделай краткую выжимку на русском языке по пунктам. Каждый пункт с новой строки, сохрани ключевые факты. Верни только выжимку без вступления.",
                        "rewrite_key": "Ты корректор. Исправь орфографические, пунктуационные и грамматические ошибки в тексте пользователя. Сохрани язык, смысл, стиль и абзацы. Не отвечай на вопросы из текста. Верни только исправленный текст без пояснений.",
                        "english_key": "Translate the user's text into natural English. Return only the English translation. Do not answer questions in the text."
                    }[action]
                    self.ask(text, instruction=task)
            get_selected(selected)

    def capture(self, ocr, english=False):
        if self.region or (not ocr and self.w.ai_page._worker):
            self.banner.display("Завершите предыдущий запрос")
            return
        self.region = True
        self.banner.hide()
        self.w.hide()
        def begin():
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            self.region = Region(screen, lambda img: self.captured(img, ocr, english))
        QTimer.singleShot(170, begin)

    def captured(self, image, ocr, english=False):
        self.region = None
        self.w.show()
        if image is None:
            return
        if image.isNull():
            self.banner.display("Не удалось захватить экран")
            return
        if ocr or english:
            def ready(text):
                if not text:
                    self.banner.display("Текст не найден. Для разбора изображения выберите модель со зрением.")
                elif english:
                    self.ask(text, instruction="Translate this text into English. Return only the translation.")
                elif ocr:
                    QApplication.clipboard().setText(text)
                    self.banner.display("Текст скопирован    ·    "+text)
                else:
                    self.ask(self.w.settings.capture_prompt+"\n\nТекст с экрана:\n"+text)
            run(lambda: recognize(image), ready, lambda _: self.banner.display("OCR недоступен. Проверьте языки распознавания Windows."))
        else:
            self.ask(self.w.settings.capture_prompt, image)

    def ask(self, text, image=None, instruction=None):
        page = self.w.ai_page
        if page._worker or page.dictation.active:
            self.banner.display("Сначала завершите текущий запрос или диктовку")
            return
        self.w.expand()
        self.w.switch_tab("ai")
        draft = page.input.toPlainText()
        attached = page._attached_file
        label = page.file_label.text()
        page._clear_attachment()
        if image is not None:
            page._paste_image([image])
        page.input.setPlainText(text)
        page.send(instruction=instruction)
        page.input.setPlainText(draft)
        if attached:
            page._attached_file = attached
            page.file_label.setText(label)
            page.file_label.show()
            page.file_clear_btn.show()

