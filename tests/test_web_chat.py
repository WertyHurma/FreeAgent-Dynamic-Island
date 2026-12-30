import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QImage
from hurma_overlay.config import Settings
from hurma_overlay.ui.actions import Controller
from hurma_overlay.ui.pages import AiPage
from hurma_overlay.ui.web_chat import WebChat, web_url

app = QApplication.instance() or QApplication([])


class WebTests(unittest.TestCase):
    def test_lazy_browser(self):
        from PyQt6.QtWidgets import QStackedWidget, QWidget
        tabs = QStackedWidget()
        self.addCleanup(tabs.deleteLater)
        tabs.addWidget(QWidget())
        web = WebChat(Settings())
        tabs.addWidget(web)
        def create():
            web.create_satellite()
            web.view = QWidget(web.satellite)
            web.view.setUrl = Mock()
            web.satellite.layout().addWidget(web.view)
        with patch.object(web, "create_browser", side_effect=create) as init:
            tabs.show()
            web.set_panel_ready(True)
            init.assert_not_called()
            web.set_panel_ready(False)
            tabs.setCurrentWidget(web)
            self.assertTrue(web.placeholder.isVisible())
            init.assert_not_called()
            web.set_panel_ready(True)
            self.assertTrue(web.view.isVisible())
            web.set_panel_ready(False)
            self.assertTrue(web.satellite.isHidden())
            self.assertTrue(web.placeholder.isVisible())
            tabs.setCurrentIndex(0)
            web.set_panel_ready(True)
            self.assertTrue(web.satellite.isHidden())
            tabs.setCurrentWidget(web)
            self.assertTrue(web.view.isVisible())
            self.assertIsNone(web.satellite.parentWidget())
            self.assertIs(web.view.window(), web.satellite)
            tabs.move(55, 80)
            tabs.resize(730, 480)
            app.processEvents()
            self.assertEqual(web.satellite.pos(), web.placeholder.mapToGlobal(web.placeholder.rect().topLeft()))
            self.assertEqual(web.satellite.size(), web.placeholder.size())
            tabs.hide()
            self.assertFalse(web.satellite.isVisible())
            tabs.show()
            app.processEvents()
            self.assertTrue(web.satellite.isVisible())
            init.assert_called_once()
            web.view.setUrl.assert_called_once_with(web.base())
            tabs.hide()

    @patch("hurma_overlay.ui.main_window.save_settings")
    def test_ai_tab_interrupts_pending_fade(self, save):
        from PyQt6.QtWidgets import QStackedWidget, QWidget
        from PyQt6.QtTest import QTest
        from hurma_overlay.ui.main_window import TABS, IslandWindow
        window = IslandWindow.__new__(IslandWindow)
        QWidget.__init__(window)
        self.addCleanup(window.deleteLater)
        window._tab_anim = None
        window.settings = Settings()
        window.stack = QStackedWidget(window)
        window.nav_buttons = {key: Mock() for key, _ in TABS}
        for key, _ in TABS:
            page = QWidget()
            window.stack.addWidget(page)
            if key == "ai":
                window.ai_page = page
        window.switch_tab("launcher")
        window.switch_tab("ai")
        QTest.qWait(170)
        self.assertIs(window.stack.currentWidget(), window.ai_page)
        self.assertIsNone(window.ai_page.graphicsEffect())
        window.switch_tab("monitor")
        self.assertEqual(window.stack.currentIndex(), 0)
        self.assertIsNone(window.stack.currentWidget().graphicsEffect())

    def test_missing_engine(self):
        page = AiPage("#aaaaaa", Settings())
        self.addCleanup(page.deleteLater)
        self.assertTrue(page.web_mode)
        with patch.object(WebChat, "create_browser", side_effect=ImportError):
            page.web.set_panel_ready(True)
            page.show()
        self.assertIn("pip install PyQt6-WebEngine", page.web.notice.text())
        page.mode.setCurrentIndex(1)
        self.assertFalse(page.web_mode)
        self.assertEqual(page.views.currentIndex(), 1)

    @patch("hurma_overlay.ui.web_chat.save_settings")
    def test_sites(self, save):
        settings = Settings()
        web = WebChat(settings)
        self.addCleanup(web.deleteLater)
        self.assertEqual(web.site.count(), 6)
        self.assertEqual(web.base().host(), "alice.yandex.ru")
        web.site.setCurrentIndex(1)
        self.assertEqual(settings.web_chat_site, "deepseek")
        web.site.setCurrentIndex(5)
        web.address.setText("example.org/chat")
        web.open_custom()
        save.assert_called_with(settings)
        restored = WebChat(settings)
        self.addCleanup(restored.deleteLater)
        self.assertEqual(restored.base().toString(), "https://example.org/chat")
        self.assertFalse(restored.custom.isHidden())
        for address in ("file:///C:/test", "javascript:alert(1)", "https://user:pass@example.com", ""):
            self.assertFalse(web_url(address).isValid())

    def test_web_capture(self):
        controller = Controller.__new__(Controller)
        controller.w = Mock()
        controller.w.ai_page.web.busy.return_value = False
        quick = controller.w.monitor_page.quick
        quick.field.text.return_value = "Подпись"
        image = QImage(12, 12, QImage.Format.Format_RGB32)
        image.fill(0)
        with patch.object(QApplication, "clipboard") as clipboard:
            Controller.captured(controller, image, False, web=True)
            clipboard.return_value.setImage.assert_called_once_with(image)
        controller.w.switch_tab.assert_called_once_with("ai")
        controller.w.ai_page.mode.setCurrentIndex.assert_called_once_with(0)
        controller.w.ai_page.web.deliver.assert_called_once_with("Подпись", image, quick.transferred)
        controller.w.ai_page.send.assert_not_called()
