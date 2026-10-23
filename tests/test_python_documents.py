"""Python documents in Find file, Write/Read, editing and byte-safe saving."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path, PureWindowsPath
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class PythonDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus(); self.events()

    def events(self):
        for _ in range(10): self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def file(self, name="script.py", text="def greet(name):\n    return f'Hello {name} 🐈'\n"):
        path = self.directory / name
        path.write_text(text, encoding="utf-8")
        return path

    def open(self, path):
        self.assertTrue(self.app.open_document(path, check_unsaved=False)); self.events()

    def test_find_file_completes_python_org_other_files_and_directories(self):
        self.file("notes.org", "* Notes\n"); self.file("script.py"); self.file("UPPER.PY")
        self.file("ignored.txt", "ignore"); (self.directory / "folder").mkdir()
        finder = self.app.file_finder; finder.start(); finder.base = self.directory
        finder.input.setText("")
        _, candidates = finder.candidates()
        self.assertEqual(candidates, ['config' + os.sep, 'folder' + os.sep, 'ignored.txt', 'notes.org', 'script.py', 'UPPER.PY'])
        finder.complete(); finder.complete(); self.events()
        self.assertEqual(finder.count.text(), "6 possible completions:")
        finder.choose_completion("script.py"); self.events()
        self.assertEqual(self.app.document.path.name, "script.py")
        self.assertFalse(finder.isVisible()); self.assertTrue(self.app.editor.hasFocus())
        finder.start(); self.assertEqual(finder.base, self.directory)

    def test_open_python_uses_write_highlighting_tabs_and_empty_org_outline(self):
        path = self.file(); self.open(path)
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertEqual(self.app.mode, "source"); self.assertFalse(self.app.preview.isVisible())
        self.assertEqual(self.app.editor.tab_width, 4)
        self.assertEqual(self.app.outline.topLevelItemCount(), 0)
        self.assertEqual(self.app.parser.headings, [])
        self.assertEqual(self.app.highlighter.language, "python")
        fmt = self.app.editor.document().firstBlock().layout().formats()
        self.assertTrue(any(item.start == 0 and item.format.fontWeight() > 400 for item in fmt))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Tab)
        self.assertTrue(self.app.editor.toPlainText().startswith("    def"))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), path.read_text(encoding="utf-8"))
        self.app.configure_tabs("python", width=2)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Tab)
        self.assertTrue(self.app.editor.toPlainText().startswith("  def"))

    def test_python_read_shows_exact_literal_source_highlighted_and_cannot_edit(self):
        source = 'text = """\n* TODO Literal heading\n- [ ] [/] Literal item\n#+TITLE: Literal\n<html> & ~code~\n"""\n\tprint(text)\n'
        self.open(self.file(text=source)); self.app.set_mode("read"); self.events()
        self.assertEqual(self.app.preview.toPlainText(), source)
        self.assertTrue(self.app.preview.isReadOnly()); self.assertFalse(self.app.preview.gutter.isVisible())
        self.assertEqual(len(self.app.preview.source_map), len(source.split("\n")))
        self.assertEqual(self.app.preview.font().family(), self.app.editor.font().family())
        self.assertTrue(self.app.preview.document().firstBlock().layout().formats())
        QTest.keyClicks(self.app.preview, "do not insert")
        self.assertEqual(self.app.preview.toPlainText(), source)
        self.assertEqual(self.app.editor.toPlainText(), source)
        self.assertFalse(self.app.document.dirty)

    def test_python_edits_update_read_and_theme_fonts_and_config_preserve_language(self):
        self.open(self.file()); self.app.set_mode("split")
        Text(self.app.editor).replace(0, 3, "class"); self.app.refresh_document(); self.events()
        self.assertEqual(self.app.preview.toPlainText(), self.app.editor.toPlainText())
        self.app.theme.load("monokai"); self.app.apply_theme(); self.events()
        self.assertEqual(self.app.preview.toPlainText(), self.app.document.text)
        self.assertEqual(self.app.editor.code_highlighter.language, "python")
        self.assertTrue(self.app.reload_config(show_message=False)); self.events()
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertEqual(self.app.mode, "split")

    def test_switch_python_org_python_restores_org_views_and_controls_without_stale_highlighters(self):
        org = self.file("notes.org", "* TODO Notes\n- [ ] Item\n")
        python = self.file()
        self.open(org); self.app.set_mode("read")
        self.open(python); self.app.set_mode("split")
        self.open(org)
        self.assertEqual(self.app.mode, "read")
        self.assertEqual(self.app.editor.editor_language, "org")
        self.assertEqual(self.app.editor.tab_width, 2)
        self.assertFalse(hasattr(self.app.editor, "code_highlighter"))
        self.assertEqual(self.app.outline.topLevelItemCount(), 1)
        self.assertIn("Notes", self.app.preview.toPlainText())
        self.app.set_mode("source"); self.app.toggle_checkbox(1)
        self.assertIn("[X]", self.app.editor.toPlainText())
        self.open(python)
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertEqual(self.app.preview.toPlainText(), python.read_text(encoding="utf-8"))
        self.app.set_mode("read"); self.open(python)
        self.assertEqual(self.app.mode, "read")

    def test_org_list_heading_and_markup_keys_do_not_rewrite_python_literals(self):
        source = 'text = """\n* TODO Literal\n- [ ] [/] List\n  - [ ] Child\n"""\n'
        self.open(self.file(text=source))
        point = source.index('List'); Text(self.app.editor).select(point, point)
        for key, modifier in ((Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier), (Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier), (Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)):
            QTest.keyClick(self.app.editor, key, modifier)
            self.assertEqual(self.app.editor.toPlainText(), source)
        for command in ('org-check', 'org-update-checkbox-counts', 'org-move-item-down', 'org-insert-todo-heading', 'org-fold', 'org-todo'):
            self.app.execute(command); self.assertEqual(self.app.editor.toPlainText(), source)
        Text(self.app.editor).select(point, point + 4); QTest.keyClicks(self.app.editor, '~')
        self.assertEqual(self.app.editor.toPlainText(), source[:point] + '~' + source[point + 4:])

    def test_python_comment_keys_navigation_and_delimiters_use_code_rules(self):
        source = '# first comment\n# second comment\n\nx = "("\ny = (1 + 2)\n'
        self.open(self.file(text=source)); Text(self.app.editor).select(7, 7)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        self.assertIn('\n# ', self.app.editor.toPlainText())
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), source)
        opening = source.index('(1'); Text(self.app.editor).select(opening, opening)
        self.assertEqual(self.app.editor.match_positions, (opening, source.index(')', opening)))
        inside = source.index('"("') + 1; Text(self.app.editor).select(inside, inside)
        self.assertEqual(self.app.editor.match_positions, ())
        Text(self.app.editor).select(0, 0)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(Text(self.app.editor).position, source.index('x ='))

    def test_python_split_scroll_sync_and_read_scroll_past_bottom_preserve_source(self):
        source = '\n'.join(f'value_{i} = "🐈"' for i in range(100))
        self.open(self.file(text=source)); self.app.set_mode('split'); self.events()
        Text(self.app.editor).select(3, 11); before = (Text(self.app.editor).anchor, Text(self.app.editor).position)
        self.app.editor.verticalScrollBar().setValue(self.app.editor.verticalScrollBar().maximum() // 2); self.events()
        self.assertGreater(self.app.preview.verticalScrollBar().value(), 0)
        self.app.preview.verticalScrollBar().setValue(self.app.preview.verticalScrollBar().maximum()); self.events()
        self.assertEqual(self.app.editor.verticalScrollBar().value(), self.app.editor.verticalScrollBar().maximum())
        self.assertEqual((Text(self.app.editor).anchor, Text(self.app.editor).position), before)
        self.app.set_mode('read'); self.app.preview.update_scroll_padding()
        self.app.preview.verticalScrollBar().setValue(self.app.preview.verticalScrollBar().maximum()); self.events()
        rect = self.app.preview.document().documentLayout().blockBoundingRect(self.app.preview.document().lastBlock())
        self.assertAlmostEqual(rect.top() - self.app.preview.verticalScrollBar().value(), self.app.preview.document().documentMargin(), delta=3)
        self.assertEqual(self.app.document.text, source)

    def test_python_save_preserves_bom_crlf_noop_bytes_and_edited_newlines(self):
        path = self.directory / 'script.py'
        raw = b'\xef\xbb\xbf# comment\r\nx = 1\r\n'
        path.write_bytes(raw); self.open(path)
        self.assertTrue(self.app.save_document()); self.assertEqual(path.read_bytes(), raw)
        point = self.app.editor.toPlainText().index('1'); Text(self.app.editor).replace(point, point + 1, '2')
        self.assertTrue(self.app.save_document()); self.assertEqual(path.read_bytes(), raw.replace(b'1', b'2'))

    def test_python_open_does_not_execute_code_and_save_conflicts_are_preserved(self):
        sentinel = self.directory / 'executed.txt'
        path = self.file(text=f'from pathlib import Path\nPath({str(sentinel)!r}).write_text("executed")\n')
        self.open(path); self.app.set_mode('read'); self.events()
        self.assertFalse(sentinel.exists())
        path.write_text('# changed externally\n', encoding="utf-8")
        Text(self.app.editor).replace(0, 0, '# local\n')
        with patch.object(self.app, 'error') as error:
            self.assertFalse(self.app.save_document())
        self.assertIn('changed on disk', error.call_args.args[1])
        self.assertEqual(path.read_text(encoding="utf-8"), '# changed externally\n')

    def test_browse_save_as_and_file_links_accept_python_and_switch_saved_type(self):
        path = self.file()
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')) as browse:
            self.app.open_dialog()
        self.assertIn('*.py', browse.call_args.args[3])
        target = self.directory / 'copy.py'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')) as save:
            self.assertTrue(self.app.save_document(save_as=True))
        self.assertIn('Python files', save.call_args.args[3])
        self.assertEqual(target.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))
        self.app.handle_link(QUrl.fromLocalFile(str(path)))
        self.assertEqual(self.app.document.path, path)
        org = self.file('copy.org', '* Copied\n')
        self.open(org)
        target = self.directory / 'converted.py'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(self.app.save_document(save_as=True))
        self.assertEqual(self.app.editor.editor_language, 'python')

    def test_file_urls_open_percent_hash_spaces_and_unicode_filenames(self):
        for extension, source in ((".py", "value = 'café 🐈'\n"), (".org", "* Café 🐈\n")):
            path = self.file("literal%20 # Café 🐈" + extension, source)
            url = QUrl.fromLocalFile(str(path))
            self.assertIn("%25", url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
            self.assertIn("%23", url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
            self.app.handle_link(url)
            self.assertEqual(self.app.document.path, path)
            self.assertEqual(self.app.editor.toPlainText(), source)

    def test_relative_file_urls_and_plain_url_paths_resolve_from_current_document(self):
        base = self.file('base.org', '* Base\n'); self.open(base)
        folder = self.directory / 'sub folder'; folder.mkdir()
        path = folder / 'café%20 #.py'; path.write_text('value = 1\n', encoding='utf-8')
        self.app.handle_link(QUrl.fromLocalFile('sub folder/café%20 #.py'))
        self.assertEqual(self.app.document.path, path)
        self.open(base)
        url = QUrl.fromLocalFile('sub folder/café%20 #.py')
        url.setScheme('')
        self.app.handle_link(url)
        self.assertEqual(self.app.document.path, path)

    def test_legacy_windows_file_url_decodes_backslashes_before_path_resolution(self):
        native = PureWindowsPath(r'C:\Users\MTDon\Documents\Café notes.py')
        url = QUrl('file:' + str(native))
        self.assertIn('%5C', url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
        # A Windows pathlib backend lets this regression run on Linux too.
        with patch('ninemacs.app.Path', PureWindowsPath), patch.object(self.app, 'open_document') as opened:
            self.app.handle_link(url)
        opened.assert_called_once_with(native)

    def test_python_new_document_returns_to_org_and_preserves_dirty_tabs(self):
        self.open(self.file()); Text(self.app.editor).replace(0, 0, '# changed\n')
        original = self.app.buffers.current
        with patch.object(self.app, 'confirm_unsaved', return_value=False) as confirm:
            self.assertTrue(self.app.open_document(self.file('other.py')))
            self.app.new_document()
            confirm.assert_not_called()
        self.assertEqual(original.document.path.name, 'script.py')
        self.assertTrue(original.document.dirty)
        self.assertTrue(original.editor.toPlainText().startswith('# changed'))
        self.assertEqual(self.app.editor.editor_language, 'org')
        self.assertTrue(self.app.document.dirty)


if __name__ == '__main__':
    unittest.main()
