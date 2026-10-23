"""Org Write separators paint rules while keeping editable source intact."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QTextCharFormat
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class WriteRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.resize(1000, 700)
        self.app.show()
        self.app.set_mode("source")

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def source(self, value):
        self.app.set_buffer(value)
        self.events()

    def foreground(self, row):
        block = self.app.editor.document().findBlockByNumber(row)
        for span in block.layout().formats():
            if span.length and span.format.hasProperty(QTextCharFormat.Property.ForegroundBrush):
                return span.format.foreground().color()
        self.fail("No rule format on row " + str(row))

    def assert_painted_rule(self, row, color):
        editor = self.app.editor
        block = editor.document().findBlockByNumber(row)
        rect = editor.blockBoundingGeometry(block).translated(editor.contentOffset())
        image = editor.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        left, right = round(image.width() / 4), round(image.width() * 3 / 4)
        y = round((rect.top() + block.layout().lineAt(0).height() / 2) * ratio)
        longest = max(sum(image.pixelColor(x, yy).name() == color for x in range(left, right))
                      for yy in range(max(0, y - 2), min(image.height(), y + 3)))
        self.assertGreaterEqual(longest, right - left - 2)

    def test_rules_paint_across_viewport_in_both_themes_and_on_the_editing_line(self):
        value = "Before\n-----\nAfter\n  ---------  \n"
        self.source(value)
        self.assertEqual(self.app.editor.horizontal_rules, {1, 3})
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme)
            self.app.theme.set("org.rule_color", "#5588dd")
            self.app.apply_theme()
            for width in (900, 1200):
                self.app.resize(width, 700); self.events()
                for numbers in (True, False):
                    self.app.editor.set_line_numbers(numbers); self.events()
                    for row in (1, 3):
                        self.assert_painted_rule(row, "#5588dd")
            self.app.editor.goto_line(1); self.events()
            self.assertGreater(self.foreground(1).alpha(), 0)
            self.assert_painted_rule(1, "#5588dd")
            self.app.editor.goto_line(0); self.events()
            self.assertEqual(self.foreground(1).alpha(), 0)
            self.assertEqual(self.app.editor.toPlainText(), value)

    def test_cursor_and_regions_reveal_source_without_moving_point_or_undo(self):
        value = "Café 🐈\n-----\nAfter\n"
        self.source(value)
        self.app.document.saved_text = value
        editor = self.app.editor
        source = Text(editor)
        self.assertEqual(self.foreground(1).alpha(), 0)
        start = value.index("-----")
        source.select(start + 2, start + 2); self.events()
        self.assertGreater(self.foreground(1).alpha(), 0)
        self.assertEqual((source.anchor, source.position), (start + 2, start + 2))
        source.select(len(value), 0); self.events()
        self.assertGreater(self.foreground(1).alpha(), 0)
        self.assertEqual((source.anchor, source.position), (len(value), 0))
        self.app.apply_theme(); self.events()
        self.assertEqual((source.anchor, source.position), (len(value), 0))
        source.select(0, 0); self.events()
        self.assertEqual(self.foreground(1).alpha(), 0)
        self.assertFalse(editor.document().isUndoAvailable())
        self.assertFalse(self.app.document.dirty)
        self.assertEqual(source.value, value)

    def test_comments_code_examples_tables_and_prose_remain_literal(self):
        value = ("----\nProse ----- stays\n# -----\n"
                 "#+BEGIN_SRC text\n-----\n#+END_SRC\n"
                 "#+BEGIN_EXAMPLE\n-----\n#+END_EXAMPLE\n"
                 "#+BEGIN_COMMENT\n-----\n#+END_COMMENT\n"
                 "| A | B |\n|---+---|\n"
                 "* COMMENT Hidden\n-----\n* Visible\n-----\n")
        self.source(value)
        self.assertEqual(self.app.editor.horizontal_rules, {17})
        self.assertEqual(self.app.editor.toPlainText(), value)

    def test_typing_undo_and_file_saving_keep_literal_source_bytes(self):
        path = Path(self.temp.name).resolve() / "rules.org"
        value = "Before\n-----\nAfter\n"
        raw = b"\xef\xbb\xbf" + value.replace("\n", "\r\n").encode("utf-8")
        path.write_bytes(raw)
        self.app.open_document(path); self.events()
        source = Text(self.app.editor)
        start = source.value.index("-----")
        source.replace(start, start + 1, "")
        self.app.refresh_document(); self.events()
        self.assertEqual(self.app.editor.horizontal_rules, set())
        self.app.editor.undo(); self.app.refresh_document(); self.events()
        self.assertEqual(self.app.editor.horizontal_rules, {1})
        self.assertEqual(source.value, value)
        self.assertTrue(self.app.save_document())
        self.assertEqual(path.read_bytes(), raw)

    def test_folding_and_python_buffer_switches_do_not_leak_rules(self):
        self.source("* Heading\n-----\n* Next\nBody\n")
        first = self.app.buffers.current
        self.assertEqual(self.app.editor.horizontal_rules, {1})
        self.app.toggle_fold(0); self.events()
        self.assertFalse(self.app.editor.document().findBlockByNumber(1).isVisible())
        self.app.unfold_all(); self.events()
        self.assertTrue(self.app.editor.document().findBlockByNumber(1).isVisible())
        path = Path(self.temp.name).resolve() / "script.py"
        path.write_text('-----\nvalue = "-----"\n', encoding="utf-8")
        self.app.open_document(path, check_unsaved=False); self.events()
        self.assertEqual(self.app.editor.horizontal_rules, set())
        self.app.buffers.activate(first); self.events()
        self.assertEqual(self.app.editor.horizontal_rules, {1})
        self.source("No rule\n")
        self.assertEqual(self.app.editor.horizontal_rules, set())


if __name__ == "__main__":
    unittest.main()
