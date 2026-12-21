import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class EditorNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / 'config')
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.dialogs = []
        self.events()

    def events(self):
        for _ in range(4):
            self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater()
        if hasattr(self.app, 'console'):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def key(self, widget, key, modifier=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(widget, key, modifier); self.events()

    def finder(self):
        self.app.document.saved_text = self.app.document.text
        self.key(self.app.editor, Qt.Key.Key_X)
        self.key(self.app.editor, Qt.Key.Key_F)
        return self.app.file_finder

    def dialog(self, filename='init.py'):
        d = ConfigDialog(self.app, filename); self.dialogs.append(d)
        d.show(); d.activateWindow(); d.editor.setFocus(); self.events()
        return d

    def test_gutters_use_source_lines_with_paragraphs_lists_code_and_tables(self):
        text = '#+TITLE: Numbers\n\n* Heading\n\nA paragraph\ncontinuation\n\n- Item\n\n#+BEGIN_SRC python\nx = 1\ny = 2\n#+END_SRC\n\n| A | B |\n| C | D |\n'
        self.app.set_buffer(text); self.events()
        mapped = {line for line, pos in self.app.preview.source_map}
        self.assertTrue({0, 2, 4, 7, 9, 10, 11, 14, 15} <= mapped)
        self.assertNotIn(5, mapped)  # one formatted paragraph, source start label
        self.assertGreater(self.app.editor.viewportMargins().left(), 0)
        margins = self.app.preview.viewportMargins()  # centred column, no gutter
        self.assertEqual(margins.left(), margins.right())
        self.assertFalse(self.app.preview.gutter.isVisible())
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.assertNotIn('A home for your thoughts.', [x.text() for x in self.app.findChildren(QLabel)])
        self.app.toggle_fold(2); self.events()
        self.assertNotIn(10, {line for line, _ in self.app.preview.source_map})
        self.assertEqual(self.app.editor.toPlainText(), text)
        small_width = self.app.editor.gutter.width()
        self.app.set_buffer('\n'.join('Line' for _ in range(1000))); self.events()
        self.assertGreater(self.app.editor.gutter.width(), small_width)

    def test_matching_nested_brackets_unicode_adjacent_cursor_and_unmatched(self):
        w = self.app.editor
        for text, point, expected in [('🐈 ([{}])', 2, (2, 7)), ('🐈 ([{}])', 5, (5, 4)),
                                      ('x (a)', 5, (4, 2)), ('([)]', 0, ()), ('abc', 1, ())]:
            self.app.set_buffer(text); Text(w).select(point, point)
            self.assertEqual(w.match_positions, expected)
            self.assertEqual(w.toPlainText(), text)
        self.app.set_buffer('(one)'); Text(w).select(1, 4)
        selection = Text(w).selection
        w.match_delimiters(); self.assertEqual(Text(w).selection, selection)

    def test_code_delimiters_skip_strings_and_comments_update_on_edit_and_theme(self):
        w = self.dialog().editor
        text = 'x = "(string)"\n# (comment)\ny = {"x": [1, 2]}\n'
        w.setPlainText(text)
        Text(w).select(text.index('(string)'), text.index('(string)'))
        self.assertEqual(w.match_positions, ())
        p = text.index('{'); Text(w).select(p, p)
        self.assertEqual(w.match_positions, (p, text.index('}')))
        Text(w).replace(text.index('}'), text.index('}') + 1, '')
        Text(w).select(p, p); self.assertEqual(w.match_positions, ())
        w.undo(); Text(w).select(p, p)
        self.app.theme.load('monokai'); self.app.apply_theme()
        self.assertEqual(w.match_positions, (p, text.index('}')))
        selections = w.extraSelections()
        self.assertEqual(selections[0].format.background().color().name(), '#353535')

    def long_buffer(self):
        self.app.set_buffer('\n'.join(f'* Heading {i}\n\n'+('Paragraph words ' * (i % 5 + 2))+'\n' for i in range(70)))
        self.events()

    def test_scroll_sync_both_directions_and_endpoints_preserve_cursor(self):
        self.long_buffer()
        w, r = self.app.editor, self.app.preview
        Text(w).select(5, 14); before = (Text(w).anchor, Text(w).position)
        self.events()
        w.verticalScrollBar().setValue(w.verticalScrollBar().maximum() // 2)
        self.events(); self.assertGreater(r.verticalScrollBar().value(), 0)
        r.verticalScrollBar().setValue(0); self.events()
        self.assertEqual(w.verticalScrollBar().value(), 0)
        r.verticalScrollBar().setValue(r.verticalScrollBar().maximum()); self.events()
        self.assertEqual(w.verticalScrollBar().value(), w.verticalScrollBar().maximum())
        w.verticalScrollBar().setValue(0); self.events()
        self.assertEqual(r.verticalScrollBar().value(), 0)
        self.assertEqual((Text(w).anchor, Text(w).position), before)

    def test_sync_matches_heading_and_survives_resize_fold_and_render(self):
        self.long_buffer(); w, r = self.app.editor, self.app.preview
        line, position = r.source_map[len(r.source_map) // 2]
        source = w.document().findBlockByNumber(line)
        w.verticalScrollBar().setValue(source.firstLineNumber()); self.events()
        read_block = r.document().findBlock(position)
        expected = r.document().documentLayout().blockBoundingRect(read_block).top() - r.document().documentMargin()
        self.assertAlmostEqual(r.verticalScrollBar().value(), expected, delta=3)
        before = w.verticalScrollBar().value()
        self.app.render_preview(); self.events()
        self.assertEqual(w.verticalScrollBar().value(), before)
        self.app.resize(950, 620); self.events()
        self.assertGreater(r.verticalScrollBar().value(), 0)
        self.app.toggle_fold(0); self.events()
        self.assertEqual(self.app.editor.toPlainText(), self.app.document.text)

    def test_scroll_is_independent_outside_split(self):
        self.long_buffer(); w, r = self.app.editor, self.app.preview
        self.app.set_mode('source'); self.events()
        original = r.verticalScrollBar().value()
        w.verticalScrollBar().setValue(w.verticalScrollBar().maximum())
        self.events(); self.assertEqual(r.verticalScrollBar().value(), original)
        self.app.set_mode('split'); self.events()
        w.verticalScrollBar().setValue(w.verticalScrollBar().maximum() // 2); self.events()
        self.assertGreater(r.verticalScrollBar().value(), 0)

    def test_find_file_starts_in_open_document_directory_and_keeps_editor_caret(self):
        folder = self.directory / 'Café 🐈'; folder.mkdir()
        path = folder / 'current.org'; path.write_text('* Current\n', encoding='utf-8')
        self.app.open_document(path); Text(self.app.editor).select(3, 3)
        f = self.finder()
        self.assertTrue(f.isVisible()); self.assertTrue(f.input.hasFocus())
        self.assertEqual(f.input.text(), str(folder) + os.sep)
        self.assertEqual(Text(f.input).position, len(f.input.text()))
        self.key(f.input, Qt.Key.Key_G)
        self.assertFalse(f.isVisible()); self.assertTrue(self.app.editor.hasFocus())
        self.assertEqual(Text(self.app.editor).position, 3)

    def test_completion_common_prefix_double_tab_and_org_python_candidates(self):
        for name in ('notes-a.org', 'notes-b.org', 'notes.py'):
            (self.directory / name).write_text('* Test\n', encoding="utf-8")
        (self.directory / 'notes-folder').mkdir()
        f = self.finder(); f.base = self.directory; f.input.setText('not')
        self.key(f.input, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(f.input.text(), 'notes'); self.assertFalse(f.completions.isVisible())
        self.key(f.input, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(f.completions.toPlainText().split(), ['notes-folder' + os.sep, 'notes-a.org', 'notes-b.org', 'notes.py'])
        self.assertTrue(f.completions.isVisible()); self.assertTrue(f.input.hasFocus())
        QTest.keyClicks(f.input, 'b'); self.events()
        self.assertFalse(f.completions.isVisible())

    def test_unique_directory_completion_relative_and_tilde_paths(self):
        folder = self.directory / 'space folder'; folder.mkdir()
        (folder / 'Café.org').write_text('* File\n', encoding='utf-8')
        f = self.finder(); f.base = self.directory; f.input.setText('space')
        f.complete(); self.assertEqual(f.input.text(), 'space folder' + os.sep)
        f.complete(); self.assertIn('Café.org', f.completions.toPlainText())
        f.input.setText('space folder/Cx'); f.complete()
        self.assertIn('No matching', f.feedback.text())
        with patch('ninemacs.find_file.os.path.expanduser', side_effect=lambda s: s.replace('~', str(self.directory), 1)):
            f.input.setText('~/spa'); f.complete()
            self.assertEqual(f.input.text(), '~/space folder' + os.sep)

    def test_footer_editing_kill_yank_unicode_and_open_return(self):
        path = self.directory / 'Café 🐈.org'; path.write_text('* Opened\n', encoding='utf-8')
        f = self.finder(); f.base = self.directory; f.input.setText(path.name)
        self.key(f.input, Qt.Key.Key_A); self.assertEqual(Text(f.input).position, 0)
        self.key(f.input, Qt.Key.Key_K); self.assertEqual(f.input.text(), '')
        self.key(f.input, Qt.Key.Key_Y); self.assertEqual(f.input.text(), path.name)
        self.key(f.input, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(self.app.document.path.resolve(), path.resolve())
        self.assertEqual(self.app.editor.toPlainText(), '* Opened\n')
        self.assertFalse(f.isVisible()); self.assertTrue(self.app.editor.hasFocus())

    def test_open_retains_unsaved_buffer_and_file_errors_keep_footer_open(self):
        path = self.directory / 'next.org'; path.write_text('* Next\n', encoding="utf-8")
        f = self.finder(); f.input.setText(str(path))
        self.app.document.saved_text = 'different'
        previous = self.app.buffers.current
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel) as question:
            f.submit()
            question.assert_not_called()
        self.assertFalse(f.isVisible()); self.assertEqual(self.app.document.path, path)
        self.assertTrue(previous.document.dirty)
        f.start()
        f.input.setText(str(self.directory / 'new.txt')); f.submit()
        self.assertEqual(self.app.document.path, self.directory / 'new.txt')
        self.assertEqual(self.app.editor.editor_language, 'text')
        self.assertFalse(f.isVisible())
        f.start()
        f.input.setText('/no-such-folder/path'); f.complete()
        self.assertTrue(f.feedback.isVisible()); self.assertTrue(f.isVisible())
        self.key(f.input, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(f.isVisible())

    def test_dialog_paragraph_keys_and_mark_do_not_navigate_main_buffer(self):
        w = self.dialog().editor
        text = 'x = 1\n\ny = 2\n\nz = 3\n'; w.setPlainText(text); Text(w).select(0, 0)
        main = Text(self.app.editor).position
        self.key(w, Qt.Key.Key_Down); self.assertEqual(Text(w).position, text.index('y'))
        self.key(w, Qt.Key.Key_Space)
        self.app.editing.element(w, 1)
        self.assertEqual(Text(w).selection, (text.index('y'), text.index('z')))
        self.assertEqual(Text(self.app.editor).position, main)
        self.assertEqual(w.toPlainText(), text)

    def test_dialog_fill_comments_undo_and_continue_preserve_code(self):
        for filename, prefix in [('init.py', '# '), ('theme.toml', '# ')]:
            w = self.dialog(filename).editor
            text = prefix + 'These words form a long explanatory comment about configuring the editor and its keyboard shortcuts.\nvalue = 1\n'
            w.setPlainText(text); w.fill_column = 35; Text(w).select(10, 10)
            self.key(w, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
            result = w.toPlainText()
            self.assertTrue(result.endswith('value = 1\n'))
            self.assertGreater(result.count('\n# '), 0)
            self.assertEqual(result.replace('# ', '').split(), text.replace('# ', '').split())
            w.undo(); self.assertEqual(w.toPlainText(), text)
            Text(w).select(text.index('\n'), text.index('\n'))
            self.key(w, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
            self.assertIn('\n# \nvalue', w.toPlainText())

    def test_fill_qss_comment_and_protect_code_and_multiline_strings(self):
        w = self.dialog('custom.qss').editor
        text = '/* A long comment about colors and fonts and several settings used by this application. */\nQLabel { color: red; }'
        w.setPlainText(text); w.fill_column = 35; Text(w).select(10, 10)
        self.key(w, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(w.toPlainText().endswith('*/\nQLabel { color: red; }'))
        self.assertGreater(w.toPlainText().count('\n'), 1)
        w = self.dialog().editor
        text = 'text = """\n# This is a string and must not change when filling\n"""\ncode = (1 + 2)\n'
        w.setPlainText(text)
        for point in (text.index('#'), text.index('code') + 3):
            Text(w).select(point, point)
            self.key(w, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
            self.key(w, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
            self.key(w, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(w.toPlainText(), text)

    def test_minimize_main_dialog_and_button_does_not_undo(self):
        for target in (self.app.editor, self.app.sidebar_button, self.dialog().editor):
            self.app.showNormal(); target.window().activateWindow(); target.setFocus(); self.events()
            original = self.app.editor.toPlainText()
            self.key(target, Qt.Key.Key_Z)
            self.assertTrue(self.app.isMinimized())
            self.assertEqual(self.app.editor.toPlainText(), original)

    def test_custom_shortcut_overrides_default_minimize_and_dialog_navigation(self):
        called = []
        self.app.commands.register('custom-test', lambda app: called.append(True))
        self.app.bind('Ctrl+Z', 'custom-test')
        w = self.app.editor; w.setFocus(); self.key(w, Qt.Key.Key_Z)
        self.assertEqual(called, [True]); self.assertFalse(self.app.isMinimized())


if __name__ == '__main__':
    unittest.main()
