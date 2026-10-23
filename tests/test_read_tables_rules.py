"""Real Qt table-cell shading and native horizontal rules in Org Read."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextFormat, QTextLength, QTextTable
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.render import Renderer


GIFTS = """| Person          | Gift                    |
|-----------------+-------------------------|
| Dad             | Automatic card shuffler |
| Mom (Christmas) |                         |
| Mom (Birthday)  |                         |
| Molly           |                         |
| Shane           | Seinfeld cook book      |
| Emily           | Muscle duck             |
| Amelia          | Stretch Armstrong       |
"""


class ReadTableRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.resize(1200, 800)
        self.app.show()
        self.app.set_mode("split")
        self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def source(self, text):
        self.app.set_buffer(text)
        self.events()

    def tables(self):
        return [frame for frame in self.app.preview.document().rootFrame().childFrames()
                if isinstance(frame, QTextTable)]

    def rules(self):
        result = []
        block = self.app.preview.document().begin()
        while block.isValid():
            if block.blockFormat().hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
                result.append(block)
            block = block.next()
        return result

    def assert_shaded(self, table, header_rows, color=None):
        color = color or self.app.theme.get("reading.table_header_background")
        for row in range(table.rows()):
            for column in range(table.columns()):
                brush = table.cellAt(row, column).format().background()
                if row in header_rows:
                    self.assertEqual(brush.color().name(), color)
                else:
                    self.assertEqual(brush.style(), Qt.BrushStyle.NoBrush)

    def test_supplied_gift_table_shades_header_only_in_both_themes(self):
        self.source(GIFTS)
        for name in ("paper", "monokai"):
            with self.subTest(theme=name):
                self.app.theme.load(name)
                self.app.apply_theme()
                self.events()
                table, = self.tables()
                self.assertEqual((table.rows(), table.columns()), (8, 2))
                self.assert_shaded(table, {0})
                read = self.app.preview.toPlainText()
                self.assertIn("Automatic card shuffler", read)
                self.assertIn("Mom (Birthday)", read)
                self.assertNotIn("---", read)
                self.assertEqual(self.app.editor.toPlainText(), GIFTS)

    def test_only_rows_before_first_separator_are_headers_and_unmarked_tables_stay_plain(self):
        self.source("| Header A | Header B |\n| Units A | Units B |\n|---+---|\n| Data | Data |\n|---+---|\n| More | More |\n\n| Plain | Table |\n| Data | Data |\n\n|---+---|\n| First | Body |\n")
        tables = self.tables()
        self.assertEqual(len(tables), 3)
        self.assert_shaded(tables[0], {0, 1})
        self.assert_shaded(tables[1], set())
        self.assert_shaded(tables[2], set())

    def test_custom_header_color_fallback_inline_markup_links_and_renderer_overrides(self):
        self.source("| *Café 🐈* | [[https://example.com][Gift]] |\n|---+---|\n| Dad | Present |\n")
        self.app.theme.set("reading.table_header_background", "#557799")
        self.app.apply_theme()
        self.events()
        self.assert_shaded(self.tables()[0], {0}, "#557799")
        html = Renderer(self.app).document(self.app.root)
        self.assertIn("<b>Café 🐈</b>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertTrue(all("reading_header" not in e.attrs for e in self.app.parser.elements))
        del self.app.theme.values["reading"]["table_header_background"]
        self.app.apply_theme()
        self.events()
        self.assert_shaded(self.tables()[0], {0}, self.app.theme.get("colors.panel"))
        self.app.renderers.register("table_row", lambda element, renderer: "<tr><td>Custom</td></tr>")
        self.app.refresh_document()
        self.assertIn("Custom", self.app.preview.toPlainText())

    def test_horizontal_rules_have_no_dash_text_and_follow_viewport_width(self):
        self.source("Before\n\n-----\n\nAfter\n\n  ---------\n")
        self.assertNotIn("-----", self.app.preview.toPlainText())
        self.assertIn("Before", self.app.preview.toPlainText())
        self.assertIn("After", self.app.preview.toPlainText())
        self.assertEqual(len(self.rules()), 2)
        for width in (1200, 900):
            self.app.resize(width, 800)
            self.events()
            for block in self.rules():
                length = block.blockFormat().property(QTextFormat.Property.BlockTrailingHorizontalRulerWidth)
                self.assertEqual(length.type(), QTextLength.Type.PercentageLength)
                self.assertEqual(length.rawValue(), 100)
                self.assertEqual(block.text(), "")
        self.app.theme.set("reading.rule_color", "#8899aa")
        self.app.apply_theme()
        self.events()
        self.assertIn('background-color:#8899aa', self.app.preview.toHtml())

    def test_dash_text_and_tables_in_comments_code_and_python_are_protected(self):
        self.source("----\nProse ----- stays\n# -----\n#+BEGIN_COMMENT\n-----\n" + GIFTS + "#+END_COMMENT\n#+BEGIN_SRC text\n-----\n| A | B |\n|---+---|\n#+END_SRC\n")
        read = self.app.preview.toPlainText()
        self.assertEqual(self.rules(), [])
        self.assertEqual(self.tables(), [])
        self.assertIn("----", read)
        self.assertIn("Prose ----- stays", read)
        self.assertIn("| A | B |", read)
        self.assertNotIn("Automatic card shuffler", read)
        self.app.document.saved_text = self.app.document.text
        path = Path(self.temp.name).resolve() / "script.py"
        text = 'value = "-----"\n# | A | B |\n# |---+---|\n'
        path.write_text(text, encoding="utf-8")
        self.app.open_document(path)
        self.assertEqual(self.app.preview.toPlainText(), text)
        self.assertEqual(self.rules(), [])
        self.assertEqual(self.tables(), [])

    def test_read_styling_preserves_bytes_caret_undo_and_updates_after_source_edits(self):
        path = Path(self.temp.name).resolve() / "notes.org"
        text = "| Header | Gift |\n|---+---|\n| Dad | A |\n\n-----\n"
        original = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")
        path.write_bytes(original)
        self.app.open_document(path)
        self.events()
        source = Text(self.app.editor)
        source.select(3, 7)
        self.app.refresh_document()
        self.events()
        self.assertEqual((source.anchor, source.position), (3, 7))
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.app.editor.document().isUndoAvailable())
        self.app.save_document()
        self.assertEqual(path.read_bytes(), original)
        start = source.value.index("|---+---|")
        source.replace(start, start + len("|---+---|\n"), "")
        self.app.refresh_document()
        self.events()
        self.assert_shaded(self.tables()[0], set())
        self.app.editor.undo()
        self.app.refresh_document()
        self.events()
        self.assert_shaded(self.tables()[0], {0})
        self.assertEqual(source.value, text)

    def test_header_and_empty_rule_blocks_keep_source_anchors_for_scroll_sync(self):
        self.source("Before\n\n" + GIFTS + "\n-----\n\nAfter\n")
        mapped = dict(self.app.preview.source_map)
        self.assertTrue({0, 2, 4, 10, 12, 14} <= mapped.keys())
        rule, = self.rules()
        self.assertEqual(mapped[12], rule.position())
        self.assertEqual(rule.charFormat().anchorNames(), ["source-12"])
        for line, position in self.app.preview.source_map:
            self.assertGreaterEqual(position, 0)
            self.assertLess(position, self.app.preview.document().characterCount())
        self.assertFalse(self.app.preview.gutter.isVisible())


if __name__ == "__main__":
    unittest.main()
