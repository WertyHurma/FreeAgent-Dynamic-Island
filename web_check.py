"""Run manually with a real Qt platform and isolated browser storage."""
import ctypes
from ctypes import wintypes
from statistics import median
from time import perf_counter
from PyQt6.QtCore import Qt, QPoint, QPropertyAnimation, QTimer, QEventLoop, QRect
from PyQt6.QtWidgets import QStackedLayout, QStackedWidget, QWidget, QLayout, QCheckBox
from PyQt6.QtTest import QTest
from hurma_overlay.ui.main_window import GeometryAnimation, IslandWindow
from hurma_overlay.ui.pages import AiPage
from hurma_overlay.config import Settings


def check():
    w = IslandWindow.__new__(IslandWindow)
    QWidget.__init__(w, None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    w._drag_active = w._drag_moved = w._expanded = w.notice_active = False
    w.game_active = w._voice_active = w._pill_has_music = False
    w._phase = 0.0
    w.settings = Settings()
    w.top_toggle = QCheckBox()
    w.tray_topmost = QCheckBox()
    class SettingsStub:
        def sync(self, **kwargs):
            pass
    w.settings_page = SettingsStub()
    w.view_stack = QStackedLayout(w)
    w.view_stack.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    w.pill_view = QWidget()
    w.panel_view = QStackedWidget()
    w.view_stack.addWidget(w.pill_view)
    w.view_stack.addWidget(w.panel_view)
    w.panel_view.addWidget(QWidget())
    w.ai_page = AiPage("#aaaaaa", w.settings)
    w.panel_view.addWidget(w.ai_page)
    web = w.ai_page.web
    web.deactivated.connect(lambda: QTimer.singleShot(100, w._collapse_if_outside))
    loads = []
    def local():
        loads.append(True)
        web.view.setHtml('<title>ready</title><style>body{background:#146038;color-scheme:dark}</style><textarea>draft</textarea><script>window.onpaste=e=>document.title=e.clipboardData.types.join(",")</script>', web.base())
        web.sync_browser()
    web.open_home = local
    ticks = []

    class TimedAnimation(GeometryAnimation):
        def updateCurrentTime(self, now):
            ticks.append(perf_counter())
            super().updateCurrentTime(now)

    anim = w._geometry_anim = TimedAnimation(w, b"geometry", w)
    anim.finished.connect(w._geometry_finished)
    w.setGeometry(w._pill_rect(w._pill_width(), 40))
    w.set_topmost(True)
    w.show()
    w.activateWindow()
    QTest.qWait(120)
    def measure(name):
        intervals = []
        for action in (w.expand, w.collapse)*3:
            ticks.clear()
            action()
            loop = QEventLoop()
            anim.finished.connect(loop.quit)
            QTimer.singleShot(1200, loop.quit)
            loop.exec()
            assert len(ticks) > 2 and anim.state() == anim.State.Stopped
            intervals += [1000*(b-a) for a,b in zip(ticks, ticks[1:])]
            QTest.qWait(40)
        print(name, len(intervals), 'median/p95/max ms', *(round(v,1) for v in (median(intervals), sorted(intervals)[int(len(intervals)*.95)], max(intervals))),flush=True)
    measure('before')
    assert web.view is None
    w.expand()
    QTest.qWait(400)
    w.panel_view.setCurrentIndex(1)
    QTest.qWait(1000)
    sat = web.satellite
    assert sat and sat.isVisible() and web.view.title() == 'ready'
    assert not sat.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert sat.parentWidget() is None and web.view.window() == sat
    user = ctypes.windll.user32
    user.GetWindow.restype = wintypes.HWND
    user.GetDC.restype = wintypes.HDC
    owner = wintypes.HWND(int(w.winId()))
    browser = wintypes.HWND(int(sat.winId()))

    def screen_color():
        # Screen DC samples the composited desktop, including any occluding window.
        rect = wintypes.RECT()
        assert user.GetWindowRect(browser, ctypes.byref(rect))
        dc = user.GetDC(None)
        try:
            return ctypes.windll.gdi32.GetPixel(wintypes.HDC(dc), rect.left + 90, rect.bottom - 90)
        finally:
            user.ReleaseDC(None, wintypes.HDC(dc))

    def check_screen(enabled, stage):
        QTest.qWait(170)
        assert sat.isVisible() and w._expanded, stage
        assert sat.geometry() == QRect(web.placeholder.mapToGlobal(QPoint()), web.placeholder.size())
        levels = [bool(user.GetWindowLongW(h, -20) & 8) for h in (owner, browser)]
        color = screen_color()
        above = user.GetWindow(owner, 3) == browser.value
        print(stage, levels, "directly above", above, "screen", hex(color), flush=True)
        assert levels == [enabled, enabled] and above, stage
        assert all(abs(((color >> shift) & 255) - expected) < 10
                   for shift, expected in ((0,20), (8,96), (16,56))), stage

    check_screen(True, "initial")
    for enabled in (False, True):
        was_active = user.GetForegroundWindow()
        w.set_topmost(enabled)
        assert user.GetForegroundWindow() == was_active
        check_screen(enabled, "toggle")
        if not enabled:
            # A separate, unowned normal window must remain above both windows.
            cover = QWidget(None, Qt.WindowType.FramelessWindowHint)
            cover.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            cover.setStyleSheet("background-color:#ac4132")
            cover.setGeometry(sat.geometry().adjusted(30, 30, -30, -30))
            cover.show()
            cover.raise_()
            QTest.qWait(100)
            web.restore_browser()
            QTest.qWait(120)
            assert screen_color() == 0x3241ac, hex(screen_color())
            assert not web._restore.isActive()
            cover.hide()
            cover.deleteLater()
            check_screen(False, "uncovered")
        sat.activateWindow()
        web.view.setFocus()
        check_screen(enabled, "web focus")
        w.activateWindow()
        check_screen(enabled, "owner focus")
        start = w.pos()
        QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=QPoint(4,4))
        QTest.mouseMove(w, QPoint(28,26))
        QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=QPoint(28,26))
        assert start != w.pos()
        check_screen(enabled, "drag")
        grip = next(g for g in w._grips if g.sides == "rb")
        original = w.size()
        QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=QPoint(4,4))
        QTest.mouseMove(grip, QPoint(-26,-16))
        QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=QPoint(4,4))
        assert w.size() != original and w.settings.panel_width == w.width()
        saved_size = w.size()
        check_screen(enabled, "resize")
        w.ai_page.mode.setCurrentIndex(1)
        assert not sat.isVisible()
        w.ai_page.mode.setCurrentIndex(0)
        check_screen(enabled, "mode")
        w.panel_view.setCurrentIndex(0)
        assert not sat.isVisible()
        w.panel_view.setCurrentIndex(1)
        check_screen(enabled, "tab")
        w.hide_to_tray(False)
        assert not sat.isVisible()
        w.expand()
        w.activateWindow()
        check_screen(enabled, "tray")
        w.collapse()
        assert not sat.isVisible()
        QTest.qWait(400)
        w.expand()
        QTest.qWait(400)
        check_screen(enabled, "reopen")
        assert w.size() == saved_size
    assert len(loads) == 1
    _check_composer(web)
    w.collapse()
    QTest.qWait(400)
    measure('chat')
    w.expand()
    QTest.qWait(400)
    w.panel_view.setCurrentIndex(0)
    assert not sat.isVisible()
    w.collapse()
    QTest.qWait(400)
    measure('after')
    assert web.view.title() == 'ready'
    w.hide()
    w.deleteLater()
    QTest.qWait(100)
    print('PASS', flush=True)




def _check_composer(web):
    """Test both submission paths against a local page without sending network traffic."""
    completed = []
    text = 'Проба "текста" <тег>\nновая строка'
    def evaluate(code):
        response = []
        web.view.page().runJavaScript(code, response.append)
        for _ in range(50):
            QTest.qWait(20)
            if response:
                return response[0]
        raise AssertionError("JavaScript timeout")

    def deliver():
        assert web.deliver(text, transferred=completed.append)
        for _ in range(100):
            QTest.qWait(50)
            if web.pending is None:
                break
        assert web.pending is None
        QTest.qWait(120)

    evaluate("""
        window.sent = [];
        document.body.innerHTML = '';
        setTimeout(() => {
            const field = document.createElement('textarea');
            document.body.appendChild(field);
            field.onkeydown = e => {
                if (e.key === 'Enter') {e.preventDefault(); sent.push(field.value);}
            };
        }, 400);
    """)
    deliver()
    assert completed == [text] and evaluate("sent") == [text]
    evaluate("""
        document.body.innerHTML = '<form><div contenteditable="true"></div><button type="button" aria-label="Отправить">OK</button></form>';
        document.querySelector("button").onclick = () => sent.push(document.querySelector("div").innerText);
    """)
    deliver()
    assert completed == [text, text] and evaluate("sent") == [text, text]
    deliver()
    assert completed == [text, text] and evaluate("sent.length") == 2
    web.notice.hide()
    print("Web composer PASS", flush=True)
