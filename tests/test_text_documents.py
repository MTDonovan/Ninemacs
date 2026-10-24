"""Extension-independent text buffers, finder completion and lossless saves."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QUrl, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from ninemacs.app import Ninemacs
from ninemacs.core import Document
from ninemacs.editing import Text


class TextDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.resize(1200, 800); self.app.show()
        self.source = '* TODO Literal\n# A comment stays visible\n- [ ] A task\n-----\n<html> & ~code~ café 🐈\n'

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def file(self, name, text=None):
        path = self.directory / name
        path.write_text(self.source if text is None else text, encoding="utf-8")
        return path

    def test_finder_lists_and_completes_all_extensions_dotfiles_and_extensionless_names(self):
        names = ["notes.txt", "README", ".env", "page.md", "data.json", "config.toml",
                 "style.qss", "script.js", "Café notes.log", "unknown.xyz"]
        for name in names:
            self.file(name)
        finder = self.app.file_finder
        finder.start(); finder.base = self.directory; finder.input.setText("")
        _, candidates = finder.candidates()
        self.assertTrue(set(names).issubset(candidates))
        finder.complete(); finder.complete(); self.events()
        self.assertEqual(finder.count.text(), f"{len(candidates)} possible completions:")
        finder.input.setText("Caf"); finder.complete()
        self.assertEqual(finder.input.text(), "Café notes.log")
        QTest.keyClick(finder.input, Qt.Key.Key_Return); self.events()
        self.assertEqual(self.app.document.path, self.directory / "Café notes.log")
        self.assertEqual(self.app.editor.editor_language, "text")
        self.assertTrue(self.app.editor.hasFocus())
        self.assertFalse(finder.isVisible())

    def test_other_text_types_open_in_write_with_literal_read_view_and_no_org_styling(self):
        for name in ("notes.txt", "README", ".gitignore", "page.md", "data.json", "settings.ini"):
            with self.subTest(name=name):
                self.app.open_document(self.file(name)); self.events()
                self.assertEqual(self.app.editor.editor_language, "text")
                self.assertEqual(self.app.mode, "source")
                self.assertEqual(self.app.editor.toPlainText(), self.source)
                self.assertEqual(self.app.outline.topLevelItemCount(), 0)
                self.assertFalse(self.app.editor.horizontal_rules)
                self.assertFalse(self.app.editor.document().firstBlock().layout().formats())
                self.assertFalse(hasattr(self.app.editor, "code_highlighter"))
                self.app.set_mode("read"); self.events()
                self.assertEqual(self.app.preview.toPlainText(), self.source)
                self.assertEqual(self.app.preview.font().family(), self.app.editor.font().family())
                self.assertTrue(self.app.preview.isReadOnly())
                self.assertFalse(self.app.preview.gutter.isVisible())
                self.assertFalse(self.app.document.dirty)

    def test_find_file_creates_arbitrary_names_and_recursively_saves_parent_directories(self):
        for name in ("new.txt", "LICENSE", "nested/deeper/file.custom"):
            path = self.directory / name
            finder = self.app.file_finder
            finder.start(); finder.input.setText(str(path)); finder.submit(); self.events()
            self.assertEqual(self.app.document.path, path)
            self.assertFalse(path.exists())
            self.assertEqual(self.app.editor.editor_language, "text")
            self.assertEqual(self.app.editor.toPlainText(), "")
            self.assertEqual(self.app.mode, "source")
            Text(self.app.editor).replace(0, 0, self.source)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(self.app.save_document())
            self.assertEqual(path.read_bytes(), self.source.encode("utf-8"))
            self.assertFalse(self.app.document.dirty)

    def test_browse_file_links_and_save_as_switch_org_python_and_text_safely(self):
        original = self.file("literal # Café.txt")
        # Exercise Windows newlines on every platform; Save As preserves them.
        original.write_bytes(self.source.replace("\n", "\r\n").encode("utf-8"))
        original_bytes = original.read_bytes()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(original), "")) as dialog:
            self.app.open_dialog()
        self.assertTrue(dialog.call_args.args[3].startswith("All files (*)"))
        buffer = self.app.buffers.current
        for name, language in (("converted.py", "python"), ("converted.org", "org"), ("converted.txt", "text")):
            target = self.directory / name
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                self.assertTrue(self.app.save_document(save_as=True))
            self.events()
            self.assertIs(self.app.buffers.current, buffer)
            self.assertEqual(self.app.editor.editor_language, language)
            self.assertEqual(target.read_bytes(), original_bytes)
            self.assertEqual(bool(self.app.outline.topLevelItemCount()), language == "org")
        self.assertIsNone(self.app.read_python_highlighter.document())
        self.assertFalse(self.app.main_python_highlighter.timer.isActive())
        self.assertFalse(self.app.editor.document().firstBlock().layout().formats())
        self.app.handle_link(QUrl.fromLocalFile(str(original)))
        self.assertEqual(self.app.document.path, original)
        self.assertEqual(self.app.editor.editor_language, "text")

    def test_plain_text_tabs_region_undo_and_org_commands_do_not_add_markup(self):
        self.app.open_document(self.file("sample.conf", "    value\n")); self.events()
        editor = self.app.editor
        self.assertEqual(editor.tab_width, 4)
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.assertEqual(editor.toPlainText(), "        value\n")
        editor.undo(); self.assertEqual(editor.toPlainText(), "    value\n")
        self.app.configure_tabs("text", width=2)
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.assertTrue(editor.toPlainText().startswith("      value"))
        editor.undo()
        self.app.toggle_checkbox(); self.app.meta_return(todo=True)
        self.assertEqual(editor.toPlainText(), "    value\n")
        Text(editor).select(9, 9); self.app.meta_return()
        self.assertEqual(editor.toPlainText(), "    value\n\n")
        editor.undo(); self.assertEqual(editor.toPlainText(), "    value\n")
        Text(editor).select(4, 9)
        self.app.theme.load("monokai"); self.app.apply_theme(); self.events()
        self.assertEqual(Text(editor).selection, (4, 9))
        self.assertEqual(editor.toPlainText(), "    value\n")

    def test_utf_boms_noop_and_edited_saves_preserve_encoding_and_newlines(self):
        value = "Café 🐈\r\nSecond line\n"
        formats = (("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"),
                   ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"),
                   ("utf-32-le", b"\xff\xfe\x00\x00"), ("utf-32-be", b"\x00\x00\xfe\xff"))
        for codec, marker in formats:
            with self.subTest(codec=codec, marker=marker):
                path = self.directory / "encoded.txt"
                raw = marker + value.encode(codec); path.write_bytes(raw)
                document = Document(); document.load(path)
                self.assertEqual(document.text, value.replace("\r\n", "\n"))
                self.assertEqual(document.encoding, codec)
                document.save(); self.assertEqual(path.read_bytes(), raw)
                document.text = document.text.replace("Second", "Changed")
                document.save()
                expected = document.text.replace("\n", document.newline).encode(codec)
                self.assertEqual(path.read_bytes(), marker + expected)
        self.app.open_document(path); self.events()
        self.assertIn("UTF-32-BE", self.app.cursor_status.text())
        self.assertEqual(self.app.editor.toPlainText(), document.text)

    def test_binary_and_invalid_unicode_opening_preserves_active_buffer_and_reports_errors(self):
        self.app.open_document(self.file("good.txt")); self.events()
        current = self.app.buffers.current
        for data in (b"\x00\x01binary", b"\x89PNG\r\n\x1a\n", b"invalid \xff text"):
            path = self.directory / "bad.bin"; path.write_bytes(data)
            with self.assertRaises(UnicodeError):
                self.app.open_document(path)
            self.assertIs(self.app.buffers.current, current)
            self.assertEqual(self.app.editor.toPlainText(), self.source)
            finder = self.app.file_finder
            finder.start(); finder.input.setText(str(path)); finder.submit()
            self.assertTrue(finder.isVisible()); self.assertTrue(finder.feedback.text())
            finder.dismiss()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), patch.object(self.app, "error") as error:
                self.app.open_dialog()
            error.assert_called_once()
            self.assertIs(self.app.buffers.current, current)

    def test_split_read_scroll_and_non_org_layout_preserve_literal_text(self):
        source = "\n".join(f"Line {number} " + "text " * 15 for number in range(100))
        self.app.set_novelist_mode("write", True)
        self.app.set_novelist_mode("read", True)
        self.app.open_document(self.file("long.log", source))
        self.app.set_mode("split"); self.events()
        self.assertGreater(self.app.editor.viewportMargins().right(), 0)
        self.assertGreater(self.app.preview.viewportMargins().right(), 0)
        self.app.preview.verticalScrollBar().setValue(self.app.preview.verticalScrollBar().maximum())
        self.events()
        self.assertGreater(self.app.editor.verticalScrollBar().value(), 0)
        self.assertEqual(self.app.preview.toPlainText(), source)
        self.assertEqual(len(self.app.preview.source_map), 100)
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.app.editor.document().isUndoAvailable())
