"""C-c C-q and C-c C-c on a heading edit its Org tags."""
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
from ninemacs.tags import heading_tags, parse_tags, retag


class TagTextTests(unittest.TestCase):
    def test_parse_accepts_org_colons_spaces_and_commas_without_duplicates(self):
        self.assertEqual(parse_tags(":work:urgent:"), ["work", "urgent"])
        self.assertEqual(parse_tags(" work urgent, @home work "), ["work", "urgent", "@home"])
        self.assertEqual(parse_tags("::"), [])
        self.assertEqual(parse_tags("été_2026 #a %b"), ["été_2026", "#a", "%b"])
        for invalid in ("a-b", "a+b", "x.y"):
            with self.assertRaises(ValueError):
                parse_tags(invalid)

    def test_heading_tags_follow_the_trailing_group_only(self):
        self.assertEqual(heading_tags("** TODO Title :a:b:"), ["a", "b"])
        self.assertEqual(heading_tags("* Title   :x:   "), ["x"])
        self.assertEqual(heading_tags("* :solo:"), ["solo"])
        self.assertEqual(heading_tags("* Ratio 1:2 here"), [])
        self.assertEqual(heading_tags("* Title :not tags"), [])

    def test_retag_aligns_like_org_tags_column(self):
        self.assertEqual(retag("* Title :old:", ["a", "b"]), "* Title :a:b:")
        self.assertEqual(retag("* Title   :old:  ", []), "* Title")
        self.assertEqual(retag("* :old:", []), "* ")
        self.assertEqual(retag("* Title", ["a"], 12), "* Title     :a:")
        self.assertEqual(retag("* Title", ["a"], -12), "* Title  :a:")
        self.assertEqual(retag("* A rather long title", ["a"], -12), "* A rather long title :a:")
        # Wide characters take two columns, as in Emacs.
        self.assertEqual(retag("* 日本", ["a"], -10), "* 日本 :a:")
        self.assertEqual(retag("* 日本", ["a"], -11), "* 日本  :a:")


class OrgTagCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.messages = []
        self.app.message = self.messages.append
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.events()

    def tearDown(self):
        prompt = self.app._tags_prompt
        if prompt is not None and prompt.isVisible():
            prompt.reject()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def buffer(self, text, point=0):
        self.app.set_buffer(text)
        self.app.activateWindow(); self.app.editor.setFocus()
        Text(self.app.editor).select(point, point)
        self.events()

    def chord(self, key):
        QTest.keyClick(self.app.editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(self.app.editor, key, Qt.KeyboardModifier.ControlModifier)
        self.events()

    @property
    def prompt(self):
        return self.app._tags_prompt

    def submit(self, value):
        self.prompt.input.setText(value)
        QTest.keyClick(self.prompt.input, Qt.Key.Key_Return)
        self.events()

    def test_ctrl_c_ctrl_c_on_heading_prompts_with_current_tags_and_applies_one_undo(self):
        text = "* Introduction :old:\nBody\n"
        self.buffer(text, len("* Intro"))
        self.chord(Qt.Key.Key_C)
        self.assertTrue(self.prompt.isVisible())
        self.assertEqual(self.prompt.input.text(), ":old:")
        self.assertIn("Introduction", self.prompt.prompt.text())
        self.submit(":old:getting_started:")
        self.assertFalse(self.prompt.isVisible())
        self.assertEqual(self.app.editor.toPlainText(), "* Introduction :old:getting_started:\nBody\n")
        self.assertIs(self.qt.focusWidget(), self.app.editor)
        self.assertEqual(Text(self.app.editor).position, len("* Intro"))
        self.assertEqual(self.messages[-1], "Tags: :old:getting_started:")
        self.assertEqual(self.app.parser.headings[0].attrs["tags"], ":old:getting_started:")
        self.app.editor.undo()
        self.assertEqual(self.app.editor.toPlainText(), text)

    def test_ctrl_c_ctrl_q_in_body_tags_the_enclosing_heading(self):
        text = "* First\n** TODO Second\nBody text\n* Third\n"
        self.buffer(text, text.index("text"))
        self.chord(Qt.Key.Key_Q)
        self.assertEqual(self.prompt.input.text(), "")
        self.submit("work urgent")
        self.assertEqual(self.app.editor.toPlainText(), "* First\n** TODO Second :work:urgent:\nBody text\n* Third\n")
        self.assertEqual(Text(self.app.editor).position, self.app.editor.toPlainText().index("text"))

    def test_ctrl_c_ctrl_c_off_a_heading_still_toggles_checkboxes(self):
        text = "* Tasks\n- [ ] Item\n"
        self.buffer(text, text.index("Item"))
        self.chord(Qt.Key.Key_C)
        self.assertIsNone(self.prompt)
        self.assertEqual(self.app.editor.toPlainText(), "* Tasks\n- [X] Item\n")

    def test_bold_line_starting_with_a_star_is_not_a_heading(self):
        text = "*bold* - [ ] text\n- [ ] Item\n"
        self.buffer(text, 2)
        self.chord(Qt.Key.Key_C)
        self.assertIsNone(self.prompt)

    def test_empty_input_removes_tags_and_caret_in_old_tags_moves_to_title_end(self):
        text = "* Title   :a:b:\nBody\n"
        self.buffer(text, text.index(":b:"))
        self.chord(Qt.Key.Key_Q)
        self.submit("")
        self.assertEqual(self.app.editor.toPlainText(), "* Title\nBody\n")
        self.assertEqual(Text(self.app.editor).position, len("* Title"))
        self.assertEqual(self.messages[-1], "Tags: removed")

    def test_invalid_tag_keeps_prompt_open_and_leaves_text(self):
        text = "* Title\n"
        self.buffer(text, 2)
        self.chord(Qt.Key.Key_Q)
        self.submit("good bad-tag")
        self.assertTrue(self.prompt.isVisible())
        self.assertIn("bad-tag", self.prompt.feedback.text())
        self.assertEqual(self.app.editor.toPlainText(), text)
        QTest.keyClick(self.prompt.input, Qt.Key.Key_Escape)
        self.events()
        self.assertFalse(self.prompt.isVisible())
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.assertIs(self.qt.focusWidget(), self.app.editor)

    def test_tab_completes_from_headings_and_tags_keywords(self):
        text = "#+TAGS: @work(w) laptop\n#+FILETAGS: :project:\n* One :language:\n* Two\n"
        self.buffer(text, text.index("Two"))
        self.chord(Qt.Key.Key_Q)
        self.assertEqual(self.prompt.tags, ["@work", "language", "laptop", "project"])
        field = self.prompt.input
        field.setText("la"); field.end(False)
        QTest.keyClick(field, Qt.Key.Key_Tab); self.events()
        # Ambiguous: the text has no longer common prefix, so list the matches.
        self.assertEqual(field.text(), "la")
        self.assertIn("language", self.prompt.feedback.text())
        self.assertIn("laptop", self.prompt.feedback.text())
        field.setText(":lap"); field.end(False)
        QTest.keyClick(field, Qt.Key.Key_Tab); self.events()
        self.assertEqual(field.text(), ":laptop:")
        QTest.keyClick(field, Qt.Key.Key_Tab); self.events()
        # Completing the empty fragment skips tags already entered.
        self.assertNotIn("laptop", self.prompt.feedback.text().removeprefix("Matches: ").split())
        field.setText(":laptop:@"); field.end(False)
        QTest.keyClick(field, Qt.Key.Key_Tab); self.events()
        self.assertEqual(field.text(), ":laptop:@work:")
        self.assertTrue(field.hasFocus())
        QTest.keyClick(field, Qt.Key.Key_Return); self.events()
        self.assertTrue(self.app.editor.toPlainText().endswith("* Two :laptop:@work:\n"))

    def test_edit_above_while_prompting_follows_heading_but_changed_heading_is_left_alone(self):
        text = "* Title\nBody\n"
        self.buffer(text, 2)
        self.chord(Qt.Key.Key_Q)
        Text(self.app.editor).replace(0, 0, "#+title: Notes\n")
        self.submit("a")
        self.assertEqual(self.app.editor.toPlainText(), "#+title: Notes\n* Title :a:\nBody\n")
        self.buffer(text, 2)
        self.chord(Qt.Key.Key_Q)
        Text(self.app.editor).replace(2, 7, "Renamed")
        self.submit("a")
        self.assertEqual(self.app.editor.toPlainText(), "* Renamed\nBody\n")
        self.assertIn("tags not set", self.messages[-1])

    def test_tags_column_setting_aligns_tags(self):
        self.buffer("* Title :x:\n", 0)
        self.app.editor.tags_column = -16
        self.chord(Qt.Key.Key_Q)
        self.submit(":x:y:")
        # The five-column group ends at column 16.
        self.assertEqual(self.app.editor.toPlainText(), "* Title    :x:y:\n")

    def test_before_first_heading_and_read_only_report_instead_of_prompting(self):
        self.buffer("Preamble\n* Heading\n", 0)
        self.chord(Qt.Key.Key_Q)
        self.assertIsNone(self.prompt)
        self.assertEqual(self.messages[-1], "Not under a heading")
        self.buffer("* Heading\n", 2)
        self.app.editor.setReadOnly(True)
        self.app.execute("org-set-tags")
        self.assertIsNone(self.prompt)
        self.app.editor.setReadOnly(False)

    def test_command_binding_and_org_menu_entry(self):
        self.assertEqual(self.app.bindings["Ctrl+C, Ctrl+Q"], "org-set-tags")
        self.assertIn("org-set-tags", self.app.commands.items)
        # Keep the action list alive so PySide keeps the menu wrapper valid.
        actions = self.app.menuBar().actions()
        org = next(a.menu() for a in actions if a.text() == "Org")
        self.assertIn("Set tags…", [action.text() for action in org.actions()])


if __name__ == "__main__":
    unittest.main()
