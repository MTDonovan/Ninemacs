import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QMessageBox
from ninemacs.app import Ninemacs, Palette
from ninemacs.config_dialog import ConfigDialog
from ninemacs.appearance import FontsDialog
from ninemacs.editing import Text


class MoreFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=Ninemacs(Path(self.temp.name).resolve())
        self.app.error=lambda title, details:self.fail(title+": "+details)
        self.app.show();self.app.activateWindow();self.app.editor.setFocus()
        self.qt.processEvents()
        self.dialogs=[]

    def tearDown(self):
        if self.app.editing.search:
            self.app.editing.search.finish(cancel=True)
        for d in self.dialogs:
            if isinstance(d, ConfigDialog):
                d.document.saved_text=d.editor.toPlainText()
            d.reject();d.deleteLater()
        if hasattr(self.app,"console"):
            self.app.console.close()
        self.app.document.saved_text=self.app.document.text
        self.app.close();self.app.deleteLater();self.qt.processEvents()
        self.temp.cleanup()

    def key(self,w,k,m=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(w,k,m);self.qt.processEvents()

    def source(self,s,pos=0):
        self.app.set_buffer(s)
        self.app.activateWindow();self.app.editor.setFocus()
        Text(self.app.editor).select(pos,pos);self.qt.processEvents()
        return self.app.editor

    def dialog(self,name):
        d=ConfigDialog(self.app,name);self.dialogs.append(d)
        d.show();d.activateWindow();d.editor.setFocus();self.qt.processEvents()
        return d

    def close_keys(self,w):
        self.key(w,Qt.Key.Key_X);self.key(w,Qt.Key.Key_C)

    def colors(self,w,row):
        return {r.format.foreground().color().name() for r in w.document().findBlockByNumber(row).layout().formats()}

    def test_region_has_a_visible_solid_block_cursor_in_all_block_editors(self):
        config=self.dialog('init.py');self.app.show_console()
        for w in (self.app.editor,config.editor,self.app.console.input):
            w.setPlainText('Café 🐈 and a region')
            w.window().activateWindow();w.setFocus()
            Text(w).select(0,10);self.qt.processEvents()
            w.reset_cursor_blink()
            self.assertFalse(w._blink_timer.isActive())
            rect=w.block_cursor_rect()
            center=rect.center().toPoint()
            block=w.viewport().grab().toImage().pixelColor(center)
            w.set_block_cursor(False);self.qt.processEvents()
            thin=w.viewport().grab().toImage().pixelColor(center)
            self.assertNotEqual(block,thin)
            self.assertEqual(Text(w).selection,(0,10))
            w.set_block_cursor(True)
        self.key(self.app.console.input,Qt.Key.Key_G)
        self.assertFalse(self.app.console.input.textCursor().hasSelection())
        self.assertTrue(self.app.console.input._blink_timer.isActive())

    def test_checkbox_preserves_unicode_cursor_at_every_column_and_selection(self):
        s='* Heading\n- [ ] Café 🐈 task\nOther line\n'
        w=self.source(s)
        for p in range(len(s)+1):
            self.app.set_buffer(s)
            Text(w).select(p,p)
            self.app.toggle_checkbox(1)
            self.assertEqual(Text(w).position,p)
            self.assertIn('[X]',w.toPlainText())
            w.undo();self.assertEqual(w.toPlainText(),s)
        self.app.set_buffer(s);Text(w).select(29,13)
        self.key(w,Qt.Key.Key_C);self.key(w,Qt.Key.Key_C)
        self.assertEqual((Text(w).anchor,Text(w).position),(29,13))
        self.assertIn('[X]',w.toPlainText())

    def test_checkbox_prefix_keeps_cursor_in_middle_of_task(self):
        s='- [ ] Some task with 🐈 emoji\n'
        w=self.source(s,12)
        for _ in range(2):
            self.key(w,Qt.Key.Key_C);self.key(w,Qt.Key.Key_C)
            self.assertEqual(Text(w).position,12)
        self.assertEqual(w.toPlainText(),s)

    def test_element_keys_skip_heading_subtree_and_preserve_mark(self):
        s='* One\nParagraph.\n** Child\nChild text.\n* Two\nEnd.\n'
        w=self.source(s,2)
        self.key(w,Qt.Key.Key_BraceRight,Qt.KeyboardModifier.AltModifier|Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(Text(w).position,s.index('* Two'))
        self.key(w,Qt.Key.Key_BraceLeft,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(Text(w).position,0)
        self.key(w,Qt.Key.Key_Space)
        self.key(w,Qt.Key.Key_BraceRight,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(Text(w).selection,(0,s.index('* Two')))
        self.assertEqual(w.toPlainText(),s)

    def test_element_navigation_paragraph_lists_tables_blocks_and_whitespace(self):
        s='Intro 🐈.\n\n- First\n- Second\n\n| A | B |\n| C | D |\n\n#+BEGIN_SRC python\nprint(1)\n\nprint(2)\n#+END_SRC\n\nAfter.\n'
        w=self.source(s,3)
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,s.index('- First'))
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,s.index('- Second'))
        self.app.editing.element(w,-1);self.assertEqual(Text(w).position,s.index('- First'))
        Text(w).select(s.index('| C'),s.index('| C'))
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,s.index('#+BEGIN_SRC'))
        Text(w).select(s.index('print(2)'),s.index('print(2)'))
        self.app.editing.element(w,-1);self.assertEqual(Text(w).position,s.index('#+BEGIN_SRC'))
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,s.index('After.'))
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,len(s))
        Text(w).select(s.index('\n\n')+1,s.index('\n\n')+1)
        self.app.editing.element(w,1);self.assertEqual(Text(w).position,s.index('- First'))

    def test_element_keys_reveal_folded_target_and_do_not_edit_config(self):
        s='* One\nParagraph.\n\nNext.\n* Two\nBody.\n'
        w=self.source(s,s.index('Paragraph'))
        self.app.toggle_fold(0)
        self.assertEqual(w.textCursor().blockNumber(), 0)
        # An explicit source position may still be supplied by Python. The
        # structural command should reveal its target, as before.
        Text(w).select(s.index('Paragraph'), s.index('Paragraph'))
        self.app.editing.element(w,1)
        self.assertEqual(Text(w).position,s.index('Next.'))
        self.assertTrue(w.textCursor().block().isVisible())
        d=self.dialog('init.py');before=d.editor.toPlainText()
        self.key(d.editor,Qt.Key.Key_BraceRight,Qt.KeyboardModifier.AltModifier|Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(d.editor.toPlainText(),before)
        self.assertEqual(w.toPlainText(),s)

    def test_sentence_kill_yank_coalescing_and_unicode_undo(self):
        s='Café 🐈 first. Second sentence! Last one?'
        w=self.source(s,5)
        self.key(w,Qt.Key.Key_K,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(w.toPlainText(),'Café  Second sentence! Last one?')
        self.key(w,Qt.Key.Key_K,Qt.KeyboardModifier.AltModifier|Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(w.toPlainText(),'Café  Last one?')
        self.assertEqual(self.app.editing.kill_ring[0],'🐈 first. Second sentence!')
        self.key(w,Qt.Key.Key_Y);self.assertEqual(w.toPlainText(),s)
        w.undo();w.undo();w.undo();self.assertEqual(w.toPlainText(),s)

    def test_sentence_kill_quotes_decimal_paragraph_end_and_singleline(self):
        samples=[('He said "hello!" Next.',0,' Next.'),('Value 3.14 is good. Next.',0,' Next.'),('No final punctuation\n\nNext paragraph.',0,'\n\nNext paragraph.')]
        for text,pos,expected in samples:
            w=self.source(text,pos);self.app.editing.kill_sentence(w)
            self.assertEqual(w.toPlainText(),expected)
        d=self.dialog('init.py');d.editor.setPlainText('First. Next.')
        self.key(d.editor,Qt.Key.Key_K,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(d.editor.toPlainText(),' Next.')
        line=QLineEdit(self.app);line.setText('First. Next.');line.setCursorPosition(0)
        self.app.editing.kill_sentence(line);self.assertEqual(line.text(),' Next.')

    def test_recenter_cycles_center_top_bottom_without_changing_region(self):
        s='\n'.join(f'Line {i}' for i in range(180))
        w=self.source(s,s.index('Line 90'))
        Text(w).select(s.index('Line 89'),s.index('Line 90'))
        original=(Text(w).anchor,Text(w).position)
        positions=[]
        for _ in range(3):
            self.key(w,Qt.Key.Key_L)
            positions.append(w.cursorRect().center().y())
            self.assertEqual((Text(w).anchor,Text(w).position),original)
        height=w.viewport().height();line=w.fontMetrics().lineSpacing()
        self.assertLess(abs(positions[0]-height/2),line*2)
        self.assertLess(positions[1],line*2)
        self.assertGreater(positions[2],height-line*2)
        self.key(w,Qt.Key.Key_F);self.key(w,Qt.Key.Key_L)
        self.assertLess(abs(w.cursorRect().center().y()-height/2),line*2)
        self.assertEqual(w.toPlainText(),s)

    def test_recenter_on_wrapped_config_and_document_edges_is_safe(self):
        d=self.dialog('init.py')
        d.editor.setPlainText('\n'.join('long text '*40 for _ in range(70)))
        Text(d.editor).select(10000,10000)
        positions=[]
        for _ in range(3):
            self.key(d.editor,Qt.Key.Key_L)
            positions.append(d.editor.cursorRect().center().y())
        height=d.editor.viewport().height();line=d.editor.fontMetrics().lineSpacing()
        self.assertLess(abs(positions[0]-height/2),line*2)
        self.assertLess(positions[1],line*2)
        self.assertGreater(positions[2],height-line*2)
        self.assertEqual(Text(d.editor).position,10000)
        Text(d.editor).select(0,0)
        self.key(d.editor,Qt.Key.Key_L)
        self.assertEqual(Text(d.editor).position,0)

    def test_close_prefix_closes_config_from_button_and_respects_cancel(self):
        d=self.dialog('init.py');d.editor.insertPlainText('# Unsaved\n')
        with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Cancel):
            self.close_keys(d.editor)
        self.assertTrue(d.isVisible());self.assertTrue(self.app.isVisible())
        button=d.buttons.button(QDialogButtonBox.StandardButton.Close)
        button.setFocus();self.qt.processEvents()
        with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Save):
            self.close_keys(button)
        self.assertFalse(d.isVisible());self.assertTrue(self.app.isVisible())
        self.assertTrue(d.path.read_text(encoding="utf-8").startswith('# Unsaved'))

    def test_close_prefix_closes_live_python_palette_and_font_dialog(self):
        self.app.show_console();self.qt.processEvents()
        self.close_keys(self.app.console.input)
        self.assertFalse(self.app.console.isVisible());self.assertTrue(self.app.isVisible())
        for d in (Palette(self.app),FontsDialog(self.app)):
            self.dialogs.append(d);d.show();d.activateWindow();self.qt.processEvents()
            field=d.query if isinstance(d,Palette) else d.controls['editor'][1].lineEdit()
            field.setFocus();self.close_keys(field)
            self.assertFalse(d.isVisible());self.assertTrue(self.app.isVisible())

    def test_close_prefix_closes_app_and_retains_unsaved_cancel(self):
        w=self.source('Unsaved text')
        with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Cancel):
            self.close_keys(w)
        self.assertTrue(self.app.isVisible())
        with patch.object(QMessageBox,'question',return_value=QMessageBox.StandardButton.Discard):
            self.close_keys(w)
        self.assertFalse(self.app.isVisible())

    def test_close_main_focus_with_console_open_closes_console_first(self):
        self.app.show_console();self.app.activateWindow();self.app.editor.setFocus();self.qt.processEvents()
        self.close_keys(self.app.editor)
        self.assertFalse(self.app.console.isVisible());self.assertTrue(self.app.isVisible())

    def test_qss_highlighting_multiline_comments_selectors_properties_and_undo(self):
        # Paper has no syntax.* colors, so tokens use the org.* fallbacks.
        self.app.theme.load('paper');self.app.apply_theme()
        d=self.dialog('custom.qss')
        s='/* Comment\nstill comment */\nQLabel#brand:hover { color: #ac7045; font-size: 13px; }\n'
        d.editor.setPlainText(s);d.highlighter.rebuild()
        self.assertIn(self.app.theme.get('colors.muted'),self.colors(d.editor,1))
        colors=self.colors(d.editor,2)
        for key in ('org.link','org.code','org.todo'):self.assertIn(self.app.theme.get(key),colors)
        Text(d.editor).select(len(s),len(s));d.editor.insertPlainText('QWidget { padding: 8px; }')
        for _ in range(20):
            QTest.qWait(50)
            if d.highlighter.text == d.editor.toPlainText() and not d.highlighter.timer.isActive():
                break
        self.assertFalse(d.highlighter.timer.isActive())
        self.assertIn(self.app.theme.get('org.todo'),self.colors(d.editor,3))
        d.editor.undo();self.assertEqual(d.editor.toPlainText(),s)
        self.app.toggle_theme();self.assertIn(self.app.theme.get('org.code'),self.colors(d.editor,2))

    def test_toml_highlighting_unicode_multiline_values_and_live_update(self):
        # Paper has no syntax.* colors, so tokens use the org.* fallbacks.
        self.app.theme.load('paper');self.app.apply_theme()
        d=self.dialog('theme.toml')
        s='# Comment\n[editor]\nfont = "Café 🐈"\nsize = 13\nmessage = """first\nsecond"""\n'
        d.editor.setPlainText(s);d.highlighter.rebuild()
        for row,key in ((0,'colors.muted'),(1,'org.code'),(2,'org.done'),(3,'org.todo'),(5,'org.done')):
            self.assertIn(self.app.theme.get(key),self.colors(d.editor,row))
        d.editor.setPlainText('[editor]\nsize = 18\n')
        for _ in range(20):
            QTest.qWait(50)
            if self.app.theme.get('org.todo') in self.colors(d.editor,1):break
        self.assertIn(self.app.theme.get('org.todo'),self.colors(d.editor,1))
        self.assertFalse(d.highlighter.timer.isActive())
        self.app.toggle_theme();self.assertIn(self.app.theme.get('syntax.number',self.app.theme.get('org.todo')),self.colors(d.editor,1))

if __name__=='__main__':unittest.main()
