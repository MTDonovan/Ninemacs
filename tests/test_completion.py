"""Completion via real keys, including Unicode, undo and editor isolation."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.completion import candidates


class CompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve(), safe_mode=True)
        self.app.show()
        self.app.set_mode("source")
        self.app.activateWindow()
        self.editor = self.app.editor
        self.editor.setFocus()
        self.qt.processEvents()

    def tearDown(self):
        self.app.document.saved_text = self.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def source(self, text, point=None):
        self.app.set_buffer(text)
        point = len(text) if point is None else point
        Text(self.editor).select(point, point)
        self.editor.setFocus()

    def complete(self):
        QTest.keyClick(self.editor, Qt.Key.Key_Slash, Qt.KeyboardModifier.AltModifier)
        self.qt.processEvents()

    def test_org_syntax_and_case(self):
        for prefix, expected in [("#+ti", "#+title:"), ("#+BEG", "#+BEGIN_SRC"),
                                 ("  #+end_s", "  #+end_src"), (":PROP", ":PROPERTIES:"),
                                 ("SCHED", "SCHEDULED:")]:
            with self.subTest(prefix=prefix):
                self.source(prefix)
                self.complete()
                self.assertEqual(self.editor.toPlainText(), expected)
                self.editor.undo()
                self.assertEqual(self.editor.toPlainText(), prefix)

    def test_cycle_buffer_words_and_original(self):
        self.source("apple apricot apple\nap")
        for expected in ("apple", "apricot", "ap", "apple"):
            self.complete()
            self.assertEqual(self.editor.toPlainText(), "apple apricot apple\n" + expected)

    def test_unicode_and_middle_of_word(self):
        text = "🦊 café cafeteria\ncafxxx!"
        self.source(text, text.index("cafxxx") + 3)
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "🦊 café cafeteria\ncafé!")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), text)
        self.source("apple\nap:", 8)
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "apple\napple:")
        self.source("#+title:", 4)
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "#+title:")

    def test_custom_todo_and_no_match(self):
        self.source("#+TODO: NEXT WAIT | FINISHED\n* NE")
        self.complete()
        self.assertTrue(self.editor.toPlainText().endswith("* NEXT"))
        self.source("unmatched")
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "unmatched")

    def test_selection_python_and_read_only_are_untouched(self):
        self.source("apple ap")
        Text(self.editor).select(6, 8)
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "apple ap")
        Text(self.editor).select(8, 8)
        self.editor.editor_language = "python"
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "apple ap")
        self.editor.editor_language = "org"
        self.editor.setReadOnly(True)
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "apple ap")

    def test_custom_binding_takes_precedence(self):
        self.source("apple ap")
        calls = []
        self.app.commands.register("test-complete", lambda a: calls.append(True))
        self.app.bind("Alt+/", "test-complete")
        self.complete()
        self.assertEqual(calls, [True])
        self.assertEqual(self.editor.toPlainText(), "apple ap")

    def test_no_candidates_from_current_token_or_other_documents(self):
        self.assertEqual(candidates("lonely", 3, ["TODO"])[2], [])
        self.source("apple ap")
        self.complete()
        self.source("apricot ap")
        self.complete()
        self.assertEqual(self.editor.toPlainText(), "apricot apricot")

    def test_movement_resets_cycle_and_typing_uses_new_prefix(self):
        self.source("apple apricot applesauce\nap")
        self.complete()
        QTest.keyClick(self.editor, Qt.Key.Key_Left)
        QTest.keyClick(self.editor, Qt.Key.Key_Right)
        self.complete()
        self.assertTrue(self.editor.toPlainText().endswith("\napplesauce"))
        self.source("apple apricot\na")
        QTest.keyClicks(self.editor, "pr")
        self.complete()
        self.assertTrue(self.editor.toPlainText().endswith("\napricot"))

    def test_other_focus_read_mode_and_palette_origin(self):
        self.source("apple ap")
        self.app.set_mode("read")
        self.app.execute("org-complete")
        self.assertEqual(self.editor.toPlainText(), "apple ap")
        self.app.set_mode("source")
        self.app.file_finder.start()
        self.app.execute("org-complete")
        self.assertEqual(self.editor.toPlainText(), "apple ap")
        # The palette passes the original widget through command_widget.
        self.app.editing.command_widget = self.editor
        try:
            self.app.execute("org-complete")
        finally:
            self.app.editing.command_widget = None
        self.assertEqual(self.editor.toPlainText(), "apple apple")
