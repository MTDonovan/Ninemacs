"""Native Qt padding and full-row Org source backgrounds, without source edits."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCursor, QTextTable
from PySide6.QtWidgets import QApplication, QTextEdit
from ninemacs.app import Ninemacs
from ninemacs.editor import SOURCE_BLOCK_BACKGROUND
from ninemacs.editing import Text
from ninemacs.reading import SOURCE_BLOCK_STATE

SOURCE = ('* Code\nNormal text.\n\n#+begin_src python\n'
          'def greet(name):\n    print("café 🐈", name)\n\n    return name\n'
          '#+end_src\n\nAfter code.\n')

class SourceBlockStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve()/'config')
        self.app.error = lambda title, detail: self.fail(title + ': ' + detail)
        self.app.resize(1100, 700)
        self.app.show()
        self.app.set_mode('split')
        self.source(SOURCE)

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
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

    def shaded(self, editor=None):
        return [s for s in (editor or self.app.editor).extraSelections()
                if s.format.property(SOURCE_BLOCK_BACKGROUND)]

    def test_read_has_real_padding_in_both_themes_and_keeps_code_source_anchors(self):
        for theme in ('paper', 'monokai'):
            with self.subTest(theme=theme):
                self.app.theme.load(theme); self.app.apply_theme(); self.events()
                browser = self.app.preview
                frame, = browser.document().rootFrame().childFrames()
                self.assertNotIsInstance(frame, QTextTable)
                self.assertEqual(frame.firstCursorPosition().block().userState(), SOURCE_BLOCK_STATE)
                fmt = frame.frameFormat()
                self.assertEqual(fmt.padding(), 12)
                self.assertEqual(fmt.border(), 0)
                self.assertEqual(fmt.background().color().name(), self.app.theme.get('colors.codebg'))
                cursor = frame.firstCursorPosition()
                rect = browser.cursorRect(cursor)
                image = browser.viewport().grab().toImage()
                ratio = image.devicePixelRatio()
                color = self.app.theme.get('colors.codebg')
                y = round((rect.top()-6)*ratio)
                xs = [x for x in range(image.width()) if image.pixelColor(x,y).name() == color]
                left = min(xs)
                ys = [y for y in range(image.height()) if image.pixelColor(left+1,y).name() == color]
                self.assertGreaterEqual(rect.left()-left/ratio, 11)
                self.assertGreaterEqual(rect.top()-min(ys)/ratio, 11)
                last = browser.cursorRect(browser.document().find('return name'))
                self.assertGreaterEqual(max(ys)/ratio-last.bottom(), 10)
                self.assertIn('    print("café 🐈", name)\n\n    return name', browser.toPlainText())
                self.assertTrue({3,4,5,6,7}.issubset({line for line, _ in browser.source_map}))
                self.assertEqual(self.app.editor.toPlainText(), SOURCE)
        self.app.theme.set('colors.codebg', '#314159')
        self.app.apply_theme(); self.events()
        frame, = self.app.preview.document().rootFrame().childFrames()
        self.assertEqual(frame.frameFormat().background().color().name(), '#314159')
        self.assertTrue(all(s.format.background().color().name() == '#314159' for s in self.shaded()))

    def test_write_paints_delimiters_blank_and_wrapped_rows_without_leaking(self):
        for theme in ('paper', 'monokai'):
            with self.subTest(theme=theme):
                self.app.theme.load(theme); self.app.apply_theme(); self.events()
                editor = self.app.editor
                self.assertEqual([s.cursor.document().findBlock(s.cursor.selectionStart()).blockNumber() for s in self.shaded()], list(range(3,9)))
                image = editor.viewport().grab().toImage()
                x = editor.viewport().width()-12
                for row in (2,3,4,6,7,8,9):
                    block = editor.document().findBlockByNumber(row)
                    rect = editor.blockBoundingGeometry(block).translated(editor.contentOffset())
                    expected = self.app.theme.get('colors.codebg' if 3 <= row <= 8 else 'colors.background')
                    self.assertEqual(image.pixelColor(round(x*image.devicePixelRatio()), round((rect.top()+rect.height()/2)*image.devicePixelRatio())).name(), expected, row)
        self.source('#+begin_src text\n' + 'long code ' * 70 + '\n\n#+end_src\nOutside\n')
        editor = self.app.editor
        block = editor.document().findBlockByNumber(1)
        self.assertGreater(block.layout().lineCount(), 1)
        image = editor.viewport().grab().toImage()
        rect = editor.blockBoundingGeometry(block).translated(editor.contentOffset())
        for line in range(block.layout().lineCount()):
            y = rect.top()+block.layout().lineAt(line).y()+3
            if y < editor.viewport().height():
                self.assertEqual(image.pixelColor(round((editor.viewport().width()-12)*image.devicePixelRatio()), round(y*image.devicePixelRatio())).name(), self.app.theme.get('colors.codebg'))
        editor.set_line_numbers(False)
        self.events()
        self.assertEqual([s.cursor.document().findBlock(s.cursor.selectionStart()).blockNumber() for s in self.shaded()], [0,1,2,3])
        editor.goto_line(3)
        editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
        self.events()
        self.source('#+begin_src python\npass\n#+end_src')
        block = editor.document().lastBlock()
        editor.goto_line(2)
        self.events()
        rect = editor.blockBoundingGeometry(block).translated(editor.contentOffset())
        image = editor.viewport().grab().toImage()
        self.assertEqual(image.pixelColor(round((editor.viewport().width()-12)*image.devicePixelRatio()), round((rect.top()+rect.height()/2)*image.devicePixelRatio())).name(), self.app.theme.get('colors.codebg'))
        self.source(SOURCE)
        self.app.toggle_fold(0)
        self.events()
        self.assertFalse(editor.document().findBlockByNumber(4).isVisible())
        self.app.unfold_all()
        self.events()
        self.assertTrue(editor.document().findBlockByNumber(4).isVisible())

    def test_refresh_keeps_selection_delimiter_overlays_undo_and_original_file_bytes(self):
        path = Path(self.temp.name).resolve()/'code.org'
        raw = b'\xef\xbb\xbf'+SOURCE.replace('\n','\r\n').encode('utf-8')
        path.write_bytes(raw)
        self.app.open_document(path, check_unsaved=False)
        editor = self.app.editor
        custom = QTextEdit.ExtraSelection()
        custom.cursor = QTextCursor(editor.document())
        custom.cursor.setPosition(0)
        custom.format.setBackground(QColor('#987654'))
        custom.format.setProperty(5000, True)
        editor.setExtraSelections(editor.extraSelections()+[custom])
        point = SOURCE.index('name):')+4
        Text(editor).select(point+1, point)
        selection = (Text(editor).anchor, Text(editor).position)
        undo = editor.document().isUndoAvailable()
        self.app.highlighter.rebuild(); self.app.refresh_document(); self.events()
        self.assertEqual((Text(editor).anchor, Text(editor).position), selection)
        self.assertEqual(editor.document().isUndoAvailable(), undo)
        self.assertFalse(self.app.document.dirty)
        self.assertEqual(len([s for s in editor.extraSelections() if s.format.property(5000)]), 1)
        self.assertTrue(editor.match_positions)
        self.assertTrue(self.shaded())
        self.app.save_document()
        self.assertEqual(path.read_bytes(), raw)
        Text(editor).select(len(SOURCE), len(SOURCE))
        editor.insertPlainText('Extra')
        self.app.refresh_document(); self.events()
        editor.undo(); self.app.refresh_document(); self.events()
        self.assertEqual(editor.toPlainText(), SOURCE)
        self.app.save_document()
        self.assertEqual(path.read_bytes(), raw)

    def test_empty_unknown_and_commented_blocks_language_and_buffer_switches(self):
        self.source('#+begin_src unknown_language\n\n#+end_src\nOutside\n')
        self.assertEqual([s.cursor.document().findBlock(s.cursor.selectionStart()).blockNumber() for s in self.shaded()], [0,1,2])
        self.assertIn('UNKNOWN_LANGUAGE', self.app.preview.toPlainText())
        self.source('#+begin_comment\n#+begin_src python\npass\n#+end_src\n#+end_comment\nAfter\n')
        self.assertFalse(self.shaded())
        self.source(SOURCE)
        first = self.app.buffers.current
        path = Path(self.temp.name).resolve()/'script.py'
        path.write_text('print("hello")\n', encoding='utf-8')
        self.app.open_document(path, check_unsaved=False); self.events()
        self.assertFalse(self.shaded())
        self.app.buffers.activate(first); self.events()
        self.assertTrue(self.shaded())
        self.assertEqual(first.editor.toPlainText(), SOURCE)
        self.source('Plain Org text\n')
        self.assertFalse(self.shaded())
