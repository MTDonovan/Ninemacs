"""Done states add a CLOSED timestamp under the heading; other states remove it."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.planning import closed_stamp

MOMENT = datetime(2026, 10, 25, 11, 12)
STAMP = "CLOSED: [2026-10-25 Sun 11:12]"


class ClosedStampTests(unittest.TestCase):
    def test_stamp_uses_org_format_and_english_day_names(self):
        self.assertEqual(closed_stamp(MOMENT), STAMP)
        days = [closed_stamp(datetime(2026, 10, 19 + offset, 7, 5)).split()[2] for offset in range(7)]
        self.assertEqual(days, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        self.assertEqual(closed_stamp(datetime(2026, 1, 2, 7, 5)), "CLOSED: [2026-01-02 Fri 07:05]")


class OrgClosedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.clock = patch("ninemacs.planning.now", return_value=MOMENT)
        self.clock.start()
        self.events()

    def tearDown(self):
        self.clock.stop()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def buffer(self, text, point=0):
        self.app.set_buffer(text)
        self.app.editor.setFocus()
        Text(self.app.editor).select(point, point)
        self.events()

    @property
    def text(self):
        return self.app.editor.toPlainText()

    def test_done_adds_stamp_below_heading_and_one_undo_reverts_both(self):
        original = "* BLOCKED Task :tag:\nBody\n"
        self.buffer(original, original.index("Task"))
        self.app.cycle_todo()
        self.assertEqual(self.text, "* DONE Task :tag:\n" + STAMP + "\nBody\n")
        self.assertEqual(Text(self.app.editor).position, self.text.index("Task"))
        self.app.editor.undo()
        self.assertEqual(self.text, original)

    def test_leaving_done_removes_stamp_and_body_caret_follows_its_text(self):
        original = "* BLOCKED Task\nBody text\n"
        self.buffer(original, original.index("text"))
        self.app.cycle_todo(0)
        self.assertEqual(Text(self.app.editor).position, self.text.index("text"))
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* Task\nBody text\n")
        self.assertEqual(Text(self.app.editor).position, self.text.index("text"))
        self.app.cycle_todo(0, -1)
        self.assertEqual(self.text, "* DONE Task\n" + STAMP + "\nBody text\n")
        self.app.cycle_todo(0, -1)
        self.assertEqual(self.text, original)

    def test_existing_planning_line_gets_closed_first_and_keeps_other_keywords(self):
        self.buffer("* BLOCKED Task\n  SCHEDULED: <2026-10-20 Tue>\nBody\n")
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* DONE Task\n  " + STAMP + " SCHEDULED: <2026-10-20 Tue>\nBody\n")
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* Task\n  SCHEDULED: <2026-10-20 Tue>\nBody\n")

    def test_stale_stamp_is_replaced_on_done_and_removed_between_open_states(self):
        self.buffer("* BLOCKED Task\nCLOSED: [2020-01-01 Wed 01:00] DEADLINE: <2026-11-01 Sun>\n")
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* DONE Task\n" + STAMP + " DEADLINE: <2026-11-01 Sun>\n")
        self.buffer("* TODO Task\nCLOSED: [2020-01-01 Wed 01:00]\nBody\n")
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* BLOCKED Task\nBody\n")

    def test_moving_between_done_states_keeps_the_original_stamp(self):
        text = "#+TODO: TODO | DONE CANCELED\n* DONE Task\nCLOSED: [2026-10-01 Thu 09:00]\n"
        self.buffer(text)
        self.app.cycle_todo(1)
        self.assertEqual(self.text, text.replace("DONE Task", "CANCELED Task"))

    def test_heading_at_end_of_document_without_newline(self):
        self.buffer("* BLOCKED Task", len("* BLOCKED Task"))
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* DONE Task\n" + STAMP)
        self.assertEqual(Text(self.app.editor).position, len("* DONE Task"))
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* Task")

    def test_prose_after_heading_is_not_a_planning_line(self):
        self.buffer("* BLOCKED Task\nSCHEDULED: talk to Bob\n")
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* DONE Task\n" + STAMP + "\nSCHEDULED: talk to Bob\n")

    def test_stamp_under_folded_heading_stays_hidden(self):
        self.buffer("* BLOCKED Task\nBody\n* Next\n")
        self.app.toggle_fold(0)
        self.app.cycle_todo(0)
        self.events()
        document = self.app.editor.document()
        self.assertEqual(document.findBlockByNumber(1).text(), STAMP)
        self.assertFalse(document.findBlockByNumber(1).isVisible())
        self.assertTrue(document.findBlockByNumber(3).isVisible())

    def test_read_view_status_click_adds_stamp(self):
        self.buffer("* BLOCKED Task\nBody\n")
        # The status link opens a state menu; choose DONE from it.
        def choose(menu, _position):
            next(a for a in menu.actions() if a.text() == "DONE").trigger()
        with patch.object(self.app.preview, "show_menu", choose):
            self.app.handle_link(QUrl("ninemacs:todo:0"))
        self.assertEqual(self.text, "* DONE Task\n" + STAMP + "\nBody\n")

    def test_setting_disables_stamps_and_reload_resets_it(self):
        self.app.org_log_done = False
        self.buffer("* BLOCKED Task\nCLOSED: [2020-01-01 Wed 01:00]\n")
        self.app.cycle_todo(0)
        self.app.cycle_todo(0)
        self.assertEqual(self.text, "* Task\nCLOSED: [2020-01-01 Wed 01:00]\n")
        path = self.app.config_dir / "init.py"
        path.write_text("app.org_log_done = False\n", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertFalse(self.app.org_log_done)
        errors = []
        self.app.error = lambda *args: errors.append(args)
        path.write_text("app.org_log_done = True\nraise ValueError('rollback')\n", encoding="utf-8")
        self.assertFalse(self.app.reload_config(show_message=False))
        self.assertTrue(errors)
        self.assertFalse(self.app.org_log_done)
        path.write_text("", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertTrue(self.app.org_log_done)


if __name__ == "__main__":
    unittest.main()
