"""Org Tab folds view rows without editing source, markers, undo or buffers."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text

LIST = ('- [ ] [0/3] List 1\n'
        '  - test 1\n'
        '  - test 2\n'
        '    - test 2-1\n'
        '    - test 2-2\n'
        '  - test 3\n\n'
        'Following text\n')


class ListBlockFoldingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.git = patch('ninemacs.git_status.GitBranchStatus.refresh', lambda self: None)
        self.git.start()
        self.addCleanup(self.git.stop)
        self.app = Ninemacs(Path(self.temp.name) / 'config')
        self.app.intelligence.configure(automatic=False)
        self.app.show()
        self.app.activateWindow()
        self.app.set_mode('source')
        self.load(LIST)

    def events(self):
        for _ in range(4): self.qt.processEvents()

    def load(self, value):
        self.app.set_buffer(value)
        self.editor = self.app.editor
        self.app.document.saved_text = value
        self.editor.setFocus()
        self.events()

    def point(self, row, column=0):
        cursor = QTextCursor(self.editor.document().findBlockByNumber(row))
        cursor.setPosition(cursor.position() + column)
        self.editor.setTextCursor(cursor)
        self.events()

    def visible(self):
        return [row for row in range(self.editor.blockCount())
                if self.editor.document().findBlockByNumber(row).isVisible()]

    def tab(self):
        QTest.keyClick(self.editor, Qt.Key_Tab)
        self.events()

    def tearDown(self):
        self.events()
        for buffer in self.app.buffers.items: buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events()
        self.temp.cleanup()

    def test_video_list_cycles_folded_children_and_full_with_ellipsis(self):
        self.point(0, 4)
        before = (self.editor.toPlainText(), Text(self.editor).position)
        self.tab()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.assertEqual(self.editor.fold_markers, {0})
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 5, 6, 7, 8])
        self.assertEqual(self.editor.fold_markers, {2})
        self.tab()
        self.assertEqual(self.visible(), list(range(9)))
        self.assertFalse(self.editor.fold_markers)
        self.assertEqual((self.editor.toPlainText(), Text(self.editor).position), before)
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.assertFalse(self.app.document.dirty)

    def test_nested_item_and_full_parent_do_not_fold_siblings(self):
        self.point(2, 5)
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 5, 6, 7, 8])
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 4, 5, 6, 7, 8])
        self.point(0)
        for _ in range(3): self.tab()
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), list(range(9)))

    def test_ordered_description_and_wrapped_item_body(self):
        for prefix in ('1.', '2)', '+', '  *'):
            with self.subTest(prefix=prefix):
                value = prefix + ' tag :: Café 🐈\n    continued body\n      - child\n        - grandchild\n\nEnd\n'
                self.load(value)
                self.point(0, 1)
                self.tab()
                self.assertEqual(self.visible(), [0, 4, 5, 6])
                self.tab()
                self.assertEqual(self.visible(), [0, 2, 4, 5, 6])
                self.tab()
                self.assertEqual(self.editor.toPlainText(), value)
                self.assertEqual(self.visible(), list(range(7)))

    def test_independent_top_level_lists_and_heading_boundary(self):
        self.load('- First\n  - child\n\n\n- Second\n  - child 2\n* Heading\nbody')
        self.point(0)
        self.tab()
        self.assertEqual(self.visible(), [0, 2, 3, 4, 5, 6, 7])
        self.point(4)
        self.tab()
        self.assertEqual(self.visible(), [0, 2, 3, 4, 6, 7])
        self.assertEqual(self.editor.fold_markers, {0, 4})

    def test_block_types_case_indentation_dynamic_and_missing_final_newline(self):
        for opener, closer in (('#+BEGIN_SRC python', '#+END_SRC'), ('  #+begin_example', '  #+end_example'),
                               ('#+BEGIN_QUOTE', '#+END_QUOTE'), ('#+BEGIN_VERSE', '#+END_VERSE'),
                               ('#+BEGIN_EXPORT html', '#+END_EXPORT'), ('#+BEGIN_COMMENT', '#+END_COMMENT'),
                               ('#+BEGIN_CUSTOM', '#+END_CUSTOM'), ('#+BEGIN: clocktable', '#+END:')):
            with self.subTest(opener=opener):
                value = opener + '\ntext 🐈\n' + closer
                self.load(value)
                self.point(0, 3)
                before = Text(self.editor).position
                self.tab()
                self.assertEqual(self.visible(), [0])
                self.assertEqual(Text(self.editor).position, before)
                self.assertEqual(self.editor.fold_markers, {0})
                self.tab()
                self.assertEqual(self.visible(), [0, 1, 2])
                self.assertEqual(self.editor.toPlainText(), value)
                self.assertFalse(self.editor.document().isUndoAvailable())

    def test_end_delimiter_moves_cursor_to_visible_opener(self):
        self.load('#+BEGIN_SRC text\nbody\n#+END_SRC\nAfter\n')
        self.point(2, 3)
        self.tab()
        self.assertEqual(self.visible(), [0, 3, 4])
        self.assertEqual(self.editor.textCursor().blockNumber(), 0)
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 4])

    def test_nested_blocks_and_fake_lists_or_delimiters_inside_source(self):
        value = ('#+BEGIN_QUOTE\n  #+BEGIN_SRC text\n- fake parent\n  - fake child\n'
                 '#+BEGIN_QUOTE\n* fake heading\n  #+END_SRC\n#+END_QUOTE\nAfter\n')
        self.load(value)
        self.point(1)
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 7, 8, 9])
        self.point(0)
        self.tab()
        self.assertEqual(self.visible(), [0, 8, 9])
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 7, 8, 9])
        self.app.unfold_all()
        self.assertEqual(self.visible(), list(range(10)))

    def test_indented_block_belongs_to_parent_list_without_creating_fake_items(self):
        self.load('- Parent\n  #+BEGIN_SRC text\n- fake\n\n  #+END_SRC\n  - Child\n- Sibling\n')
        self.point(0)
        self.tab()
        self.assertEqual(self.visible(), [0, 6, 7])
        self.tab()
        self.assertEqual(self.visible(), [0, 5, 6, 7])
        self.tab()
        self.assertEqual(self.visible(), list(range(8)))
        self.assertEqual(set(self.editor.org_folds.items), {0, 5, 6})

    def test_body_tab_does_not_fold_and_unmatched_blocks_do_not_swallow_text(self):
        self.load('#+BEGIN_SRC text\n- fake\n  - fake child\n#+END_SRC\n')
        self.point(1, 6)
        self.tab()
        self.assertFalse(self.editor.org_folds.states)
        self.assertIn('- fake\t', self.editor.toPlainText())
        self.load('#+BEGIN_SRC text\n- fake\n  - fake child\n')
        self.point(1)
        self.tab()
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), list(range(self.editor.blockCount())))

    def test_empty_item_cycle_selected_region_and_custom_tab_keep_precedence(self):
        self.load('- Parent\n  - Previous\n  - ')
        self.point(2, 4)
        self.tab()
        self.assertTrue(self.editor.toPlainText().endswith('\n    - '))
        self.load(LIST)
        Text(self.editor).select(2, 4)
        self.tab()
        self.assertFalse(self.editor.org_folds.states)
        self.load(LIST)
        calls = []
        self.app.editing.keymap['Tab'] = lambda widget: calls.append(widget)
        self.tab()
        self.assertEqual(calls, [self.editor])
        self.assertFalse(self.editor.org_folds.states)
        self.app.editing.keymap.pop('Tab')
        self.app.command('tab-test')(lambda app: calls.append('bound'))
        self.app.bind('Tab', 'tab-test')
        self.tab()
        self.assertEqual(calls[-1], 'bound')

    def test_navigation_skips_hidden_rows_and_goto_reveals_them(self):
        self.point(0)
        self.tab()
        for key, mods in ((Qt.Key_Down, Qt.NoModifier), (Qt.Key_N, Qt.ControlModifier)):
            self.point(0)
            QTest.keyClick(self.editor, key, mods)
            self.events()
            self.assertTrue(self.editor.textCursor().block().isVisible())
            self.assertEqual(self.editor.textCursor().blockNumber(), 6)
        self.editor.goto_line(3)
        self.assertEqual(self.visible(), list(range(9)))
        self.assertEqual(self.editor.textCursor().blockNumber(), 3)
        self.assertFalse(self.editor.org_folds.states)

    def test_eof_navigation_never_enters_collapsed_block(self):
        self.load('#+BEGIN_SRC text\nhidden\n#+END_SRC')
        self.tab()
        self.point(0, len('#+BEGIN_SRC text'))
        for key, mods in ((Qt.Key_Right, Qt.NoModifier), (Qt.Key_End, Qt.ControlModifier),
                          (Qt.Key_N, Qt.ControlModifier), (Qt.Key_Down, Qt.NoModifier)):
            QTest.keyClick(self.editor, key, mods)
            self.events()
            self.assertEqual(self.editor.textCursor().blockNumber(), 0)
            self.assertTrue(self.editor.textCursor().block().isVisible())

    def test_fold_state_survives_refresh_themes_and_buffer_switches(self):
        self.tab()
        first = self.app.buffers.current
        self.app.refresh_document()
        self.app.theme.load('monokai')
        self.app.apply_theme()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.app.new_document()
        self.app.buffers.activate(first)
        self.editor = self.app.editor
        self.events()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})

    def test_edits_undo_and_unfold_all_clear_folds_without_stale_ranges(self):
        self.tab()
        QTest.keyClicks(self.editor, 'x')
        self.events()
        self.assertEqual(self.visible(), list(range(9)))
        self.assertFalse(self.editor.org_folds.states)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), LIST)
        self.tab()
        self.app.execute('org-unfold-all')
        self.assertEqual(self.visible(), list(range(9)))
        self.assertFalse(self.editor.org_folds.states)

    def test_heading_and_element_folds_compose_and_all_expand(self):
        self.load('* Heading\n- Parent\n  - child\n#+BEGIN_SRC text\nbody\n#+END_SRC\n* Next\n')
        self.point(1)
        self.tab()
        self.point(3)
        self.tab()
        self.app.toggle_fold(0)
        self.assertEqual(self.visible(), [0, 6, 7])
        self.app.toggle_fold(0)
        self.assertEqual(self.visible(), [0, 1, 3, 6, 7])
        self.app.unfold_all()
        self.assertEqual(self.visible(), list(range(8)))
        self.assertFalse(self.app.folded)
        self.assertFalse(self.editor.fold_markers)

    def test_read_only_folding_and_cached_navigation_do_not_edit_or_rescan(self):
        self.editor.setReadOnly(True)
        self.tab()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        with patch.object(self.editor.org_folds, 'prepare', side_effect=AssertionError('Rescan during motion')):
            QTest.keyClick(self.editor, Qt.Key_Down)
            QTest.keyClick(self.editor, Qt.Key_Up)
            self.events()
        self.assertEqual(self.editor.toPlainText(), LIST)
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.editor.document().isUndoAvailable())
