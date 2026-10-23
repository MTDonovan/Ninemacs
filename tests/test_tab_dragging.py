"""Tab reordering keeps stable document identities, close buttons and MRU."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar

from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class TabDraggingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / "config", safe_mode=True)
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show(); self.app.activateWindow(); self.qt.processEvents()

    def tearDown(self):
        self.app.buffers.switcher.reject()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def open(self, name, text="* Heading\nBody\n"):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        self.app.open_document(path); self.qt.processEvents()
        return self.app.buffers.current

    def check_order(self):
        bar, manager = self.app.tab_bar, self.app.buffers
        self.assertEqual(manager.items, [bar.tabData(index) for index in range(bar.count())])
        self.assertIs(bar.tabData(bar.currentIndex()), manager.current)
        for index, buffer in enumerate(manager.items):
            self.assertEqual(bar.tabText(index), buffer.title.replace("&", "&&"))
            button = bar.tabButton(index, QTabBar.RightSide)
            self.assertEqual(button.toolTip(), "Close " + buffer.title.removesuffix(" •"))

    def test_real_mouse_drag_moves_tab_and_keeps_its_active_editor(self):
        a, b, c = self.open("a.org"), self.open("b.org"), self.open("c.org")
        self.app.buffers.activate(a)
        bar = self.app.tab_bar
        self.assertTrue(bar.isMovable())
        start, finish = bar.tabRect(0).center(), bar.tabRect(2).center()
        QTest.mousePress(bar, Qt.LeftButton, pos=start)
        for fraction in (0.3, 0.6, 1.0):
            point = QPointF(start + (finish - start) * fraction)
            event = QMouseEvent(QEvent.MouseMove, point, point, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            self.qt.sendEvent(bar, event)
            self.qt.processEvents()
        QTest.mouseRelease(bar, Qt.LeftButton, pos=finish)
        QTest.qWait(180)
        self.assertEqual(self.app.buffers.items, [b, c, a])
        self.assertIs(self.app.editor, a.editor)
        self.check_order()

    def test_inactive_move_preserves_active_selection_folds_edits_undo_and_mru(self):
        a, b, c = self.open("a.org"), self.open("b.org"), self.open("c.org")
        self.app.buffers.activate(b)
        source = Text(b.editor)
        source.replace(9, 9, " 🐈")
        self.app.refresh_document(); self.app.toggle_fold(0)
        source.select(8, 2)
        selection = source.anchor, source.position
        recent = list(self.app.buffers.recent)
        self.app.tab_bar.moveTab(2, 0)
        self.assertEqual(self.app.buffers.items, [c, a, b])
        self.assertIs(self.app.buffers.current, b)
        self.assertEqual((source.anchor, source.position), selection)
        self.assertEqual(self.app.folded, {0})
        self.assertEqual(self.app.buffers.recent, recent)
        self.check_order()
        b.editor.undo()
        self.assertEqual(b.editor.toPlainText(), "* Heading\nBody\n")
        self.app.tab_bar.setCurrentIndex(1)
        self.assertIs(self.app.buffers.current, a)
        self.assertIs(self.app.editor, a.editor)

    def test_close_buttons_after_multiple_moves_and_dirty_cancel_target_correct_buffer(self):
        a, b, c = self.open("a.org"), self.open("b.org"), self.open("c.org")
        manager, bar = self.app.buffers, self.app.tab_bar
        bar.moveTab(2, 0); bar.moveTab(1, 2)
        manager.activate(a)
        self.check_order()
        bar.tabButton(0, QTabBar.RightSide).click()
        self.assertNotIn(c, manager.items)
        self.assertIs(manager.current, a)
        self.check_order()
        Text(b.editor).replace(0, 0, "Unsaved ")
        order = list(manager.items)
        with patch.object(self.app, "confirm_unsaved", return_value=False):
            bar.tabButton(manager.tab_index(b), QTabBar.RightSide).click()
        self.assertEqual(manager.items, order)
        self.assertIs(manager.current, a)
        self.check_order()
        with patch.object(self.app, "confirm_unsaved", return_value=True):
            bar.tabButton(manager.tab_index(b), QTabBar.RightSide).click()
        self.assertEqual(manager.items, [a])
        bar.tabButton(0, QTabBar.RightSide).click()
        self.assertEqual(len(manager.items), 1)
        self.assertIsNot(manager.current, a)
        self.assertEqual(self.app.editor.toPlainText(), "")
        self.check_order()

    def test_org_python_and_dired_keep_their_state_and_recent_switch_order(self):
        org = self.open("notes.org")
        python = self.open("script.py", "def hello():\n    return 1\n")
        self.app.open_directory(self.root)
        directory = self.app.buffers.current
        recent = list(self.app.buffers.recent)
        self.app.tab_bar.moveTab(2, 0)
        self.assertEqual(self.app.buffers.recent, recent)
        self.check_order()
        self.app.tab_bar.setCurrentIndex(self.app.buffers.tab_index(python))
        self.assertEqual(self.app.editor.editor_language, "python")
        self.app.buffers.switcher.start(1)
        self.assertIs(self.app.buffers.switcher.order[1], directory)
        self.app.buffers.switcher.commit()
        self.assertIs(self.app.directory_browser(), directory.browser)
        self.app.tab_bar.setCurrentIndex(self.app.buffers.tab_index(org))
        self.assertEqual(self.app.editor.editor_language, "org")
        self.assertIsNone(self.app.directory_browser())
        self.check_order()


if __name__ == "__main__":
    unittest.main()
