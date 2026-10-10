"""Org comment styling and omission without changing source or literal code."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCharFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from orgmachine.app import OrgMachine
from orgmachine.editing import Text, utf16
from orgmachine.parser import OrgParser


class OrgCommentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.app = OrgMachine(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show(); self.app.activateWindow(); self.events()

    def events(self):
        for _ in range(5): self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def source(self, text):
        self.app.set_buffer(text); self.events()
        self.assertEqual(self.app.editor.toPlainText(), text)
        return self.app.preview.toPlainText()

    def format_at(self, row, character):
        block = self.app.editor.document().findBlockByNumber(row)
        offset = utf16(block.text(), character)
        formats = block.layout().formats()
        return QTextCharFormat(next(item.format for item in formats if item.start <= offset < item.start + item.length))

    def test_commented_checkbox_items_and_markup_are_absent_from_read(self):
        text = "- [ ] Visible\n# - [ ] Hidden task\n# *bold* /italic/ ~code~ [[https://example.com][Secret]]\nAfter\n"
        read = self.source(text)
        self.assertIn("Visible", read); self.assertIn("After", read)
        for word in ("Hidden", "bold", "italic", "code", "Secret"):
            self.assertNotIn(word, read)
        self.assertNotIn("example.com", self.app.preview.toHtml())
        self.assertEqual(self.app.preview.toHtml().count("orgmachine:check:"), 1)

    def test_comment_formats_override_inline_links_and_emphasis_in_both_themes(self):
        text = "# *bold* /italic/ ~code~ https://example.com\n  # Café 🐈\n#+TITLE: Visible\n"
        self.source(text)
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme); self.app.apply_theme(); self.events()
            color = self.app.theme.get("colors.muted")
            for row in (0, 1):
                block = self.app.editor.document().findBlockByNumber(row)
                for index in range(len(block.text())):
                    fmt = self.format_at(row, index)
                    self.assertEqual(fmt.foreground().color().name(), color)
                    self.assertTrue(fmt.fontItalic()); self.assertFalse(fmt.fontUnderline())
                    self.assertEqual(fmt.fontWeight(), 400)
            self.assertEqual(self.app.editor.plain_urls(), [])
        self.app.theme.set("org.comment", "#775599"); self.app.apply_theme()
        self.assertEqual(self.format_at(0, 3).foreground().color().name(), "#775599")

    def test_comment_lines_with_indent_tabs_bare_hash_and_eof_are_hidden(self):
        read = self.source("Before\n  # Hidden one\n\t#\tHidden two\n#\nAfter\n# Hidden EOF")
        self.assertIn("Before", read); self.assertIn("After", read)
        self.assertNotIn("Hidden", read)
        self.assertNotIn("#", read)

    def test_directives_inline_hash_and_hash_without_whitespace_stay_visible(self):
        read = self.source("#+TITLE: Visible title\nText # not a comment\n#hashtag remains\n")
        self.assertIn("Visible title", read); self.assertIn("# not a comment", read)
        self.assertIn("#hashtag remains", read)
        self.assertEqual(self.app.parser.comment_ranges, [])

    def test_comment_blocks_hide_headings_tables_and_keywords_and_preserve_offsets(self):
        text = "Before\n#+begin_comment\n* Hidden Café 🐈\n| Secret | table |\n#+TITLE: Private\n#+TODO: BAD | WORSE\n#+end_comment\n* Visible 🐈\nAfter\n"
        read = self.source(text)
        self.assertIn("Before", read); self.assertIn("Visible", read); self.assertIn("After", read)
        for word in ("Hidden", "Secret", "Private", "BAD", "COMMENT"):
            self.assertNotIn(word, read)
        self.assertEqual([h.attrs["title"] for h in self.app.parser.headings], ["Visible 🐈"])
        self.assertEqual(self.app.parser.todo_states, ["TODO", "BLOCKED", "DONE"])
        for e in self.app.parser.elements:
            self.assertEqual(e.text, text[e.start:e.end])
        self.assertIn(8, [line for line, _ in self.app.preview.source_map])

    def test_unclosed_comment_block_hides_remainder_and_reopening_updates_incremental_tree(self):
        samples = ["#+BEGIN_COMMENT\n* Hidden 🐈\n", "#+BEGIN_COMMENT\n* Hidden 🐈\n#+END_COMMENT\n* Visible\n",
                   "* Hidden 🐈\n* Visible\n", "#+BEGIN_COMMENT\n* Hidden 🐈\n#+END_COMMENT\n* Visible\n"]
        for text in samples:
            self.source(text)
            fresh = OrgParser(); fresh.parse(text)
            self.assertEqual(str(self.app.parser.tree.root_node), str(fresh.tree.root_node))
            self.assertEqual(self.app.parser.comment_ranges, fresh.comment_ranges)
            if text.startswith("#+"):
                self.assertNotIn("Hidden", self.app.preview.toPlainText())
        self.assertIn("Visible", self.app.preview.toPlainText())

    def test_comment_heading_hides_subtree_and_retains_visible_parent_and_sibling(self):
        text = "* Parent\nVisible body\n** COMMENT Hidden\nSecret body\n*** Child\nChild secret\n** Sibling\nSibling body\n* End\n"
        read = self.source(text)
        for word in ("Parent", "Visible body", "Sibling", "Sibling body", "End"):
            self.assertIn(word, read)
        for word in ("Hidden", "Secret", "Child", "COMMENT"):
            self.assertNotIn(word, read)
        self.assertNotIn(2, [line for line, _ in self.app.preview.source_map])
        self.assertIn(6, [line for line, _ in self.app.preview.source_map])
        self.assertTrue(self.format_at(2, 4).fontItalic())

    def test_comment_heading_after_custom_todo_priority_and_tabs_is_hidden(self):
        read = self.source("#+TODO: NEXT | FINISHED\n* NEXT\t[#A] COMMENT Hidden\nSecret\n* FINISHED Visible\n")
        self.assertNotIn("Hidden", read); self.assertNotIn("Secret", read)
        self.assertIn("Visible", read)
        read = self.source("* COMMENTARY Visible\nA COMMENT word in prose\n")
        self.assertIn("COMMENTARY", read); self.assertIn("word in prose", read)

    def test_literal_source_example_and_export_block_comment_text_is_not_hidden(self):
        for name in ("SRC python", "EXAMPLE", "EXPORT html"):
            end = name.split()[0]
            text = f"#+BEGIN_{name}\n# Literal comment\n@@comment:literal@@\n#+BEGIN_COMMENT\nLiteral text\n#+END_COMMENT\n#+END_{end}\n"
            read = self.source(text)
            self.assertEqual(self.app.parser.comment_ranges, [])
            self.assertIn("Literal comment", read); self.assertIn("literal", read)
            self.assertIn("Literal text", read)

    def test_inline_export_comments_are_hidden_but_literal_code_is_preserved(self):
        read = self.source("Before @@comment:Private *text*@@ after\n~@@comment:literal@@~ and =@@comment:verbatim@@=\n")
        self.assertIn("Before", read); self.assertIn("after", read)
        self.assertNotIn("Private", read)
        self.assertIn("@@comment:literal@@", read); self.assertIn("@@comment:verbatim@@", read)

    def test_comments_in_metadata_and_unknown_markup_are_hidden_without_losing_source(self):
        read = self.source("#+TITLE: Visible @@comment:Private title@@\n#+UNKNOWN: Known @@comment:Private value@@\n")
        self.assertIn("Visible", read); self.assertIn("Known", read)
        self.assertNotIn("Private", read)
        read = self.source("#+TODO: NEXT | FINISHED\n* NEXT COMMENT Hidden\n#+TODO: BAD | WORSE\n* NEXT Visible\n")
        self.assertIn("Visible", read)
        self.assertEqual(self.app.parser.todo_states, ["NEXT", "FINISHED"])

    def test_meta_semicolon_live_preview_and_undo_restore_content_and_highlighting(self):
        text = "- [ ] Task 🐈\nAfter\n"
        self.source(text); self.app.set_mode("split"); self.app.editor.setFocus()
        Text(self.app.editor).select(6, 6)
        QTest.keyClick(self.app.editor, Qt.Key.Key_Semicolon, Qt.KeyboardModifier.AltModifier)
        QTest.qWait(200); self.events()
        self.assertNotIn("Task", self.app.preview.toPlainText())
        self.assertTrue(self.format_at(0, 9).fontItalic())
        self.app.editor.undo(); QTest.qWait(200); self.events()
        self.assertIn("Task", self.app.preview.toPlainText())
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.app.editor.redo(); QTest.qWait(200); self.events()
        self.assertNotIn("Task", self.app.preview.toPlainText())

    def test_comments_do_not_modify_file_bytes_or_python_read(self):
        path = self.directory / "notes.org"
        raw = b'\xef\xbb\xbf# hidden\r\n* Visible\r\n'
        path.write_bytes(raw); self.app.open_document(path, check_unsaved=False)
        for theme in ("monokai", "paper"):
            self.app.theme.load(theme); self.app.apply_theme()
            self.assertNotIn("hidden", self.app.preview.toPlainText())
        self.assertTrue(self.app.save_document()); self.assertEqual(path.read_bytes(), raw)
        python = self.directory / "code.py"; python.write_text("# Visible Python comment\n", encoding="utf-8")
        self.app.open_document(python); self.app.set_mode("read"); self.events()
        self.assertEqual(self.app.preview.toPlainText(), "# Visible Python comment\n")

    def test_comment_only_document_has_empty_read_view_and_valid_scroll_ranges(self):
        self.source("# Only\n#+BEGIN_COMMENT\n- [ ] Hidden\n#+END_COMMENT\n")
        self.assertEqual(self.app.preview.toPlainText().strip(), "")
        self.assertEqual(self.app.preview.source_map, [])
        self.app.set_mode("split"); self.events()
        self.assertGreaterEqual(self.app.preview.verticalScrollBar().maximum(), 0)

    def test_fill_comment_block_keeps_delimiters_hidden_preview_and_one_undo(self):
        text = "#+BEGIN_COMMENT\nThese words describe a private note which should wrap into shorter lines while remaining editable.\n#+END_COMMENT\n* Visible\n"
        self.source(text); self.app.set_mode("source"); self.app.editor.setFocus()
        Text(self.app.editor).select(text.index("private"), text.index("private"))
        self.app.editor.fill_column = 30
        QTest.keyClick(self.app.editor, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
        self.app.refresh_document()
        result = self.app.editor.toPlainText()
        self.assertGreater(result.count("\n"), text.count("\n"))
        self.assertEqual(result.split(), text.split())
        self.assertTrue(result.startswith("#+BEGIN_COMMENT\n"))
        self.assertTrue(result.endswith("#+END_COMMENT\n* Visible\n"))
        self.assertNotIn("private", self.app.preview.toPlainText())
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_scroll_sync_uses_visible_source_lines_across_hidden_comment_regions(self):
        text = "\n".join(f"* Visible {i}\nBody {i}\n# Hidden {i}\n" for i in range(50))
        self.source(text); self.app.set_mode("split"); self.events()
        self.assertFalse(any(line % 4 == 2 for line, _ in self.app.preview.source_map))
        self.app.editor.verticalScrollBar().setValue(self.app.editor.verticalScrollBar().maximum() // 2)
        self.events(); self.assertGreater(self.app.preview.verticalScrollBar().value(), 0)
        self.app.preview.verticalScrollBar().setValue(self.app.preview.verticalScrollBar().maximum())
        self.events()
        self.assertEqual(self.app.editor.verticalScrollBar().value(), self.app.editor.verticalScrollBar().maximum())


if __name__ == "__main__":
    unittest.main()
