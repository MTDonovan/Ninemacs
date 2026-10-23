"""Built-in literal region replacement, palette targeting and safe prompting."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit
from ninemacs.app import Ninemacs, Palette
from ninemacs.config_dialog import ConfigDialog
from ninemacs.dialog_actions import replacement_prompt
from ninemacs.editing import Text


class ReplaceStringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.set_mode("source")
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app, "console"):
            self.app.console.close()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def select(self, text, anchor, point, widget=None):
        widget = widget or self.app.editor
        if widget is self.app.editor:
            self.app.set_buffer(text)
        else:
            widget.setPlainText(text)
        Text(widget).select(anchor, point)
        self.app.editing.marks[widget] = True
        self.app.editing.command_widget = widget
        return Text(widget)

    def replace(self, old, new):
        with patch("ninemacs.dialog_actions.replacement_prompt", side_effect=[(old, True), (new, True)]):
            self.app.execute("replace-string")

    def test_builtin_available_in_safe_mode_and_survives_reload_and_custom_binding(self):
        self.assertIn("replace-string", self.app.base_commands)
        Path(self.temp.name, "init.py").write_text('app.bind("Ctrl+Alt+H", "replace-string")\n', encoding="utf-8")
        self.assertTrue(self.app.reload_config(False))
        self.assertEqual(self.app.bindings["Ctrl+Alt+H"], "replace-string")
        self.app.safe_mode = True
        self.assertTrue(self.app.reload_config(False))
        self.assertIn("replace-string", self.app.commands.items)

    def test_reversed_unicode_region_limits_replacement_and_has_one_undo_and_saved_mark(self):
        original = "cat outside\n🐈 cat cat\ncat outside"
        source = self.select(original, 21, 12)
        with patch.object(self.app, "message") as message:
            self.replace("cat", "doggy")
        self.assertEqual(source.value, "cat outside\n🐈 doggy doggy\ncat outside")
        self.assertEqual((source.anchor, source.position), (25, 25))
        self.assertNotIn(self.app.editor, self.app.editing.marks)
        self.assertEqual(message.call_args.args[0], "Replaced 2 occurrences")
        self.app.editing.exchange_point_and_mark(self.app.editor)
        self.assertEqual(source.selection, (12, 25))
        self.app.editor.undo()
        self.assertEqual(source.value, original)
        self.app.editor.redo()
        self.assertEqual(source.value, "cat outside\n🐈 doggy doggy\ncat outside")

    def test_literal_case_sensitive_nonoverlapping_matches_deletion_and_partial_words(self):
        for original, old, new, expected in [
            ("Cat cat c.t c.t", "c.t", "", "Cat cat  "),
            ("Cat cat catapult", "cat", "dog", "Cat dog dogapult"),
            ("aaa", "aa", "x", "xa"),
            ("one\ntwo\none\ntwo", "one\ntwo", "🐈", "🐈\n🐈"),
        ]:
            with self.subTest(old=old):
                source = self.select(original, 0, len(original))
                self.replace(old, new)
                self.assertEqual(source.value, expected)
                self.app.editor.undo()
                self.assertEqual(source.value, original)

    def test_cancel_empty_search_no_matches_and_identical_replacement_preserve_region(self):
        for answers in [[("", False)], [("cat", True), ("", False)], [("", True)],
                        [("CAT", True), ("X", True)], [("cat", True), ("cat", True)]]:
            with self.subTest(answers=answers):
                source = self.select("cat cat", 7, 0)
                with patch("ninemacs.dialog_actions.replacement_prompt", side_effect=answers):
                    self.app.execute("replace-string")
                self.assertEqual(source.value, "cat cat")
                self.assertEqual((source.anchor, source.position), (7, 0))
                self.assertTrue(self.app.editing.marks.get(self.app.editor))
                self.assertFalse(self.app.editor.document().isUndoAvailable())

    def test_no_region_read_only_and_read_mode_do_not_prompt_or_edit(self):
        self.select("cat cat", 1, 1)
        with patch("ninemacs.dialog_actions.replacement_prompt") as prompt:
            self.app.execute("replace-string")
            prompt.assert_not_called()
        self.select("cat cat", 0, 7)
        self.app.editor.setReadOnly(True)
        with patch("ninemacs.dialog_actions.replacement_prompt") as prompt:
            self.app.execute("replace-string")
            prompt.assert_not_called()
        self.app.editor.setReadOnly(False)
        self.app.set_mode("read")
        with patch("ninemacs.dialog_actions.replacement_prompt") as prompt:
            self.app.execute("replace-string")
            prompt.assert_not_called()
        self.assertEqual(self.app.editor.toPlainText(), "cat cat")

    def test_palette_targets_original_editor_and_restores_focus_after_prompts(self):
        self.app.show()
        self.app.activateWindow()
        self.app.editor.setFocus()
        self.qt.processEvents()
        source = self.select("cat outside\ncat cat", 12, 19)
        self.app.editing.command_widget = None
        palette = Palette(self.app)
        palette.query.setText("replace-string")
        self.assertEqual(palette.results.count(), 1)
        QTimer.singleShot(0, palette.run)
        with patch("ninemacs.dialog_actions.replacement_prompt", side_effect=[("cat", True), ("dog", True)]):
            palette.exec()
            self.qt.processEvents()
        self.assertEqual(source.value, "cat outside\ndog dog")
        self.assertIsNone(self.app.editing.command_widget)
        self.assertTrue(self.app.editor.hasFocus())
        palette.deleteLater()

    def test_shared_config_and_live_python_editors_use_the_origin_selection(self):
        fields = []
        for filename in ("init.py", "theme.toml", "custom.qss"):
            dialog = ConfigDialog(self.app, filename)
            self.dialogs.append(dialog)
            fields.append(dialog.editor)
        self.app.show_console()
        fields.append(self.app.console.input)
        original = self.app.editor.toPlainText()
        for widget in fields:
            source = self.select("cat cat", 0, 7, widget)
            self.replace("cat", "dog")
            self.assertEqual(source.value, "dog dog")
            self.assertNotIn(widget, self.app.editing.marks)
            widget.undo()
            self.assertEqual(source.value, "cat cat")
        self.assertEqual(self.app.editor.toPlainText(), original)

    def test_changed_buffer_during_prompts_is_not_overwritten(self):
        self.select("cat cat", 0, 7)
        def prompt(parent, label):
            if label == "Replace:":
                return "cat", True
            self.app.set_buffer("New buffer content")
            return "dog", True
        with patch("ninemacs.dialog_actions.replacement_prompt", side_effect=prompt), patch.object(self.app, "message") as message:
            self.app.execute("replace-string")
        self.assertEqual(self.app.editor.toPlainText(), "New buffer content")
        self.assertIn("changed while prompting", message.call_args.args[0])

    def test_real_prompt_disables_pairing_and_accepts_literal_brackets(self):
        errors = []
        def answer():
            try:
                dialog = self.qt.activeModalWidget()
                self.assertIsInstance(dialog, QInputDialog)
                field = dialog.findChild(QLineEdit)
                self.assertTrue(field.property("orgmachine_no_pairs"))
                QTest.keyClicks(field, "([{")
                self.assertEqual(field.text(), "([{")
                dialog.accept()
            except Exception as error:
                errors.append(error)
                self.qt.activeModalWidget().reject()
        QTimer.singleShot(0, answer)
        self.assertEqual(replacement_prompt(self.app, "Replace:"), ("([{", True))
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
