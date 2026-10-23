"""Org commands reuse structure and never lay out a hidden reading view."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.navigation import element_target
from ninemacs.parser import OrgParser
from ninemacs.lists import indent_list


class OrgCommandPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name) / "config")
        self.app.intelligence.configure(automatic=False)
        self.app.show(); self.app.activateWindow(); self.app.set_mode("source")
        self.app.editor.setFocus(); self.qt.processEvents()

    def tearDown(self):
        QThreadPool.globalInstance().waitForDone(5000)
        self.qt.processEvents()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.document.saved_text = self.app.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def load(self, prefix="", count=150):
        text = prefix + "".join(
            f"* TODO Section {i}\n- [ ] tag :: Café 🐈 task {i}\n"
            "  wrapped text for this task\n  - [ ] Child\n\n"
            "#+begin_src python\nprint('example')\n#+end_src\n\n" for i in range(count))
        self.app.editor.setPlainText(text)
        self.app.refresh_document(update_hidden=False)
        self.qt.processEvents()
        self.app.timer.stop()
        return text

    def parse_spy(self):
        # Spy at class level so the application's extension override detection
        # is not confused with a user-provided parser method.
        return patch.object(OrgParser, "parse", autospec=True, side_effect=OrgParser.parse)

    def own_calls(self, spy):
        return sum(call.args[0] is self.app.parser for call in spy.call_args_list)

    def key(self, key, modifiers=Qt.AltModifier):
        QTest.keyClick(self.app.editor, key, modifiers)

    def test_repeated_element_keys_reuse_parse_and_do_not_rebuild_either_view(self):
        text = self.load()
        source = Text(self.app.editor)
        with self.parse_spy() as parse, patch.object(self.app.highlighter, "rebuild") as highlight, \
                patch.object(self.app, "render_preview") as render:
            for direction, key in [(1, Qt.Key_BraceRight)] * 8 + [(-1, Qt.Key_BraceLeft)] * 8:
                expected = element_target(self.app.root, source.position, direction, len(text))
                self.key(key)
                self.assertEqual(source.position, expected)
            self.assertEqual(self.own_calls(parse), 0)
            highlight.assert_not_called(); render.assert_not_called()
        self.assertEqual(source.value, text)

    def test_navigation_immediately_after_edit_uses_fresh_unicode_offsets_once(self):
        self.load()
        source = Text(self.app.editor)
        source.select(0, 0)
        self.app.editor.insertPlainText("* New 🐈\nParagraph\n\n")
        source.select(0, 0)
        fresh = OrgParser(); root = fresh.parse(source.value)
        with self.parse_spy() as parse, patch.object(self.app, "render_preview") as render, \
                patch.object(self.app.highlighter, "rebuild") as highlight:
            for _ in range(5):
                expected = element_target(root, source.position, 1, len(source.value))
                self.key(Qt.Key_BraceRight)
                self.assertEqual(source.position, expected)
            self.assertEqual(self.own_calls(parse), 1)
            render.assert_not_called(); highlight.assert_not_called()
        self.assertEqual(self.app.parser.text, source.value)
        self.assertTrue(self.app.timer.isActive())  # presentation still gets its debounce
        self.assertTrue(self.app.preview._source_dirty)

    def test_insert_and_indent_child_via_configured_key_skips_hidden_read(self):
        text = self.load("- [ ] Parent\n", count=12)
        source = Text(self.app.editor)
        source.select(len("- [ ] Parent"), len("- [ ] Parent"))

        @self.app.command("test-child", title="Insert child")
        def child(app):
            app.meta_return(todo=True)
            indent_list(app)

        self.app.bind("Ctrl+Alt+Return", "test-child")
        with patch.object(self.app, "render_preview") as render:
            self.key(Qt.Key_Return, Qt.ControlModifier | Qt.AltModifier)
            render.assert_not_called()
        self.assertEqual(source.value, text.replace("- [ ] Parent\n", "- [ ] Parent\n  - [ ] \n", 1))
        self.assertEqual(source.position, len("- [ ] Parent\n  - [ ] "))
        self.assertEqual(self.app.parser.text, source.value)
        self.assertTrue(self.app.preview._source_dirty)
        self.app.set_mode("read")
        self.assertFalse(self.app.preview._source_dirty)
        self.assertIn("Parent", self.app.preview.toPlainText())

    def test_insert_parses_once_keeps_checkbox_caret_and_single_undo(self):
        text = self.load("- [X] Café 🐈\n")
        source = Text(self.app.editor)
        point = text.index("\n")
        source.select(point, point)
        with self.parse_spy() as parse, patch.object(self.app, "render_preview") as render:
            self.key(Qt.Key_Return)
            self.assertEqual(self.own_calls(parse), 1)
            render.assert_not_called()
        expected = text[:point] + "\n- [ ] " + text[point:]
        self.assertEqual(source.value, expected)
        self.assertEqual(source.position, point + len("\n- [ ] "))
        self.assertEqual(self.app.parser.text, expected)
        self.app.editor.undo()
        self.assertEqual(source.value, text)

    def test_split_navigation_does_not_redraw_and_insertion_redraws_once(self):
        text = self.load("- First\n", count=12)
        self.app.set_mode("split")
        source = Text(self.app.editor)
        with patch.object(self.app, "render_preview", wraps=self.app.render_preview) as render:
            self.key(Qt.Key_BraceRight); self.key(Qt.Key_BraceLeft)
            render.assert_not_called()
            source.select(len("- First"), len("- First"))
            self.key(Qt.Key_Return)
            self.assertEqual(render.call_count, 1)
        self.assertEqual(source.value, text.replace("- First\n", "- First\n- \n", 1))
        self.assertFalse(self.app.preview._source_dirty)

    def test_navigation_reveals_folds_without_rendering_hidden_read(self):
        self.load(count=12)
        self.app.toggle_fold(0)
        self.assertFalse(self.app.editor.document().findBlockByNumber(1).isVisible())
        with patch.object(self.app, "render_preview") as render:
            self.key(Qt.Key_BraceRight)
            render.assert_not_called()
        self.assertFalse(self.app.folded)
        self.assertTrue(self.app.editor.document().findBlockByNumber(1).isVisible())
        self.app.set_mode("read")
        self.assertIn("task 0", self.app.preview.toPlainText())

    def test_custom_parser_callback_still_runs_for_commands(self):
        self.load()
        with patch.object(self.app.parser, "parse", wraps=self.app.parser.parse) as parse:
            self.key(Qt.Key_BraceRight)
            parse.assert_called_once()

    def test_changed_parser_defaults_are_not_hidden_by_unchanged_source(self):
        self.load("* NEXT New task\n")
        self.app.parser.default_todo_states = ["NEXT", "FINISHED"]
        self.app.parser.default_done_states = ["FINISHED"]
        with self.parse_spy() as parse:
            self.key(Qt.Key_BraceRight)
            self.assertEqual(self.own_calls(parse), 1)
            self.assertEqual(self.app.parser.headings[0].attrs["todo"], "NEXT")
            self.key(Qt.Key_BraceLeft)
            self.assertEqual(self.own_calls(parse), 1)

    def test_parse_only_navigation_does_not_lose_pending_worker_highlights(self):
        text = self.load()
        self.app.editor.insertPlainText(text)  # large enough for background analysis
        self.app.refresh_document(update_hidden=False)
        self.app.editor.insertPlainText("First ")
        analysis = self.app.org_analysis
        old_key = analysis.key()
        analysis.job = object()  # an older snapshot is still being processed
        self.app.editor.insertPlainText("Second ")
        self.key(Qt.Key_BraceRight)
        self.assertTrue(analysis.command_pending)
        self.assertEqual(self.app.parser.text, Text(self.app.editor).value)
        self.app.timer.timeout.emit()  # debounce elapses before the old job finishes
        self.assertFalse(self.app.timer.isActive())
        analysis.ready((old_key, None))
        self.assertTrue(self.app.timer.isActive())
        self.app.timer.timeout.emit()
        deadline = time.monotonic() + 5
        while analysis.job is not None and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertIsNone(analysis.job)
        self.assertFalse(analysis.command_pending)
        self.assertEqual(self.app.parser.text, Text(self.app.editor).value)

    def test_heading_navigation_does_not_parse_plain_text_as_org(self):
        self.app.document.path = Path(self.temp.name) / "notes.txt"
        self.app.set_buffer("* This is plain text\n* Another line\n")
        source = Text(self.app.editor)
        source.select(0, 0)
        self.app.goto_heading(1)
        self.assertEqual(source.position, 0)
        self.assertEqual(self.app.parser.headings, [])
        self.assertEqual(self.app.document.text, source.value)
