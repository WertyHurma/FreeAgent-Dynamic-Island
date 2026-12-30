import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QDateTime, QRect, Qt, QThread
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from hurma_overlay import config
from hurma_overlay.calendar_feed import feed_url, parse_calendar
from hurma_overlay.notifications import matching_text
from hurma_overlay.qr import decode
from hurma_overlay.ui.actions import Controller
from hurma_overlay.ui.main_window import IslandWindow
from hurma_overlay.ui.selection import SelectionDialog
from hurma_overlay.workers import hotkey_to_vk

app = QApplication.instance() or QApplication([])


class Features(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config,"CONFIG_FILE",Path(temp)/"config.json"))
        self.enterContext(patch.object(config,"load_key",return_value=""))

    def window(self):
        self.enterContext(patch.object(QThread,"start"))
        self.enterContext(patch("hurma_overlay.ui.actions.call",return_value=True))
        w = IslandWindow()
        self.addCleanup(w.tray.hide)
        self.addCleanup(w.actions.stop)
        self.addCleanup(w.hide)
        self.addCleanup(w.reminders_page.clock.stop)
        return w

    def test_qr_hotkey(self):
        c = Controller.__new__(Controller)
        c.w = Mock(settings=config.Settings())
        c.capture = Mock()
        c.hotkey("ctrl+shift+q")
        c.capture.assert_called_once_with(False, False, True)

    def test_ask_cancel(self):
        c = Controller.__new__(Controller)
        c.w = Mock(settings=config.Settings())
        c.ask = Mock()
        box = QRect(740,550,48,30)
        img = QImage(10,10,QImage.Format.Format_RGB32)
        c.selection(box,img)
        dlg = c.region
        self.assertFalse(dlg.go.isEnabled())
        self.assertTrue(app.primaryScreen().availableGeometry().contains(dlg.geometry()))
        QTest.keyClick(dlg.field,Qt.Key.Key_Escape)
        c.ask.assert_not_called()
        self.assertIsNone(c.region)
        c.selection(box,img)
        c.region.field.setText("  Объясни график  ")
        QTest.keyClick(c.region.field,Qt.Key.Key_Return)
        c.ask.assert_called_once_with("Объясни график",img)

    def test_qr(self):
        # Version 1-M, byte mode, mask zero, MSB first, one integer per row.
        rows = [2084735,1070401,1527645,1525341,1530205,1066305,2086271,1792,
                1395218,731761,1786263,98578,1996584,8115,2082775,1066928,1528074,
                1526106,1531669,1066258,2085403]
        image = QImage(35,30,QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        self.assertEqual(decode(image),"")
        for y,row in enumerate(rows):
            for x in range(21):
                if row & (1<<(20-x)):
                    image.setPixel(x+6,y+4,0)
        self.assertEqual(decode(image.scaled(175,150)),"https://a.org")
        for value,safe in [("file:///C:/test",False),("https://a.org",True),("javascript:x",False)]:
            dlg = SelectionDialog(QRect(10,10,20,20),"#aaaaaa",value)
            self.assertEqual(not dlg.url.isEmpty(),safe)

    def test_retry(self):
        c = Controller.__new__(Controller)
        c.w = Mock(settings=config.Settings())
        c.capture = Mock()
        c.selection(QRect(10,10,20,20),result="")
        c.region.go.click()
        c.capture.assert_called_once_with(False,qr=True)

    def test_calendar(self):
        self.assertEqual(feed_url("webcal://example.org/c").scheme(),"https")
        with self.assertRaises(ValueError):
            feed_url("file:///c:/private")
        with self.assertRaises(ValueError):
            parse_calendar(b"<html>",0)
        data = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=Europe/Moscow:20270101T120000
SUMMARY:Вст
 речa\\, тест
RRULE:FREQ=DAILY;COUNT=3
EXDATE:20270102T090000Z
END:VEVENT
BEGIN:VEVENT
STATUS:CANCELLED
DTSTART:20270102T090000Z
END:VEVENT
BEGIN:VEVENT
DTSTART:bad
END:VEVENT
END:VCALENDAR"""
        now = 1798794000
        events, skipped = parse_calendar(data.encode(),now)
        self.assertEqual(skipped,1)
        self.assertEqual(events,[(now,"Встречa, тест"),(now+172800,"Встречa, тест")])

    def test_reminders(self):
        w = self.window()
        page = w.reminders_page
        page.set_sound("test.wav")
        page.volume.setValue(32)
        page.text.setText("Чай")
        page.save()
        self.assertEqual(len(config.load_settings().reminders),1)
        page.select(page.list.item(0))
        page.text.setText("Кофе")
        page.save()
        self.assertEqual(config.load_settings().reminder_volume,32)
        self.assertEqual(config.load_settings().reminder_sound,"test.wav")
        self.assertEqual(w.settings.reminders[0]["text"],"Кофе")
        w.settings.reminders[0]["at"] = int(time.time())-1
        with patch.object(page,"play") as sound:
            page.tick()
            page.tick()
            sound.assert_called_once()
        self.assertTrue(config.load_settings().reminders[0]["done"])
        self.assertEqual(w.actions.current_notice[:2],("Напоминание","Кофе"))
        page.show_items(None,True)
        page.select(page.list.item(0))
        page.remove()
        self.assertEqual(config.load_settings().reminders,[])
        page.events = [(int(time.time())+600,"Встреча")]
        page.redraw()
        page.select(page.list.item(0))
        page.save()
        self.assertEqual(config.load_settings().reminders[0]["text"],"Встреча")

    def test_inbox(self):
        w = self.window()
        c = w.actions
        c.update_alerts(([[1,"Telegram","Чат · Иван · Привет"],[2,"Discord","Ира · ОК"]],[]))
        self.assertEqual(c.inbox.items.count(),2)
        with patch("hurma_overlay.ui.actions.run",side_effect=lambda f,ok,err:ok(False)):
            c.inbox.open()
        self.assertEqual(c.inbox.items.count(),2)
        c.inbox.read()
        self.assertEqual(c.inbox.items.count(),2)
        self.assertEqual(c.inbox.unread,1)
        c.inbox.filters.setCurrentIndex(1)
        self.assertTrue(c.inbox.items.currentItem().isHidden())
        c.inbox.read_all.click()
        self.assertEqual(c.inbox.unread,0)
        self.assertTrue(c.inbox.items.isHidden())
        c.inbox.filters.setCurrentIndex(0)
        self.assertFalse(c.inbox.items.item(0).isHidden())
        c.inbox.clear()
        self.assertEqual(c.inbox.items.count(),0)
        self.assertTrue(matching_text("Иван (Чат) · Привет","Чат · Иван: Привет"))
        self.assertFalse(matching_text("Чат · Иван · Привет","Другой Чат · Иван · Привет"))


    def test_burst_and_silence(self):
        w = self.window()
        c = w.actions
        rows = [[i, "Telegram", "Анна (Чат)", str(i), False, 100+i] for i in range(10)]
        c.update_alerts((rows, []))
        self.assertEqual(c.current_notice[2], 0)
        self.assertEqual(c.inbox.items.count(), 10)
        self.assertFalse(c.pending)
        c.notice_timer.stop()
        c.finish_notice()
        self.assertIsNone(c.current_notice)
        c.update_alerts(([[11,"Discord","Ира","текст",True,111]], []))
        self.assertIsNone(c.current_notice)
        self.assertEqual(c.inbox.items.count(), 11)
        from hurma_overlay.notifications import target, chat_name
        self.assertEqual(target(c.inbox.items.item(0).notice[2]), {"id":11,"stamp":111})
        self.assertEqual(chat_name("Telegram","Анна (Чат)"),"Чат")
        self.assertEqual(chat_name("Discord","Ира #тест @ Сервер"),"тест")

    def test_popup_upgraded_to_toast(self):
        c = self.window().actions
        c.update_alerts(([], [((1,2,False), "Telegram", "Анна · Привет")]))
        c.update_alerts(([[22,"Telegram","Анна","Привет",False,999]], []))
        self.assertEqual(c.inbox.items.count(), 1)
        self.assertEqual(c.current_notice[2],22)
        self.assertIs(c.current_notice, c.inbox.items.item(0).notice)

    def test_timed_line(self):
        from hurma_overlay.ui.widgets import LyricLine
        from PyQt6.QtGui import QColor
        line = LyricLine()
        line.accent = QColor("#7777ff")
        self.addCleanup(line.close)
        line.resize(120, 24)
        line.show()
        line.setText("Заголовок " * 18)
        self.assertEqual(line.scroll.state(), line.scroll.State.Running)
        line.progress = .1
        line.setText(line.text())
        self.assertEqual(line.scroll.state(), line.scroll.State.Stopped)
        line.grab()
        self.assertEqual(line.width(), 120)

    def test_python_fallback(self):
        with patch("hurma_overlay.native.core", None):
            self.test_calendar()
            self.test_burst_and_silence()

    def test_reminders_batch(self):
        w = self.window()
        page = w.reminders_page
        now = int(time.time())
        w.settings.reminders = [dict(text="Задача", at=now+i*90, done=False) for i in range(1,4)]
        page.events = [(now+25,"Календарь")]
        page.redraw()
        self.assertEqual(len(page.local_items),3)
        page.select_all.click()
        page.local_items[1].setCheckState(Qt.CheckState.Unchecked)
        page.redraw()
        self.assertEqual(len(page.checked),2)
        page.remove_selected.click()
        self.assertEqual(config.load_settings().reminders, [dict(text="Задача",at=now+180,done=False)])
        self.assertEqual(page.events,[(now+25,"Календарь")])
        page.set_sound("test.wav")
        page.reset_sound.click()
        self.assertEqual(config.load_settings().reminder_sound,"")
        self.assertFalse(page.reset_sound.isEnabled())

    def test_activation_reusable_after_read(self):
        w = self.window()
        c = w.actions
        c.update_alerts(([[17,"Telegram","Анна @ Канал","Привет",False,123]],[]))
        notice = c.current_notice
        self.assertEqual(notice[2].group,"Канал")
        self.assertEqual(notice[2].sender,"Анна")
        with patch("hurma_overlay.ui.actions.run", side_effect=lambda f, ok, err:ok(f())), patch("hurma_overlay.native.call",return_value=True) as native:
            c.activate_notice()
            self.assertEqual(c.inbox.unread, 0)
            c.inbox.open()
            self.assertEqual(native.call_count, 2)
            native.assert_called_with("notice_activate","Telegram",id=17,stamp=123)
            c.inbox.clear()
            self.assertEqual(native.call_args.args[0],"notice_dismiss")

    def test_inbox_mouse_actions(self):
        from PyQt6.QtCore import QPoint
        w = self.window()
        inbox = w.actions.inbox
        inbox.add(("Telegram","Группа",123,"Первое"))
        inbox.add(("Discord","Миша",124,"Второе"))
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(920,630)
        w._expanded = True
        w.view_stack.setCurrentWidget(w.panel_view)
        w.show()
        app.processEvents()
        item = inbox.items.item(0)
        rect = inbox.items.visualItemRect(item)
        open_rect, read_rect = inbox.items.itemDelegate().buttons(rect)
        viewport = inbox.items.viewport()
        with patch.object(w.actions,"open_item") as opened:
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=read_rect.center())
            self.assertFalse(item.unread)
            opened.assert_not_called()
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=open_rect.center())
            opened.assert_called_once_with(item.notice)
            opened.reset_mock()
            QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(100,rect.center().y()))
            opened.assert_called_once_with(item.notice)

    def test_hotkey_capture_default(self):
        w = self.window()
        web = w.ai_page.web
        w.settings_page.default_web_ai.setCurrentIndex(2)
        web.site.setCurrentIndex(1)
        w.ai_page.mode.setCurrentIndex(1)
        image = QImage(10,10,QImage.Format.Format_RGB32)
        image.fill(0)
        w.monitor_page.quick.field.setText("Задание")
        with patch("hurma_overlay.ui.actions.Region") as region, patch.object(w,"expand"), patch.object(QApplication,"clipboard") as clip:
            w._on_hotkey("ctrl+shift+i")
            QTest.qWait(240)
            self.assertFalse(region.call_args.kwargs["ask_question"])
            region.call_args.args[1](image,"")
            clip.return_value.setImage.assert_called_once_with(image)
        self.assertTrue(w.ai_page.web_mode)
        self.assertEqual(web.pending.target[1],"giga.chat")
        self.assertEqual(web.pending.text,"Задание")
        self.assertEqual(web.pending.image,image)
