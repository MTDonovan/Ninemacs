"""Indentation guides on actual editor layouts and painted Qt viewports."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtGui import QColor, QTextCursor, QFont
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.indent_guides import guide_lines, depths


class IndentGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.dialogs = []
        self.app.show()
        self.app.set_mode("source")
        self.events()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
        if hasattr(self.app, "console"):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.events()
        self.temp.cleanup()

    def python(self, text):
        path = self.directory / "example.py"
        path.write_text(text, encoding="utf-8")
        self.app.open_document(path, check_unsaved=False)
        self.events()
        return self.app.editor

    def dialog(self, name):
        dialog = ConfigDialog(self.app, name)
        self.dialogs.append(dialog)
        dialog.show()
        self.events()
        return dialog.editor

    def assert_painted(self, editor):
        editor.clearFocus()
        self.events()
        lines = guide_lines(editor)
        self.assertTrue(lines)
        image = editor.viewport().grab().toImage()
        expected = QColor(self.app.theme.get("editor.indent_guide_color"))
        def pixels(image, line):
            ratio = image.devicePixelRatio()
            x = line.x1() * ratio
            y = round((line.y1() + line.y2()) / 2 * ratio)
            return [image.pixelColor(column, y) for column in range(math.floor(x), math.ceil(x) + 1)]
        for line in lines:
            self.assertIn(expected, pixels(image, line))
        editor.set_indent_guides(False)
        self.events()
        image = editor.viewport().grab().toImage()
        first = lines[0]
        self.assertNotIn(expected, pixels(image, first))
        editor.set_indent_guides(True)

    def test_painted_in_write_config_and_live_input_for_both_themes(self):
        python = self.python("if True:\n    print('one')\n        print('two')")
        editors = [python] + [self.dialog(name) for name in ("init.py", "theme.toml", "custom.qss")]
        self.app.show_console()
        editors.append(self.app.console.input)
        for editor in editors[1:]:
            editor.setPlainText("top\n    one\n        two")
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme)
            self.app.apply_theme()
            self.events()
            for editor in editors:
                self.assert_painted(editor)
        self.assertFalse(hasattr(self.app.console.output, "indent_guides"))
        self.assertFalse(hasattr(self.app.preview, "indent_guides"))
        self.app.document.saved_text = self.app.document.text
        org = self.directory / "example.org"
        org.write_text("- parent\n  - child\n    - grandchild", encoding="utf-8")
        self.app.open_document(org, check_unsaved=False)
        self.events()
        self.assertEqual(self.app.editor.tab_width, 2)
        self.assertEqual(len(guide_lines(self.app.editor)), 3)
        self.assert_painted(self.app.editor)

    def test_guides_follow_real_tab_layout_font_width_and_gutter(self):
        editor = self.python(" \t    body")
        for width in (4, 2, 8):
            self.app.configure_tabs("python", width=width, insert_spaces=False)
            for family in ("DejaVu Sans Mono", "DejaVu Sans"):
                editor.setFont(QFont(family, 16))
                self.app.style_tabs(editor)
                self.events()
                lines = guide_lines(editor)
                self.assertEqual(len(lines), (width + 4) // width)
                for guide, index in zip(lines[:2], (0, 2)):
                    cursor = QTextCursor(editor.document())
                    cursor.setPosition(index)
                    self.assertAlmostEqual(guide.x1(), editor.cursorRect(cursor).x(), delta=1)
                x = lines[0].x1()
                editor.set_line_numbers(not editor.line_numbers)
                self.events()
                self.assertEqual(guide_lines(editor)[0].x1(), x)
        editor.setPlainText("\t\tbody\n\n\t\tbody")
        self.events()
        lines = guide_lines(editor)
        self.assertEqual([line.x1() for line in lines[0:2]], [line.x1() for line in lines[2:4]])
        self.assertEqual([line.x1() for line in lines[0:2]], [line.x1() for line in lines[4:6]])

    def test_empty_rows_continue_blocks_and_edits_invalidate_depths(self):
        editor = self.python("top\n    one\n\n        two\n\n    three\n\nend\n")
        # Empty rows bridge the indentation shared by their neighbors.
        self.assertEqual(len(guide_lines(editor)), 6)
        original = editor.toPlainText()
        Text(editor).replace(original.index("    three"), original.index("    three") + 4, "")
        self.events()
        self.assertEqual(len(guide_lines(editor)), 4)
        editor.undo()
        self.events()
        self.assertEqual(editor.toPlainText(), original)
        self.assertEqual(len(guide_lines(editor)), 6)
        editor.setPlainText("top\n\nend\n")
        self.events()
        self.assertEqual(guide_lines(editor), [])

    def test_guides_refresh_while_a_multiline_edit_block_is_open(self):
        editor = self.python("top\n    one")
        self.assertEqual(depths(editor), [0, 4])
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        try:
            for suffix, expected in (("\n        two", [0, 4, 8]),
                                     ("\n    three", [0, 4, 8, 4])):
                cursor.insertText(suffix)
                self.events()
                self.assertEqual(depths(editor), expected)
                self.assertEqual(len(guide_lines(editor)), sum(expected) // 4)
                self.assertFalse(editor.viewport().grab().isNull())
        finally:
            cursor.endEditBlock()
        editor.undo()
        self.assertEqual(editor.toPlainText(), "top\n    one")
        self.assertEqual(depths(editor), [0, 4])

    def test_wrapping_folding_and_scrolling_keep_guides_off_body_text(self):
        editor = self.python("    " + "long body text " * 80 + "\n        nested\n" + "    next\n" * 100)
        editor.setFixedSize(280, 180)
        self.events()
        block = editor.document().firstBlock()
        self.assertGreater(block.layout().lineCount(), 1)
        first = guide_lines(editor)[0]
        self.assertLessEqual(first.y2() - first.y1(), block.layout().lineAt(0).height())
        block.setVisible(False)
        editor.document().markContentsDirty(0, editor.document().characterCount())
        self.events()
        self.assertTrue(guide_lines(editor))
        block.setVisible(True)
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.events()
        editor.horizontalScrollBar().setValue(100)
        self.events()
        self.assertEqual(guide_lines(editor), [])
        editor.horizontalScrollBar().setValue(0)
        editor.verticalScrollBar().setValue(40)
        self.events()
        self.assertTrue(guide_lines(editor))
        self.assertTrue(all(0 <= line.x1() < editor.viewport().width() and line.y1() <= editor.viewport().height()
                            for line in guide_lines(editor)))
        editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
        self.events()
        self.assertTrue(all(line.y2() < editor.viewport().height() / 2 for line in guide_lines(editor)))

    def test_toggle_persists_and_config_reload_safe_mode_and_rollback(self):
        config = self.dialog("init.py")
        self.app.commands.execute("view-toggle-indent-guides")
        self.assertFalse(config.indent_guides)
        preferences = self.app.config_dir / "view.json"
        self.assertFalse(json.loads(preferences.read_text(encoding="utf-8"))["indent_guides"])
        other = Ninemacs(self.app.config_dir)
        self.assertFalse(other.editor.indent_guides)
        other.close()
        other.deleteLater()
        self.app.config_dir.joinpath("theme.toml").write_text('[editor]\nindent_guides = true\nindent_guide_color = "#654321"\n', encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertTrue(config.indent_guides)
        self.app.config_dir.joinpath("init.py").write_text('app.set_indent_guides(False)\nraise ValueError("failed")\n', encoding="utf-8")
        with patch.object(self.app, "error"):
            self.assertFalse(self.app.reload_config(show_message=False))
        self.assertTrue(config.indent_guides)
        self.app.config_dir.joinpath("init.py").write_text('app.set_indent_guides(False)\n', encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertFalse(self.dialog("custom.qss").indent_guides)
        safe = Ninemacs(self.app.config_dir, safe_mode=True)
        self.assertTrue(safe.editor.indent_guides)
        before = preferences.read_bytes()
        safe.set_indent_guides(False, persist=True)
        self.assertEqual(preferences.read_bytes(), before)
        safe.close()
        safe.deleteLater()

    def test_paint_and_toggle_preserve_unicode_region_undo_and_file_bytes(self):
        path = self.directory / "preserved.py"
        raw = b"\xef\xbb\xbf" + "if True:\r\n    name = '🐈 café'\r\n".encode("utf-8")
        path.write_bytes(raw)
        self.app.open_document(path, check_unsaved=False)
        editor = self.app.editor
        Text(editor).select(22, 15)
        cursor = editor.textCursor()
        expected = (cursor.anchor(), cursor.position())
        for enabled in (False, True, False, True):
            self.app.set_indent_guides(enabled)
            editor.viewport().grab()
            self.events()
            self.assertEqual((editor.textCursor().anchor(), editor.textCursor().position()), expected)
            self.assertFalse(editor.document().isUndoAvailable())
            self.assertFalse(self.app.document.dirty)
        self.app.document.save(path)
        self.assertEqual(path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
