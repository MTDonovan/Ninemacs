"""Following Org internal links and editing Org tables."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QUrl, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ninemacs import links, tables
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class LinkParsingTests(unittest.TestCase):
    def test_parse(self):
        cases = {
            "*My Heading": ("heading", "My Heading", ""),
            "#custom": ("custom_id", "custom", ""),
            "id:abc-123": ("id", "abc-123", ""),
            "file:notes.org::*Target": ("file", "notes.org", "*Target"),
            "file:notes.org": ("file", "notes.org", ""),
            "./notes.org::42": ("file", "./notes.org", "42"),
            "notes.org::#x": ("file", "notes.org", "#x"),
            "C:/x/notes.org": ("file", "C:/x/notes.org", ""),
            "~/notes.org": ("file", "~/notes.org", ""),
            "anchor": ("fuzzy", "anchor", ""),
            "notes.org": ("fuzzy", "notes.org", ""),
            "https://example.org/a#b": ("external", "https://example.org/a#b", ""),
            "elisp:(kill-emacs)": ("unsupported", "elisp", ""),
        }
        for raw, expected in cases.items():
            link = links.parse(raw)
            self.assertEqual((link.kind, link.target, link.search), expected, raw)

    def test_heading_titles_ignore_todo_priority_cookies_and_tags(self):
        text = "#+TODO: NEXT | DONE\n* intro\n** NEXT [#A] Plan the trip [1/3] :travel:work:\n"
        self.assertEqual(links.find_heading(text, "Plan the trip"), 2)
        self.assertEqual(links.find_heading(text, "plan THE trip"), 2)
        self.assertIsNone(links.find_heading(text, "Plan"))

    def test_searches(self):
        text = ("* One\n:PROPERTIES:\n:CUSTOM_ID: first\n:ID: 1234\n:END:\nbody <<here>>\n"
                "#+NAME: tbl\n| a |\n* Two\nsome words  here\n")
        self.assertEqual(links.find(text, "#first"), 0)
        self.assertEqual(links.find_property(text, "ID", "1234"), 0)
        self.assertEqual(links.find(text, "here"), 5)
        self.assertEqual(links.find(text, "tbl"), 6)
        self.assertEqual(links.find(text, "*Two"), 8)
        self.assertEqual(links.find(text, "some words here"), 9)
        self.assertEqual(links.find(text, "/w.rds/"), 9)
        self.assertEqual(links.find(text, "3"), 2)
        self.assertIsNone(links.find(text, "missing"))
        self.assertIsNone(links.find_fuzzy(text, "some words here"))

    def test_bracket_at(self):
        text = "see [[*Two][the second]] and [[id:x]]\n"
        self.assertEqual(links.bracket_at(text, 8), "*Two")
        self.assertEqual(links.bracket_at(text, 32), "id:x")
        self.assertIsNone(links.bracket_at(text, 2))


class TableLayoutTests(unittest.TestCase):
    def test_align_pads_columns_right_aligns_numbers_and_draws_rules(self):
        table = tables.table_at("|name|qty|\n|-\n|apple|3|\n|kiwi|12|", 0)
        lines, offsets, count = tables.layout(table)
        self.assertEqual(lines, ["| name  | qty |",
                                 "|-------+-----|",
                                 "| apple |   3 |",
                                 "| kiwi  |  12 |"])
        self.assertEqual(count, 2)
        self.assertIsNone(offsets[1])
        self.assertEqual(offsets[2], [2, 12])

    def test_wide_characters_count_double(self):
        table = tables.table_at("| 漢字 | x |\n| ab | y |", 0)
        lines, _, _ = tables.layout(table)
        self.assertEqual(lines, ["| 漢字 | x |", "| ab   | y |"])


class AppCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / "config", safe_mode=True)
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show()
        self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.recovery.stop()
        self.app.close()
        self.app.deleteLater()
        self.events()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(4):
            self.qt.processEvents()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def open(self, path, mode="source"):
        self.app.open_document(path)
        self.app.set_mode(mode)
        self.app.editor.setFocus()
        self.events()

    def row(self):
        return self.app.editor.textCursor().blockNumber()


class FollowLinkTests(AppCase):
    TEXT = ("* Start\nSee [[*Target heading]] and [[#cid]] and [[anchor]].\n"
            "* DONE Target heading :tag:\ntext\n* Custom\n:PROPERTIES:\n:CUSTOM_ID: cid\n:ID: 42-abc\n:END:\n"
            "* Last\nthe <<anchor>> lives here\n")

    def test_read_view_clicks_follow_internal_links(self):
        path = self.write("main.org", self.TEXT)
        self.open(path, "read")
        self.app.handle_link(QUrl("*Target heading"))
        self.assertEqual(self.row(), 2)
        self.app.handle_link(QUrl("#cid"))
        self.assertEqual(self.row(), 4)
        self.app.handle_link(QUrl("anchor"))
        self.assertEqual(self.row(), 10)
        self.assertEqual(self.app.document.path, path)

    def test_id_links_search_open_buffers_and_sibling_files(self):
        main = self.write("main.org", "* Main\n[[id:42-abc]]\n")
        other = self.write("other.org", self.TEXT)
        self.open(main)
        self.assertTrue(self.app.follow_link("id:42-abc"))
        self.assertEqual(self.app.document.path, other)
        self.assertEqual(self.row(), 4)
        self.open(main)
        self.assertTrue(self.app.follow_link("id:42-abc"))  # now an open buffer
        self.assertEqual(self.app.document.path, other)
        self.assertFalse(self.app.follow_link("id:missing"))
        self.assertIn("No heading with ID", self.app.statusBar().currentMessage())

    def test_file_links_with_searches(self):
        other = self.write("sub dir/other.org", self.TEXT)
        main = self.write("main.org", "* Main\n")
        for raw, row in (("file:sub dir/other.org::*Target heading", 2),
                         ("file:sub dir/other.org::#cid", 4),
                         ("./sub dir/other.org::11", 10),
                         ("sub dir/other.org::anchor", 10),
                         ("file:sub dir/other.org::/l.ves/", 10)):
            self.open(main)
            self.assertTrue(self.app.follow_link(raw), raw)
            self.assertEqual((self.app.document.path, self.row()), (other, row), raw)
        self.open(main)
        self.app.handle_link(QUrl("file:sub dir/other.org::*Target heading"))
        self.assertEqual((self.app.document.path, self.row()), (other, 2))

    def test_plain_file_name_and_missing_targets(self):
        other = self.write("other.org", "* Other\n")
        main = self.write("main.org", "* Main\n")
        self.open(main)
        self.assertTrue(self.app.follow_link("other.org"))
        self.assertEqual(self.app.document.path, other)
        self.open(main)
        self.assertFalse(self.app.follow_link("*Nowhere"))
        self.assertIn("No target for link", self.app.statusBar().currentMessage())
        self.assertFalse(self.app.follow_link("nothing here"))
        self.assertFalse(self.app.follow_link("elisp:(beep)"))
        self.assertIn("Unsupported link type: elisp", self.app.statusBar().currentMessage())
        self.assertEqual(self.app.document.path, main)

    def test_c_c_c_o_follows_link_at_point_and_reveals_folds(self):
        path = self.write("main.org", self.TEXT)
        self.open(path)
        self.app.toggle_fold(2)
        self.app.toggle_fold(9)
        self.events()
        editor = self.app.editor
        Text(editor).select(14, 14)  # inside [[*Target heading]]
        QTest.keyClick(editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(editor, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertEqual(self.row(), 2)
        self.assertEqual(self.app.folded, {2, 9})  # the target heading itself is visible
        Text(editor).select(52, 52)  # inside [[anchor]]
        self.app.execute("org-open-at-point")
        self.assertEqual(self.row(), 10)
        self.assertEqual(self.app.folded, {2})
        self.assertTrue(editor.document().findBlockByNumber(10).isVisible())
        # The mark stays where the link was followed.
        self.app.editing.exchange_point_and_mark(editor)
        self.assertEqual(Text(editor).position, 52)

    def test_ctrl_click_target_in_write_view(self):
        path = self.write("main.org", self.TEXT)
        self.open(path)
        editor = self.app.editor
        cursor = QTextCursor(editor.document().findBlockByNumber(1))
        cursor.setPosition(cursor.position() + 10)
        point = editor.cursorRect(cursor).center()
        self.assertEqual(editor.url_at(point), "*Target heading")


class TableEditingTests(AppCase):
    def start(self, text, row, column, name="t.org"):
        path = self.write(name, text)
        self.open(path)
        editor = self.app.editor
        block = editor.document().findBlockByNumber(row)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + column)
        editor.setTextCursor(cursor)
        self.events()
        return editor

    def key(self, key, modifier=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(self.app.editor, key, modifier)
        self.events()

    def cell(self):
        cursor = self.app.editor.textCursor()
        return cursor.blockNumber(), cursor.positionInBlock()

    def test_tab_aligns_and_moves_through_cells_adding_a_row(self):
        editor = self.start("Intro\n|a|bb|\n|-\n|ccc|d|\nAfter\n", 1, 2)
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(editor.toPlainText(),
                         "Intro\n| a   | bb |\n|-----+----|\n| ccc | d  |\nAfter\n")
        self.assertEqual(self.cell(), (1, 8))
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(self.cell(), (3, 2))  # skips the rule
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(self.cell(), (3, 8))
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(editor.toPlainText(),
                         "Intro\n| a   | bb |\n|-----+----|\n| ccc | d  |\n|     |    |\nAfter\n")
        self.assertEqual(self.cell(), (4, 2))
        QTest.keyClicks(editor, "x")
        self.events()
        self.key(Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.cell(), (3, 8))
        self.assertIn("| x   |    |", editor.toPlainText())
        editor.undo()
        self.events()
        self.assertIn("| x    |    |", editor.toPlainText())

    def test_enter_moves_down_and_adds_rows_before_rules_and_at_the_end(self):
        editor = self.start("| a | b |\n|---+---|\n| c | d |\n", 0, 6)
        self.key(Qt.Key.Key_Return)
        self.assertEqual(editor.toPlainText(), "| a | b |\n|   |   |\n|---+---|\n| c | d |\n")
        self.assertEqual(self.cell(), (1, 6))
        Text(editor).select(len("| a | b |\n|   |   |\n|---+---|\n| c"), len("| a | b |\n|   |   |\n|---+---|\n| c"))
        self.key(Qt.Key.Key_Return)
        self.assertEqual(self.cell(), (4, 2))
        self.assertTrue(editor.toPlainText().endswith("| c | d |\n|   |   |\n"))

    def test_rule_line_expands_and_c_c_c_c_aligns_in_place(self):
        editor = self.start("| name | n |\n|-", 1, 2)
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(editor.toPlainText(), "| name | n |\n|------+---|\n|      |   |")
        self.assertEqual(self.cell(), (2, 2))
        editor = self.start("|long value|1|\n|x|22|\n", 1, 2, "u.org")
        self.app.execute("org-ctrl-c-ctrl-c")
        self.assertEqual(editor.toPlainText(), "| long value |  1 |\n| x          | 22 |\n")
        self.assertEqual(self.cell(), (1, 2))

    def test_shift_tab_at_first_cell_stays_put(self):
        editor = self.start("| a | b |\n", 0, 2)
        self.key(Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.cell(), (0, 2))
        self.assertIn("Cannot move", self.app.statusBar().currentMessage())

    def test_keys_outside_tables_are_unchanged(self):
        editor = self.start("* Heading\nplain line\n", 1, 5)
        self.key(Qt.Key.Key_Return)
        self.assertEqual(editor.toPlainText(), "* Heading\nplain\n line\n")


if __name__ == "__main__":
    unittest.main()
