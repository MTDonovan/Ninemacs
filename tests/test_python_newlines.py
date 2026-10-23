"""Real keyboard checks for inherited Python indentation across editors."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class PythonNewlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.dialogs = []
        self.app.show()
        path = self.directory / "script.py"
        path.write_text("", encoding="utf-8")
        self.app.open_document(path, check_unsaved=False)
        self.focus(self.app.editor)

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def focus(self, editor):
        editor.window().activateWindow()
        editor.setFocus()
        self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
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

    def buffer(self, editor, text, point=None):
        editor.setPlainText(text)
        point = len(text) if point is None else point
        Text(editor).select(point, point)
        self.focus(editor)

    def dialog(self, name):
        dialog = ConfigDialog(self.app, name)
        self.dialogs.append(dialog)
        dialog.show()
        self.focus(dialog.editor)
        return dialog.editor

    def test_enter_in_main_config_and_live_python_is_one_undoable_edit(self):
        config = self.dialog("init.py")
        self.app.show_console()
        for editor in (self.app.editor, config, self.app.console.input):
            with self.subTest(editor=editor.objectName()):
                text = "def greet():\n    value = '🐈'"
                self.buffer(editor, text)
                QTest.keyClick(editor, Qt.Key.Key_Return)
                self.assertEqual(editor.toPlainText(), text + "\n    ")
                self.assertEqual(Text(editor).position, len(text) + 5)
                self.assertFalse(editor.textCursor().hasSelection())
                self.assertTrue(editor.hasFocus())
                editor.undo()
                self.assertEqual(editor.toPlainText(), text)
                editor.redo()
                QTest.keyClicks(editor, "next_value")
                self.assertEqual(editor.toPlainText(), text + "\n    next_value")

    def test_spaces_tabs_blank_lines_and_colons_copy_existing_indentation(self):
        editor = self.app.editor
        self.app.configure_tabs("python", width=8, insert_spaces=False)
        for text, prefix in (("  value = 1", "  "), ("\t  value = 1", "\t  "),
                             ("    ", "    "), ("", ""), ("value = 1", ""),
                             ("  if ready:", "  ")):
            with self.subTest(text=text):
                self.buffer(editor, text)
                QTest.keyClick(editor, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
                self.assertEqual(editor.toPlainText(), text + "\n" + prefix)
                editor.undo()
                self.assertEqual(editor.toPlainText(), text)

    def test_splitting_lines_keeps_suffix_and_caret_after_copied_prefix(self):
        for text, point, expected, caret in (
                ("    first + second", 12, "    first + \n    second", 17),
                ("    value", 0, "\n    value", 1),
                ("    value", 2, "  \n    value", 5),
                ("\t  value", 3, "\t  \n\t  value", 7)):
            with self.subTest(text=text, point=point):
                self.buffer(self.app.editor, text, point)
                QTest.keyClick(self.app.editor, Qt.Key.Key_Return)
                self.assertEqual(self.app.editor.toPlainText(), expected)
                self.assertEqual(Text(self.app.editor).position, caret)
                self.app.editor.undo()
                self.assertEqual(self.app.editor.toPlainText(), text)

    def test_replacing_forward_backward_unicode_regions_uses_insertion_line(self):
        text = "    🐈 first\n        second\n    third"
        start, end = text.index("first"), text.index("second") + len("second")
        for anchor, point in ((start, end), (end, start)):
            self.buffer(self.app.editor, text)
            Text(self.app.editor).select(anchor, point)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Return)
            self.assertEqual(self.app.editor.toPlainText(), text[:start] + "\n    " + text[end:])
            self.assertEqual(Text(self.app.editor).position, start + 5)
            self.app.editor.undo()
            self.assertEqual(self.app.editor.toPlainText(), text)

    def test_ctrl_j_matches_enter_and_custom_return_binding_takes_precedence(self):
        editor = self.app.editor
        self.buffer(editor, "    value")
        QTest.keyClick(editor, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.toPlainText(), "    value\n    ")
        self.app.command("custom-return")(lambda app: app.editor.insertPlainText("CUSTOM"))
        self.app.bind("Return", "custom-return")
        self.buffer(editor, "    value")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(editor.toPlainText(), "    valueCUSTOM")

    def test_other_languages_readonly_and_modified_enter_keep_their_behavior(self):
        editor = self.app.editor
        self.buffer(editor, "    value")
        editor.setReadOnly(True)
        try:
            QTest.keyClick(editor, Qt.Key.Key_Return)
            self.assertEqual(editor.toPlainText(), "    value")
        finally:
            editor.setReadOnly(False)
        org = self.directory / "notes.org"
        org.write_text("    plain", encoding="utf-8")
        self.app.open_document(org, check_unsaved=False)
        editor = self.app.editor
        self.focus(editor)
        Text(editor).select(9, 9)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(editor.toPlainText(), "    plain\n")
        for name in ("theme.toml", "custom.qss"):
            field = self.dialog(name)
            self.buffer(field, "    value")
            QTest.keyClick(field, Qt.Key.Key_Return)
            self.assertEqual(field.toPlainText(), "    value\n")
        self.app.show_console()
        field = self.app.console.input
        self.buffer(field, "    # comment")
        QTest.keyClick(field, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(field.toPlainText(), "    # comment\n    # ")
        self.buffer(field, "value = 1")
        with patch.object(self.app.console.interpreter, "runsource", return_value=False) as run:
            QTest.keyClick(field, Qt.Key.Key_Return)
            run.assert_not_called()
            QTest.keyClick(field, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            run.assert_called_once_with("value = 1\n", symbol="exec")

    def test_python_split_read_dirty_undo_and_bom_crlf_saving(self):
        self.app.buffers.close()
        path = self.directory / "script.py"
        raw = b"\xef\xbb\xbfdef greet():\r\n    value = 1"
        path.write_bytes(raw)
        self.app.open_document(path, check_unsaved=False)
        self.app.set_mode("split")
        editor = self.app.editor
        Text(editor).select(len(editor.toPlainText()), len(editor.toPlainText()))
        self.focus(editor)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.refresh_document()
        self.events()
        self.assertTrue(self.app.document.dirty)
        self.assertEqual(self.app.preview.toPlainText(), "def greet():\n    value = 1\n    ")
        self.assertEqual(path.read_bytes(), raw)
        editor.undo()
        self.app.refresh_document()
        self.assertFalse(self.app.document.dirty)
        editor.redo()
        self.app.refresh_document()
        self.assertTrue(self.app.save_document())
        self.assertEqual(path.read_bytes(), raw + b"\r\n    ")


if __name__ == "__main__":
    unittest.main()
