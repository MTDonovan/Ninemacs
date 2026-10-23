"""Alt-arrow indentation targets selected lines in the focused editor."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QTextEdit, QVBoxLayout
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class RegionIndentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        guard = patch('ninemacs.git_status.GitBranchStatus.refresh', lambda self: None)
        guard.start(); self.addCleanup(guard.stop)
        self.app = Ninemacs(self.root / 'config', safe_mode=True)
        self.app.intelligence.configure(automatic=False)
        self.app.set_buffer('Primary document')
        self.app.set_mode('source'); self.app.show(); self.app.activateWindow()
        self.dialogs = []
        self.focus(self.app.editor)

    def focus(self, widget):
        widget.window().show(); widget.window().activateWindow(); widget.setFocus()
        for _ in range(4): self.qt.processEvents()
        self.assertIs(self.qt.focusWidget(), widget)

    def select(self, value, anchor, point, widget=None):
        widget = widget or self.app.editor
        if widget is self.app.editor: self.app.set_buffer(value)
        else: widget.setPlainText(value)
        self.focus(widget)
        source = Text(widget); source.select(anchor, point)
        return source

    def arrow(self, widget, outdent=False):
        QTest.keyClick(widget, Qt.Key_Left if outdent else Qt.Key_Right, Qt.AltModifier)
        for _ in range(3): self.qt.processEvents()

    def tearDown(self):
        for dialog in self.dialogs:
            if isinstance(dialog, ConfigDialog): dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater()
        if hasattr(self.app, 'console'): self.app.console.reject()
        for buffer in self.app.buffers.items: buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.qt.processEvents(); self.temp.cleanup()

    def test_partial_forward_and_backward_regions_shift_all_touched_lines_only(self):
        value = 'Before\nalpha 🐈\nbeta\nUntouched\n'
        start, end = value.index('alpha') + 2, value.index('Untouched')
        expected = 'Before\n  alpha 🐈\n  beta\nUntouched\n'
        for anchor, point in ((start, end), (end, start)):
            with self.subTest(backward=anchor > point):
                source = self.select(value, anchor, point)
                self.arrow(self.app.editor)
                self.assertEqual(source.value, expected)
                self.assertEqual((source.anchor, source.position), (anchor + (4 if anchor == end else 2), point + (4 if point == end else 2)))
                self.assertIs(self.qt.focusWidget(), self.app.editor)
                self.arrow(self.app.editor, outdent=True)
                self.assertEqual(source.value, value)
                self.assertEqual((source.anchor, source.position), (anchor, point))
                self.app.editor.undo(); self.assertEqual(source.value, expected)
                self.app.editor.undo(); self.assertEqual(source.value, value)

    def test_emacs_mark_stays_active_for_repeated_region_indentation(self):
        value = 'one\ntwo\nthree'
        source = self.select(value, 0, 0)
        QTest.keyClick(self.app.editor, Qt.Key_Space, Qt.ControlModifier)
        QTest.keyClick(self.app.editor, Qt.Key_N, Qt.ControlModifier)
        QTest.keyClick(self.app.editor, Qt.Key_N, Qt.ControlModifier)
        self.assertEqual(source.selection, (0, value.index('three')))
        for width in (2, 4):
            self.arrow(self.app.editor)
            self.assertEqual(source.value, ' ' * width + 'one\n' + ' ' * width + 'two\nthree')
            self.assertTrue(self.app.editing.marks.get(self.app.editor))
            self.assertNotEqual(source.anchor, source.position)
        self.arrow(self.app.editor, outdent=True)
        self.arrow(self.app.editor, outdent=True)
        self.assertEqual(source.value, value)
        self.assertEqual(source.selection, (0, value.index('three')))

    def test_region_does_not_implicitly_include_unselected_list_descendants(self):
        value = '- Parent\n  - Child\n    detail\n- Sibling\n'
        source = self.select(value, 2, value.index('    detail'))
        self.arrow(self.app.editor)
        self.assertEqual(source.value, '  - Parent\n    - Child\n    detail\n- Sibling\n')
        self.arrow(self.app.editor, outdent=True)
        self.assertEqual(source.value, value)

    def test_blank_lines_eof_tabs_and_partial_outdent_use_editor_policy(self):
        value = 'one\n\n🐈 last'
        source = self.select(value, 0, len(value))
        self.arrow(self.app.editor)
        self.assertEqual(source.value, '  one\n  \n  🐈 last')
        self.arrow(self.app.editor, outdent=True); self.assertEqual(source.value, value)
        self.app.configure_tabs('org', width=4, insert_spaces=False)
        value = '\tone\n  two\nthree'
        source = self.select(value, len(value), 0)
        self.arrow(self.app.editor)
        self.assertEqual(source.value, '\t\tone\n\t  two\n\tthree')
        self.arrow(self.app.editor, outdent=True); self.assertEqual(source.value, value)
        self.arrow(self.app.editor, outdent=True)
        self.assertEqual(source.value, 'one\ntwo\nthree')
        self.assertGreater(source.anchor, source.position)

    def test_python_and_dialog_editors_indent_the_focused_region(self):
        path = self.root / 'example.py'; path.write_text('one\ntwo', encoding='utf-8')
        self.app.open_document(path)
        editors = [self.app.editor]
        for filename in ('init.py', 'theme.toml', 'custom.qss'):
            dialog = ConfigDialog(self.app, filename); self.dialogs.append(dialog)
            editors.append(dialog.editor)
        self.app.show_console(); editors.append(self.app.console.input)
        for editor in editors:
            with self.subTest(editor=editor.objectName()):
                original = 'one\n🐈 two'
                source = self.select(original, len(original), 0, editor)
                main_before = self.app.editor.toPlainText()
                self.arrow(editor)
                self.assertEqual(source.value, '    one\n    🐈 two')
                self.assertGreater(source.anchor, source.position)
                if editor is not self.app.editor:
                    self.assertEqual(self.app.editor.toPlainText(), main_before)
                self.arrow(editor, outdent=True); self.assertEqual(source.value, original)
        self.app.configure_tabs('python', width=6)
        editor = editors[1]
        source = self.select('one\ntwo', 0, 7, editor)
        self.arrow(editor); self.assertEqual(source.value, '      one\n      two')

    def test_generic_multiline_field_defaults_and_single_line_finder_is_unchanged(self):
        dialog = QDialog(self.app); editor = QTextEdit(dialog)
        QVBoxLayout(dialog).addWidget(editor); self.dialogs.append(dialog)
        source = self.select('one\ntwo', 0, 7, editor)
        self.arrow(editor); self.assertEqual(source.value, '    one\n    two')
        self.arrow(editor, outdent=True); self.assertEqual(source.value, 'one\ntwo')
        main = self.app.editor.toPlainText()
        self.app.file_finder.start(); field = self.app.file_finder.input
        self.focus(field); field.selectAll(); original = field.text()
        self.arrow(field); self.arrow(field, outdent=True)
        self.assertEqual(field.text(), original)
        self.assertEqual(self.app.editor.toPlainText(), main)

    def test_readonly_regions_and_custom_hotkeys_preserve_existing_dispatch(self):
        source = self.select('one\ntwo', 0, 7)
        selection = (source.anchor, source.position)
        self.app.editor.setReadOnly(True)
        self.arrow(self.app.editor); self.arrow(self.app.editor, outdent=True)
        self.assertEqual(source.value, 'one\ntwo')
        self.assertEqual((source.anchor, source.position), selection)
        self.app.editor.setReadOnly(False)
        self.app.editing.keymap['Alt+Right'] = lambda widget: widget.insertPlainText('custom')
        self.arrow(self.app.editor)
        self.assertEqual(source.value, 'custom')
