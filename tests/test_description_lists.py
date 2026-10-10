"""Description-list term highlighting in source and inline reading output."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtGui import QFont, QTextCharFormat
from PySide6.QtWidgets import QApplication

from orgmachine.app import OrgMachine
from orgmachine.editing import Text, utf16
from orgmachine.render import Renderer


class DescriptionListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = OrgMachine(Path(self.temp.name) / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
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
        for _ in range(5):
            self.qt.processEvents()

    def source(self, text):
        self.app.set_buffer(text)
        self.events()

    def format_at(self, row, character):
        block = self.app.editor.document().findBlockByNumber(row)
        offset = utf16(block.text(), character)
        for item in block.layout().formats():
            if item.start <= offset < item.start + item.length:
                return QTextCharFormat(item.format)
        return QTextCharFormat()

    def assert_term(self, row, start, end):
        color = self.app.theme.get("org.description_term", self.app.theme.get("org.heading"))
        for position in range(start, end):
            fmt = self.format_at(row, position)
            self.assertEqual(fmt.foreground().color().name(), color)
            self.assertEqual(fmt.fontWeight(), QFont.Weight.Bold)

    def test_term_separator_and_description_are_distinct_in_both_themes(self):
        self.source("- text 1 :: text 2\n")
        for theme in ("paper", "monokai"):
            with self.subTest(theme=theme):
                self.app.theme.load(theme)
                self.app.apply_theme()
                self.events()
                self.assert_term(0, 2, 8)
                for point in (9, 10):
                    fmt = self.format_at(0, point)
                    self.assertEqual(fmt.foreground().color().name(), self.app.theme.get("colors.muted"))
                    self.assertEqual(fmt.fontWeight(), QFont.Weight.Normal)
                self.assertEqual(self.format_at(0, 12).fontWeight(), QFont.Weight.Normal)

    def test_nested_checkbox_counter_and_unicode_terms_keep_exact_ranges(self):
        text = "- Café 🐈 :: one\n  + [X] Child :: two\n  * Star :: three\n1. [@3] [ ] Count :: four\n"
        self.source(text)
        self.assert_term(0, 2, 8)
        self.assert_term(1, 8, 13)
        self.assert_term(2, 4, 8)
        self.assert_term(3, 12, 17)
        for row in range(4):
            line = text.splitlines()[row]
            self.assertEqual(self.format_at(row, line.index("::")).foreground().color().name(), self.app.theme.get("colors.muted"))
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_inline_emphasis_code_links_and_description_markup_keep_their_styles(self):
        text = "- /italic/ *bold* =code= [[https://example.com][link]] :: /body/ ~code~\n- https://example.com :: details\n"
        self.source(text)
        first = text.splitlines()[0]
        italic = self.format_at(0, first.index("italic"))
        self.assertTrue(italic.fontItalic())
        self.assertEqual(italic.fontWeight(), QFont.Weight.Bold)
        self.assertEqual(self.format_at(0, first.index("code")).foreground().color().name(), self.app.theme.get("org.code"))
        self.assertEqual(self.format_at(0, first.index("link")).foreground().color().name(), self.app.theme.get("org.link"))
        body = self.format_at(0, first.index("body"))
        self.assertTrue(body.fontItalic())
        self.assertEqual(body.fontWeight(), QFont.Weight.Normal)
        self.assertEqual(self.format_at(1, 3).foreground().color().name(), self.app.theme.get("org.link"))
        self.assertTrue(self.format_at(1, 3).fontUnderline())

    def test_plain_colons_headings_comments_and_literal_blocks_are_not_terms(self):
        text = "prose :: text\n- ordinary::item\n# - Hidden :: comment\n* COMMENT Hidden\n- Secret :: body\n* Visible :: heading\n#+BEGIN_EXAMPLE\n- Literal :: example\n#+END_EXAMPLE\n#+BEGIN_SRC text\n- Literal :: source\n#+END_SRC\n"
        self.source(text)
        for row in (0, 1, 7, 10):
            self.assertNotEqual(self.format_at(row, text.splitlines()[row].index("::")).foreground().color().name(), self.app.theme.get("org.description_term"))
        for row in (2, 4):
            fmt = self.format_at(row, text.splitlines()[row].index("::"))
            self.assertTrue(fmt.fontItalic())
            self.assertEqual(fmt.fontWeight(), QFont.Weight.Normal)
            self.assertEqual(fmt.foreground().color().name(), self.app.theme.get("colors.muted"))
        self.assertEqual(self.format_at(5, 2).foreground().color().name(), self.app.theme.get("org.heading"))

    def test_theme_overrides_and_legacy_theme_fallback_apply_in_both_views(self):
        self.source("- Term :: Description\n")
        self.app.theme.set("org.description_term", "#8844bb")
        self.app.theme.set("org.description_separator", "#668899")
        self.app.apply_theme()
        self.events()
        self.assert_term(0, 2, 6)
        self.assertEqual(self.format_at(0, 7).foreground().color().name(), "#668899")
        html = Renderer(self.app).document(self.app.root)
        self.assertIn('<b style="color:#8844bb">Term</b>', html)
        self.assertIn('<span style="color:#668899">::</span>', html)
        del self.app.theme.values["org"]["description_term"]
        del self.app.theme.values["org"]["description_separator"]
        self.app.apply_theme()
        self.assert_term(0, 2, 6)

    def test_read_terms_are_inline_with_links_and_no_fallback_pre_block(self):
        self.source("- Term :: Description\n- [[https://example.com][Link]] :: details\n  + [X] Child :: Nested\n")
        read = self.app.preview.toPlainText()
        self.assertIn("Term :: Description", read)
        self.assertIn("Link :: details", read)
        self.assertIn("Child :: Nested", read)
        html = Renderer(self.app).document(self.app.root)
        self.assertNotIn("<pre>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertIn("orgmachine:check:2", html)
        self.assertEqual([line for line, _ in self.app.preview.source_map], [0, 1, 2])

    def test_live_edits_undo_and_python_documents_preserve_source_and_caret(self):
        path = Path(self.temp.name) / "notes.org"
        original = b"\xef\xbb\xbf- Caf\xc3\xa9 :: Description\r\n"
        path.write_bytes(original)
        self.app.open_document(path)
        source = Text(self.app.editor)
        source.select(4, 4)
        before = (source.anchor, source.position)
        self.app.highlighter.rebuild()
        self.assertEqual((source.anchor, source.position), before)
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.app.editor.document().isUndoAvailable())
        self.app.save_document()
        self.assertEqual(path.read_bytes(), original)
        source.replace(7, 9, ":")
        self.app.refresh_document()
        self.assertEqual(self.format_at(0, 2).fontWeight(), QFont.Weight.Normal)
        self.app.editor.undo()
        self.app.refresh_document()
        self.assert_term(0, 2, 6)
        self.app.document.saved_text = self.app.document.text
        python = Path(self.temp.name) / "script.py"
        python.write_text('value = "- Term :: description"\n', encoding="utf-8")
        self.app.open_document(python)
        self.assertEqual(self.app.editor.editor_language, "python")
        self.app.main_python_highlighter.rebuild()
        self.assertEqual(self.format_at(0, 11).fontWeight(), QFont.Weight.Normal)
        self.assertEqual(self.app.preview.toPlainText(), python.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
