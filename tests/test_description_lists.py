"""Description-list term highlighting in source and inline reading output."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QTextCharFormat, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs
from ninemacs.editing import Text, utf16
from ninemacs.render import Renderer


class DescriptionListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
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

    def item(self, text):
        """The Read block holding text; list items are never tables."""
        cursor = self.app.preview.document().find(text)
        self.assertFalse(cursor.isNull(), text)
        self.assertIsNone(cursor.currentTable())
        self.assertIsNone(cursor.currentList())
        return cursor.block()

    def text_x(self, text):
        """Left edge of text on its first line, in document pixels."""
        block = self.item(text)
        line = block.layout().lineForTextPosition(block.text().index(text))
        x = line.cursorToX(block.text().index(text))
        return block.layout().position().x() + (x[0] if isinstance(x, tuple) else x)

    def wide(self):
        self.app.sidebar.hide()
        self.app.resize(1200, 740)
        self.app.set_mode('read')
        self.events()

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

    def test_source_theme_overrides_and_independent_read_term_color(self):
        self.source("- Term :: Description\n")
        self.app.theme.set("org.description_term", "#8844bb")
        self.app.theme.set("org.description_separator", "#668899")
        self.app.apply_theme()
        self.events()
        self.assert_term(0, 2, 6)
        self.assertEqual(self.format_at(0, 7).foreground().color().name(), "#668899")
        html = Renderer(self.app).document(self.app.root)
        self.assertIn('<b style="color:' + self.app.theme.get('colors.foreground') + '">Term:</b>', html)
        self.assertNotIn('::</span>', html)
        self.app.theme.set('reading.description_term', '#996633')
        self.app.apply_theme()
        self.assertIn('<b style="color:#996633">Term:</b>', Renderer(self.app).document(self.app.root))
        del self.app.theme.values["org"]["description_term"]
        del self.app.theme.values["org"]["description_separator"]
        self.app.apply_theme()
        self.assert_term(0, 2, 6)

    def test_read_terms_run_in_with_links_and_no_fallback_pre_block(self):
        self.source("- Term :: Description\n- [[https://example.com][Link]] :: details\n  + [X] Child :: Nested\n")
        read = self.app.preview.toPlainText()
        for value in ('Term', 'Description', 'Link', 'details', 'Child', 'Nested'):
            self.assertIn(value, read)
        self.assertNotIn('::', read)
        html = Renderer(self.app).document(self.app.root)
        self.assertNotIn("<pre>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertIn("ninemacs:check:2", html)
        self.assertEqual([line for line, _ in self.app.preview.source_map], [0, 1, 2])

    def test_markers_hang_and_all_text_shares_one_column_in_both_themes(self):
        self.wide()
        long = 'words that wrap onto more lines ' * 12
        text = ('- [ ] Tag :: Tagged ' + long + '\n- Plain ' + long + '\n- [X] Boxed ' + long + '\n\nBreak\n\n'
                + '9. Nine ' + long + '\n10. Ten ' + long + '\n')
        self.source(text)
        for theme in ('paper', 'monokai'):
            for size in (11, 18):
                with self.subTest(theme=theme, size=size):
                    self.app.theme.load(theme)
                    self.app.appearance.setdefault('reading', {})['size'] = size
                    self.app.apply_theme(); self.events()
                    for group in (('Tag:', 'Plain', 'Boxed'), ('Nine', 'Ten')):
                        column = self.text_x(group[0])
                        for start in group:
                            self.assertAlmostEqual(self.text_x(start), column, delta=1.01)
                            layout = self.item(start).layout()
                            self.assertGreater(layout.lineCount(), 1)
                            for i in range(1, layout.lineCount()):
                                self.assertAlmostEqual(layout.position().x() + layout.lineAt(i).x(), column, delta=1.01)
                    cursor = self.app.preview.document().find('Tag:')
                    self.assertEqual(cursor.charFormat().fontWeight(), QFont.Weight.Bold)
                    self.assertEqual(cursor.charFormat().fontPointSize(), size)
                    self.assertEqual(cursor.charFormat().foreground().color().name(), self.app.theme.get('colors.foreground'))
                    self.assertEqual(self.app.preview.document().find('Tagged').charFormat().fontWeight(), QFont.Weight.Normal)
                    self.assertEqual(self.app.preview.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_items_are_evenly_spaced_with_no_blank_blocks(self):
        self.wide()
        self.source('- One :: x\n- Notes ::\n  - Two\n  - Three\n- Four\n  1. Five\n  2. Six\n- Seven\n')
        layout = self.app.preview.document().documentLayout()
        block, tops = self.app.preview.document().begin(), []
        while block.isValid():
            self.assertTrue(block.text().strip())
            tops.append(layout.blockBoundingRect(block).top())
            block = block.next()
        self.assertEqual(len(tops), 8)
        steps = [b - a for a, b in zip(tops, tops[1:])]
        self.assertLess(max(steps) - min(steps), 1.5)
        self.assertGreater(self.text_x('Two'), self.text_x('Notes'))
        self.assertAlmostEqual(self.text_x('Two'), self.text_x('Five'), delta=1.01)

    def test_wrapped_lines_starting_with_numbers_stay_in_one_sentence(self):
        self.source('- Actual :: which is what the\n  transfers add up to, Transfers\n  1000 to 1013 in OData). More\n  2028, end.\n')
        self.assertIn('Actual: which is what the transfers add up to, Transfers 1000 to 1013 in OData). More 2028, end.',
                      self.item('Actual').text().replace('\xa0', ' '))

    def test_later_paragraphs_line_up_with_the_item_text(self):
        self.source('- Item\n\n  Second paragraph\n  - Child\n\n    Child paragraph\n\nOutside\n')
        self.assertAlmostEqual(self.text_x('Second paragraph'), self.text_x('Item'), delta=1.01)
        self.assertLess(self.text_x('Outside'), self.text_x('Item'))

    def test_resizing_preserves_region_focus_and_source_cursor(self):
        self.wide()
        text = '- [ ] Café 🐈 :: This has a preserved phrase followed by more description words.\n'
        self.source(text)
        self.app.document.saved_text = text
        Text(self.app.editor).select(3, 3)
        source = Text(self.app.preview)
        start = source.value.index('preserved phrase')
        source.select(start + len('preserved phrase'), start)
        self.app.activateWindow(); self.app.preview.setFocus()
        for _ in range(100):
            if self.qt.focusWidget() is self.app.preview:
                break
            QTest.qWait(5)
        self.events()
        for width in (280, 1000, 300):
            self.app.preview.setFixedWidth(width); self.events()
            selected = Text(self.app.preview)
            self.assertEqual(selected.value[slice(*selected.selection)], 'preserved phrase')
            self.assertGreater(selected.anchor, selected.position)
            self.assertIs(self.qt.focusWidget(), self.app.preview)
            self.assertEqual(Text(self.app.editor).position, 3)
            self.assertEqual(self.app.editor.toPlainText(), text)
            self.assertFalse(self.app.document.dirty)
            self.assertFalse(self.app.editor.document().isUndoAvailable())
            self.assertEqual(self.app.preview.horizontalScrollBar().maximum(), 0)

    def test_nested_checkbox_click_updates_counter_with_source_anchors_and_undo(self):
        self.wide()
        text = '- [ ] Parent :: Progress [0/1]\n  - [ ] Child :: [[https://example.com][Details]]\n'
        self.source(text)
        self.assertEqual([line for line, _ in self.app.preview.source_map], [0, 1])
        cursor = QTextCursor(self.item('Child'))
        first = self.app.preview.cursorRect(cursor)
        cursor.movePosition(QTextCursor.NextCharacter)
        last = self.app.preview.cursorRect(cursor)
        point = QPoint((first.x() + last.x()) // 2, first.center().y())
        self.assertEqual(self.app.preview.anchorAt(point), 'ninemacs:check:1')
        with patch('ninemacs.app.QDesktopServices.openUrl') as external:
            QTest.mouseClick(self.app.preview.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.events()
            external.assert_not_called()
        self.assertIn('Progress [1/1]', self.app.editor.toPlainText())
        self.assertIn('  - [X] Child :: ', self.app.editor.toPlainText())
        self.assertNotIn('::', self.app.preview.toPlainText())
        self.app.editor.undo(); self.app.refresh_document()
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_mixed_ordered_items_and_recovered_long_first_tag_keep_one_marker(self):
        self.wide()
        body = 'The line could have been formed as a Ship of Theseus. ' * 8
        text = '12. [ ] Tag :: ' + body + '\n13. ordinary item\n14. Last :: Final description\n'
        self.source(text)
        self.assertTrue(self.item('Tag:').text().startswith('12.'))
        self.assertIn('\u2610', self.item('Tag:').text())
        self.assertTrue(self.item('ordinary item').text().startswith('13.'))
        self.assertTrue(self.item('Last:').text().startswith('14.'))
        self.assertIn('The line could', self.app.preview.toPlainText())
        self.assertNotIn('::', self.app.preview.toPlainText())
        self.assertEqual([line for line, _ in self.app.preview.source_map], [0, 1, 2])
        block = self.app.preview.document().begin()
        while block.isValid():
            self.assertIsNone(block.textList())
            block = block.next()

    def test_markup_links_long_terms_and_custom_list_renderer_remain_supported(self):
        self.wide()
        text = '- /italic/ *bold* =code= [[https://example.com][link]] :: *Bold body* and ~code~\n- Name <&> :: Description\n- ' + 'LongTag' * 30 + ' :: Body\n'
        self.source(text)
        read = self.app.preview.toPlainText()
        self.assertIn('italic bold code link', read)
        self.assertIn('Name <&>', read)
        self.assertIn('Bold body', read)
        self.assertNotIn('::', read)
        html = Renderer(self.app).document(self.app.root)
        self.assertIn('href="https://example.com"', html)
        self.assertIn('&lt;&amp;&gt;', html)
        self.assertEqual(self.app.preview.horizontalScrollBar().maximum(), 0)
        self.app.renderers.register('list_item', lambda e, r: '<li>CUSTOM</li>')
        self.app.render_preview()
        self.assertEqual(self.app.preview.toPlainText().count('CUSTOM'), 3)
        self.app.renderers.register('list_item', lambda e, r: r.default(e), replace=True)
        self.source('- Tag :: Description\n')
        self.assertIn('Tag: Description', self.app.preview.toPlainText())

    def test_live_edits_undo_and_python_documents_preserve_source_and_caret(self):
        path = Path(self.temp.name).resolve() / "notes.org"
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
        python = Path(self.temp.name).resolve() / "script.py"
        python.write_text('value = "- Term :: description"\n', encoding="utf-8")
        self.app.open_document(python)
        self.assertEqual(self.app.editor.editor_language, "python")
        self.app.main_python_highlighter.rebuild()
        self.assertEqual(self.format_at(0, 11).fontWeight(), QFont.Weight.Normal)
        self.assertEqual(self.app.preview.toPlainText(), python.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
