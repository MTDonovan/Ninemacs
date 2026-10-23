"""Independent buffers and real Ctrl-held MRU navigation."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class BufferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / "config", safe_mode=True)
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.app.activateWindow()
        self.app.editor.setFocus()
        self.events()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def tearDown(self):
        if self.app.buffers.kill_prompt:
            self.app.buffers.kill_prompt.reject()
        self.app.buffers.switcher.reject()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        self.events()
        self.temp.cleanup()

    def open(self, name, text="* Heading\nBody\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.assertTrue(self.app.open_document(path))
        self.events()
        return self.app.buffers.current

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier, release=False):
        # Deliver press/release independently: QTest.keyClick releases Ctrl too.
        event = QKeyEvent(QEvent.Type.KeyRelease if release else QEvent.Type.KeyPress, key, modifiers)
        QApplication.sendEvent(widget, event)
        self.events()

    def test_buffers_keep_edits_undo_selection_folds_and_language(self):
        a = self.open("a.org", "* A\nBody\n* B\nMore\n")
        editor = self.app.editor
        Text(editor).replace(4, 4, "🦊 ")
        self.app.refresh_document()
        self.app.toggle_fold(0)
        Text(editor).select(0, 3)
        b = self.open("b.py", "def hello():\n    return 1\n")
        self.assertEqual(self.app.editor.editor_language, "python")
        Text(self.app.editor).replace(0, 0, "# edit\n")
        self.app.buffers.activate(a)
        self.events()
        self.assertIs(self.app.editor, editor)
        self.assertEqual((Text(editor).anchor, Text(editor).position), (0, 3))
        self.assertEqual(self.app.folded, {0})
        self.assertEqual(self.app.parser.headings[0].attrs["title"], "A")
        self.assertIn("•", self.app.tab_bar.tabText(self.app.tab_bar.currentIndex()))
        editor.undo()
        self.assertNotIn("🦊", editor.toPlainText())
        self.app.buffers.activate(b)
        self.assertTrue(self.app.editor.toPlainText().startswith("# edit"))
        self.app.editor.undo()
        self.assertTrue(self.app.editor.toPlainText().startswith("def"))

    def test_ctrl_held_forward_backward_wrap_and_release(self):
        a, b, c = self.open("a.org"), self.open("b.org"), self.open("c.org")
        manager = self.app.buffers
        order = list(manager.recent)
        picker = manager.switcher
        self.key(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(picker.active)
        self.assertTrue(picker.isVisible())
        self.assertEqual(picker.order, order)
        self.assertIs(manager.current, c)
        self.assertIs(picker.order[picker.list.currentRow()], b)
        self.key(picker.list, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertIs(picker.order[picker.list.currentRow()], a)
        self.key(picker.list, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertIs(picker.order[picker.list.currentRow()], b)
        self.key(picker.list, Qt.Key.Key_Shift, Qt.KeyboardModifier.ControlModifier, release=True)
        self.assertTrue(picker.active)
        self.key(picker.list, Qt.Key.Key_Control, release=True)
        self.assertFalse(picker.active)
        self.assertIs(manager.current, b)
        self.assertIs(manager.recent[0], b)
        self.key(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.key(picker.list, Qt.Key.Key_Control, release=True)
        self.assertIs(manager.current, c)

    def test_reverse_starts_at_end_and_escape_preserves_mru(self):
        self.open("a.org"); self.open("b.org")
        manager = self.app.buffers
        order = list(manager.recent)
        self.key(self.app.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        picker = manager.switcher
        self.assertIs(picker.order[picker.list.currentRow()], order[-1])
        self.key(picker.list, Qt.Key.Key_Escape)
        self.assertFalse(picker.active)
        self.assertEqual(manager.recent, order)
        self.assertIs(manager.current, order[0])

    def test_one_tab_does_not_open_picker_and_losing_focus_cancels(self):
        picker = self.app.buffers.switcher
        self.key(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(picker.active)
        self.open("a.org")
        self.open("b.org")
        current = self.app.buffers.current
        self.key(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(picker.active)
        QApplication.sendEvent(picker, QEvent(QEvent.Type.WindowDeactivate))
        self.assertFalse(picker.active)
        self.assertIs(self.app.buffers.current, current)

    def test_many_tabs_wrap_and_click_selects_tab(self):
        for i in range(12):
            self.open(f"notes-{i}.org")
        manager = self.app.buffers
        first = manager.items[1]
        self.app.tab_bar.setCurrentIndex(1)
        self.assertIs(manager.current, first)
        self.key(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        picker = manager.switcher
        for _ in range(len(manager.items) - 1):
            self.key(picker.list, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertIs(picker.order[picker.list.currentRow()], first)
        self.key(picker.list, Qt.Key.Key_Control, release=True)
        self.assertIs(manager.current, first)

    def test_open_existing_and_same_names_in_different_directories(self):
        a = self.open("one/notes.org")
        b = self.open("two/notes.org")
        count = len(self.app.buffers.items)
        Text(a.editor).replace(0, 0, "changed\n")
        self.app.open_document(self.root / "one" / ".." / "one" / "notes.org")
        self.assertEqual(len(self.app.buffers.items), count)
        self.assertIs(self.app.buffers.current, a)
        self.assertTrue(self.app.document.dirty)
        self.app.buffers.switcher.start(1)
        labels = [self.app.buffers.switcher.list.item(i).text() for i in range(count)]
        self.assertTrue(any(str(a.document.path) in label for label in labels))
        self.assertTrue(any(str(b.document.path) in label for label in labels))

    def test_close_cancel_discard_and_quit_checks_background_buffer(self):
        a = self.open("a.org")
        Text(a.editor).replace(0, 0, "dirty\n")
        b = self.open("b.org")
        with patch("ninemacs.app.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel) as question:
            self.assertFalse(self.app.buffers.close(a))
            question.assert_called_once()
        self.assertIs(self.app.buffers.current, b)
        self.assertIn(a, self.app.buffers.items)
        with patch("ninemacs.app.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.app.close())
        self.assertTrue(self.app.isVisible())
        with patch("ninemacs.app.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.app.buffers.close(a))
        self.assertNotIn(a, self.app.buffers.items)

    def test_save_as_cannot_overwrite_another_open_buffer(self):
        a = self.open("a.org")
        b = self.open("b.org")
        original = a.document.path.read_bytes()
        Text(b.editor).replace(0, 0, "new\n")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(a.document.path), "")):
            self.assertFalse(self.app.save_document(save_as=True))
        self.assertEqual(a.document.path.read_bytes(), original)
        self.assertEqual(b.document.path.name, "b.org")

    def test_close_final_tab_and_ctrl_f4_keep_usable_empty_editor(self):
        self.assertEqual(len(self.app.buffers.items), 1)
        QTest.keyClick(self.app.editor, Qt.Key.Key_F4, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertEqual(len(self.app.buffers.items), 1)
        self.assertIsNone(self.app.document.path)
        self.assertEqual(self.app.editor.toPlainText(), "")
        QTest.keyClicks(self.app.editor, "hello")
        self.assertEqual(self.app.editor.toPlainText(), "hello")

    def test_custom_shortcut_and_configuration_dialog_do_not_switch(self):
        self.open("a.org")
        (self.root / "init.py").write_text("", encoding="utf-8")
        dialog = ConfigDialog(self.app, self.root / "init.py")
        dialog.show(); dialog.editor.setFocus(); self.events()
        self.key(dialog.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.app.buffers.switcher.active)
        dialog.reject(); dialog.deleteLater(); self.events()
        calls = []
        self.app.commands.register("custom-switch", lambda a: calls.append(True))
        self.app.bind("Ctrl+Tab", "custom-switch")
        self.app.editor.setFocus()
        QTest.keyClick(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(calls, [True])
        self.assertFalse(self.app.buffers.switcher.active)

    def test_save_on_close_and_independent_scroll_modes(self):
        a = self.open("a.org", "* A\n" + "line\n" * 250)
        self.app.set_mode("source")
        self.app.editor.verticalScrollBar().setValue(100)
        self.events()
        scroll = self.app.editor.verticalScrollBar().value()
        b = self.open("b.org")
        self.app.set_mode("read")
        self.app.buffers.activate(a); self.events()
        self.assertEqual(self.app.mode, "source")
        self.assertEqual(self.app.editor.verticalScrollBar().value(), scroll)
        Text(a.editor).replace(0, 0, "saved\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(self.app.buffers.close(a))
        self.assertTrue((self.root / "a.org").read_text(encoding="utf-8").startswith("saved"))
        self.assertIs(self.app.buffers.current, b)
        self.assertEqual(self.app.mode, "read")

    def kill_prompt(self):
        widget = self.app.preview if self.app.mode == "read" else self.app.editor
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(widget, Qt.Key.Key_K)
        self.events()
        dialog = self.app.buffers.kill_prompt
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        return dialog

    def test_kill_buffer_prefix_enter_closes_current_only_and_keeps_file(self):
        a, b = self.open("a.org"), self.open("b.org")
        dialog = self.kill_prompt()
        self.assertEqual(dialog.input.currentText(), "")
        self.assertIn("b.org", dialog.prompt.text())
        QTest.keyClick(dialog.input.lineEdit(), Qt.Key.Key_Return)
        self.events()
        self.assertNotIn(b, self.app.buffers.items)
        self.assertIn(a, self.app.buffers.items)
        self.assertTrue(b.document.path.exists())
        self.assertFalse(dialog.isVisible())
        self.assertTrue(self.app.editor.hasFocus())

    def test_kill_buffer_can_select_other_buffer_and_reject_ambiguous_names(self):
        a, b = self.open("one/a.org"), self.open("two/a.org")
        dialog = self.kill_prompt()
        dialog.input.setEditText("a.org")
        dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertIn("full path", dialog.feedback.text())
        dialog.input.setEditText("not-open.org")
        dialog.accept()
        self.assertIn("No open buffer", dialog.feedback.text())
        label = next(label for label, buffer in dialog.choices.items() if buffer is a)
        dialog.input.setCurrentText(label)
        QTest.keyClick(dialog.input.lineEdit(), Qt.Key.Key_Return)
        self.events()
        self.assertNotIn(a, self.app.buffers.items)
        self.assertIs(self.app.buffers.current, b)

    def test_kill_buffer_escape_and_ctrl_g_preserve_selection(self):
        self.open("a.org")
        Text(self.app.editor).select(0, 3)
        current = self.app.buffers.current
        for key, modifier in ((Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
                              (Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)):
            dialog = self.kill_prompt()
            QTest.keyClick(dialog.input.lineEdit(), key, modifier)
            self.events()
            self.assertFalse(dialog.isVisible())
            self.assertIs(self.app.buffers.current, current)
            self.assertEqual(Text(self.app.editor).selection, (0, 3))

    def test_kill_buffer_modified_cancel_then_save(self):
        buffer = self.open("changed.org")
        Text(self.app.editor).replace(0, 0, "changed\n")
        dialog = self.kill_prompt()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            QTest.keyClick(dialog.input.lineEdit(), Qt.Key.Key_Return)
        self.events()
        self.assertIn(buffer, self.app.buffers.items)
        self.assertTrue(buffer.document.dirty)
        dialog = self.kill_prompt()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            QTest.keyClick(dialog.input.lineEdit(), Qt.Key.Key_Return)
        self.events()
        self.assertNotIn(buffer, self.app.buffers.items)
        self.assertTrue(buffer.document.path.read_text(encoding="utf-8").startswith("changed"))

    def test_kill_buffer_enter_on_final_tab_leaves_empty_buffer(self):
        self.app.set_mode("read")
        dialog = self.kill_prompt()
        QTest.keyClick(dialog.input.lineEdit(), Qt.Key.Key_Return)
        self.events()
        self.assertEqual(len(self.app.buffers.items), 1)
        self.assertIsNone(self.app.document.path)
        self.assertEqual(self.app.editor.toPlainText(), "")
