import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text, utf16


class OrgFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.errors = []
        self.app.error = lambda title,details:self.errors.append((title,details))
        self.app.show()
        self.app.activateWindow()
        self.app.editor.setFocus()
        self.qt.processEvents()
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app,"console"):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def key(self, widget, key, modifier=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(widget,key,modifier)
        self.qt.processEvents()

    def source(self,text,position=0):
        self.app.set_buffer(text)
        self.app.activateWindow()
        self.app.editor.setFocus()
        Text(self.app.editor).select(position,position)
        self.qt.processEvents()
        return self.app.editor

    def config(self,filename):
        dialog=ConfigDialog(self.app,filename)
        self.dialogs.append(dialog)
        dialog.show()
        dialog.activateWindow()
        dialog.editor.setFocus()
        self.qt.processEvents()
        return dialog

    def colors(self,widget,row):
        return {r.format.foreground().color().name() for r in widget.document().findBlockByNumber(row).layout().formats()}

    def test_block_cursor_is_default_and_still_inserts_text(self):
        source=self.source("hello",1)
        config=self.config("init.py")
        self.app.show_console()
        for editor in (source,config.editor,self.app.console.input):
            self.assertTrue(editor.block_cursor)
            self.assertFalse(editor.overwriteMode())
            self.assertGreater(editor.block_cursor_rect().width(),1)
        source.window().activateWindow()
        source.setFocus()
        QTest.keyClicks(source,"X")
        self.assertEqual(source.toPlainText(),"hXello")

    def test_checkbox_control_c_sequence_toggles_and_undoes(self):
        original="* Tasks\n- [ ] Café 🐈\n"
        editor=self.source(original,original.index("Café"))
        self.key(editor,Qt.Key.Key_C)
        self.key(editor,Qt.Key.Key_C)
        self.assertIn("[X] Café 🐈",editor.toPlainText())
        editor.undo()
        self.assertEqual(editor.toPlainText(),original)
        self.key(editor,Qt.Key.Key_C)
        self.key(editor,Qt.Key.Key_C)
        self.key(editor,Qt.Key.Key_C)
        self.key(editor,Qt.Key.Key_C)
        self.assertEqual(editor.toPlainText(),original)

    def test_checkbox_shortcut_does_not_edit_source_blocks_or_other_editors(self):
        original="* Tasks\n#+BEGIN_SRC org\n- [ ] Example\n#+END_SRC\n- [ ] Real\n"
        editor=self.source(original,original.index("Example"))
        self.key(editor,Qt.Key.Key_C);self.key(editor,Qt.Key.Key_C)
        self.assertEqual(editor.toPlainText(),original)
        Text(editor).select(original.index("Real"),original.index("Real"))
        dialog=self.config("custom.qss")
        self.key(dialog.editor,Qt.Key.Key_C);self.key(dialog.editor,Qt.Key.Key_C)
        self.assertEqual(editor.toPlainText(),original)

    def test_shift_on_stars_changes_only_current_heading_level(self):
        original="** TODO Parent 🐈 :tag:\n*** Child\nBody\n"
        editor=self.source(original,1)
        self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(editor.toPlainText(),"* TODO Parent 🐈 :tag:\n*** Child\nBody\n")
        self.assertEqual(editor.textCursor().positionInBlock(),0)
        self.key(editor,Qt.Key.Key_Right,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(editor.toPlainText(),original)
        self.assertEqual(self.app.parser.headings[0].attrs["todo"],"TODO")
        editor.undo()
        self.assertTrue(editor.toPlainText().startswith("* TODO"))
        editor.undo()
        self.assertEqual(editor.toPlainText(),original)

    def test_top_level_heading_cannot_lose_final_star(self):
        editor=self.source("* Heading\n",0)
        self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(editor.toPlainText(),"* Heading\n")
        self.assertEqual(editor.textCursor().positionInBlock(),0)

    def test_shift_in_title_cycles_both_directions_and_preserves_cursor_tags(self):
        original="** Café 🐈 :work:\nBody\n"
        editor=self.source(original,original.index(" :work:"))
        for expected in ("TODO","BLOCKED","DONE",""):
            self.key(editor,Qt.Key.Key_Right,Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(self.app.parser.headings[0].attrs["todo"],expected)
            self.assertEqual(self.app.parser.headings[0].attrs["level"],2)
            self.assertEqual(editor.textCursor().position(),utf16(editor.toPlainText(),editor.toPlainText().index(" :work:")))
            lines=editor.toPlainText().split("\n")
            self.assertTrue(lines[0].endswith(":work:"))
            # DONE adds a CLOSED line under the heading; other states remove it.
            self.assertEqual(lines[1].startswith("CLOSED: ["),expected=="DONE")
            self.assertTrue(editor.toPlainText().endswith("\nBody\n"))
        self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.app.parser.headings[0].attrs["todo"],"DONE")
        self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.app.parser.headings[0].attrs["todo"],"BLOCKED")

    def test_shift_after_stars_uses_status_and_body_keeps_normal_selection(self):
        editor=self.source("** Title\nBody text\n",2)
        with patch("ninemacs.planning.now",return_value=datetime(2026,10,25,11,12)):
            self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(editor.toPlainText(),"** DONE Title\nCLOSED: [2026-10-25 Sun 11:12]\nBody text\n")
        source=editor.toPlainText()
        Text(editor).select(source.index("text"),source.index("text"))
        self.key(editor,Qt.Key.Key_Right,Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(editor.textCursor().hasSelection())
        self.assertEqual(editor.toPlainText(),source)

    def test_file_custom_todo_sequence_overrides_defaults(self):
        text="#+TODO: NEXT(n) WAIT(w) | FINISHED(f)\n* Item\n"
        editor=self.source(text,text.index("Item"))
        with patch("ninemacs.planning.now",return_value=datetime(2026,10,25,11,12)):
            self.key(editor,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(editor.toPlainText().endswith("* FINISHED Item\nCLOSED: [2026-10-25 Sun 11:12]\n"))
        self.key(editor,Qt.Key.Key_Right,Qt.KeyboardModifier.ShiftModifier)
        self.key(editor,Qt.Key.Key_Right,Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(editor.toPlainText().endswith("* NEXT Item\n"))

    def test_python_and_qss_save_buttons_stay_open_for_repeated_saves(self):
        for filename,first,second in (
            ("init.py",'app.message("First")\n','app.message("Second")\n'),
            ("custom.qss","QPushButton { padding: 8px; }\n","QPushButton { padding: 9px; }\n"),
        ):
            dialog=self.config(filename)
            for text in (first,second):
                dialog.editor.setPlainText(text)
                Text(dialog.editor).select(4,4)
                QTest.mouseClick(dialog.buttons.button(QDialogButtonBox.StandardButton.Save),Qt.MouseButton.LeftButton)
                self.assertTrue(dialog.isVisible())
                self.assertEqual(dialog.path.read_text(encoding="utf-8"),text)
                self.assertEqual(Text(dialog.editor).position,4)
                self.assertIn("reloaded",dialog.status.text())
            dialog.reject()

    def test_configuration_prefix_save_stays_open_and_failed_reload_remains_editable(self):
        dialog=self.config("init.py")
        dialog.editor.setPlainText('app.message("Valid")\n')
        self.key(dialog.editor,Qt.Key.Key_X);self.key(dialog.editor,Qt.Key.Key_S)
        self.assertTrue(dialog.isVisible())
        self.assertIn("Valid",dialog.path.read_text(encoding="utf-8"))
        dialog.editor.setPlainText("def invalid(\n")
        dialog.save_changes()
        self.assertTrue(dialog.isVisible())
        self.assertIn("failed",dialog.status.text())
        self.assertTrue(self.errors)
        self.assertIn("file-save",self.app.commands.items)
        dialog.editor.setPlainText('app.message("Repaired")\n')
        dialog.save_changes()
        self.assertIn("reloaded",dialog.status.text())

    def test_configuration_disk_conflict_and_close_cancel_protect_edits(self):
        dialog=self.config("init.py")
        dialog.path.write_text("# External edit\n", encoding="utf-8")
        dialog.editor.setPlainText("# Local edit\n")
        self.assertFalse(dialog.save_changes())
        self.assertEqual(dialog.path.read_text(encoding="utf-8"),"# External edit\n")
        self.assertTrue(dialog.isVisible())
        with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Cancel):
            dialog.reject()
        self.assertTrue(dialog.isVisible())

    def test_python_highlighting_handles_multiline_strings_and_live_changes(self):
        # Paper has no syntax.* colors, so tokens use the org.* fallbacks.
        self.app.theme.load("paper");self.app.apply_theme()
        dialog=self.config("init.py")
        source='# comment\ndef greet():\n    text = """Café 🐈\ncontinued"""\n    return text\n'
        dialog.editor.setPlainText(source)
        dialog.highlighter.rebuild()
        self.assertIn(self.app.theme.get("colors.muted"),self.colors(dialog.editor,0))
        self.assertIn(self.app.theme.get("org.code"),self.colors(dialog.editor,1))
        self.assertIn(self.app.theme.get("org.done"),self.colors(dialog.editor,3))
        self.app.show_console()
        console=self.app.console
        console.input.setPlainText('import sys\nprint("hello")\n')
        # Let the debounced lexer finish even while the full GUI suite is busy.
        for _ in range(20):
            QTest.qWait(50)
            if self.app.theme.get("org.code") in self.colors(console.input,0):
                break
        self.assertIn(self.app.theme.get("org.code"),self.colors(console.input,0))
        self.assertIn(self.app.theme.get("org.done"),self.colors(console.input,1))
        self.assertEqual(console.input.toPlainText(),'import sys\nprint("hello")\n')
        self.assertFalse(console.highlighter.timer.isActive())
        self.app.toggle_theme()
        self.assertIn(self.app.theme.get("org.code"),self.colors(console.input,0))


if __name__ == "__main__":
    unittest.main()
