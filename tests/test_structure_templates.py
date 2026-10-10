"""Org structure selection through real prefix, submenu and minibuffer keys."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox
from orgmachine.app import OrgMachine, Palette
from orgmachine.config_dialog import ConfigDialog
from orgmachine.editing import Text


class StructureTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.app = OrgMachine(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.questions = []
        def unexpected_question(*args, **kwargs):
            self.questions.append(args[1:3])
            return QMessageBox.StandardButton.Cancel
        guard = patch("orgmachine.app.QMessageBox.question", side_effect=unexpected_question)
        guard.start()
        self.addCleanup(guard.stop)
        self.app.show()
        self.app.set_mode("source")
        self.dialogs = []
        self.source("")

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
            if isinstance(dialog, ConfigDialog):
                dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app, "console"):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.events()
        self.temp.cleanup()
        self.assertEqual(self.questions, [], "Unexpected modal confirmation")

    def source(self, text, position=0, anchor=None):
        self.app.structure_menu.dismiss(focus=False)
        self.app.set_buffer(text)
        self.app.document.saved_text = text
        self.app.activateWindow()
        self.app.editor.setFocus()
        Text(self.app.editor).select(position if anchor is None else anchor, position)
        self.events()
        return Text(self.app.editor)

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(widget, key, modifiers)
        self.events()

    def open(self, widget=None):
        widget = widget or self.app.editor
        self.key(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.key(widget, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)

    def choose(self, key):
        self.key(self.app.structure_menu, getattr(Qt.Key, "Key_" + key.upper()),
                 Qt.KeyboardModifier.ShiftModifier if key.isupper() else Qt.KeyboardModifier.NoModifier)

    def test_all_default_keys_insert_correct_blocks_and_restore_focus(self):
        choices = {"a": "export ascii", "c": "center", "C": "comment", "e": "example",
                   "E": "export", "h": "export html", "l": "export latex",
                   "q": "quote", "s": "src", "v": "verse"}
        for key, value in choices.items():
            with self.subTest(key=key):
                source = self.source("")
                self.open()
                self.assertTrue(self.app.structure_menu.active)
                self.assertIs(QApplication.focusWidget(), self.app.structure_menu)
                self.choose(key)
                kind = value.split()[0]
                opening = "#+begin_" + value + (" " if value in ("src", "export") else "")
                self.assertEqual(source.value, opening + "\n\n#+end_" + kind + "\n")
                self.assertEqual(source.position, len(opening) if value in ("src", "export") else len(opening) + 1)
                self.assertFalse(self.app.structure_menu.active)
                self.assertTrue(self.app.editor.hasFocus())
                self.app.editor.undo()
                self.assertEqual(source.value, "")
                self.assertFalse(self.app.editor.document().isUndoAvailable())

    def test_region_wraps_selected_text_in_both_directions_with_unicode_and_indentation(self):
        text = "before\n  🐈 café\n  second\nafter\n"
        start, end = text.index("🐈"), text.index("after")
        expected = "before\n  #+begin_quote\n  🐈 café\n  second\n  #+end_quote\nafter\n"
        for anchor, position in ((start, end), (end, start)):
            with self.subTest(anchor=anchor, position=position):
                source = self.source(text, position, anchor)
                self.app.editing.marks[self.app.editor] = True
                self.open()
                QTest.qWait(self.app.timer.interval() + 25)
                self.choose("q")
                self.assertEqual(source.value, expected)
                self.assertEqual(source.position, expected.index("🐈"))
                self.assertEqual(source.anchor, source.position)
                self.assertNotIn(self.app.editor, self.app.editing.marks)
                self.app.editor.undo()
                self.assertEqual(source.value, text)
                self.app.editor.redo()
                self.assertEqual(source.value, expected)
        text = "before 🐈 café after"
        start, end = text.index("🐈"), text.index(" after")
        for anchor, position in ((start, end), (end, start)):
            source = self.source(text, position, anchor)
            self.open()
            self.choose("q")
            self.assertEqual(source.value, "before \n#+begin_quote\n🐈 café\n#+end_quote\n after")
            self.assertEqual(source.position, source.value.index("🐈"))
            self.app.editor.undo()
            self.assertEqual(source.value, text)

    def test_empty_whitespace_and_midline_insertion_keep_surrounding_text(self):
        cases = [("before\n  \nafter", 9, "before\n  #+begin_example\n  \n  #+end_example\nafter"),
                 ("before after", 7, "before \n#+begin_example\n\n#+end_example\nafter"),
                 ("🐈", 1, "🐈\n#+begin_example\n\n#+end_example\n"),
                 ("next", 0, "#+begin_example\n\n#+end_example\nnext"),
                 ("  next", 1, "  #+begin_example\n  \n  #+end_example\n  next"),
                 ("before\nafter", 6, "before\n#+begin_example\n\n#+end_example\nafter")]
        for text, position, expected in cases:
            with self.subTest(text=text):
                source = self.source(text, position)
                self.open()
                self.choose("e")
                self.assertEqual(source.value, expected)
                self.app.editor.undo()
                self.assertEqual(source.value, text)

    def test_cancel_unknown_key_and_click_outside_preserve_selection_and_clean_buffer(self):
        text = "A🐈 café tail"
        source = self.source(text, 2, 7)
        for cancel_key, modifiers in ((Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier),
                                      (Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)):
            self.open()
            self.choose("x")
            self.assertTrue(self.app.structure_menu.active)
            self.assertTrue(self.app.structure_menu.feedback.isVisible())
            self.key(self.app.structure_menu, cancel_key, modifiers)
            self.assertFalse(self.app.structure_menu.active)
            self.assertEqual((source.anchor, source.position), (7, 2))
            self.assertEqual(source.value, text)
            self.assertFalse(self.app.document.dirty)
            self.assertFalse(self.app.editor.document().isUndoAvailable())
        self.open()
        self.key(self.app.structure_menu, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        self.key(self.app.structure_menu, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(self.app.editing.prefix)
        self.assertEqual((source.anchor, source.position), (7, 2))
        self.open()
        QTest.mouseClick(self.app.sidebar_button, Qt.MouseButton.LeftButton)
        self.events()
        self.assertFalse(self.app.structure_menu.active)
        self.assertEqual((source.anchor, source.position), (7, 2))

    def test_custom_prompt_accepts_tab_enter_space_and_shared_editing_keys(self):
        for entry_key in (Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Enter):
            with self.subTest(entry_key=entry_key):
                source = self.source("")
                self.open()
                self.key(self.app.structure_menu, entry_key, Qt.KeyboardModifier.KeypadModifier if entry_key == Qt.Key.Key_Enter else Qt.KeyboardModifier.NoModifier)
                field = self.app.structure_menu.input
                self.assertTrue(field.hasFocus())
                self.key(field, Qt.Key.Key_Return)
                self.assertTrue(self.app.structure_menu.active)
                self.assertFalse(source.value)
                QTest.keyClicks(field, "wrong")
                self.key(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                self.key(field, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(field, "src python :results output")
                self.key(field, Qt.Key.Key_Return)
                self.assertEqual(source.value, "#+begin_src python :results output\n\n#+end_src\n")
                self.assertEqual(source.position, len("#+begin_src python :results output\n"))
        source = self.source("")
        self.open()
        self.key(self.app.structure_menu, Qt.Key.Key_Tab)
        QTest.keyClicks(self.app.structure_menu.input, "CUSTOM")
        self.key(self.app.structure_menu.input, Qt.Key.Key_Return)
        self.assertEqual(source.value, "#+BEGIN_CUSTOM\n\n#+END_CUSTOM\n")
        self.open()
        self.key(self.app.structure_menu, Qt.Key.Key_Tab)
        # The prior insertion still has a delayed preview/highlight refresh.
        # Format-only textChanged signals must keep this prompt alive.
        QTest.qWait(self.app.timer.interval() + 50)
        self.assertTrue(self.app.structure_menu.active)
        self.key(self.app.structure_menu.input, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        with patch("orgmachine.app.QApplication.activeWindow", return_value=None):
            self.key(self.app.structure_menu.input, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.app.structure_menu.active)
        self.assertTrue(self.app.isVisible())
        self.open()
        self.key(self.app.structure_menu, Qt.Key.Key_Tab)
        self.key(self.app.structure_menu.input, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        self.key(self.app.structure_menu.input, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.app.structure_menu.active)
        self.assertTrue(self.app.file_finder.isVisible())
        self.app.file_finder.dismiss()
        self.open()
        self.app.set_mode("read")
        self.assertFalse(self.app.structure_menu.active)
        self.assertEqual(source.value, "#+BEGIN_CUSTOM\n\n#+END_CUSTOM\n")

    def test_palette_menu_mouse_and_custom_binding_use_the_same_command(self):
        source = self.source("")
        palette = Palette(self.app)
        palette.query.setText("org-insert-structure-template")
        QTimer.singleShot(20, palette.run)
        palette.exec()
        self.events()
        self.assertTrue(self.app.structure_menu.active)
        button = next(b for b in self.app.structure_menu.findChildren(QPushButton) if b.text() == "[q]   quote")
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.events()
        self.assertEqual(source.value, "#+begin_quote\n\n#+end_quote\n")
        menu_actions = self.app.menuBar().actions()
        menus = {action.text(): action.menu() for action in menu_actions}
        menu = menus["Org"]
        action = next(a for a in menu.actions() if a.text() == "Insert structure template…")
        action.trigger()
        self.assertTrue(self.app.structure_menu.active)
        self.app.structure_menu.dismiss()
        called = []
        self.app.commands.register("custom-template", lambda app: called.append(True), title="Custom template")
        self.app.bind("Ctrl+C, Ctrl+,", "custom-template")
        self.open()
        self.assertEqual(called, [True])
        self.assertFalse(self.app.structure_menu.active)

    def test_python_read_config_find_file_and_changed_document_are_protected(self):
        source = self.source("untouched")
        path = self.directory / "script.py"
        path.write_text("print('safe')", encoding="utf-8")
        self.app.open_document(path, check_unsaved=False)
        source = Text(self.app.editor)
        self.app.editor.setFocus()
        self.open()
        self.assertFalse(self.app.structure_menu.active)
        self.assertEqual(source.value, "print('safe')")
        org = self.directory / "note.org"
        org.write_text("untouched", encoding="utf-8")
        self.app.open_document(org, check_unsaved=False)
        source = Text(self.app.editor)
        self.app.set_mode("read")
        self.app.preview.setFocus()
        self.open(self.app.preview)
        self.assertFalse(self.app.structure_menu.active)
        self.app.set_mode("source")
        dialog = ConfigDialog(self.app, "init.py")
        self.dialogs.append(dialog)
        dialog.show()
        dialog.activateWindow()
        dialog.editor.setFocus()
        self.events()
        before = dialog.editor.toPlainText()
        self.open(dialog.editor)
        self.assertFalse(self.app.structure_menu.active)
        self.assertEqual(dialog.editor.toPlainText(), before)
        dialog.hide()
        self.app.activateWindow()
        self.app.file_finder.start()
        before = self.app.file_finder.input.text()
        self.open(self.app.file_finder.input)
        self.assertFalse(self.app.structure_menu.active)
        self.assertEqual(self.app.file_finder.input.text(), before)
        self.app.file_finder.dismiss()
        self.open()
        self.assertTrue(self.app.structure_menu.active)
        self.app.set_buffer("replacement document")
        self.assertFalse(self.app.structure_menu.active)
        self.app.structure_menu.choose("comment")
        self.assertEqual(source.value, "replacement document")
        self.app.editor.setFocus()
        self.open()
        self.assertTrue(self.app.structure_menu.active)
        self.app.highlighter.rebuild()
        self.app.refresh_document()
        self.assertTrue(self.app.structure_menu.active)
        self.app.set_buffer(source.value)
        self.assertFalse(self.app.structure_menu.active)

    def test_wrapped_comment_hides_in_read_and_save_undo_keep_bom_crlf(self):
        path = self.directory / "preserved.org"
        raw = b"\xef\xbb\xbf" + "* Header\r\nSecret 🐈 text\r\nVisible text\r\n".encode("utf-8")
        path.write_bytes(raw)
        self.app.open_document(path, check_unsaved=False)
        self.app.set_mode("split")
        source = Text(self.app.editor)
        text = source.value
        source.select(text.index("Secret"), text.index("Visible"))
        self.app.editor.setFocus()
        self.open()
        self.choose("C")
        self.app.refresh_document()
        self.assertNotIn("Secret", self.app.preview.toPlainText())
        self.assertIn("Visible text", self.app.preview.toPlainText())
        self.app.save_document()
        saved = path.read_bytes()
        self.assertTrue(saved.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", saved.replace(b"\r\n", b""))
        self.app.editor.undo()
        self.app.refresh_document()
        self.app.save_document()
        self.assertEqual(path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
