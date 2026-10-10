"""Comment hotkeys and disk-free Find file buffers, including save conflicts."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from orgmachine.app import OrgMachine
from orgmachine.config_dialog import ConfigDialog
from orgmachine.editing import Text


class CommentAndNewFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.app = OrgMachine(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show(); self.app.activateWindow(); self.app.set_mode("source")
        self.dialogs = []
        self.events()

    def events(self):
        for _ in range(5): self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def source(self, text, anchor=0, point=None):
        self.app.set_buffer(text)
        self.app.editor.setFocus(); Text(self.app.editor).select(anchor, anchor if point is None else point)
        self.events()
        return self.app.editor

    def comment(self, widget):
        QTest.keyClick(widget, Qt.Key.Key_Semicolon, Qt.KeyboardModifier.AltModifier)
        self.events()

    def finder(self, name):
        self.app.document.saved_text = self.app.document.text
        finder = self.app.file_finder; finder.start(); finder.base = self.directory
        finder.input.setText(name)
        return finder

    def test_comment_org_current_line_preserves_unicode_caret_and_one_undo(self):
        text = "* Heading\n  Café 🐈 note\nNext\n"
        point = text.index("note") + 2
        widget = self.source(text, point)
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), text.replace("Café", "# Café"))
        self.assertEqual(Text(widget).position, point + 2)
        self.assertEqual(self.app.document.text, widget.toPlainText())
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), text)
        self.assertEqual(Text(widget).position, point)
        widget.undo(); self.assertEqual(widget.toPlainText(), text.replace("Café", "# Café"))
        widget.undo(); self.assertEqual(widget.toPlainText(), text)

    def test_comment_region_excludes_endpoint_line_and_preserves_reverse_selection(self):
        text = "Before\n  Alpha 🐈\n\tBeta\nAfter"
        first, end = text.index("Alpha"), text.index("After")
        widget = self.source(text, end, first)
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), "Before\n  # Alpha 🐈\n\t# Beta\nAfter")
        self.assertGreater(Text(widget).anchor, Text(widget).position)
        self.assertEqual(Text(widget).anchor, end + 4)
        self.comment(widget); self.assertEqual(widget.toPlainText(), text)
        self.assertEqual((Text(widget).anchor, Text(widget).position), (end, first))

    def test_mixed_region_comments_every_nonblank_line_without_losing_existing_hash(self):
        text = "# Already\n\n  New\n"
        widget = self.source(text, 0, len(text))
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), "# # Already\n\n  # New\n")
        self.comment(widget); self.assertEqual(widget.toPlainText(), text)

    def test_org_keywords_and_source_block_delimiters_can_be_commented_and_restored(self):
        text = "#+TITLE: Notes\n#+BEGIN_SRC python\nprint(1)\n#+END_SRC"
        widget = self.source(text, 0, len(text))
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), "\n".join("# " + line for line in text.split("\n")))
        self.comment(widget); self.assertEqual(widget.toPlainText(), text)

    def test_comment_empty_current_line_at_eof_and_undo(self):
        widget = self.source("Text\n  ", 7)
        self.comment(widget); self.assertEqual(widget.toPlainText(), "Text\n  # ")
        self.assertEqual(Text(widget).position, 9)
        self.comment(widget); self.assertEqual(widget.toPlainText(), "Text\n  ")
        widget.undo(); self.assertEqual(widget.toPlainText(), "Text\n  # ")

    def test_python_main_editor_comment_uses_code_indentation(self):
        path = self.directory / "code.py"
        path.write_text("def greet():\n    print('🐈')\n", encoding="utf-8")
        self.app.open_document(path, check_unsaved=False)
        widget = self.app.editor; Text(widget).select(20, 20); widget.setFocus()
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), "def greet():\n    # print('🐈')\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "def greet():\n    print('🐈')\n")
        self.comment(widget); self.assertEqual(widget.toPlainText(), path.read_text(encoding="utf-8"))

    def test_dialog_comments_use_hash_or_qss_wrappers_and_one_undo(self):
        main = self.app.editor.toPlainText()
        for filename, expected in (("init.py", "  # value = 1\n\t# other = 2"),
                                   ("theme.toml", "  # value = 1\n\t# other = 2"),
                                   ("custom.qss", "  /* value = 1 */\n\t/* other = 2 */")):
            dialog = ConfigDialog(self.app, filename); self.dialogs.append(dialog)
            dialog.show(); dialog.editor.setFocus(); self.events()
            widget = dialog.editor; text = "  value = 1\n\tother = 2"
            widget.setPlainText(text); Text(widget).select(0, len(text))
            self.comment(widget); self.assertEqual(widget.toPlainText(), expected)
            self.comment(widget); self.assertEqual(widget.toPlainText(), text)
            widget.undo(); self.assertEqual(widget.toPlainText(), expected)
            widget.undo(); self.assertEqual(widget.toPlainText(), text)
            dialog.hide()
        self.assertEqual(self.app.editor.toPlainText(), main)

    def test_live_python_comments_without_executing_input(self):
        self.app.show_console(); self.events()
        widget = self.app.console.input
        widget.setPlainText("raise RuntimeError('never execute')")
        widget.setFocus(); self.comment(widget)
        self.assertEqual(widget.toPlainText(), "# raise RuntimeError('never execute')")
        self.comment(widget)
        self.assertEqual(widget.toPlainText(), "raise RuntimeError('never execute')")
        self.app.console.close()

    def test_custom_alt_semicolon_binding_overrides_default(self):
        widget = self.source("Body")
        called = []
        self.app.commands.register("custom-comment", lambda app: called.append(app))
        self.app.bind("Alt+;", "custom-comment")
        self.comment(widget)
        self.assertEqual(called, [self.app])
        self.assertEqual(widget.toPlainText(), "Body")

    def test_comment_is_inert_in_read_view_and_file_path_input(self):
        self.app.set_mode("read"); self.events()
        before = self.app.preview.toPlainText()
        self.comment(self.app.preview); self.assertEqual(self.app.preview.toPlainText(), before)
        finder = self.finder("notes.org")
        self.comment(finder.input); self.assertEqual(finder.input.text(), "notes.org")

    def test_find_new_org_opens_empty_write_buffer_without_creating_file_and_saves(self):
        self.app.set_mode("read")
        finder = self.finder("Café 🐈 new.org"); path = self.directory / finder.input.text()
        QTest.keyClick(finder.input, Qt.Key.Key_Return); self.events()
        self.assertEqual(self.app.document.path, path)
        self.assertFalse(path.exists()); self.assertEqual(self.app.editor.toPlainText(), "")
        self.assertEqual(self.app.mode, "source"); self.assertTrue(self.app.editor.hasFocus())
        self.assertFalse(finder.isVisible()); self.assertIn(path.name, self.app.windowTitle())
        self.assertFalse(self.app.document.dirty)
        QTest.keyClicks(self.app.editor, "* New")
        self.assertTrue(self.app.document.dirty)
        with patch.object(QFileDialog, "getSaveFileName") as save_dialog:
            self.assertTrue(self.app.save_document())
        save_dialog.assert_not_called()
        self.assertEqual(path.read_text(encoding="utf-8"), "* New")
        self.assertFalse(self.app.document.dirty)

    def test_find_new_python_uses_highlighting_tabs_empty_outline_and_future_directory(self):
        finder = self.finder("future.PY"); finder.submit(); self.events()
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertEqual(self.app.editor.tab_width, 4)
        self.assertEqual(self.app.highlighter.language, "python")
        self.assertEqual(self.app.outline.topLevelItemCount(), 0)
        self.assertFalse(self.app.document.path.exists())
        finder.start(); self.assertEqual(finder.base, self.directory)

    def test_find_new_preserves_dirty_buffer_without_a_save_prompt(self):
        text = "* Unsaved\n"
        self.source(text, 2, 6)
        finder = self.app.file_finder; finder.start(); finder.base = self.directory
        finder.input.setText("new.org")
        before = (self.app.document, Text(self.app.editor).anchor, Text(self.app.editor).position)
        old_buffer = self.app.buffers.current
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as question:
            finder.submit()
            question.assert_not_called()
        self.assertFalse(finder.isVisible())
        self.assertEqual(self.app.document.path.name, "new.org")
        self.app.buffers.activate(old_buffer)
        self.assertEqual((self.app.document, Text(self.app.editor).anchor, Text(self.app.editor).position), before)
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.assertTrue(self.app.editor.hasFocus())
        self.assertFalse((self.directory / "new.org").exists())

    def test_new_buffer_save_detects_external_creation(self):
        finder = self.finder("new.py"); finder.submit()
        path = self.app.document.path
        Text(self.app.editor).replace(0, 0, "local = 1\n")
        path.write_text("external = 2\n", encoding="utf-8")
        with patch.object(self.app, "error") as error:
            self.assertFalse(self.app.save_document())
        self.assertIn("changed on disk", error.call_args.args[1])
        self.assertEqual(path.read_text(encoding="utf-8"), "external = 2\n")
        self.assertEqual(self.app.editor.toPlainText(), "local = 1\n")

    def test_finder_still_opens_existing_files_and_navigates_directories(self):
        folder = self.directory / "folder"; folder.mkdir()
        path = folder / "old.org"; path.write_text("* Existing\n", encoding="utf-8")
        finder = self.finder("folder"); finder.submit()
        self.assertTrue(finder.isVisible()); self.assertEqual(finder.input.text(), str(folder) + os.sep)
        finder.input.setText(str(path)); finder.submit()
        self.assertEqual(self.app.editor.toPlainText(), "* Existing\n")
        self.assertEqual(self.app.document.disk_bytes, path.read_bytes())

    def test_open_document_missing_file_still_errors_without_explicit_create(self):
        before = self.app.document
        with self.assertRaises(FileNotFoundError):
            self.app.open_document(self.directory / "missing.org")
        self.assertIs(self.app.document, before)


if __name__ == "__main__":
    unittest.main()
