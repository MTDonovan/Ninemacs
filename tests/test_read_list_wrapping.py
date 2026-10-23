"""Source filling must not create extra paragraphs in the reading view."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.render import Renderer


class ReadListWrappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.app.sidebar.hide()
        self.app.resize(1100, 700)
        self.app.set_mode("read")
        self.events()

    def tearDown(self):
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def source(self, value):
        self.app.set_buffer(value)
        self.events()

    def block(self, text):
        cursor = self.app.preview.document().find(text)
        self.assertFalse(cursor.isNull(), text)
        return cursor.block()

    def test_plain_ordered_checkbox_and_markup_continuations_match_unfilled_items(self):
        for prefix in ("- ", "+ ", "12. ", "3) ", "- [ ] [0/2] "):
            with self.subTest(prefix=prefix):
                wrapped = prefix + "Café 🐈 *bold words* on the first line\n  followed by /italic words/ and [[https://example.com][a link]]\n  and https://example.org/path with the final words.\n"
                self.source(wrapped)
                first = self.block("Café 🐈")
                self.assertEqual(first, self.block("final words."))
                actual = self.app.preview.toPlainText().strip()
                html = Renderer(self.app).render(self.app.root)
                self.assertNotIn("<p>", html)
                self.assertIn("<b>bold words</b>", html)
                self.assertIn("<i>italic words</i>", html)
                self.assertIn('href="https://example.com"', html)
                self.assertIn('href="https://example.org/path"', html)
                self.source(wrapped.replace("\n  ", " "))
                self.assertEqual(self.app.preview.toPlainText().strip(), actual)

    def test_nested_description_and_checkbox_bodies_reflow_with_pane_width(self):
        text = ("- [ ] [0/2] Parent first words,\n"
                "  continued parent words and final parent words.\n"
                "  - [ ] Child first words,\n"
                "    continued child words and final child words.\n"
                "  - [ ] Tag :: Description first words,\n"
                "    continued description words and final description words.\n")
        self.source(text)
        for theme in ("paper", "monokai", "tron-legacy"):
            self.app.theme.load(theme)
            self.app.apply_theme()
            for width in (1000, 300, 900):
                with self.subTest(theme=theme, width=width):
                    self.app.preview.setFixedWidth(width)
                    self.events()
                    for start, end in (("Parent first", "final parent words."),
                                       ("Child first", "final child words."),
                                       ("Description first", "final description words.")):
                        self.assertEqual(self.block(start), self.block(end))
                    self.assertEqual([line for line, _ in self.app.preview.source_map], [0, 2, 4])
                    self.assertEqual(self.app.preview.horizontalScrollBar().maximum(), 0)
                    if width == 300:
                        self.assertGreater(self.block("Description first").layout().lineCount(), 1)
        self.app.handle_link(QUrl("ninemacs:check:2"))
        self.events()
        self.assertIn("  - [X] Child first", self.app.editor.toPlainText())
        self.assertIn("[1/2]", self.app.editor.toPlainText())
        self.app.editor.undo()
        self.app.refresh_document()
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_meta_q_changes_only_source_wrapping_and_remains_one_undo(self):
        self.app.set_mode("split")
        self.app.activateWindow()
        for prefix in ("- ", "- [ ] [0/0] ", "- [ ] Tag :: "):
            with self.subTest(prefix=prefix):
                original = prefix + "These are enough words with *bold text* to fill across several short source lines while keeping the reading paragraph continuous.\n"
                self.source(original)
                expected = self.app.preview.toPlainText().strip()
                Text(self.app.editor).select(original.index("enough"), original.index("enough"))
                self.app.editor.fill_column = 38
                self.app.editor.setFocus()
                QTest.keyClick(self.app.editor, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
                self.app.refresh_document()
                self.events()
                self.assertGreater(self.app.editor.toPlainText().count("\n"), 2)
                self.assertEqual(self.app.preview.toPlainText().strip(), expected)
                self.app.editor.undo()
                self.app.refresh_document()
                self.assertEqual(self.app.editor.toPlainText(), original)
                self.assertEqual(self.app.preview.toPlainText().strip(), expected)

    def test_real_paragraphs_hard_breaks_tables_and_code_remain_separate(self):
        text = ("- First sentence\n  continuation sentence.\n\n"
                "  Separate paragraph.\n\n"
                "- Before code\n  #+BEGIN_SRC python\n  print('one')\n  print('two')\n  #+END_SRC\n"
                "  After code\n"
                "- Before table\n  | A | B |\n  | C | D |\n  After table\n"
                "- Deliberate break " + "\\" * 2 + "\n  After deliberate break\n"
                "- Following item\n")
        self.source(text)
        self.assertEqual(self.block("First sentence"), self.block("continuation sentence."))
        self.assertNotEqual(self.block("First sentence"), self.block("Separate paragraph."))
        self.assertNotEqual(self.block("Before code"), self.block("After code"))
        self.assertNotEqual(self.block("Before table"), self.block("After table"))
        self.assertNotEqual(self.block("After deliberate break"), self.block("Following item"))
        read = self.app.preview.toPlainText()
        self.assertIn("print('one')\n  print('two')", read)
        self.assertIn("Deliberate break \nAfter deliberate break", read)
        self.assertNotIn("\\\\", read)
        self.assertNotIn("<pre>\\\\</pre>", Renderer(self.app).render(self.app.root))

    def test_inline_markup_spanning_soft_wraps_matches_unfilled_formatting(self):
        for marker in ("*", "/", "_", "+", "~", "="):
            with self.subTest(marker=marker):
                original = "- Intro " + marker + "styled phrase" + marker + " and ending.\n"
                self.source(original)
                expected_text = self.app.preview.toPlainText().strip()
                expected_format = self.app.preview.document().find("styled phrase").charFormat()
                wrapped = original.replace("styled phrase", "styled\n  phrase")
                self.source(wrapped)
                self.assertEqual(self.app.preview.toPlainText().strip(), expected_text)
                actual = self.app.preview.document().find("styled phrase")
                self.assertFalse(actual.isNull())
                self.assertEqual(actual.charFormat().font(), expected_format.font())
                self.assertEqual(actual.charFormat().foreground(), expected_format.foreground())
                self.assertEqual(self.app.editor.toPlainText(), wrapped)

    def test_read_reflow_keeps_comments_hidden_and_source_selection_save_and_undo_intact(self):
        text = "- Visible start\n  # hidden note\n  continuation with a final word.\n"
        self.source(text)
        self.app.document.saved_text = text
        Text(self.app.editor).select(22, 4)
        for width in (300, 1000):
            self.app.preview.setFixedWidth(width)
            self.events()
            self.assertEqual(self.block("Visible start"), self.block("final word."))
            self.assertNotIn("hidden note", self.app.preview.toPlainText())
            self.assertEqual(self.app.editor.toPlainText(), text)
            self.assertEqual((Text(self.app.editor).anchor, Text(self.app.editor).position), (22, 4))
            self.assertFalse(self.app.document.dirty)
            self.assertFalse(self.app.editor.document().isUndoAvailable())
        target = Path(self.temp.name).resolve() / "wrapped.org"
        self.app.document.save(target)
        self.assertEqual(target.read_bytes(), text.encode("utf-8"))
