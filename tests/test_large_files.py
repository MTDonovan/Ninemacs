"""Large-file responsiveness without sacrificing source, state or Unicode."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QTimer, QThreadPool
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text, characters, utf16
from ninemacs.highlighting import PythonHighlighter, lexical_data
from ninemacs.text_index import text_index
from ninemacs.text_widgets import BlockTextEdit


class LargeFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.app.intelligence.configure(automatic=False)
        self.qt.processEvents()

    def tearDown(self):
        QThreadPool.globalInstance().waitForDone(5000)
        self.qt.processEvents()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_shared_snapshot_navigation_and_utf16_index(self):
        editor = self.app.editor
        value = "a🐈e\u0301\nCafé 😀\n" * 4000
        editor.setPlainText(value)
        index = text_index(editor)
        source = Text(editor)
        snapshot = source.value
        with patch.object(editor.document(), "toPlainText", wraps=editor.document().toPlainText) as read:
            for point in (0, 1, 2, len(value) // 2, len(value) - 2, len(value)):
                source.select(point, point)
                self.assertEqual(source.position, point)
                self.assertEqual(source.anchor, point)
                self.assertIs(source.value, snapshot)
            self.assertEqual(read.call_count, 0)
        short = "a🐈e\u0301\nCafé 😀\n"
        editor.setPlainText(short)
        for point in range(len(short) + 1):
            self.assertEqual(index.utf16(point), utf16(short, point))
        for point in range(utf16(short, len(short)) + 1):
            self.assertEqual(index.characters(point), characters(short, point))

    def test_snapshot_changes_on_edit_undo_and_set_text_but_not_formatting(self):
        editor = self.app.editor
        editor.setPlainText("value = False\n")
        index = text_index(editor)
        generation = index.generation
        original = index.text
        highlighter = PythonHighlighter(editor, self.app)
        highlighter.rebuild()
        self.assertEqual(index.generation, generation)
        self.assertIs(index.text, original)
        Text(editor).replace(8, 13, "True")
        self.assertGreater(index.generation, generation)
        self.assertEqual(Text(editor).value, "value = True\n")
        editor.undo()
        self.assertEqual(Text(editor).value, original)
        editor.setPlainText("new source")
        self.assertEqual(Text(editor).value, "new source")
        highlighter.setDocument(None)

    def test_open_edit_block_reads_live_equal_length_changes_with_and_without_undo(self):
        editor = self.app.editor
        for enabled in (True, False):
            editor.setUndoRedoEnabled(enabled)
            editor.setPlainText("abc")
            source = Text(editor)
            self.assertEqual(source.value, "abc")
            cursor = editor.textCursor()
            cursor.beginEditBlock()
            for value in ("x", "y", "🐈"):
                cursor.setPosition(0)
                cursor.setPosition(1, QTextCursor.KeepAnchor)
                cursor.insertText(value)
                self.assertEqual(source.value, value + "bc")
                self.assertEqual(text_index(editor).utf16(len(source.value)), editor.document().characterCount() - 1)
            cursor.endEditBlock()

    def test_hidden_preview_is_deferred_until_read_and_switch_back_to_edit(self):
        self.app.set_mode("source")
        self.app.editor.setPlainText("* Heading\n\nEdited paragraph.\n")
        with patch.object(self.app, "render_preview", wraps=self.app.render_preview) as render:
            self.app.timer.timeout.emit()
            self.assertEqual(render.call_count, 0)
            self.assertTrue(self.app.preview._source_dirty)
            self.app.set_mode("read")
            self.assertEqual(render.call_count, 1)
            self.assertIn("Edited paragraph.", self.app.preview.toPlainText())
            self.app.set_mode("source")
            self.assertTrue(self.app.editor.hasFocus())
            self.assertFalse(self.app.preview._source_dirty)
        self.app.set_mode("split")
        self.app.editor.insertPlainText("Updated ")
        self.app.timer.timeout.emit()
        self.assertIn("Updated", self.app.preview.toPlainText())

    def test_python_rebuild_formats_only_changed_blocks_and_preserves_region_undo(self):
        editor = BlockTextEdit()
        source = "value = False\n" * 3000
        editor.setPlainText(source)
        highlighter = PythonHighlighter(editor, self.app)
        Text(editor).select(8, 13)
        with patch.object(highlighter, "rehighlightBlock", wraps=highlighter.rehighlightBlock) as paint:
            Text(editor).replace(8, 13, "True")
            highlighter.rebuild()
            self.assertLessEqual(paint.call_count, 2)
        editor.undo()
        self.assertEqual(editor.toPlainText(), source)
        highlighter.rebuild()
        self.assertEqual(highlighter.text, source)
        highlighter.setDocument(None); editor.deleteLater()

    def test_large_lexer_runs_off_gui_and_discards_obsolete_results(self):
        editor = BlockTextEdit()
        source = "value = False\n" * 3000
        editor.setPlainText(source)
        highlighter = PythonHighlighter(editor, self.app)
        started, release = threading.Event(), threading.Event()
        gui = threading.get_ident()
        worker_threads = []
        def delayed(text, lexer):
            worker_threads.append(threading.get_ident())
            started.set()
            release.wait(3)
            return lexical_data(text, lexer)
        try:
            with patch("ninemacs.highlighting.lexical_data", delayed):
                Text(editor).replace(8, 13, "True")
                highlighter.schedule_rebuild()
                self.wait(started.is_set)
                Text(editor).replace(8, 12, "None")
                heartbeat = []
                QTimer.singleShot(0, lambda: heartbeat.append(True))
                self.qt.processEvents()
                self.assertTrue(heartbeat)
                self.assertEqual(highlighter.text, source)
                release.set()
                self.wait(lambda: highlighter.text == editor.toPlainText() and highlighter._job is None)
                self.assertTrue(all(identity != gui for identity in worker_threads))
                self.assertTrue(highlighter.text.startswith("value = None"))
        finally:
            release.set()
            QThreadPool.globalInstance().waitForDone(5000)
            self.qt.processEvents()
            highlighter.setDocument(None); editor.deleteLater()

    def test_pending_lexer_can_detach_without_applying_to_another_document(self):
        editor = BlockTextEdit()
        editor.setPlainText("value = False\n" * 3000)
        highlighter = PythonHighlighter(editor, self.app)
        Text(editor).replace(8, 13, "True")
        highlighter.schedule_rebuild()
        highlighter.setDocument(None)
        QThreadPool.globalInstance().waitForDone(5000)
        self.qt.processEvents()
        self.assertIsNone(highlighter.document())
        editor.deleteLater()

    def test_large_org_analysis_is_async_and_uses_latest_source(self):
        from ninemacs.editor import prepare_org_highlights
        source = "* TODO Heading\n" + "Plain body text.\n" * 2500
        self.app.set_mode("source")
        self.app.editor.setPlainText(source)
        self.app.refresh_document(update_hidden=False)
        started, release = threading.Event(), threading.Event()
        threads = []
        def delayed(*args):
            threads.append(threading.get_ident())
            started.set()
            release.wait(3)
            return prepare_org_highlights(*args)
        try:
            with patch("ninemacs.org_analysis.prepare_org_highlights", delayed):
                self.app.editor.insertPlainText("First ")
                self.app.timer.timeout.emit()
                self.wait(started.is_set)
                self.app.editor.insertPlainText("Second ")
                heartbeat = []
                QTimer.singleShot(0, lambda: heartbeat.append(True))
                self.qt.processEvents()
                self.assertTrue(heartbeat)
                self.assertEqual(self.app.parser.text, source)
                release.set()
                self.wait(lambda: self.app.parser.text == self.app.editor.toPlainText()
                          and self.app.org_analysis.job is None)
                self.assertTrue(threads)
                self.assertTrue(all(identity != threading.get_ident() for identity in threads))
                self.assertTrue(self.app.preview._source_dirty)
                self.assertFalse(self.app.document.saved_text == self.app.document.text)
        finally:
            release.set()
            QThreadPool.globalInstance().waitForDone(5000)
            self.qt.processEvents()

    def test_org_job_does_not_overwrite_an_explicit_refresh_or_switched_buffer(self):
        source = "* Heading\n" + "Body.\n" * 6000
        self.app.set_mode("source")
        self.app.editor.setPlainText(source)
        self.app.refresh_document(update_hidden=False)
        self.app.editor.insertPlainText("New ")
        self.app.timer.timeout.emit()
        self.assertIsNotNone(self.app.org_analysis.job)
        self.app.new_document()
        self.app.editor.setPlainText("* Other buffer\n")
        self.app.refresh_document(update_hidden=False)
        QThreadPool.globalInstance().waitForDone(5000)
        self.qt.processEvents()
        self.assertEqual(self.app.parser.text, "* Other buffer\n")
        self.assertEqual(self.app.outline.topLevelItem(0).text(0), "Other buffer")
        self.assertEqual(self.app.editor.toPlainText(), "* Other buffer\n")

    def test_navigation_and_non_delimiter_typing_do_not_lex(self):
        editor = BlockTextEdit()
        source = 'value = ("🐈", 2)\n' * 3000
        editor.setPlainText(source)
        highlighter = PythonHighlighter(editor, self.app)
        with patch("ninemacs.highlighting.lexical_data", wraps=lexical_data) as lex:
            for point in range(9):
                Text(editor).select(point, point)
                editor.match_delimiters()
            self.assertEqual(lex.call_count, 0)
            self.assertTrue(editor.match_positions)
            Text(editor).select(0, 0)
            QTest.keyClicks(editor, "abc")
            self.assertEqual(lex.call_count, 0)
        highlighter.timer.stop(); highlighter.setDocument(None); editor.deleteLater()
