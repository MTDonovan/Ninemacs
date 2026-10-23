"""Org strike decorations preserve nested styles and source-editing state."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QFont, QTextCharFormat
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text, utf16


class OrgStrikethroughTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def format_at(self, row, point):
        block = self.app.editor.document().findBlockByNumber(row)
        position = utf16(block.text(), point)
        for item in block.layout().formats():
            if item.start <= position < item.start + item.length:
                return QTextCharFormat(item.format)
        return QTextCharFormat()

    def test_plain_strike_unicode_and_markers_in_both_themes(self):
        value = "Plain +café 🐈 crossed out+ and +another+ end"
        self.app.set_buffer(value)
        for name in ("paper", "monokai"):
            self.app.theme.load(name)
            self.app.apply_theme()
            for point, char in enumerate(value):
                expected = 6 <= point < 26 or 31 <= point < 40
                self.assertEqual(self.format_at(0, point).fontStrikeOut(), expected, (point, char))
            self.assertEqual(self.app.editor.toPlainText(), value)

    def test_nested_emphasis_and_links_keep_styles_under_strike(self):
        value = "+word /italic/ and *bold* and [[https://example.com][link]] and https://example.com/path end+"
        self.app.set_buffer(value)
        for point in range(len(value)):
            self.assertTrue(self.format_at(0, point).fontStrikeOut(), point)
        self.assertTrue(self.format_at(0, value.index("italic")).fontItalic())
        self.assertEqual(self.format_at(0, value.index("bold")).fontWeight(), QFont.Weight.Bold)
        self.assertEqual(self.format_at(0, value.index("link")).foreground().color().name(), self.app.theme.get("org.link"))
        plain = self.format_at(0, value.rindex("https://"))
        self.assertTrue(plain.fontUnderline())
        self.assertEqual(plain.foreground().color().name(), self.app.theme.get("org.link"))

    def test_heading_description_and_table_preserve_colors_and_weights(self):
        value = "* Heading +crossed+\n- +term+ :: body\n| +cell+ |\n"
        self.app.set_buffer(value)
        heading = self.format_at(0, 11)
        self.assertTrue(heading.fontStrikeOut())
        self.assertEqual(heading.fontWeight(), QFont.Weight.Bold)
        self.assertEqual(heading.foreground().color().name(), self.app.theme.get("org.heading"))
        self.assertGreater(heading.fontPointSize(), self.app.area_font("editor").pointSizeF())
        term = self.format_at(1, 3)
        self.assertTrue(term.fontStrikeOut())
        self.assertEqual(term.fontWeight(), QFont.Weight.Bold)
        self.assertEqual(term.foreground().color().name(), self.app.theme.get("org.description_term"))
        table = self.format_at(2, 3)
        self.assertTrue(table.fontStrikeOut())
        self.assertEqual(table.foreground().color().name(), self.app.theme.get("org.table", self.app.theme.get("colors.muted")))

    def test_list_markers_invalid_boundaries_literal_code_and_comments_are_not_struck(self):
        value = ("a+b+c\n+ item\n++invalid++\n+ leading+\n+trailing +\n"
                 "~+code+~ =+verbatim+=\n# +comment+\n"
                 "#+BEGIN_SRC text\n+source+\n#+END_SRC\n"
                 "#+BEGIN_EXAMPLE\n+example+\n#+END_EXAMPLE\n"
                 "#+BEGIN_COMMENT\n+hidden+\n#+END_COMMENT\n"
                 "* COMMENT Heading +hidden+\n+hidden body+\n* Visible\n+visible+\n")
        self.app.set_buffer(value)
        for row, line in enumerate(value.splitlines()):
            for point in range(len(line)):
                self.assertEqual(self.format_at(row, point).fontStrikeOut(), row == 19, (row, point))

    def test_edits_undo_and_theme_reload_do_not_leave_stale_strikes_or_move_selection(self):
        value = "Text +crossed+ tail"
        self.app.set_buffer(value)
        source = Text(self.app.editor)
        source.select(14, 5)
        self.app.apply_theme()
        self.assertEqual((source.anchor, source.position), (14, 5))
        self.assertFalse(self.app.editor.document().isUndoAvailable())
        source.replace(13, 14, "")
        self.app.refresh_document()
        self.assertFalse(self.format_at(0, 7).fontStrikeOut())
        self.app.editor.undo()
        self.app.refresh_document()
        self.assertEqual(source.value, value)
        self.assertTrue(self.format_at(0, 7).fontStrikeOut())
        self.app.editor.redo()
        self.app.refresh_document()
        self.assertFalse(self.format_at(0, 7).fontStrikeOut())


if __name__ == "__main__":
    unittest.main()
