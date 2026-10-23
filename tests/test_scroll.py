import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class ScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=Ninemacs(Path(self.temp.name).resolve())
        self.app.show();self.qt.processEvents()
        self.dialogs=[]

    def tearDown(self):
        for d in self.dialogs:
            d.document.saved_text=d.editor.toPlainText();d.reject();d.deleteLater()
        if hasattr(self.app,'console'):self.app.console.close()
        self.app.document.saved_text=self.app.document.text
        self.app.close();self.app.deleteLater();self.qt.processEvents()
        self.temp.cleanup()

    def assert_last_line_at_top(self,w):
        original=(Text(w).anchor,Text(w).position,w.toPlainText())
        w.verticalScrollBar().setValue(w.verticalScrollBar().maximum())
        self.qt.processEvents()
        last=QTextCursor(w.document().lastBlock())
        last.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        y=w.cursorRect(last).y()
        self.assertGreaterEqual(y,-2)
        self.assertLess(y,w.fontMetrics().lineSpacing()*2)
        self.assertEqual((Text(w).anchor,Text(w).position,w.toPlainText()),original)

    def test_all_editor_types_scroll_beyond_last_line_without_changing_text_or_selection(self):
        self.app.show_console();self.qt.processEvents()
        editors=[self.app.editor,self.app.console.input]
        for filename in ('init.py','custom.qss','theme.toml'):
            d=ConfigDialog(self.app,filename);self.dialogs.append(d);d.show()
            editors.append(d.editor)
        for w in editors:
            for count in (6,120):
                with self.subTest(editor=w.objectName(),lines=count):
                    text='\n'.join(f'Line {i} 🐈' for i in range(count))
                    if w is self.app.editor:self.app.set_buffer(text)
                    else:w.setPlainText(text)
                    w.window().activateWindow();w.setFocus();self.qt.processEvents()
                    Text(w).select(2,10)
                    self.assert_last_line_at_top(w)
                    self.assertEqual(w.toPlainText(),text)

    def test_wrapping_resize_font_changes_and_undo_keep_scroll_space(self):
        w=self.app.editor
        text='\n'.join('A long wrapped line with 🐈 ' * 10 for _ in range(30))
        self.app.set_buffer(text);self.qt.processEvents()
        self.assert_last_line_at_top(w)
        self.app.resize(900,550);self.qt.processEvents()
        self.assert_last_line_at_top(w)
        self.app.appearance['editor']={'font':w.font().family(),'size':18}
        self.app.apply_theme();self.qt.processEvents()
        self.assert_last_line_at_top(w)
        end=len(w.toPlainText());Text(w).select(end,end)
        w.insertPlainText('\nNew last line');self.qt.processEvents()
        self.assert_last_line_at_top(w)
        w.undo();self.qt.processEvents()
        self.assertEqual(w.toPlainText(),text)
        self.assert_last_line_at_top(w)

    def test_empty_document_and_folded_document_keep_valid_scroll_ranges(self):
        w=self.app.editor
        self.app.set_buffer('');self.qt.processEvents()
        self.assertEqual(w.verticalScrollBar().maximum(),0)
        self.assert_last_line_at_top(w)
        text='* One\n'+('\n'.join('Body' for _ in range(70)))+'\n* Final heading'
        self.app.set_buffer(text);self.qt.processEvents()
        self.app.toggle_fold(0);self.qt.processEvents()
        self.assert_last_line_at_top(w)
        self.app.unfold_all();self.qt.processEvents()
        self.assert_last_line_at_top(w)
        self.assertEqual(w.toPlainText(),text)

if __name__=='__main__':unittest.main()
