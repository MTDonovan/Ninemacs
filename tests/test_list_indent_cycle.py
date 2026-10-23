"""Empty Org items cycle through meaningful indentation with real Tab keys."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import re
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.lists import scan


class ListIndentCycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show()
        self.app.activateWindow()
        self.app.set_mode("source")
        self.editor = self.app.editor

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def buffer(self, text, point=None):
        self.app.set_buffer(text)
        self.editor = self.app.editor
        point = len(text) if point is None else point
        Text(self.editor).select(point, point)
        self.editor.setFocus()
        self.qt.processEvents()

    def tab(self):
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.qt.processEvents()
        source = Text(self.editor)
        line = self.editor.textCursor().block().text()
        self.assertEqual(source.position, source.value.rfind("\n", 0, source.position) + 1 + len(line))
        self.assertEqual(source.anchor, source.position)
        self.assertTrue(self.editor.hasFocus())
        return len(re.match(r"[ \t]*", line)[0].expandtabs(8))

    def test_new_meta_return_item_cycles_child_ancestor_origin_and_restarts(self):
        self.buffer("- Root 🐈\n  - Previous")
        QTest.keyClick(self.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        original = self.editor.toPlainText()
        self.assertTrue(original.endswith("\n  - "))
        for expected in (4, 0, 2, 4, 0, 2):
            self.assertEqual(self.tab(), expected)
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertIsNone(self.editor.list_indent_cycle)

    def test_deeper_cycles_follow_ancestors_and_existing_child_levels(self):
        self.buffer("- Root\n  - Parent\n    - Previous\n    - ")
        self.assertEqual([self.tab() for _ in range(5)], [6, 2, 0, 4, 6])
        # Descending under a previous item reuses its existing child levels.
        self.buffer("- Previous\n    + Branch\n       - Leaf\n- ")
        self.assertEqual([self.tab() for _ in range(4)], [4, 7, 9, 0])

    def test_numeric_bullet_width_configured_step_and_original_tabs(self):
        self.buffer("10. Previous\n11. ")
        self.assertEqual([self.tab() for _ in range(2)], [4, 0])
        self.assertTrue(self.editor.toPlainText().endswith("11. "))
        self.app.configure_tabs("org", width=4)
        self.buffer("- Root\n    - Previous\n    - ")
        self.assertEqual([self.tab() for _ in range(3)], [8, 0, 4])
        original = "- Root\n\t- Previous\n\t- "
        self.buffer(original)
        self.assertEqual([self.tab() for _ in range(3)], [12, 0, 8])
        self.assertEqual(self.editor.toPlainText(), original)

    def test_empty_first_or_middle_items_do_not_acquire_invalid_parents(self):
        for text, point in (("- ", 2), ("- Root\n  - \n  - Following", 11)):
            self.buffer(text, point)
            for _ in range(2):
                QTest.keyClick(self.editor, Qt.Key.Key_Tab)
                self.assertEqual(self.editor.toPlainText(), text)
                self.assertTrue(self.editor.hasFocus())
        # With no preceding sibling, a last child can first move outward.
        self.buffer("- Root\n  - ")
        self.assertEqual([self.tab() for _ in range(2)], [0, 2])
        # A following sibling prevents promotion that would change its parent.
        text = "- Root\n  - Previous\n  - \n  - Following"
        self.buffer(text, text.index("\n  - Following"))
        self.assertEqual([self.tab() for _ in range(2)], [4, 2])

    def test_cycle_survives_background_refresh_and_resets_after_other_commands(self):
        self.buffer("- Root\n  - Previous\n  - ")
        self.assertEqual(self.tab(), 4)
        QTest.qWait(140)
        self.assertEqual(self.tab(), 0)
        QTest.keyClick(self.editor, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        # C-g interrupts the old cycle: this root item now starts a new one.
        self.assertEqual(self.tab(), 2)
        self.assertEqual(self.tab(), 4)
        end = Text(self.editor).position
        Text(self.editor).select(end - 1, end - 1)
        Text(self.editor).select(end, end)
        self.assertEqual(self.tab(), 2)
        QTest.keyClicks(self.editor, "x")
        QTest.keyClick(self.editor, Qt.Key.Key_Backspace)
        self.assertEqual(self.tab(), 4)
        self.editor.undo()
        self.assertIsNone(self.editor.list_indent_cycle)
        self.assertEqual(self.tab(), 4)

    def test_checkbox_statistics_and_indent_form_one_undo_step(self):
        original = "- [1/2] Root\n  - [X] Previous\n  - [ ] "
        self.buffer(original)
        self.assertEqual(self.tab(), 4)
        self.assertEqual(self.editor.toPlainText(), "- [0/1] Root\n  - [ ] Previous\n    - [ ] ")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertIsNone(self.editor.list_indent_cycle)
        self.assertEqual(self.tab(), 4)

    def test_indented_star_stays_a_list_item_and_restores_its_marker(self):
        original = "- Root\n  + Previous\n  * "
        self.buffer(original)
        for expected in (4, 0, 2):
            self.assertEqual(self.tab(), expected)
            self.assertEqual(len(scan(self.editor.toPlainText())), 3)
        self.assertEqual(self.editor.toPlainText(), original)

    def test_focus_mouse_and_buffer_switch_interrupt_the_cycle(self):
        original = "- Root\n  - Previous\n  - "
        self.buffer(original)
        self.assertEqual(self.tab(), 4)
        QTest.mouseClick(self.editor.viewport(), Qt.MouseButton.LeftButton,
                         pos=self.editor.cursorRect().center())
        Text(self.editor).select(len(self.editor.toPlainText()), len(self.editor.toPlainText()))
        self.assertIsNone(self.editor.list_indent_cycle)
        self.assertEqual(self.tab(), 2)
        other = QLineEdit(self.app)
        other.show(); other.setFocus(); self.qt.processEvents()
        self.assertIsNone(self.editor.list_indent_cycle)
        self.editor.setFocus()
        self.assertEqual(self.tab(), 4)
        first = self.app.buffers.current
        self.app.new_document()
        self.app.buffers.activate(first)
        self.editor = self.app.editor
        self.assertIsNone(self.editor.list_indent_cycle)

    def test_text_selection_code_and_nonempty_items_keep_their_tab_behavior(self):
        self.buffer("- Previous\n- Text")
        original = self.editor.toPlainText()
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), original + "  ")
        self.editor.undo()
        text = "- Previous\n- "
        self.buffer(text)
        Text(self.editor).select(len(text) - 1, len(text))
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), text[:-1] + "  ")
        self.assertIsNone(self.editor.list_indent_cycle)
        text = "#+BEGIN_SRC text\n- Previous\n- \n#+END_SRC\n"
        self.buffer(text, text.index("\n#+END_SRC"))
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertIsNone(self.editor.list_indent_cycle)
        self.assertEqual(self.editor.toPlainText(), text[:text.index("\n#+END_SRC")] + "\t" + text[text.index("\n#+END_SRC"):])

    def test_read_only_and_custom_tab_bindings_do_not_resume_a_stale_cycle(self):
        original = "- Root\n  - Previous\n  - "
        self.buffer(original)
        self.editor.setReadOnly(True)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), original)
        self.editor.setReadOnly(False)
        self.editor.setFocus()
        self.assertEqual(self.tab(), 4)
        calls = []
        self.app.command("custom-tab", title="Custom Tab")(lambda app: calls.append(True))
        self.app.bind("Tab", "custom-tab")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(calls, [True])
        self.assertIsNone(self.editor.list_indent_cycle)


if __name__ == "__main__":
    unittest.main()
