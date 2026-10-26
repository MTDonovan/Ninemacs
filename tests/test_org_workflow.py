import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel
from ninemacs.app import Ninemacs, Palette
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.theme import Theme


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.app=Ninemacs(Path(self.temp.name).resolve())
        self.app.error=lambda title,detail:self.fail(title+': '+detail)
        self.app.show();self.app.activateWindow();self.app.editor.setFocus();self.qt.processEvents()
        self.dialogs=[]

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for d in self.dialogs:
            if isinstance(d,ConfigDialog):d.document.saved_text=d.editor.toPlainText()
            d.reject();d.deleteLater()
        if hasattr(self.app,'console'):self.app.console.close()
        self.app.document.saved_text=self.app.document.text
        self.app.close();self.app.deleteLater();self.qt.processEvents();self.temp.cleanup()

    def source(self,text,point=0):
        self.app.set_buffer(text);self.app.editor.setFocus();Text(self.app.editor).select(point,point)
        self.qt.processEvents();return self.app.editor

    def key(self,key,modifier=Qt.KeyboardModifier.AltModifier):
        QTest.keyClick(self.app.editor,key,modifier);self.qt.processEvents()

    def insert(self,stateful=False,key=Qt.Key.Key_Return):
        self.key(key,Qt.KeyboardModifier.AltModifier|(Qt.KeyboardModifier.ShiftModifier if stateful else Qt.KeyboardModifier.NoModifier))

    def test_meta_return_heading_start_end_preserves_original_and_is_undoable(self):
        s='** BLOCKED Café 🐈 title :tag:\nBody\n'
        for point,expected,caret in [(0,'** BLOCKED \n'+s,11),(s.index('\n'),s.split('\n')[0]+'\n** BLOCKED \nBody\n',s.index('\n')+12)]:
            w=self.source(s,point);self.insert()
            self.assertEqual(w.toPlainText(),expected);self.assertEqual(Text(w).position,caret)
            self.assertEqual(self.app.document.text,expected)
            w.undo();self.assertEqual(w.toPlainText(),s)

    def test_stateful_return_adds_todo_heading_above_and_below(self):
        s='*** DONE Existing\n'
        for point in (0,len(s)-1):
            w=self.source(s,point);self.insert(True)
            expected='*** TODO \n'+s if point==0 else s[:-1]+'\n*** TODO \n'
            self.assertEqual(w.toPlainText(),expected)
            self.assertEqual(len(self.app.parser.headings),2)
            w.undo();self.assertEqual(w.toPlainText(),s)

    def test_stateful_heading_respects_custom_file_todo_sequence(self):
        s='#+TODO: NEXT WAIT | FINISHED\n* Plain'
        w=self.source(s,len(s));self.insert(True)
        self.assertEqual(w.toPlainText(),s+'\n* NEXT ')

    def test_list_return_above_below_and_checkbox_inheritance(self):
        for marker in ('- ','+ ','  * ','- [X] '):
            for above in (True,False):
                s=marker+'Café 🐈\n';w=self.source(s,0 if above else len(s)-1)
                self.insert()
                new=marker.replace('[X]','[ ]')
                expected=new+'\n'+s if above else s[:-1]+'\n'+new+'\n'
                self.assertEqual(w.toPlainText(),expected)
                w.undo();self.assertEqual(w.toPlainText(),s)

    def test_stateful_return_makes_checkbox_items_above_and_below(self):
        s='  + Existing task\n'
        for point in (0,len(s)-1):
            w=self.source(s,point);self.insert(True)
            expected='  + [ ] \n'+s if point==0 else s[:-1]+'\n  + [ ] \n'
            self.assertEqual(w.toPlainText(),expected)

    def test_return_splits_heading_and_list_text_at_unicode_caret(self):
        for s,point,expected in [('** TODO Café 🐈 remainder',14,'** TODO Café 🐈\n** TODO remainder'),('- Café 🐈 remainder',8,'- Café 🐈\n- [ ] remainder')]:
            w=self.source(s,point);self.insert(s.startswith('-'))
            self.assertEqual(w.toPlainText(),expected)
            w.undo();self.assertEqual(w.toPlainText(),s)

    def test_numeric_list_insert_renumbers_siblings_in_one_undo(self):
        s='7. First\n8. Second\n9. Third\n'
        for point,expected in [(0,'7. \n8. First\n9. Second\n10. Third\n'),(8,'7. First\n8. \n9. Second\n10. Third\n')]:
            w=self.source(s,point);self.insert()
            self.assertEqual(w.toPlainText(),expected)
            w.undo();self.assertEqual(w.toPlainText(),s)

    def test_nested_list_continuation_and_keypad_return_use_same_indent(self):
        s='- Parent\n  - Child text\n    continued 🐈'
        w=self.source(s,len(s));self.insert(True,Qt.Key.Key_Enter)
        self.assertEqual(w.toPlainText(),s+'\n  - [ ] ')
        s='- Parent\n  - Child item with many words for filling at EOF\n    continued text with more words'
        w=self.source(s,len(s));w.fill_column=30;self.key(Qt.Key.Key_Q)
        self.assertEqual(w.toPlainText().split(),s.split())
        self.assertGreater(w.toPlainText().count('\n'),2)
        w.undo();self.assertEqual(w.toPlainText(),s)

    def test_return_and_fill_do_not_rewrite_source_blocks_or_other_editor_fields(self):
        s='* Header\n#+BEGIN_SRC org\n** Fake heading\n- Fake item\n#+END_SRC\n'
        w=self.source(s,s.index('Fake item')+4)
        self.insert(True);self.key(Qt.Key.Key_Q);self.assertEqual(w.toPlainText(),s)
        d=ConfigDialog(self.app,'init.py');self.dialogs.append(d);d.show();d.editor.setFocus();self.qt.processEvents()
        before=d.editor.toPlainText()
        for key,mods in [(Qt.Key.Key_Return,Qt.KeyboardModifier.AltModifier),(Qt.Key.Key_Return,Qt.KeyboardModifier.AltModifier|Qt.KeyboardModifier.ShiftModifier),(Qt.Key.Key_Q,Qt.KeyboardModifier.AltModifier)]:
            QTest.keyClick(d.editor,key,mods)
        self.assertEqual(d.editor.toPlainText(),before);self.assertEqual(w.toPlainText(),s)

    def test_fill_prose_preserves_words_links_hard_breaks_boundaries_and_undo(self):
        body='These are some words about Café 🐈 and [[https://example.com][a long link label]] that should wrap neatly without breaking links.'
        s='* Header\n\n'+body+'\n\n* Next\nUnchanged\n';w=self.source(s,s.index('Café')+2)
        w.fill_column=38;self.key(Qt.Key.Key_Q)
        after=w.toPlainText()
        self.assertIn('[[https://example.com][a long link label]]',after)
        self.assertTrue(after.endswith('\n\n* Next\nUnchanged\n'))
        self.assertEqual(after.split(),s.split())
        self.assertIn('Café',after[Text(w).position-2:Text(w).position+2])
        self.assertEqual(self.app.document.text,after)
        w.undo();self.assertEqual(w.toPlainText(),s)
        s='First line has an explicit break. \\\\\nSecond line with more words for wrapping.'
        w=self.source(s,0);w.fill_column=25;self.key(Qt.Key.Key_Q)
        self.assertIn('\\\\\n',w.toPlainText())

    def test_fill_list_preserves_checkbox_prefix_description_nested_item_and_neighbors(self):
        s='- [ ] Note :: These are many words in an item that need wrapping to a sensible width.\n  More continuation text for this same item.\n  - Nested item remains as-is.\n- Neighbor item.\n'
        w=self.source(s,25);w.fill_column=42;self.key(Qt.Key.Key_Q)
        after=w.toPlainText()
        self.assertTrue(after.startswith('- [ ] Note :: '))
        self.assertTrue(after.endswith('  - Nested item remains as-is.\n- Neighbor item.\n'))
        self.assertEqual(after.split(),s.split())
        paragraph = after.split('  - Nested item')[0].splitlines()
        self.assertTrue(all(line.startswith('  ') and not line.startswith('   ')
                            for line in paragraph[1:]), paragraph)
        w.undo();self.assertEqual(w.toPlainText(),s)

    def test_fill_checkbox_and_description_continuations_follow_bullet(self):
        body = 'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda'
        for prefix, expected in (
            ('- [ ] ', '- [ ] alpha beta gamma delta\n  epsilon zeta eta theta iota\n  kappa lambda'),
            ('- [ ] tag :: ', '- [ ] tag :: alpha beta gamma\n  delta epsilon zeta eta theta\n  iota kappa lambda'),
        ):
            with self.subTest(prefix=prefix):
                original = prefix + body
                w = self.source(original, original.index('gamma') + 2)
                w.fill_column = 32
                self.key(Qt.Key.Key_Q)
                self.assertEqual(w.toPlainText(), expected)
                point = Text(w).position
                self.assertEqual(w.toPlainText()[point-2:point+3], 'gamma')
                self.key(Qt.Key.Key_Q)
                self.assertEqual(w.toPlainText(), expected)
                w.undo(); self.assertEqual(w.toPlainText(), original)

    def test_fill_bullet_widths_spacing_counters_and_unicode(self):
        body = 'Café 🐈 alpha beta gamma delta epsilon zeta eta theta iota kappa lambda'
        for prefix, indentation in (
            ('- [ ] [0/0] ', 2), ('  + [X] ', 4), ('  * [-] tag :: ', 4),
            ('12. [ ] tag :: ', 4), ('  12) [ ] ', 6), ('A) [ ] ', 3),
            ('- [@7] [ ] ', 2), ('\t- [ ] ', 10), ('-\t[ ] tag :: ', 8),
            ('- tag :: ', 2), ('  + tag :: ', 4), ('  * ', 4), ('10) ', 4),
        ):
            with self.subTest(prefix=prefix):
                original = prefix + body
                w = self.source(original, len(original)); w.fill_column = 40
                self.key(Qt.Key.Key_Q)
                after = w.toPlainText()
                self.assertTrue(after.startswith(prefix), after)
                self.assertEqual(after.split(), original.split())
                self.assertGreater(len(after.splitlines()), 1)
                for line in after.splitlines()[1:]:
                    self.assertEqual(len(line) - len(line.lstrip(' ')), indentation, after)
                self.key(Qt.Key.Key_Q); self.assertEqual(w.toPlainText(), after)
                w.undo(); self.assertEqual(w.toPlainText(), original)

    def test_fill_selected_nested_checkbox_lists_preserves_tree_region_and_undo(self):
        body = 'The line could have been formed as a Ship of Theseus. First, there were reasons to enter the line, then the reasons changed.'
        original = '- [ ] [0/2] ' + body + '\n  - [ ] ' + body + '\n  - [ ] tag :: ' + body + '\n\nOutside the selected list.\n'
        boundary = original.index('\n\n')
        w = self.source(original); w.fill_column = 48
        Text(w).select(boundary, 0)
        self.key(Qt.Key.Key_Q)
        after = w.toPlainText()
        self.assertTrue(after.endswith('\n\nOutside the selected list.\n'))
        self.assertEqual(after.split(), original.split())
        self.assertEqual(after.count('- [ ]'), 3)
        self.assertIn('[0/2]', after)
        indentation = 2
        for line in after.split('\n\n')[0].splitlines()[1:]:
            if line.startswith('  - '):
                indentation = 4
            else:
                self.assertEqual(len(line) - len(line.lstrip(' ')), indentation, line)
        source = Text(w)
        self.assertEqual((source.anchor, source.position), (after.index('\n\n'), 0))
        self.key(Qt.Key.Key_Q); self.assertEqual(w.toPlainText(), after)
        w.undo(); self.assertEqual(w.toPlainText(), original)

    def test_fill_recovered_list_item_uses_same_bullet_alignment(self):
        original = '- Parent\n  - [ ] tag :: alpha beta gamma delta epsilon zeta eta theta iota kappa lambda'
        w = self.source(original, len(original)); w.fill_column = 34
        parse = self.app.parser.parse
        omitted = []
        def omit_incomplete_item(text):
            root = parse(text)
            omitted.extend(e for e in self.app.parser.elements if e.kind == 'list_item' and e.line == 1)
            self.app.parser.elements = [e for e in self.app.parser.elements
                                       if e.kind != 'list_item' or e.line != 1]
            return root
        with patch.object(self.app.parser, 'parse', side_effect=omit_incomplete_item):
            self.key(Qt.Key.Key_Q)
        after = w.toPlainText()
        self.assertTrue(omitted)
        self.assertTrue(after.startswith('- Parent\n  - [ ] tag :: '))
        self.assertEqual(after.split(), original.split())
        self.assertGreater(len(after.splitlines()), 2)
        for line in after.splitlines()[2:]:
            self.assertEqual(len(line) - len(line.lstrip(' ')), 4, after)
        w.undo(); self.assertEqual(w.toPlainText(), original)

    def test_fill_selected_paragraphs_and_eof_keeps_region_and_one_undo(self):
        s='First paragraph has a collection of words that should become shorter lines.\n\nSecond paragraph contains more words that should wrap at the chosen width.'
        w=self.source(s,len(s));w.fill_column=30
        self.key(Qt.Key.Key_Q);self.assertGreater(w.toPlainText().count('\n'),2)
        w.undo();self.assertEqual(w.toPlainText(),s)
        Text(w).select(0,len(s));self.key(Qt.Key.Key_Q)
        self.assertTrue(w.textCursor().hasSelection())
        self.assertEqual(Text(w).selection,(0,len(w.toPlainText())))
        self.assertEqual(w.toPlainText().split(),s.split())
        self.assertIn('\n\n',w.toPlainText())
        w.undo();self.assertEqual(w.toPlainText(),s)

    def test_fill_comments_examples_and_aligns_table(self):
        s='# A comment paragraph with many words that will wrap over several lines.\n# More words in the comment.\n\n#+BEGIN_EXAMPLE\nExample prose with many words that need to wrap over several lines.\n#+END_EXAMPLE\n\n| A | Longer 🐈 |\n|---+---|\n| value | B |\n'
        w=self.source(s,4);w.fill_column=30;self.key(Qt.Key.Key_Q)
        self.assertTrue(all(line.startswith('# ') for line in w.toPlainText().split('\n\n')[0].splitlines()))
        w.undo();self.assertEqual(w.toPlainText(),s)
        Text(w).select(s.index('Example prose'),s.index('Example prose'));self.key(Qt.Key.Key_Q)
        self.assertIn('#+BEGIN_EXAMPLE\nExample prose with many words\n',w.toPlainText())
        w.undo();self.assertEqual(w.toPlainText(),s)
        Text(w).select(s.index('| A'),s.index('| A'));self.key(Qt.Key.Key_Q)
        self.assertIn('| A     | Longer 🐈 |',w.toPlainText())
        w.undo();self.assertEqual(w.toPlainText(),s)

    def test_sidebar_toggle_button_palette_command_and_removed_footer(self):
        self.assertTrue(self.app.sidebar.isVisible())
        self.assertFalse(any('PLAIN TEXT. OPEN POSSIBILITIES' in label.text() for label in self.app.findChildren(QLabel)))
        QTest.mouseClick(self.app.sidebar_button,Qt.MouseButton.LeftButton);self.qt.processEvents()
        self.assertFalse(self.app.sidebar.isVisible());self.assertEqual(self.app.sidebar_button.text(),'Sidebar')
        self.assertEqual(self.app.sidebar_button.toolTip(), 'Show sidebar')
        self.assertFalse(self.app.sidebar_button.icon().isNull())
        self.app.execute('view-toggle-sidebar');self.qt.processEvents()
        self.assertTrue(self.app.sidebar.isVisible());self.assertEqual(self.app.sidebar_button.text(),'Sidebar')
        self.assertEqual(self.app.sidebar_button.toolTip(), 'Hide sidebar')
        self.app.execute('view-toggle-sidebar')
        self.assertTrue(self.app.sidebar_button.isVisible())

    def test_open_dialog_uses_current_file_folder_and_home_for_unsaved_document(self):
        file=Path(self.temp.name).resolve()/'notes'/'note.org';file.parent.mkdir();file.write_text('* Open', encoding="utf-8")
        self.app.open_document(file,check_unsaved=False)
        with patch.object(QFileDialog,'getOpenFileName',return_value=('','')) as dialog:
            self.app.open_dialog();self.assertEqual(dialog.call_args.args[2],str(file.parent))
        self.app.new_document()
        with patch.object(QFileDialog,'getOpenFileName',return_value=('','')) as dialog:
            self.app.open_dialog();self.assertEqual(dialog.call_args.args[2],str(Path.home()))

    def test_read_to_write_and_split_buttons_restore_cursor_selection_and_typing_focus(self):
        w=self.source('* Header\nCafé 🐈 prose',17);Text(w).select(12,17)
        original=(Text(w).anchor,Text(w).position)
        for mode in ('source','split'):
            QTest.mouseClick(self.app.view_buttons['read'],Qt.MouseButton.LeftButton);self.qt.processEvents()
            QTest.mouseClick(self.app.view_buttons[mode],Qt.MouseButton.LeftButton);self.qt.processEvents()
            self.assertTrue(w.hasFocus());self.assertEqual((Text(w).anchor,Text(w).position),original)
        Text(w).select(17,17);QTest.keyClicks(w,'!')
        self.assertEqual(Text(w).position,18)

    def test_palette_view_command_restores_editor_focus_and_saved_caret(self):
        w=self.source('* Header\nBody 🐈',12)
        for mode in ('view-source','view-split'):
            self.app.set_mode('read');self.qt.processEvents()
            d=Palette(self.app);self.dialogs.append(d)
            def run():
                d.query.setText(mode);d.run()
            QTimer.singleShot(0,run);d.exec();QTest.qWait(60)
            self.assertTrue(w.hasFocus());self.assertEqual(Text(w).position,12)

    def test_monokai_theme_applies_to_ui_code_source_and_reading_and_old_alias(self):
        # The legacy toggle alternates Paper and Monokai.
        self.app.theme.load('paper');self.app.apply_theme()
        self.app.toggle_theme();self.assertEqual(self.app.theme.name,'monokai')
        self.assertIn('#141414',self.app.styleSheet())
        self.app.show_console();self.app.console.input.setPlainText('def greet():\n    return "hello", 42 # Comment\n')
        self.app.console.highlighter.rebuild()
        formats=self.app.console.input.document().findBlockByNumber(1).layout().formats()
        colors={r.format.foreground().color().name() for r in formats}
        for color in ('#f92672','#e6db74','#ae81ff','#929282'):self.assertIn(color,colors)
        self.source('* Heading\n#+BEGIN_SRC python\nprint("hello", 42)\n#+END_SRC\n')
        colors={r.format.foreground().color().name() for r in self.app.editor.document().findBlockByNumber(2).layout().formats()}
        self.assertIn('#e6db74',colors);self.assertIn('#ae81ff',colors)
        self.assertIn('#e6db74',self.app.preview.toHtml().lower())
        theme=Theme();theme.load('midnight');self.assertEqual(theme.name,'monokai')
        self.app.toggle_theme();self.assertEqual(self.app.theme.name,'paper')

if __name__=='__main__':unittest.main()
