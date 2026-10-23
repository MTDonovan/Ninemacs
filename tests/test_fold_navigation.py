"""Cursor movement treats folded Org subtrees as hidden source."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class FoldNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.show(); self.app.activateWindow(); self.app.set_mode("source")
        self.editor = self.app.editor
        self.value = "* Café 🐈\nhidden one\n** Child\nhidden two\n-----\n* Next\nvisible\n"
        self.app.set_buffer(self.value)
        self.app.document.saved_text = self.value
        self.events()
        self.app.toggle_fold(0)
        self.editor.setFocus(); self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(4):
            self.qt.processEvents()

    def point(self, row, end=False, column=0):
        block = self.editor.document().findBlockByNumber(row)
        cursor = QTextCursor(block)
        if end:
            cursor.movePosition(QTextCursor.EndOfBlock)
        else:
            cursor.setPosition(block.position() + column)
        self.editor.setTextCursor(cursor)
        self.events()

    def key(self, key, modifier=Qt.NoModifier):
        QTest.keyClick(self.editor, key, modifier); self.events()
        self.assertTrue(self.editor.textCursor().block().isVisible())
        self.assertEqual(self.app.folded, {0})
        self.assertEqual(self.editor.toPlainText(), self.value)
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.assertFalse(self.app.document.dirty)

    def test_vertical_native_and_emacs_navigation_preserves_column(self):
        for down, up, modifier in ((Qt.Key_Down, Qt.Key_Up, Qt.NoModifier),
                                   (Qt.Key_N, Qt.Key_P, Qt.ControlModifier)):
            with self.subTest(modifier=modifier):
                self.point(0, column=2)
                self.key(down, modifier)
                self.assertEqual(self.editor.textCursor().blockNumber(), 5)
                self.assertEqual(self.editor.textCursor().positionInBlock(), 2)
                self.assertFalse(self.editor.textCursor().visualNavigation())
                self.key(up, modifier)
                self.assertEqual(self.editor.textCursor().blockNumber(), 0)
                self.assertEqual(self.editor.textCursor().positionInBlock(), 2)

    def test_characters_and_words_skip_both_directions_with_unicode(self):
        for forward, backward, modifier in ((Qt.Key_Right, Qt.Key_Left, Qt.NoModifier),
                                            (Qt.Key_F, Qt.Key_B, Qt.ControlModifier),
                                            (Qt.Key_F, Qt.Key_B, Qt.AltModifier)):
            with self.subTest(modifier=modifier):
                self.point(0, end=True)
                end = Text(self.editor).position
                self.key(forward, modifier)
                self.assertEqual(Text(self.editor).position, self.value.index("* Next"))
                self.key(backward, modifier)
                self.assertEqual(Text(self.editor).position, end)

    def test_active_mark_and_native_selection_keep_the_visible_endpoint(self):
        self.point(0, column=2)
        anchor = Text(self.editor).position
        self.key(Qt.Key_Space, Qt.ControlModifier)
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.assertTrue(self.app.editing.marks.get(self.editor))
        self.assertEqual(Text(self.editor).anchor, anchor)
        self.assertEqual(self.editor.textCursor().blockNumber(), 5)
        self.assertIn("hidden one", self.editor.textCursor().selectedText())
        self.key(Qt.Key_G, Qt.ControlModifier)
        self.point(5)
        anchor = Text(self.editor).position
        self.key(Qt.Key_Up, Qt.ShiftModifier)
        self.assertEqual(Text(self.editor).anchor, anchor)
        self.assertEqual(self.editor.textCursor().blockNumber(), 0)
        self.point(5)
        self.key(Qt.Key_Left, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(Text(self.editor).anchor, anchor)
        self.assertEqual(self.editor.textCursor().blockNumber(), 0)

    def test_folded_final_subtree_end_and_page_commands_stay_visible(self):
        self.value = "* Last 🐈\nhidden\n** Child\nlast hidden"
        self.app.set_buffer(self.value); self.app.document.saved_text = self.value
        self.app.toggle_fold(0); self.events()
        for key, modifier in ((Qt.Key_Right, Qt.NoModifier), (Qt.Key_Down, Qt.NoModifier),
                              (Qt.Key_End, Qt.ControlModifier), (Qt.Key_PageDown, Qt.NoModifier),
                              (Qt.Key_F, Qt.ControlModifier), (Qt.Key_N, Qt.ControlModifier),
                              (Qt.Key_F, Qt.AltModifier), (Qt.Key_V, Qt.ControlModifier),
                              (Qt.Key_Greater, Qt.AltModifier | Qt.ShiftModifier)):
            with self.subTest(key=key, modifier=modifier):
                self.point(0, end=True)
                end = Text(self.editor).position
                self.key(key, modifier)
                self.assertEqual(Text(self.editor).position, end)

    def test_collapsing_around_point_moves_it_to_heading_and_nested_folds_survive(self):
        self.app.toggle_fold(0)
        self.app.toggle_fold(2)
        self.point(1, column=3)
        self.app.toggle_fold(0); self.events()
        self.assertEqual(self.editor.textCursor().blockNumber(), 0)
        self.assertEqual(self.app.folded, {0, 2})
        self.app.toggle_fold(0); self.events()
        self.assertTrue(self.editor.document().findBlockByNumber(2).isVisible())
        self.assertFalse(self.editor.document().findBlockByNumber(3).isVisible())
        self.point(2)
        self.app.editing.move(self.editor, QTextCursor.Down)
        self.assertEqual(self.editor.textCursor().blockNumber(), 5)
        self.assertEqual(self.app.folded, {2})

    def test_wrapped_heading_uses_visual_lines_and_unfolded_movement_is_unchanged(self):
        self.app.toggle_fold(0)
        self.value = "* " + "long heading " * 70 + "\nbody\n* Next\n"
        self.app.set_buffer(self.value); self.app.document.saved_text = self.value
        self.app.toggle_fold(0); self.events(); self.point(0)
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.assertEqual(self.editor.textCursor().blockNumber(), 0)
        self.assertGreater(self.editor.textCursor().position(), 0)
        self.point(0, end=True)
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.assertEqual(self.editor.textCursor().blockNumber(), 2)
        self.app.toggle_fold(0); self.point(0, end=True)
        self.app.editing.move(self.editor, QTextCursor.NextCharacter)
        self.assertEqual(self.editor.textCursor().blockNumber(), 1)

    def test_editing_another_section_preserves_fold_after_refresh_undo_and_redo(self):
        for mode in ('source', 'split'):
            with self.subTest(mode=mode):
                self.app.set_buffer(self.value)
                self.app.document.saved_text = self.value
                self.app.toggle_fold(0)
                self.app.set_mode(mode)
                self.point(6, end=True)
                QTest.keyClicks(self.editor, ' edited')
                point = Text(self.editor).position
                self.events()
                self.assertEqual(self.app.folded, {0})
                self.assertFalse(self.editor.document().findBlockByNumber(1).isVisible())
                self.app.refresh_document()
                self.assertEqual(self.app.folded, {0})
                self.assertFalse(self.editor.document().findBlockByNumber(3).isVisible())
                self.assertEqual(Text(self.editor).position, point)
                self.assertNotIn('hidden one', self.app.preview.toPlainText())
                self.editor.undo(); self.events()
                self.assertEqual(self.editor.toPlainText(), self.value)
                self.assertEqual(self.app.folded, {0})
                self.editor.redo(); self.events()
                self.assertEqual(self.app.folded, {0})
                self.app.unfold_all()
                self.assertTrue(self.editor.document().findBlockByNumber(1).isVisible())

    def test_newlines_above_nested_headings_track_folds_through_undo_and_redo(self):
        self.app.toggle_fold(2)
        source = Text(self.editor)
        source.replace(0, 0, 'Before 🐈\n\n')
        self.assertEqual(self.app.folded, {2, 4})
        self.assertFalse(self.editor.document().findBlockByNumber(3).isVisible())
        self.assertTrue(self.editor.document().findBlockByNumber(7).isVisible())
        self.app.refresh_document()
        self.editor.undo(); self.events()
        self.assertEqual(self.app.folded, {0, 2})
        self.editor.redo(); self.events()
        self.assertEqual(self.app.folded, {2, 4})
        self.app.toggle_fold(2)
        self.assertTrue(self.editor.document().findBlockByNumber(4).isVisible())
        self.assertFalse(self.editor.document().findBlockByNumber(5).isVisible())

    def test_tab_can_reopen_a_moved_heading_before_background_parse_finishes(self):
        Text(self.editor).replace(0, 0, 'Intro 🐈\n')
        self.app.timer.stop()
        self.assertNotIn(1, [heading.line for heading in self.app.parser.headings])
        value = self.editor.toPlainText()
        self.point(1)
        QTest.keyClick(self.editor, Qt.Key_Tab)
        self.assertFalse(self.app.folded)
        self.assertTrue(self.editor.document().findBlockByNumber(2).isVisible())
        self.assertEqual(self.editor.toPlainText(), value)

    def test_hidden_body_edits_and_new_sibling_recompute_heading_boundaries(self):
        source = Text(self.editor)
        point = source.value.index('hidden one')
        source.replace(point, point, 'new hidden 🐈\n')
        self.assertEqual(self.app.folded, {0})
        self.assertFalse(self.editor.document().findBlockByNumber(1).isVisible())
        self.assertFalse(self.editor.document().findBlockByNumber(5).isVisible())
        self.assertTrue(self.editor.document().findBlockByNumber(6).isVisible())
        point = source.value.index('hidden one')
        source.replace(point, point, '* New sibling\n')
        self.assertFalse(self.editor.document().findBlockByNumber(1).isVisible())
        self.assertTrue(self.editor.document().findBlockByNumber(2).isVisible())
        self.assertTrue(self.editor.document().findBlockByNumber(3).isVisible())
        self.app.refresh_document()
        self.assertNotIn('new hidden 🐈', self.app.preview.toPlainText())
        self.assertIn('hidden one', self.app.preview.toPlainText())

    def test_editing_heading_title_retains_fold_but_removing_heading_drops_it(self):
        source = Text(self.editor)
        source.replace(2, len('* Café 🐈'), 'Renamed 🦊')
        self.assertEqual(self.app.folded, {0})
        self.assertFalse(self.editor.document().findBlockByNumber(1).isVisible())
        source.replace(0, source.value.index('* Next'), '')
        self.assertFalse(self.app.folded)
        self.assertTrue(self.editor.document().findBlockByNumber(1).isVisible())

    def test_heading_folds_are_buffer_local_and_track_edits_in_inactive_buffer(self):
        first = self.app.buffers.current
        self.app.new_document()
        second = self.app.buffers.current
        self.app.set_buffer('* Other\nother body\n* Open\nvisible\n')
        self.app.toggle_fold(0)
        Text(first.editor).replace(0, 0, 'Intro 🐈\n')
        self.assertEqual(self.app.folded, {0})
        self.app.buffers.activate(first)
        self.editor = self.app.editor
        self.assertEqual(self.app.folded, {1})
        self.assertFalse(self.editor.document().findBlockByNumber(2).isVisible())
        self.app.buffers.activate(second)
        self.assertEqual(self.app.folded, {0})
        self.assertFalse(self.app.editor.document().findBlockByNumber(1).isVisible())

    def test_heading_list_and_block_folds_survive_the_same_edit(self):
        value = '* Parent\n- List\n  - child\n#+begin_src python\nprint(1)\n#+end_src\n* Next\nvisible'
        self.app.set_buffer(value)
        self.point(1); self.assertTrue(self.editor.org_folds.cycle())
        self.point(3); self.assertTrue(self.editor.org_folds.cycle())
        self.app.toggle_fold(0)
        Text(self.editor).replace(0, 0, 'Intro 🐈\n')
        self.app.refresh_document()
        self.assertEqual(self.app.folded, {1})
        self.assertEqual(self.editor.org_folds.states, {2: 'folded', 4: 'folded'})
        self.app.toggle_fold(1)
        self.assertTrue(self.editor.document().findBlockByNumber(2).isVisible())
        self.assertFalse(self.editor.document().findBlockByNumber(3).isVisible())
        self.assertTrue(self.editor.document().findBlockByNumber(4).isVisible())
        self.assertFalse(self.editor.document().findBlockByNumber(5).isVisible())
