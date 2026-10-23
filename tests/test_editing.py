"""Keyboard-level checks against real editor, console, config, and line widgets."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit, QVBoxLayout

from ninemacs.app import Ninemacs, Palette
from ninemacs.editing import Text, utf16
from ninemacs.appearance import FontsDialog


class EditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.app.activateWindow()
        self.app.editor.setFocus()
        self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        if self.app.editing.search:
            self.app.editing.search.finish(cancel=True)
        if hasattr(self.app, "console"):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def key(self, widget, key, modifier=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(widget, key, modifier)
        self.qt.processEvents()

    def fixtures(self):
        dialog = QDialog(self.app)
        layout = QVBoxLayout(dialog)
        config = QPlainTextEdit()
        single = QLineEdit()
        layout.addWidget(config)
        layout.addWidget(single)
        dialog.show()
        self.app.show_console()
        return [self.app.editor, config, self.app.console.input, single]

    def reset(self, widget, text="", pos=0):
        if isinstance(widget,QLineEdit):
            widget.setText(text)
        else:
            widget.setPlainText(text)
        widget.window().activateWindow()
        widget.setFocus()
        Text(widget).select(pos,pos)
        self.qt.processEvents()

    def test_pairing_typethrough_delete_wrap_and_undo_in_all_text_fields(self):
        for widget in self.fixtures():
            for opening,closing in self.app.editing.pairs.items():
                with self.subTest(widget=type(widget).__name__,pair=opening):
                    self.reset(widget)
                    QTest.keyClicks(widget,opening)
                    self.assertEqual(Text(widget).value,opening+closing)
                    self.assertEqual(Text(widget).position,1)
                    QTest.keyClick(widget,Qt.Key.Key_Backspace)
                    self.assertEqual(Text(widget).value,"")
                    QTest.keyClicks(widget,opening+"abc"+closing)
                    self.assertEqual(Text(widget).value,opening+"abc"+closing)
                    self.assertEqual(Text(widget).position,5)
                    self.reset(widget,"tea",3)
                    Text(widget).select(0,3)
                    QTest.keyClicks(widget,opening)
                    self.assertEqual(Text(widget).value,opening+"tea"+closing)
                    self.assertEqual(Text(widget).selection,(1,4))
                    widget.undo()
                    self.assertEqual(Text(widget).value,"tea")

    def test_nested_org_link_pairs_and_apostrophes(self):
        w = self.app.editor
        self.reset(w)
        QTest.keyClicks(w,"[[file:notes.org][Notes]]")
        self.assertEqual(w.toPlainText(),"[[file:notes.org][Notes]]")
        self.reset(w)
        QTest.keyClicks(w,"don't stop")
        self.assertEqual(w.toPlainText(),"don't stop")
        self.reset(w,'\\',1)
        QTest.keyClicks(w,'"')
        self.assertEqual(w.toPlainText(),'\\"')

    def test_horizontal_navigation_words_and_kills_across_fields(self):
        for w in self.fixtures():
            with self.subTest(widget=type(w).__name__):
                self.reset(w,"one, café 🐈 three",0)
                self.key(w,Qt.Key.Key_F)
                self.assertEqual(Text(w).position,1)
                self.key(w,Qt.Key.Key_B)
                self.assertEqual(Text(w).position,0)
                self.key(w,Qt.Key.Key_F,Qt.KeyboardModifier.AltModifier)
                self.assertEqual(Text(w).position,3)
                self.key(w,Qt.Key.Key_F,Qt.KeyboardModifier.AltModifier)
                self.assertEqual(Text(w).position,9)
                self.key(w,Qt.Key.Key_B,Qt.KeyboardModifier.AltModifier)
                self.assertEqual(Text(w).position,5)
                self.key(w,Qt.Key.Key_D,Qt.KeyboardModifier.AltModifier)
                self.assertEqual(Text(w).value,"one,  🐈 three")
                self.key(w,Qt.Key.Key_Backspace,Qt.KeyboardModifier.AltModifier)
                self.assertEqual(Text(w).value," 🐈 three")
                self.key(w,Qt.Key.Key_E)
                self.assertEqual(Text(w).position,len(Text(w).value))
                self.key(w,Qt.Key.Key_A)
                self.assertEqual(Text(w).position,0)

    def test_vertical_navigation_does_not_create_document(self):
        w = self.app.editor
        self.reset(w,"one\ntwo\nthree",1)
        original_path = self.app.document.path
        self.key(w,Qt.Key.Key_N)
        self.assertEqual(w.textCursor().blockNumber(),1)
        self.key(w,Qt.Key.Key_P)
        self.assertEqual(w.textCursor().blockNumber(),0)
        self.assertEqual(self.app.document.path,original_path)
        self.assertEqual(w.toPlainText(),"one\ntwo\nthree")

    def test_highlighting_does_not_restart_preview_timer(self):
        self.app.set_buffer("* Heading\n*bold* and ~code~\n")
        self.app.highlighter.rebuild()
        self.assertFalse(self.app.timer.isActive())
        QTest.keyClicks(self.app.editor,"x")
        self.assertIn("x", self.app.editor.toPlainText())
        # Wait for the actual debounced render, allowing slow CI/Windows
        # event queues without weakening the no-restart assertion below.
        for _ in range(100):
            if "x" in self.app.preview.toPlainText():
                break
            QTest.qWait(20)
        self.assertIn("x",self.app.preview.toPlainText())
        self.assertFalse(self.app.timer.isActive())

    def test_selection_kill_yank_and_kill_ring(self):
        w = self.app.editor
        self.reset(w,"alpha beta",0)
        self.key(w,Qt.Key.Key_Space)
        self.key(w,Qt.Key.Key_F,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(Text(w).selection,(0,5))
        self.key(w,Qt.Key.Key_W)
        self.assertEqual(w.toPlainText()," beta")
        self.key(w,Qt.Key.Key_Y)
        self.assertEqual(w.toPlainText(),"alpha beta")
        self.app.editing.kill_ring.append("other")
        self.key(w,Qt.Key.Key_Y,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(w.toPlainText(),"other beta")
        self.key(w,Qt.Key.Key_G)
        self.assertFalse(w.textCursor().hasSelection())

    def test_kill_line_coalesces_and_yanks_newline(self):
        w = self.app.editor
        self.reset(w,"first\nsecond",0)
        self.key(w,Qt.Key.Key_K)
        self.assertEqual(w.toPlainText(),"\nsecond")
        self.key(w,Qt.Key.Key_K)
        self.assertEqual(w.toPlainText(),"second")
        self.assertEqual(self.app.editing.kill_ring[0],"first\n")
        self.key(w,Qt.Key.Key_Y)
        self.assertEqual(w.toPlainText(),"first\nsecond")

    def test_kill_sentence_at_empty_buffer_and_eof_is_noop_in_all_fields(self):
        editing = self.app.editing
        for w in self.fixtures():
            for text in ("", "café 🐈 tail", "last line\n"):
                with self.subTest(widget=type(w).__name__, text=text):
                    self.reset(w, text, len(text))
                    self.app.timer.stop()
                    Text(w).select(0, len(text))
                    editing.kill_ring[:] = ["previous kill"]
                    editing.last_kill = w
                    editing.marks[w] = True
                    self.qt.clipboard().setText("previous kill")
                    undo = w.isUndoAvailable() if isinstance(w, QLineEdit) else w.document().isUndoAvailable()
                    modified = w.isModified() if isinstance(w, QLineEdit) else w.document().isModified()
                    # Direct invocation exposes exceptions Qt's event filter
                    # would otherwise print and swallow.
                    editing.kill_sentence(w)
                    errors = io.StringIO()
                    with contextlib.redirect_stderr(errors):
                        for modifier in (Qt.KeyboardModifier.AltModifier,
                                         Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier):
                            self.key(w, Qt.Key.Key_K, modifier)
                    self.assertEqual(errors.getvalue(), "")
                    self.assertEqual(Text(w).value, text)
                    self.assertEqual((Text(w).anchor, Text(w).position), (0, len(text)))
                    self.assertEqual(editing.kill_ring, ["previous kill"])
                    self.assertIs(editing.last_kill, w)
                    self.assertTrue(editing.marks[w])
                    self.assertEqual(self.qt.clipboard().text(), "previous kill")
                    self.assertEqual(w.isUndoAvailable() if isinstance(w, QLineEdit) else w.document().isUndoAvailable(), undo)
                    self.assertEqual(w.isModified() if isinstance(w, QLineEdit) else w.document().isModified(), modified)

    def test_kill_sentence_preserves_endings_paragraphs_kill_ring_yank_and_undo(self):
        w = self.app.editor
        original = '🐈 First?!") Next\n \t\nLast'
        self.reset(w, original)
        self.app.editing.kill_ring.clear()
        self.app.editing.last_kill = None
        killed = ""
        for chunk in ('🐈 First?!")', " Next", "\n \t\n", "Last"):
            self.key(w, Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
            killed += chunk
            self.assertEqual(Text(w).value, original[len(killed):])
            self.assertEqual(Text(w).position, 0)
            self.assertEqual(self.app.editing.kill_ring, [killed])
            self.assertEqual(self.qt.clipboard().text(), killed)
        self.app.editing.kill_sentence(w)
        self.key(w, Qt.Key.Key_Y)
        self.assertEqual(Text(w).value, original)
        w.undo()
        self.assertEqual(Text(w).value, "")
        w.undo()
        self.assertEqual(Text(w).value, "Last")

    def test_kill_sentence_in_read_only_view_preserves_text_and_selection(self):
        w = self.app.preview
        for text, position in (("", 0), ("🐈 First.\n\nLast", 0), ("Tail", 4)):
            with self.subTest(text=text, position=position):
                # This fixture replaces Read directly, outside render_preview.
                w.source_map = []
                self.reset(w, text, position)
                self.app.timer.stop()
                Text(w).select(len(text), position)
                self.app.editing.kill_ring[:] = ["keep"]
                self.qt.clipboard().setText("keep")
                selection = (Text(w).anchor, Text(w).position)
                self.app.editing.kill_sentence(w)
                self.key(w, Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
                self.assertEqual(Text(w).value, text)
                self.assertEqual((Text(w).anchor, Text(w).position), selection)
                self.assertEqual(self.app.editing.kill_ring, ["keep"])
                self.assertEqual(self.qt.clipboard().text(), "keep")

    def test_open_line_transpose_case_and_unicode_delete(self):
        w = self.app.editor
        self.reset(w,"ab",2)
        self.key(w,Qt.Key.Key_T)
        self.assertEqual(w.toPlainText(),"ba")
        self.key(w,Qt.Key.Key_O)
        self.assertEqual(w.toPlainText(),"ba\n")
        self.assertEqual(Text(w).position,2)
        self.reset(w,"café 🐈",0)
        self.key(w,Qt.Key.Key_U,Qt.KeyboardModifier.AltModifier)
        self.assertEqual(w.toPlainText(),"CAFÉ 🐈")
        Text(w).select(5,5)
        self.key(w,Qt.Key.Key_D)
        self.assertEqual(w.toPlainText(),"CAFÉ ")

    def test_document_save_prefix_and_prefix_cancel(self):
        path = Path(self.temp.name).resolve()/"saved.org"
        path.write_text("* Old\n", encoding="utf-8")
        self.app.open_document(path,check_unsaved=False)
        w = self.app.editor
        w.insertPlainText("* New\n")
        self.key(w,Qt.Key.Key_X)
        self.key(w,Qt.Key.Key_G)
        self.assertEqual(path.read_text(encoding="utf-8"),"* Old\n")
        self.key(w,Qt.Key.Key_X)
        self.key(w,Qt.Key.Key_S)
        self.assertEqual(path.read_text(encoding="utf-8"),w.toPlainText())
        self.assertIsNone(self.app.editing.search)
        self.assertFalse(self.app.document.dirty)

    def test_config_editor_prefix_saves_its_file(self):
        def interact():
            editor=self.app.findChild(QPlainTextEdit,"configEditor")
            self.reset(editor,'# Saved through C-x C-s\n',0)
            QTest.keyClicks(editor,'(')
            self.assertTrue(editor.toPlainText().startswith('()'))
            editor.undo()
            self.key(editor,Qt.Key.Key_X)
            self.key(editor,Qt.Key.Key_S)
            self.assertTrue(editor.window().isVisible())
            editor.window().reject()
        QTimer.singleShot(10,interact)
        self.app.edit_config("custom.qss")
        self.assertEqual((Path(self.temp.name).resolve()/"custom.qss").read_text(encoding="utf-8"),"# Saved through C-x C-s\n")

    def test_incremental_search_repeats_backwards_wraps_and_never_edits_source(self):
        w = self.app.editor
        source="🐈 tea\nTEA\nmore tea\n"
        self.reset(w,source)
        self.key(w,Qt.Key.Key_S)
        search=self.app.editing.search
        QTest.keyClicks(search.query,"tea")
        self.assertEqual(Text(w).selection,(2,5))
        self.key(search.query,Qt.Key.Key_S)
        self.assertEqual(Text(w).selection,(6,9))
        self.key(search.query,Qt.Key.Key_S)
        self.assertEqual(Text(w).selection,(15,18))
        self.key(search.query,Qt.Key.Key_R)
        self.assertEqual(Text(w).selection,(6,9))
        self.key(search.query,Qt.Key.Key_R)
        self.key(search.query,Qt.Key.Key_R)
        self.assertIn("Wrapped",search.result.text())
        self.key(search.query,Qt.Key.Key_G)
        self.assertEqual(Text(w).position,0)
        self.assertEqual(w.toPlainText(),source)
        self.assertIsNone(self.app.editing.search)

    def test_search_query_backspace_missing_smart_case_and_accept(self):
        w=self.app.editor
        self.reset(w,"tea TEA tea",0)
        self.key(w,Qt.Key.Key_S)
        s=self.app.editing.search
        QTest.keyClicks(s.query,"TEA")
        self.assertEqual(Text(w).selection,(4,7))
        QTest.keyClicks(s.query,"missing")
        self.assertIn("Failing",s.result.text())
        for _ in "missing":
            QTest.keyClick(s.query,Qt.Key.Key_Backspace)
        self.assertEqual(Text(w).selection,(4,7))
        self.key(s.query,Qt.Key.Key_Return,Qt.KeyboardModifier.NoModifier)
        self.assertEqual(Text(w).position,7)
        self.assertFalse(w.textCursor().hasSelection())
        self.assertEqual(w.toPlainText(),"tea TEA tea")
        self.key(w,Qt.Key.Key_S)
        s=self.app.editing.search
        self.key(s.query,Qt.Key.Key_S)
        self.assertEqual(s.query.text(),"TEA")

    def test_search_and_plain_query_work_in_each_field(self):
        for w in self.fixtures():
            self.reset(w,"one (two) one",len("one (two) one"))
            self.key(w,Qt.Key.Key_R)
            s=self.app.editing.search
            QTest.keyClicks(s.query,"(two)")
            self.assertEqual(s.query.text(),"(two)")
            self.assertEqual(Text(w).selection,(4,9))
            self.key(s.query,Qt.Key.Key_G)
            self.assertEqual(Text(w).position,13)

    def test_multikey_and_single_custom_bindings_override_defaults(self):
        w=self.app.editor
        self.reset(w,"abc",0)
        calls=[]
        self.app.commands.register("my-action",lambda app:calls.append("hit"))
        self.app.bind("Ctrl+X, Ctrl+S","my-action")
        self.key(w,Qt.Key.Key_X)
        self.key(w,Qt.Key.Key_S)
        self.assertEqual(calls,["hit"])
        self.app.bind("Ctrl+N","my-action")
        self.key(w,Qt.Key.Key_N)
        self.assertEqual(calls,["hit","hit"])

    def test_palette_emacs_down_moves_results_and_font_cancel_restores(self):
        palette=Palette(self.app)
        palette.show()
        palette.query.setFocus()
        self.key(palette.query,Qt.Key.Key_N)
        self.assertEqual(palette.results.currentRow(),1)
        self.key(palette.query,Qt.Key.Key_P)
        self.assertEqual(palette.results.currentRow(),0)
        palette.close()
        prior=self.app.area_font("editor").pointSize()
        dialog=FontsDialog(self.app)
        dialog.controls["editor"][1].setValue(prior+4)
        self.assertEqual(self.app.area_font("editor").pointSize(),prior+4)
        dialog.reject()
        self.assertEqual(self.app.area_font("editor").pointSize(),prior)

    def test_font_settings_persist_across_reload_theme_and_restart(self):
        dialog=FontsDialog(self.app)
        dialog.controls["editor"][1].setValue(17)
        dialog.controls["reading"][1].setValue(15)
        dialog.controls["interface"][1].setValue(12)
        dialog.accept()
        values=json.loads((Path(self.temp.name).resolve()/"appearance.json").read_text(encoding="utf-8"))
        self.assertEqual(values["editor"]["size"],17)
        self.app.toggle_theme()
        self.app.reload_config()
        self.assertEqual(self.app.editor.font().pointSize(),17)
        self.assertEqual(self.app.preview.font().pointSize(),15)
        self.app.show_console()
        self.assertEqual(self.app.console.input.font().pointSize(),17)
        self.assertEqual(self.app.console.output.font().pointSize(),17)
        restarted=Ninemacs(Path(self.temp.name).resolve())
        self.assertEqual(restarted.area_font("editor").pointSize(),17)
        self.assertEqual(restarted.area_font("reading").pointSize(),15)
        restarted.close()
        restarted.deleteLater()

    def test_editing_customization_reloads_and_failed_config_rolls_back(self):
        config=Path(self.temp.name).resolve()/"init.py"
        config.write_text('app.editing.keymap["Ctrl+F"] = lambda widget: widget.insertPlainText("changed")\n', encoding="utf-8")
        self.app.reload_config()
        self.reset(self.app.editor)
        self.key(self.app.editor,Qt.Key.Key_F)
        self.assertEqual(self.app.editor.toPlainText(),"changed")
        original=self.app.editing.keymap["Ctrl+F"]
        errors=[]
        self.app.error=lambda title,details:errors.append(title)
        config.write_text('app.editing.pairs.clear()\nraise ValueError("no")\n', encoding="utf-8")
        self.app.reload_config()
        self.assertTrue(errors)
        self.assertIs(self.app.editing.keymap["Ctrl+F"],original)
        self.assertIn("(",self.app.editing.pairs)
        config.write_text('# Removed override\n', encoding="utf-8")
        self.app.reload_config()
        self.reset(self.app.editor,"abc",0)
        self.key(self.app.editor,Qt.Key.Key_F)
        self.assertEqual(self.app.editor.toPlainText(),"abc")
        self.assertEqual(Text(self.app.editor).position,1)


if __name__ == "__main__":
    unittest.main()
