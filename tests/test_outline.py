"""Sidebar outline rows, and the TODO keywords they depend on."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest

from PySide6.QtCore import Qt

from ninemacs.outline import TODO_ROLE
from ninemacs.parser import OrgParser
from tests.test_read_rendering_speed import AppCase


class TodoLineTests(unittest.TestCase):
    def parse(self, text):
        parser = OrgParser()
        parser.parse(text)
        return parser

    def test_every_todo_line_adds_its_keywords(self):
        parser = self.parse("#+TODO: TODO | DONE\n#+TODO: PASS | FAIL\n* PASS Foo\n* DONE Bar\n")
        self.assertEqual(parser.todo_states, ["TODO", "DONE", "PASS", "FAIL"])
        self.assertEqual(parser.done_states, ["DONE", "FAIL"])
        self.assertEqual([(h.attrs["todo"], h.attrs["title"]) for h in parser.headings],
                         [("PASS", "Foo"), ("DONE", "Bar")])

    def test_crlf_headings_have_clean_titles(self):
        parser = self.parse("* DONE Bar :x:\r\n* Plain\r\n")
        self.assertEqual([(h.attrs["todo"], h.attrs["title"], h.attrs["tags"]) for h in parser.headings],
                         [("DONE", "Bar", ":x:"), ("", "Plain", "")])


class OutlineRowTests(AppCase):
    def test_rows_carry_their_state_separately_from_the_title(self):
        self.load("#+TODO: TODO | DONE\n#+TODO: PASS | FAIL\n* DONE Test Cases\n** PASS Labour hours\n*** Steps\n")
        top = self.app.outline.topLevelItem(0)
        child = top.child(0)
        self.assertEqual(top.data(0, TODO_ROLE), ("DONE", True))
        self.assertEqual(child.text(0), "PASS  Labour hours")
        self.assertEqual(child.data(0, TODO_ROLE), ("PASS", False))
        self.assertIsNone(child.child(0).data(0, TODO_ROLE))
        self.assertEqual(child.child(0).data(0, Qt.ItemDataRole.UserRole), 4)


if __name__ == "__main__":
    unittest.main()


class EmptyTermTests(AppCase):
    def test_term_with_nothing_after_it_keeps_its_nested_list(self):
        self.load("- Where :: x\n- Notes ::\n  - Seen it.\n  - Other.\n")
        text = self.app.preview.toPlainText()
        self.assertIn("Notes", text)
        self.assertNotIn("::", text)
        # Each nested item keeps its own marker.
        self.assertEqual(text.count("\u2022"), 4)
        self.assertIn("Seen it.", text)


class SearchBoxTests(AppCase):
    def check_clear_of_box(self, widget):
        self.app.resize(900, 500)
        self.events()
        self.app.editing.start_search(widget, 1)
        search = self.app.editing.search
        try:
            search.query.setText("needle")
            self.events()
            window = search.bar.parentWidget()
            rect = widget.cursorRect()
            bottom = widget.viewport().mapTo(window, rect.bottomLeft()).y()
            self.assertLess(bottom, search.bar.geometry().top())
            self.assertGreaterEqual(widget.viewport().mapTo(window, rect.topLeft()).y(),
                                    widget.viewport().mapTo(window, widget.viewport().rect().topLeft()).y())
        finally:
            search.finish(cancel=True)

    def text(self):
        filler = "".join(f"Line {i} of filler text.\n\n" for i in range(60))
        # Text after the match, so a minimal scroll leaves it at the bottom.
        return filler + "The needle is here.\n\n" + filler

    def test_write_match_is_not_under_the_search_box(self):
        self.load(self.text())
        self.app.set_mode("source")
        self.events()
        self.check_clear_of_box(self.app.editor)

    def test_read_match_is_not_under_the_search_box(self):
        self.load(self.text())
        self.app.set_mode("read")
        self.events()
        self.check_clear_of_box(self.app.preview)
