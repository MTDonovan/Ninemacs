"""Keyboard/mouse regression checks for lists, URLs, tab policies, and Read."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.lists import scan


class ListsUrlsTabsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.dialogs = []; self.events()

    def events(self):
        for _ in range(8): self.qt.processEvents()

    def tearDown(self):
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater()
        if hasattr(self.app, "console"): self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def buffer(self, text, point=0):
        self.app.set_buffer(text); self.app.editor.setFocus()
        Text(self.app.editor).select(point, point); self.events()

    def dialog(self, name):
        dialog = ConfigDialog(self.app, name); self.dialogs.append(dialog)
        dialog.show(); dialog.activateWindow(); dialog.editor.setFocus(); self.events()
        return dialog

    def test_save_button_uses_escaped_literal_ampersand(self):
        for name in ("init.py", "theme.toml", "custom.qss"):
            button = self.dialog(name).buttons.button(QDialogButtonBox.StandardButton.Save)
            self.assertEqual(button.text(), "Save && Reload")

    def test_default_code_tabs_insert_four_spaces_and_undo(self):
        self.app.show_console()
        editors = [self.app.console.input] + [self.dialog(name).editor for name in ("init.py", "theme.toml", "custom.qss")]
        for editor in editors:
            editor.setPlainText("🐈 value"); Text(editor).select(2, 2)
            QTest.keyClick(editor, Qt.Key.Key_Tab)
            self.assertEqual(editor.toPlainText(), "🐈     value")
            editor.undo(); self.assertEqual(editor.toPlainText(), "🐈 value")

    def test_code_multiline_indent_and_backtab_preserve_backward_region(self):
        editor = self.dialog("init.py").editor
        text = "one\n🐈 two\nuntouched"
        editor.setPlainText(text); Text(editor).select(10, 0)
        QTest.keyClick(editor, Qt.Key.Key_Tab)
        self.assertEqual(editor.toPlainText(), "    one\n    🐈 two\nuntouched")
        self.assertGreater(Text(editor).anchor, Text(editor).position)
        QTest.keyClick(editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(editor.toPlainText(), text)
        editor.undo(); self.assertEqual(editor.toPlainText(), "    one\n    🐈 two\nuntouched")

    def test_python_tab_configuration_updates_open_and_future_editors_and_reload(self):
        dialog = self.dialog("init.py")
        path = self.app.config_dir / "init.py"
        path.write_text('app.configure_tabs("python", width=8, insert_spaces=False)\napp.configure_tabs("toml", width=2)\n', encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        dialog.editor.setPlainText(""); QTest.keyClick(dialog.editor, Qt.Key.Key_Tab)
        self.assertEqual(dialog.editor.toPlainText(), "\t")
        self.assertEqual(dialog.editor.tab_width, 8)
        self.app.show_console(); self.assertFalse(self.app.console.input.insert_spaces)
        toml = self.dialog("theme.toml").editor; toml.setPlainText("")
        QTest.keyClick(toml, Qt.Key.Key_Tab); self.assertEqual(toml.toPlainText(), "  ")
        path.write_text("", encoding="utf-8"); self.app.reload_config(show_message=False)
        self.assertEqual(dialog.editor.tab_width, 4); self.assertTrue(dialog.editor.insert_spaces)

    def test_failed_tab_configuration_rolls_back_policies(self):
        self.app.configure_tabs("qss", width=6)
        before = {name: value.copy() for name, value in self.app.tab_settings.items()}
        (self.app.config_dir / "init.py").write_text('app.configure_tabs("qss", width=8)\nraise ValueError("stop")\n', encoding="utf-8")
        with patch.object(self.app, "error"):
            self.assertFalse(self.app.reload_config(show_message=False))
        self.assertEqual(self.app.tab_settings, before)
        editor = self.dialog("custom.qss").editor
        self.assertEqual(editor.tab_width, 6)

    def test_org_tab_folds_parent_alt_right_indents_and_leaf_tab_inserts_spaces(self):
        text = "- Parent 🐈\n  - Child\n    continuation\n- Sibling\n"
        self.buffer(text)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.assertFalse(self.app.editor.document().findBlockByNumber(1).isVisible())
        self.assertEqual(Text(self.app.editor).position, 0)
        self.app.unfold_all()
        QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.app.editor.toPlainText(), "  - Parent 🐈\n    - Child\n      continuation\n- Sibling\n")
        self.assertEqual(Text(self.app.editor).position, 2)
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)
        end = text.index("\n", text.index("- Sibling")); Text(self.app.editor).select(end, end)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.app.editor.toPlainText(), text[:end] + "  " + text[end:])
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_alt_arrows_indent_outdent_once_at_any_point_with_subtree_and_undo(self):
        text = '- Other\n- Parent 🐈\n  continuation\n  - Child\n- Sibling\n'
        expected = '- Other\n  - Parent 🐈\n    continuation\n    - Child\n- Sibling\n'
        for point in (text.index('- Parent'), text.index('Parent'), text.index('\n', text.index('Parent'))):
            self.buffer(text, point)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(self.app.editor.toPlainText(), expected)
            self.assertEqual(Text(self.app.editor).position, point + 2)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(self.app.editor.toPlainText(), text)
            self.assertEqual(Text(self.app.editor).position, point)
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), expected)
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_alt_indent_configured_width_preserves_region_and_updates_counts_in_one_undo(self):
        self.app.configure_tabs('org', width=4)
        text = '- [1/1] Parent\n    - [X] Child\n- [ ] Next 🐈'
        self.buffer(text)
        source = Text(self.app.editor); point = text.index('Next')
        source.select(len(text), point)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        expected = '- [1/2] Parent\n    - [X] Child\n    - [ ] Next 🐈'
        self.assertEqual(source.value, expected)
        self.assertEqual(source.value[slice(*source.selection)], 'Next 🐈')
        self.assertGreater(source.anchor, source.position)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(source.value, text)
        self.assertEqual(source.value[slice(*source.selection)], 'Next 🐈')
        self.app.editor.undo(); self.assertEqual(source.value, expected)
        self.app.editor.undo(); self.assertEqual(source.value, text)

    def test_alt_list_indent_root_boundary_protected_text_and_readonly(self):
        self.buffer('- Root\n  - Child', 3)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.app.editor.toPlainText(), '- Root\n  - Child')
        self.assertTrue(self.app.editor.hasFocus())
        text = '#+BEGIN_SRC text\n- Literal\n#+END_SRC\n\nPlain body\n- Item\n'
        for point in (text.index('Literal'), text.index('Plain')):
            self.buffer(text, point)
            for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                QTest.keyClick(self.app.editor, key, Qt.KeyboardModifier.AltModifier)
                self.assertEqual(self.app.editor.toPlainText(), text)
        self.buffer(text, text.index('Item')); self.app.editor.setReadOnly(True)
        try:
            for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                QTest.keyClick(self.app.editor, key, Qt.KeyboardModifier.AltModifier)
                self.assertEqual(self.app.editor.toPlainText(), text)
        finally:
            self.app.editor.setReadOnly(False)

    def test_org_backtab_moves_item_subtree_at_any_point_and_undo(self):
        text = "- Other\n  - Parent 🐈\n    continuation\n    - Child\n  - Sibling\n"
        expected = "- Other\n- Parent 🐈\n  continuation\n  - Child\n  - Sibling\n"
        for point in (text.index("  - Parent"), text.index("Parent"), text.index("\n", text.index("Parent"))):
            self.buffer(text, point)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(self.app.editor.toPlainText(), expected)
            self.assertEqual(Text(self.app.editor).position, max(text.index("  - Parent"), point - 2))
            self.assertTrue(self.app.editor.hasFocus())
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_org_backtab_preserves_backward_region_and_updates_counts_in_same_undo(self):
        text = "- [1/2] Parent\n  - [X] First\n  - [ ] Second 🐈\n- Other\n"
        self.buffer(text)
        point = text.index("Second")
        source = Text(self.app.editor); source.select(point + len("Second 🐈"), point)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(source.value, "- [1/1] Parent\n  - [X] First\n- [ ] Second 🐈\n- Other\n")
        self.assertEqual(source.value[slice(*source.selection)], "Second 🐈")
        self.assertGreater(source.anchor, source.position)
        self.app.editor.undo(); self.assertEqual(source.value, text)

    def test_org_backtab_handles_configured_width_partial_indent_and_tabs(self):
        self.app.configure_tabs("org", width=4)
        for text, expected in (("- Root\n - Child\n   - Grandchild", "- Root\n- Child\n  - Grandchild"),
                               ("- Root\n\t- Child\n\t  body\n\t  - Grandchild", "- Root\n    - Child\n      body\n      - Grandchild")):
            self.buffer(text, text.index("Child"))
            QTest.keyClick(self.app.editor, Qt.Key.Key_Backtab)
            self.assertEqual(self.app.editor.toPlainText(), expected)
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_org_backtab_root_noop_and_protected_source_block(self):
        self.buffer("- Root\n  - Child", 3)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.app.editor.toPlainText(), "- Root\n  - Child")
        self.assertTrue(self.app.editor.hasFocus())
        text = "#+BEGIN_SRC text\n  - Literal\n#+END_SRC\n"
        self.buffer(text, text.index("Literal"))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_heading_tab_keeps_folding_and_code_literal_lists_are_protected(self):
        self.buffer("* Heading\nBody\n"); QTest.keyClick(self.app.editor, Qt.Key.Key_Tab)
        self.assertIn(0, self.app.folded)
        text = "#+BEGIN_SRC python\n- [ ] [/] literal\n  - [ ] child\n#+END_SRC\n"
        self.buffer(text, text.index("literal"))
        self.app.toggle_checkbox(1); self.app.move_list_item(1); self.app.update_checkbox_counts()
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_shift_arrows_cycle_all_list_styles_forward_backward_with_sequential_numbers(self):
        text = ''.join(f'- Item {number}\n' for number in range(1, 13))
        self.buffer(text, text.index('Item 10'))
        for style in ('+', '.', ')', '-'):
            QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
            expected = ''.join((f'{number}{style}' if style in '.)' else style) + f' Item {number}\n' for number in range(1, 13))
            self.assertEqual(self.app.editor.toPlainText(), expected)
            source = Text(self.app.editor)
            self.assertEqual(source.value[source.position:source.position + 7], 'Item 10')
            self.assertIn('10.  Item 10' if style in '.)' else '\u2022  Item 10', self.app.preview.toPlainText())
            self.assertNotIn('<pre>', self.app.preview.toHtml())
        for style in (')', '.', '+', '-'):
            QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
            expected = ''.join((f'{number}{style}' if style in '.)' else style) + f' Item {number}\n' for number in range(1, 13))
            self.assertEqual(self.app.editor.toPlainText(), expected)
        self.app.editor.undo()
        self.assertTrue(self.app.editor.toPlainText().startswith('+ Item 1'))

    def test_shift_list_style_keeps_nested_levels_and_separate_lists_unchanged(self):
        text = '- Parent\n  - Child\n    - Grandchild\n  - Second child\n- Other\n  - Other child\n\n\n- Separate\n'
        self.buffer(text, text.index('Child'))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.app.editor.toPlainText(), text.replace('  - Child', '  + Child').replace('  - Second child', '  + Second child'))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)
        Text(self.app.editor).select(text.index('Parent'), text.index('Parent'))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        expected = text.replace('- Parent', '1) Parent').replace('\n- Other\n', '\n2) Other\n')
        self.assertEqual(self.app.editor.toPlainText(), expected)
        self.assertIn('1.  Parent', self.app.preview.toPlainText())
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_shift_list_style_preserves_unicode_region_boxes_cookies_and_continuations(self):
        text = '- [ ] [0/1] Parent 🐈\n  continuation\n  - [ ] Child\n- [X] Second 🐈'
        self.buffer(text)
        source = Text(self.app.editor); point = text.index('Second')
        source.select(len(text), point)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(source.value, text.replace('- [ ] [0/1]', '1) [ ] [0/1]').replace('\n- [X]', '\n2) [X]'))
        self.assertEqual(source.value[slice(*source.selection)], 'Second 🐈')
        self.assertGreater(source.anchor, source.position)
        self.app.editor.undo(); self.assertEqual(source.value, text)
        Text(self.app.editor).select(text.index('continuation'), text.index('continuation'))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(source.value, text.replace('- [ ] [0/1]', '+ [ ] [0/1]').replace('\n- [X]', '\n+ [X]'))

    def test_shift_list_style_protects_source_blocks_plain_body_and_readonly_buffer(self):
        text = '#+BEGIN_SRC text\n- Literal\n#+END_SRC\n\nPlain body\n- Item\n'
        for point in (text.index('Literal'), text.index('Plain')):
            self.buffer(text, point)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(self.app.editor.toPlainText(), text)
        self.buffer(text, text.index('Item'))
        self.app.editor.setReadOnly(True)
        try:
            QTest.keyClick(self.app.editor, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(self.app.editor.toPlainText(), text)
        finally:
            self.app.editor.setReadOnly(False)

    def test_move_item_with_subtree_and_continuation_preserves_region_and_undo(self):
        text = "- First\n  first continuation\n  - Child\n- Second 🐈\n  body\n- Third\n"
        self.buffer(text)
        source = Text(self.app.editor); start = text.index("First")
        source.select(start, start + 5)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(source.value, "- Second 🐈\n  body\n- First\n  first continuation\n  - Child\n- Third\n")
        self.assertEqual(source.value[slice(*source.selection)], "First")
        QTest.keyClick(self.app.editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(source.value, text)
        self.app.editor.undo(); self.assertTrue(source.value.startswith("- Second"))
        self.app.editor.undo(); self.assertEqual(source.value, text)

    def test_nested_movement_stays_in_respective_list_and_keeps_missing_eof_newline(self):
        text = "- Parent\n  - First\n  - Second 🐈\n- Other"
        self.buffer(text, text.index("Second"))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.app.editor.toPlainText(), "- Parent\n  - Second 🐈\n  - First\n- Other")
        before = self.app.editor.toPlainText()
        QTest.keyClick(self.app.editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.app.editor.toPlainText(), before)
        self.buffer("- A\n- Last 🐈", len("- A\n- Last 🐈"))
        QTest.keyClick(self.app.editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.app.editor.toPlainText(), "- Last 🐈\n- A")
        self.assertEqual(Text(self.app.editor).position, len("- Last 🐈"))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), "- A\n- Last 🐈")

    def test_ordered_move_renumbers_without_crossing_heading_boundaries(self):
        self.buffer("1. First\n2. Second\n* Heading\n1. Separate\n", 3)
        self.app.move_list_item(1)
        self.assertEqual(self.app.editor.toPlainText(), "1. Second\n2. First\n* Heading\n1. Separate\n")
        before = self.app.editor.toPlainText(); self.app.move_list_item(1)
        self.assertEqual(self.app.editor.toPlainText(), before)

    def test_checkbox_counts_short_and_standard_forms_and_single_undo(self):
        for parent in ("- [ ] [/] Parent", "- [/] Parent", "-[/] Parent"):
            text = parent + "\n  - [ ] Child 🐈\n  - [X] Done\n  - Ordinary\n"
            self.buffer(text, text.index("Child"))
            point = self.app.editor.textCursor().positionInBlock()
            QTest.keyClick(self.app.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(self.app.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            self.assertIn("[2/2]", self.app.editor.toPlainText())
            self.assertIn("- [X] Child 🐈", self.app.editor.toPlainText())
            self.assertEqual(self.app.editor.textCursor().blockNumber(), 1)
            self.assertEqual(self.app.editor.textCursor().positionInBlock(), point)
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_nested_statistics_percentage_partial_parent_and_parent_toggle(self):
        text = "- [ ] [/] Root\n  - [ ] [%] Branch\n    - [ ] One\n    - [X] Two\n  - [ ] Other\n"
        self.buffer(text); self.app.update_checkbox_counts()
        self.assertIn("- [-] [0/2] Root", self.app.editor.toPlainText())
        self.assertIn("- [-] [50%] Branch", self.app.editor.toPlainText())
        self.app.toggle_checkbox(2)
        self.assertIn("- [-] [1/2] Root", self.app.editor.toPlainText())
        self.assertIn("- [X] [100%] Branch", self.app.editor.toPlainText())
        self.app.toggle_checkbox(0)
        self.assertIn("- [X] [2/2] Root", self.app.editor.toPlainText())
        self.assertNotIn("[ ]", self.app.editor.toPlainText())
        self.app.toggle_checkbox(0)
        self.assertIn("- [ ] [0/2] Root", self.app.editor.toPlainText())
        self.assertIn("- [ ] [0%] Branch", self.app.editor.toPlainText())

    def test_cookie_command_zero_children_literal_examples_and_manual_checkbox(self):
        text = "- [/] Empty\n- Parent ~[/]~\n  - [ ] Child\n"
        self.buffer(text); self.app.toggle_checkbox(0)
        self.assertIn("- [0/0] Empty", self.app.editor.toPlainText())
        self.assertIn("~[/]~", self.app.editor.toPlainText())
        source = Text(self.app.editor); p = source.value.index("[ ]") + 1
        source.replace(p, p + 1, "X"); self.app.update_checkbox_counts()
        self.assertIn("~[/]~", source.value)

    def test_read_counter_and_description_are_on_one_row_and_checkbox_click_updates_counts(self):
        text = "- [ ] [/] Example line 1\n  - [ ] Example line 2\n  - [ ] Example line 3\n"
        self.buffer(text); self.app.set_mode("read"); self.events()
        self.assertEqual(self.app.preview.toPlainText().splitlines()[0], "☐  [/] Example line 1")
        cursor = self.app.preview.document().find("Example line 2")
        block_cursor = QTextCursor(cursor.block())
        position = self.app.preview.cursorRect(block_cursor).center() + QPoint(3, 0)
        QTest.mouseClick(self.app.preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, position)
        self.events()
        self.assertIn("[1/2]", self.app.editor.toPlainText())
        self.assertTrue(self.app.preview.toPlainText().startswith("☐  [1/2] Example line 1"))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_meta_return_updates_counter_in_one_undo(self):
        text = "- [1/1] Parent\n  - [X] First\n"
        self.buffer(text, len(text) - 1)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        self.assertIn("[1/2]", self.app.editor.toPlainText())
        self.assertTrue(self.app.editor.toPlainText().endswith("\n  - [ ] \n"))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_plain_urls_highlight_and_read_anchors_preserve_punctuation_and_balanced_paths(self):
        text = "🐈 https://example.com/a_b?q=1&x=2. www.example.org; https://en.example.org/wiki/Thing_(name).\n"
        self.buffer(text)
        for label, target in (("https://example.com/a_b?q=1&x=2", "https://example.com/a_b?q=1&x=2"),
                              ("www.example.org", "https://www.example.org"),
                              ("https://en.example.org/wiki/Thing_(name)", "https://en.example.org/wiki/Thing_(name)")):
            cursor = self.app.preview.document().find(label)
            self.assertEqual(cursor.charFormat().anchorHref(), target)
        ranges = self.app.editor.document().firstBlock().layout().formats()
        self.assertTrue(any(item.format.fontUnderline() and item.format.foreground().color().name() == self.app.theme.get("org.link") for item in ranges))
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_write_ctrl_click_and_read_click_open_urls_without_changing_source_region(self):
        self.buffer("🐈 https://example.com/path.\n"); self.app.set_mode("source"); self.events()
        source = Text(self.app.editor); source.select(0, 1)
        cursor = QTextCursor(self.app.editor.document()); cursor.setPosition(6)
        point = self.app.editor.cursorRect(cursor).center()
        before = (source.anchor, source.position, source.value)
        with patch("ninemacs.app.QDesktopServices.openUrl") as opened:
            QTest.mouseClick(self.app.editor.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, point)
            self.assertEqual(opened.call_args[0][0].toString(), "https://example.com/path")
        self.assertEqual((source.anchor, source.position, source.value), before)
        self.app.set_mode("read"); self.events()
        cursor = self.app.preview.document().find("https://example.com/path")
        cursor.setPosition(cursor.selectionStart() + 3)
        point = self.app.preview.cursorRect(cursor).center()
        with patch("ninemacs.app.QDesktopServices.openUrl") as opened:
            QTest.mouseClick(self.app.preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            self.assertEqual(opened.call_args[0][0].toString(), "https://example.com/path")

    def test_literal_code_urls_are_not_active_links(self):
        text = "~https://example.com/inline~\n\n#+BEGIN_SRC python\nurl = 'https://example.com/source'\n#+END_SRC\n"
        self.buffer(text)
        for value in ("https://example.com/inline", "https://example.com/source"):
            cursor = self.app.preview.document().find(value)
            self.assertEqual(cursor.charFormat().anchorHref(), "")
            source = Text(self.app.editor); source.select(text.index(value) + 3, text.index(value) + 3)
            point = self.app.editor.cursorRect().center()
            self.assertIsNone(self.app.editor.url_at(point))

    def test_read_has_no_line_numbers_even_after_config_and_toggle(self):
        self.buffer("* One\nBody\n"); self.app.set_mode("read"); self.events()
        for visible in (False, True):
            self.app.set_line_numbers(visible); self.app.preview.set_line_numbers(visible)
            self.app.apply_theme(); self.events()
            self.assertFalse(self.app.preview.line_numbers)
            self.assertFalse(self.app.preview.gutter.isVisible())
            margins = self.app.preview.viewportMargins()  # centred column, no gutter
            self.assertEqual(margins.left(), margins.right())
            self.assertEqual(self.app.editor.line_numbers, visible)
        self.assertTrue(self.app.preview.source_map)

    def test_read_scroll_past_bottom_survives_resize_font_theme_and_render_without_source_edits(self):
        for text in ("#+TITLE: One large title\n", "\n".join("Paragraph words " * 10 for _ in range(20)), "| A | B |\n| C | D |\n"):
            self.buffer(text); self.app.set_mode("read"); self.events()
            before = (self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position)
            for size in ((900, 600), (1200, 800)):
                self.app.resize(*size); self.app.appearance["reading"] = {"font": self.app.preview.font().family(), "size": 16}
                self.app.apply_theme(); self.events()
                preview = self.app.preview; block = preview.document().lastBlock()
                while not block.text() and block.previous().isValid(): block = block.previous()
                cursor = QTextCursor(block); cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                preview.verticalScrollBar().setValue(preview.verticalScrollBar().maximum()); self.events()
                self.assertAlmostEqual(preview.cursorRect(cursor).y(), preview.document().documentMargin(), delta=4)
                self.assertEqual((self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position), before)


if __name__ == "__main__":
    unittest.main()
