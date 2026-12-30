"""Offline contracts for the Calendar UI. No browser, API, registry, or calendar data required."""
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QDate, QDateTime, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox
from hurma_overlay.config import Settings
from hurma_overlay.ui import reminders as ui

app = QApplication.instance() or QApplication([])


class CalendarUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path
        from PyQt6.QtGui import QFont, QFontDatabase
        # Windows offscreen Qt otherwise computes nonrepresentative fallback-font geometry.
        for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
        original = app.font()
        app.setFont(QFont("Segoe UI", 10))
        cls.addClassCleanup(app.setFont, original)

    def setUp(self):
        self.api = Mock()
        self.api.has_token.return_value = False
        self.api.account_id.return_value = self.api.login.return_value = "primary-a"
        self.api.list_events.return_value = []
        self.work = []
        self.enterContext(patch.object(ui, "GoogleCalendar", return_value=self.api))
        self.enterContext(patch.object(ui, "write_settings"))
        self.enterContext(patch.object(ui, "run", side_effect=lambda f, ok, bad: self.work.append((f, ok, bad))))
        self.page = ui.RemindersPage(Settings())
        self.page.toast = Mock()
        self.page.clock.stop()
        self.page.refresh.stop()
        self.addCleanup(self.page.deleteLater)
        self.time = (datetime.now().astimezone() + timedelta(hours=4)).replace(second=0, microsecond=0)

    def test_description_field_fits_two_lines_under_real_theme(self):
        from hurma_overlay.ui.theme import stylesheet
        p = self.page
        p.setStyleSheet(stylesheet(p.settings.accent))
        p.resize(1120, 650)
        p.show()
        app.processEvents()
        editor = p.description
        needed = 2 * editor.fontMetrics().lineSpacing() + 2 * editor.document().documentMargin()
        self.assertGreaterEqual(editor.viewport().height(), needed)
        self.assertTrue(editor.placeholderText())
        self.assertEqual(editor.accessibleName(), "Описание события (необязательно)")
        editor.setPlainText("Первый ряд\nВторой ряд")
        self.assertEqual(editor.toPlainText(), "Первый ряд\nВторой ряд")
        p.hide()

    def drain(self, idx=0):
        f, ok, bad = self.work.pop(idx)
        try:
            result = f()
        except Exception as e:
            bad(str(e))
        else:
            ok(result)

    def event(self, eid="external", **changes):
        return dict(dict(id=eid, account_id="primary-a", summary="Meeting", description="Agenda",
                         start=self.time, end=self.time + timedelta(hours=1), all_day=False, recurring=False),
                    **changes)

    def login(self):
        p = self.page
        p.google_toggle()
        p.google_toggle()  # double-click cannot start a second OAuth flow
        self.assertEqual(len(self.work), 1)
        self.api.login.assert_not_called()
        self.drain()
        self.assertEqual(len(self.work), 1)
        self.drain()
        self.assertEqual(p.google_account, "primary-a")
        self.assertEqual(p.refresh.interval(), 60000)
        self.assertEqual(p.google_login.text(), "Отключить Google")

    def select_title(self, title):
        p = self.page
        p.show_items(None, True)
        for i in range(p.list.count()):
            item = p.list.item(i)
            if item.text().endswith("\n" + title):
                p.select(item)
                return item
        self.fail("Missing agenda row: " + title)

    def test_insert_failure_retry_stable_id_and_single_row(self):
        self.login()
        p = self.page
        p.text.setText("New")
        p.description.setPlainText("one\ntwo")
        p.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(self.time.timestamp())))
        def create(title, start, end, desc, *, client_id, account_id):
            self.assertEqual(account_id, "primary-a")
            self.assertEqual(end.timestamp()-start.timestamp(), 1800)
            return self.event(client_id, summary=title, start=start, end=end, description=desc)
        self.api.insert.side_effect = ui.CalendarError("Сеть недоступна")
        p.save()
        p.save()
        self.assertEqual(len(self.work), 1)
        self.assertEqual(len(p.settings.reminders), 1)
        local = p.settings.reminders[0]
        event_id = local["google_pending_id"]
        self.assertEqual(local["google_account_id"], "primary-a")
        self.drain()
        self.assertIn("Сеть", p.google_status.text())
        self.assertEqual(local["description"], "one\ntwo")
        self.api.insert.side_effect = create
        p.save()
        self.drain()
        self.assertEqual(local["google_event_id"], event_id)
        self.assertNotIn("google_pending_id", local)
        self.assertEqual(self.api.insert.call_args_list[0].kwargs["client_id"], event_id)
        self.assertEqual(self.api.insert.call_args_list[1].kwargs["client_id"], event_id)
        p.show_items(None, True)
        self.assertEqual(p.list.count(), 1)
        self.assertEqual(len(p.local_items), 1)  # linked local alarms are selectable, unlike remote-only events

    def test_ics_and_existing_local_stay_local(self):
        self.login()
        p = self.page
        p.settings.reminders.append(dict(at=int(self.time.timestamp()), text="Old", done=False))
        p.events = [(int(self.time.timestamp())+60, "ICS")]
        p.redraw()
        self.select_title("Old")
        self.assertFalse(p.to_google.isChecked())
        p.text.setText("Local edit")
        p.save()
        self.select_title("ICS")
        self.assertFalse(p.to_google.isChecked())
        p.save()
        self.assertEqual(len(self.work), 0)
        self.api.insert.assert_not_called()
        self.assertEqual([r["text"] for r in p.settings.reminders], ["Local edit", "ICS"])

    def test_remote_time_description_and_delete_confirmation(self):
        original = self.event()
        self.api.list_events.return_value = [original]
        self.login()
        p = self.page
        self.select_title("Meeting")
        self.assertFalse(p.edit_btn.isHidden())
        p.description.setPlainText("Updated")
        p.when.setDateTime(p.when.dateTime().addSecs(900))
        changed = dict(original, description="Updated", start=original["start"]+timedelta(minutes=15),
                       end=original["end"]+timedelta(minutes=15))
        self.api.update.return_value = changed
        p.save()
        self.drain()
        self.api.update.assert_called_once_with("external", account_id="primary-a", description="Updated", start=changed["start"])
        self.select_title("Meeting")
        with patch.object(p, "confirm_google_delete", return_value=False):
            p.remove()
        self.assertFalse(self.work)
        with patch.object(p, "confirm_google_delete", return_value=True):
            self.api.delete.side_effect = ui.CalendarError("Ошибка удаления")
            p.remove()
            self.drain()
            self.assertIn("external", p.google_events)
            self.api.delete.side_effect = None
            p.remove()
            self.drain()
        self.assertNotIn("external", p.google_events)
        self.assertEqual(p.settings.reminders, [])
        self.api.delete.assert_called_with("external", account_id="primary-a")

    def test_all_day_spans_midnight_exclusive_on_calendar(self):
        start = self.time.date()
        event = self.event(start=start, end=start+timedelta(days=2), all_day=True)
        self.api.list_events.return_value = [event]
        self.login()
        p = self.page
        d = QDate(start.year, start.month, start.day)
        p.day(d.addDays(1))
        item = p.list.item(0)
        self.assertIn("весь день", item.text())
        self.assertIn("Meeting", item.text())
        self.assertIn("google", p.calendar.sources[d.addDays(1).toJulianDay()])
        p.day(d.addDays(2))
        self.assertEqual(p.list.item(0).text(), "Событий нет")

    def test_moved_cancelled_and_other_account_records(self):
        p = self.page
        def alarm(eid, acct):
            return dict(at=int(self.time.timestamp()), text=eid, done=False, google_event_id=eid, google_account_id=acct)
        moved, gone, other = alarm("moved", "primary-a"), alarm("gone", "primary-a"), alarm("other", "primary-b")
        p.settings.reminders[:] = [moved, gone, other]
        self.api.get.side_effect = lambda eid, **kw: self.event("moved", summary="Rescheduled",
            start=self.time+timedelta(days=70), end=self.time+timedelta(days=70, hours=1)) if eid=="moved" else None
        self.login()
        self.assertEqual(moved["text"], "Rescheduled")
        self.assertEqual(gone["text"], "gone")
        self.assertTrue(gone["google_cancelled"] and gone["done"])
        self.assertEqual(other["google_event_id"], "other")
        self.assertEqual(self.api.get.call_count, 2)
        self.select_title("other")
        self.assertFalse(p.save_btn.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            p.focus_editor()
        self.assertNotIn("google_account_id", other)
        p.text.setText("Detached")
        p.save()
        self.assertEqual(other["text"], "Detached")
        self.api.update.assert_not_called()
        self.api.insert.assert_not_called()

    def test_disconnect_ignores_late_read_and_retains_local(self):
        self.login()
        p = self.page
        local = dict(at=int(self.time.timestamp()), text="Keep", done=False)
        p.settings.reminders.append(local)
        p.google_sync()
        p.google_toggle()
        self.assertEqual(len(self.work), 2)
        # Simulate a completed network read whose queued UI callback arrives late.
        _, stale, _ = self.work.pop(0)
        self.drain()
        stale(("primary-a", {"external": self.event()}, set()))
        self.assertFalse(p.google_enabled)
        self.assertFalse(p.google_events)
        self.assertEqual(p.settings.reminders, [local])
        self.api.disconnect.assert_called_once_with()

    def test_bulk_google_partial_success_retry_and_qt_checkbox(self):
        self.login()
        p = self.page
        def row(title, eid=None):
            r = dict(at=int(self.time.timestamp()), text=title, done=False)
            if eid:
                r.update(google_account_id="primary-a", google_event_id=eid)
            return r
        first, second, local = row("OK","ok"), row("Retry","retry"), row("Local")
        p.settings.reminders[:] = [first, second, local]
        p.events = [(int(self.time.timestamp()), "ICS: no delete")]
        p.google_events = {e["id"]: e for e in [self.event("ok", summary="OK"),
                                               self.event("retry", summary="Retry"), self.event("unrelated")]}
        p.redraw()
        p.show_items(None, True)
        self.assertEqual(len(p.local_items), 3)
        self.assertFalse(p.remove_selected.isEnabled())
        p.local_items[1].setCheckState(Qt.CheckState.Checked)
        self.assertTrue(p.remove_selected.isEnabled())
        self.assertIn("(1)", p.remove_selected.text())
        p.select_all.click()
        self.assertIn("(3)", p.remove_selected.text())
        with patch.object(p, "confirm_batch", return_value=False) as confirm:
            p.remove_selected.click()
            confirm.assert_called_once_with(3, 2, 0)
            self.assertFalse(self.work)
        self.api.delete.side_effect = lambda eid, **_: (_ for _ in ()).throw(ui.CalendarError("Сеть")) if eid=="retry" else None
        with patch.object(p, "confirm_batch", return_value=True):
            p.remove_selected.click()
            p.delete_selected()
            self.assertEqual(len(self.work), 1)
            self.assertFalse(p.remove_selected.isEnabled())
            self.api.delete.assert_not_called()
            self.drain()
            self.assertEqual(p.settings.reminders, [second])
            self.assertEqual(p.checked, {id(second)})
            self.assertIn("Не удалось", p.google_status.text())
            self.assertEqual(set(p.google_events), {"retry", "unrelated"})
            self.assertTrue(p.events)
            self.api.delete.side_effect = None
            p.remove_selected.click()
            self.drain()
        self.assertEqual(p.settings.reminders, [])
        self.assertEqual([call.args[0] for call in self.api.delete.call_args_list], ["ok", "retry", "retry"])
        self.assertTrue(all(c.kwargs == {"account_id":"primary-a"} for c in self.api.delete.call_args_list))

    def test_real_checkbox_click_updates_count(self):
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QStyle, QStyleOptionViewItem
        p = self.page
        p.settings.reminders[:] = [dict(at=int(self.time.timestamp()), text="Click", done=False)]
        p.redraw()
        p.show_items(None, True)
        p.resize(920, 620)
        p.show()
        app.processEvents()
        item = p.local_items[0]
        opt = QStyleOptionViewItem()
        opt.initFrom(p.list)
        opt.widget = p.list
        p.list.itemDelegate().initStyleOption(opt, p.list.indexFromItem(item))
        opt.rect = p.list.visualItemRect(item)
        check = p.list.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, p.list)
        for count in (1, 0):
            QTest.mouseClick(p.list.viewport(), Qt.MouseButton.LeftButton, pos=check.center())
            self.assertEqual(p.remove_selected.isEnabled(), bool(count))
            self.assertEqual(p.remove_selected.text(), f"Удалить выбранные ({count})")
        p.hide()

    def test_bulk_disconnected_and_other_account_detach_only(self):
        p = self.page
        stamp = int(self.time.timestamp())
        for connected in (False, True):
            if connected:
                self.login()
            r = dict(text="Other", at=stamp, done=False, google_account_id="primary-b", google_event_id="never")
            p.settings.reminders[:] = [r]
            p.redraw()
            p.show_items(None, True)
            p.toggle_all()
            with patch.object(p, "confirm_batch", return_value=False) as confirm:
                p.delete_selected()
                confirm.assert_called_once_with(1, 0, 1)
                self.assertEqual(p.settings.reminders, [r])
            with patch.object(p, "confirm_batch", return_value=True):
                p.delete_selected()
            self.assertFalse(p.settings.reminders)
            self.assertFalse(self.work)
            self.api.delete.assert_not_called()

    def test_calendar_dots_and_month_controls(self):
        self.login()
        p = self.page
        day = QDate.currentDate().addDays(1)
        stamp = QDateTime.currentDateTime().addDays(1).toSecsSinceEpoch()
        start = day.toPyDate()
        p.settings.reminders[:] = [dict(at=stamp, text="Local", done=False)]
        p.google_events = {"id":self.event("id", start=start, end=start+timedelta(days=2), all_day=True)}
        p.events = [(stamp,"ICS")]
        p.redraw()
        self.assertEqual(p.calendar.sources[day.toJulianDay()], {"local", "google", "ics"})
        self.assertEqual(p.calendar.sources[day.addDays(1).toJulianDay()], {"google"})
        self.assertNotIn(day.addDays(2).toJulianDay(), p.calendar.sources)
        p.browse_month(1)
        self.assertEqual(p.calendar.selectedDate().month(), QDate.currentDate().addMonths(1).month())
        p.today_btn.click()
        self.assertEqual(p.filtered, QDate.currentDate())
        self.assertTrue(p.ics_panel.isHidden())
        p.ics_toggle.click()
        self.assertFalse(p.ics_panel.isHidden())

    def test_picker_popup_keyboard_and_bidirectional_day(self):
        from PyQt6.QtCore import QPoint, QTime
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QAbstractSpinBox, QDateEdit, QTimeEdit
        p, picker = self.page, self.page.when
        self.assertIsInstance(picker.date_edit, QDateEdit)
        self.assertIsInstance(picker.time_edit, QTimeEdit)
        self.assertTrue(picker.date_edit.calendarPopup())
        self.assertEqual(picker.time_edit.displayFormat(), "HH:mm")
        self.assertEqual(picker.time_edit.buttonSymbols(), QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.assertEqual([b.text() for b in picker.presets], ["Через 15 мин", "Через 1 час", "Завтра в 10:00"])
        for edit in (picker.date_edit, picker.time_edit):
            self.assertIn(edit.height(), range(36, 39))
        p.resize(1080, 680)
        p.show()
        app.processEvents()
        p.calendar.setSelectedDate(QDate(2027, 2, 5))
        self.assertEqual(picker.date(), QDate(2027, 2, 5))
        picker.date_edit.setDate(QDate(2027, 2, 8))
        self.assertEqual(p.calendar.selectedDate(), QDate(2027, 2, 8))
        picker.time_edit.setFocus()
        QTest.keyClick(picker.time_edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(picker.time_edit, "13:45")
        QTest.keyClick(picker.time_edit, Qt.Key.Key_Return)
        self.assertEqual(picker.time_edit.time(), QTime(13,45))
        p.scroll.ensureWidgetVisible(picker.date_edit)
        QTest.mouseClick(picker.date_edit, Qt.MouseButton.LeftButton,
                         pos=QPoint(picker.date_edit.width()-12, picker.date_edit.height()//2))
        app.processEvents()
        self.assertTrue(picker.date_edit.calendarWidget().isVisible())
        QTest.keyClick(picker.date_edit.calendarWidget(), Qt.Key.Key_Escape)
        p.hide()

    def test_presets_local_time_dst_and_calendar_selection(self):
        from PyQt6.QtCore import QTime, QTimeZone
        p, picker = self.page, self.page.when
        zone = QTimeZone(b"Europe/Berlin")
        self.assertTrue(zone.isValid())
        before = QDateTime(QDate(2027,3,28), QTime(1,50,15), zone)
        picker.apply_preset(15, before)
        self.assertEqual(picker.dateTime().toSecsSinceEpoch() - before.toSecsSinceEpoch(), 900)
        self.assertEqual(picker.time_edit.time(), QTime(3,5))
        self.assertEqual(p.calendar.selectedDate(), before.date())
        picker.time_edit.setTime(QTime(2,25))
        self.assertFalse(picker.dateTime().isValid())   # missing spring hour, not silently moved
        fall = QDateTime(QDate(2027,10,31), QTime(2,25), zone, QDateTime.TransitionResolution.PreferBefore)
        picker.apply_preset(60, fall)
        self.assertEqual(picker.dateTime().toSecsSinceEpoch() - fall.toSecsSinceEpoch(), 3600)
        self.assertEqual(picker.time_edit.time(), QTime(2,25))  # same wall clock, different occurrence
        picker.apply_preset(0, QDateTime(QDate(2027,3,27), QTime(23,50), zone))
        self.assertEqual(picker.dateTime().date(), QDate(2027,3,28))
        self.assertEqual(picker.time_edit.time(), QTime(10,0))
        self.assertEqual(p.filtered, picker.date())
        old = QDateTime.currentDateTime().toSecsSinceEpoch()
        picker.presets[0].click()
        self.assertLessEqual(abs(picker.dateTime().toSecsSinceEpoch()-old-900), 2)

    def test_legacy_pending_preserves_exact_payload_and_end(self):
        self.login()
        p = self.page
        stamp = int(self.time.timestamp())+17
        r = dict(at=stamp,text="Оригинал",description="Не менять",done=False,
                 google_pending_id="c"*32,google_account_id="primary-a",google_pending_end=stamp+2700)
        p.settings.reminders[:] = [r]
        p.redraw()
        self.select_title("Оригинал")
        self.assertFalse(p.when.isEnabled())
        p.text.setText("Do not replay this editor")
        p.when.setDateTime(QDateTime.fromSecsSinceEpoch(stamp+7200))
        self.api.insert.return_value = self.event("c"*32)
        p.save()
        self.drain()
        args = self.api.insert.call_args
        self.assertEqual(args.args[0], "Оригинал")
        self.assertEqual((int(args.args[1].timestamp()),int(args.args[2].timestamp())), (stamp,stamp+2700))
        self.assertEqual(args.args[3], "Не менять")
        self.assertEqual(args.kwargs, dict(client_id="c"*32, account_id="primary-a"))

    def test_all_day_move_and_metadata_only_no_temporal_patch(self):
        p = self.page
        original = self.event("all", start=self.time.date(), end=self.time.date()+timedelta(days=3), all_day=True)
        self.api.list_events.return_value = [original]
        self.login()
        self.select_title("Meeting")
        self.assertTrue(p.when.time_edit.isHidden())
        self.assertTrue(p.when.preset_row.isHidden())
        self.assertFalse(p.when.day_only.isHidden())
        p.description.setPlainText("New notes only")
        self.api.update.return_value = dict(original, description="New notes only")
        p.save()
        self.drain()
        self.api.update.assert_called_once_with("all", description="New notes only", account_id="primary-a")
        self.select_title("Meeting")
        target = original["start"] + timedelta(days=2)
        self.api.list_events.return_value = []
        self.api.get.return_value = dict(original, description="New notes only")
        p.calendar.setSelectedDate(QDate(target))
        if self.work:  # navigating to a different month refreshes its range first
            self.drain()
        self.assertFalse(p.remote_changed)
        self.api.update.return_value = dict(original, start=target, end=target+timedelta(days=3), description="New notes only")
        p.save()
        self.drain()
        self.assertEqual(self.api.update.call_args.kwargs, dict(start=target, account_id="primary-a"))

    def test_cards_usable_at_normal_and_minimum_panel(self):
        from hurma_overlay.ui.theme import stylesheet
        p = self.page
        p.setStyleSheet(stylesheet("#8B8CFF"))
        p.show()
        for width, height in ((1120, 620), (776, 332), (540, 360)):
            p.resize(width, height)
            app.processEvents()
            self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0, (width, height, p.width(), p.columns.direction(), p.scroll.widget().minimumSizeHint()))
            self.assertEqual(p.text.height(), 36)
            self.assertTrue(p.to_google.isVisibleTo(p))
            self.assertFalse(hasattr(p, "end_when"))
            self.assertTrue(p.when.date_edit.isVisibleTo(p))
            self.assertTrue(p.when.time_edit.isVisibleTo(p))
            self.assertIn("Добавить напоминание", p.save_btn.text())
            self.assertGreater(p.description.viewport().height(), 2*p.description.fontMetrics().lineSpacing())
            p.scroll.ensureWidgetVisible(p.save_btn)
            app.processEvents()
            self.assertGreaterEqual(p.save_btn.mapTo(p.scroll.viewport(), p.save_btn.rect().center()).y(), 0)

if __name__ == "__main__":
    unittest.main()
