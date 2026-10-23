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
        self.app = Ninemacs(Path(self.temp.name).resolve() / 'config')
        self.app.error = lambda title, detail: self.fail(title + ': ' + detail)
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

    def test_child_tab_opens_from_parent_children_view_and_cycles_independently(self):
        self.point(0); self.tab(); self.tab()
        self.point(2, 5)
        before = (Text(self.editor).position, self.editor.toPlainText())
        self.tab()
        self.assertEqual(self.visible(), list(range(9)))
        self.assertFalse(self.editor.fold_markers)
        self.assertEqual(self.editor.org_folds.states[0], 'children')
        self.tab()
        self.assertEqual(self.visible(), list(range(9)))
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 5, 6, 7, 8])
        self.assertEqual(self.editor.fold_markers, {2})
        self.tab()
        self.assertEqual(self.visible(), list(range(9)))
        self.assertEqual((Text(self.editor).position, self.editor.toPlainText()), before)
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.assertFalse(self.app.document.dirty)

    def test_child_continuation_opens_on_first_tab_without_opening_sibling(self):
        self.load('- Parent\n  intro\n  - First\n    first body\n  - Second\n    second body\nAfter')
        self.point(0); self.tab(); self.tab()
        self.assertEqual(self.visible(), [0, 2, 4, 6])
        self.point(2); self.tab()
        self.assertEqual(self.visible(), [0, 2, 3, 4, 6])
        self.assertEqual(self.editor.fold_markers, {0, 4})
        self.point(4); self.tab()
        self.assertEqual(self.visible(), [0, 2, 3, 4, 5, 6])
        self.point(2); self.tab()
        self.assertEqual(self.visible(), [0, 2, 4, 5, 6])
        self.point(0); self.tab()
        self.assertEqual(self.visible(), list(range(7)))
        self.assertFalse(self.editor.org_folds.states)

    def test_grandchild_opens_through_multiple_children_states(self):
        self.load('- Root\n  - Branch\n    branch body\n    - Twig\n      twig body\n      - Leaf\n        leaf body\n  - Sibling\n    sibling body\nAfter')
        self.point(0); self.tab(); self.tab()
        self.assertEqual(self.visible(), [0, 1, 7, 9])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 7, 9])
        self.point(3); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 5, 7, 9])
        self.point(5); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 5, 6, 7, 9])
        self.point(3); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 4, 5, 6, 7, 9])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 4, 5, 6, 7, 9])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 7, 9])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 7, 9])
        self.point(0); self.tab()
        self.assertEqual(self.visible(), list(range(10)))

    def test_expanded_child_overrides_survive_edits_refresh_and_buffer_switch(self):
        self.load('- Parent 🐈\n  - Child\n    child body\n  - Sibling\n    sibling body\nAfter')
        self.point(0); self.tab(); self.tab()
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 5])
        Text(self.editor).replace(0, 0, 'Before 🐈\n')
        self.assertEqual(self.visible(), [0, 1, 2, 3, 4, 6])
        self.app.refresh_document()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 4, 6])
        self.editor.undo()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 5])
        first = self.app.buffers.current
        self.app.new_document()
        self.app.buffers.activate(first)
        self.editor = self.app.editor
        self.assertEqual(self.visible(), [0, 1, 2, 3, 5])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 3, 5])
        self.app.unfold_all()
        self.assertEqual(self.visible(), list(range(6)))
        self.assertFalse(self.editor.org_folds.states)

    def test_reparenting_expanded_child_drops_unneeded_override(self):
        self.load('- Parent\n  - Child\n    body\nAfter')
        self.point(0); self.tab(); self.tab()
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3])
        from ninemacs.tabs import replace_edits
        replace_edits(self.editor, [(9, 11, ''), (19, 21, '')])
        self.assertEqual(self.editor.toPlainText(), '- Parent\n- Child\n  body\nAfter')
        self.assertEqual(self.visible(), [0, 1, 2, 3])
        self.assertNotIn('subtree', self.editor.org_folds.states.values())

    def test_read_only_child_tab_uses_command_path_and_keeps_navigation_visible(self):
        self.editor.setReadOnly(True)
        self.point(0); self.tab(); self.tab()
        self.point(2)
        self.app.execute('org-fold')
        self.events()
        self.assertEqual(self.visible(), list(range(9)))
        QTest.keyClick(self.editor, Qt.Key_N, Qt.ControlModifier)
        self.events()
        self.assertEqual(self.editor.textCursor().blockNumber(), 3)
        self.assertTrue(self.editor.textCursor().block().isVisible())
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.editor.document().isUndoAvailable())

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

    def test_edits_undo_redo_preserve_folds_until_explicit_unfold(self):
        self.point(0, 12)
        self.tab()
        QTest.keyClicks(self.editor, 'x')
        self.events()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), LIST)
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.editor.redo()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.app.execute('org-unfold-all')
        self.assertEqual(self.visible(), list(range(9)))
        self.assertFalse(self.editor.org_folds.states)
        self.assertFalse(self.editor.org_folds._anchors)

    def test_inserting_and_removing_lines_above_multiple_folds_tracks_their_markers(self):
        value = 'Intro 🐈\n' + LIST + '#+BEGIN_SRC python\nprint(1)\n#+END_SRC\nEnd'
        self.load(value)
        self.point(1); self.tab()
        self.point(9); self.tab()
        Text(self.editor).replace(0, 0, 'Added 🐈\n\n')
        self.assertEqual(self.editor.org_folds.states, {3: 'folded', 11: 'folded'})
        self.assertEqual(self.visible(), [0, 1, 2, 3, 9, 10, 11, 14])
        self.assertEqual(self.editor.fold_markers, {3, 11})
        self.editor.undo()
        self.assertEqual(self.editor.org_folds.states, {1: 'folded', 9: 'folded'})
        self.assertEqual(self.visible(), [0, 1, 7, 8, 9, 12])
        self.editor.redo()
        self.assertEqual(self.editor.org_folds.states, {3: 'folded', 11: 'folded'})
        Text(self.editor).replace(0, len('Added 🐈\n\n'), '')
        self.assertEqual(self.editor.org_folds.states, {1: 'folded', 9: 'folded'})

    def test_newlines_inserted_at_fold_marker_stay_above_the_fold(self):
        for value, visible in ((LIST, [0, 6, 7, 8]), ('#+BEGIN_SRC python\npass\n#+END_SRC\nAfter', [0, 3])):
            with self.subTest(value=value):
                self.load(value)
                self.tab()
                Text(self.editor).replace(0, 0, '\n🐈 intro\n')
                self.assertEqual(self.editor.org_folds.states, {2: 'folded'})
                self.assertEqual(self.editor.fold_markers, {2})
                self.assertEqual(self.visible(), [0, 1] + [row + 2 for row in visible])
                self.editor.undo()
                self.assertEqual(self.editor.org_folds.states, {0: 'folded'})

    def test_edits_after_fold_and_refresh_do_not_expand_it(self):
        self.tab()
        self.point(7, 3)
        QTest.keyClicks(self.editor, 'some text')
        self.app.refresh_document()
        self.assertEqual(self.visible(), [0, 6, 7, 8])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})
        self.assertTrue(self.editor.textCursor().block().isVisible())
        self.assertTrue(self.app.document.dirty)

    def test_programmatic_body_edits_extend_a_collapsed_block_and_list(self):
        self.load('- Parent\n  - child\n#+BEGIN_SRC python\npass\n#+END_SRC\nAfter')
        self.point(0); self.tab()
        self.point(2); self.tab()
        source = Text(self.editor)
        point = source.value.index('child')
        source.replace(point, point + 5, 'child\n    - grandchild')
        self.assertEqual(self.editor.org_folds.states, {0: 'folded', 3: 'folded'})
        point = source.value.index('pass')
        source.replace(point, point + 4, 'print("🐈")\nprint(2)')
        self.assertEqual(self.visible(), [0, 3, 7])
        self.app.refresh_document()
        self.assertEqual(self.visible(), [0, 3, 7])
        self.editor.undo()
        self.assertEqual(self.visible(), [0, 3, 6])

    def test_children_view_and_nested_folds_survive_edits(self):
        self.point(0); self.tab(); self.tab()
        self.assertEqual(self.editor.org_folds.states, {0: 'children'})
        self.point(2, 8)
        QTest.keyClicks(self.editor, ' changed')
        self.assertEqual(self.visible(), [0, 1, 2, 5, 6, 7, 8])
        self.assertEqual(self.editor.org_folds.states, {0: 'children'})
        self.point(0); self.tab()
        self.point(2); self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 5, 6, 7, 8])
        self.point(0); self.tab()
        Text(self.editor).replace(0, 0, 'Before\n')
        self.assertEqual(self.editor.org_folds.states, {3: 'folded', 1: 'folded'})
        self.assertEqual(self.visible(), [0, 1, 7, 8, 9])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), [0, 1, 2, 3, 6, 7, 8, 9])

    def test_marker_replacement_and_preceding_newline_join_keep_fold(self):
        self.load('\n- Parent\n  - child\nAfter')
        self.point(1); self.tab()
        Text(self.editor).replace(0, 1, '')
        self.assertEqual(self.visible(), [0, 2])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})
        self.app.replace_line(0, lambda line: line.replace('- Parent', '+ Renamed 🐈'))
        self.assertEqual(self.visible(), [0, 2])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})
        self.load('#+BEGIN_SRC python\npass\n#+END_SRC\nAfter')
        self.tab()
        self.app.replace_line(0, lambda line: line + ' :results output')
        self.assertEqual(self.visible(), [0, 3])
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})

    def test_deleted_fold_does_not_transfer_to_following_identical_item(self):
        self.load('- Parent\n  - child\n- Parent\n  - child\nAfter')
        self.tab()
        Text(self.editor).replace(0, len('- Parent\n  - child\n'), '')
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), [0, 1, 2])
        self.load('#+BEGIN_SRC python\npass\n#+END_SRC\n#+BEGIN_SRC python\npass\n#+END_SRC')
        self.tab()
        Text(self.editor).replace(0, len('#+BEGIN_SRC python\npass\n#+END_SRC\n'), '')
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), [0, 1, 2])

    def test_invalidated_structure_releases_only_its_fold(self):
        self.load('- Parent\n  - child\n#+BEGIN_SRC python\npass\n#+END_SRC\nAfter')
        self.point(0); self.tab()
        self.point(2); self.tab()
        self.app.replace_line(2, lambda line: 'No longer a block')
        self.assertEqual(self.editor.org_folds.states, {0: 'folded'})
        self.assertEqual(self.visible(), [0, 2, 3, 4, 5])
        self.app.replace_line(0, lambda line: 'No longer an item')
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), list(range(6)))

    def test_checkbox_and_list_marker_commands_preserve_collapsed_children(self):
        self.load('- [ ] Parent\n  - [ ] child\nAfter')
        self.point(0, 8); self.tab()
        QTest.keyClick(self.editor, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(self.editor, Qt.Key_C, Qt.ControlModifier)
        self.events()
        self.assertTrue(self.editor.toPlainText().startswith('- [X] Parent'))
        self.assertEqual(self.visible(), [0, 2])
        QTest.keyClick(self.editor, Qt.Key_Right, Qt.ShiftModifier)
        self.events()
        self.assertTrue(self.editor.toPlainText().startswith('+ [X] Parent'))
        self.assertEqual(self.visible(), [0, 2])
        self.tab()
        self.assertEqual(self.visible(), [0, 1, 2])

    def test_grouped_structure_edits_and_undo_keep_the_same_fold(self):
        from ninemacs.tabs import replace_edits
        self.load('#+BEGIN_SRC python\npass\n#+END_SRC\nAfter')
        self.tab()
        original = Text(self.editor).value
        start = original.index('SRC')
        end = original.rindex('SRC')
        replace_edits(self.editor, [(start, start + 3, 'EXAMPLE'), (end, end + 3, 'EXAMPLE'),
                                    (0, 0, 'Before 🐈\n')])
        self.assertEqual(self.editor.org_folds.states, {1: 'folded'})
        self.assertEqual(self.visible(), [0, 1, 4])
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertEqual(self.visible(), [0, 3])
        self.editor.redo()
        self.assertEqual(self.visible(), [0, 1, 4])
        self.point(1); self.tab()
        self.assertEqual(self.visible(), list(range(5)))

    def test_inactive_buffer_edits_reconcile_folds_on_activation(self):
        self.tab()
        first = self.app.buffers.current
        original = self.editor
        self.app.new_document()
        Text(original).replace(0, 0, 'Before 🐈\n')
        self.app.buffers.activate(first)
        self.editor = self.app.editor
        self.assertEqual(self.editor.org_folds.states, {1: 'folded'})
        self.assertEqual(self.visible(), [0, 1, 7, 8, 9])
        self.app.set_buffer(LIST)
        self.assertFalse(self.editor.org_folds.states)
        self.assertEqual(self.visible(), list(range(9)))

    def test_unfolded_edits_do_not_parse_fold_structure(self):
        with patch.object(self.editor.org_folds, 'prepare', side_effect=AssertionError('Unnecessary fold scan')):
            self.point(0, 12)
            QTest.keyClicks(self.editor, 'typing')
            self.events()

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
