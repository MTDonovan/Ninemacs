"""External file changes, revert, autosave recovery, search folds and C-k on folds."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from ninemacs.app import Ninemacs
from ninemacs.editing import Text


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
        if self.app.editing.search:
            self.app.editing.search.finish(cancel=True)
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
        path.write_text(text, encoding="utf-8")
        return path

    def change_on_disk(self, path, text):
        # Make sure the stat signature differs even on coarse file systems.
        before = path.stat().st_mtime_ns
        path.write_text(text, encoding="utf-8")
        os.utime(path, ns=(before + 2_000_000_000, before + 2_000_000_000))


class SaveHookTests(AppCase):
    def test_failing_after_save_hook_still_reports_a_successful_save(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "new ")
        def broken(app):
            raise ValueError("hook broke")
        self.app.hooks.add("after-save", broken)
        errors = []
        self.app.error = lambda title, details: errors.append((title, details))
        self.assertTrue(self.app.save_document())
        self.assertEqual(path.read_text(encoding="utf-8"), "new * One\n")
        self.assertFalse(self.app.document.dirty)
        self.assertEqual([title for title, _ in errors], ["After-save hook failed"])
        self.assertIn("hook broke", errors[0][1])
        self.assertIn("after-save hook failed", self.app.statusBar().currentMessage())

    def test_failing_before_save_hook_still_blocks_the_save(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "new ")
        self.app.hooks.add("before-save", lambda app: 1 / 0)
        errors = []
        self.app.error = lambda title, details: errors.append(title)
        self.assertFalse(self.app.save_document())
        self.assertEqual(errors, ["Unable to save"])
        self.assertEqual(path.read_text(encoding="utf-8"), "* One\n")


class DiskChangeTests(AppCase):
    def test_clean_buffer_reloads_when_its_file_changes_and_the_reload_can_be_undone(self):
        path = self.write("note.org", "* One\nbody\n")
        self.app.open_document(path)
        self.app.set_mode("source")
        self.change_on_disk(path, "* One\nchanged body\n")
        self.assertTrue(self.app.check_disk_changes())
        self.assertEqual(self.app.editor.toPlainText(), "* One\nchanged body\n")
        self.assertFalse(self.app.document.dirty)
        self.assertIn("Reloaded note.org", self.app.statusBar().currentMessage())
        self.assertFalse(self.app.check_disk_changes())
        self.app.editor.undo()
        self.events()
        self.assertEqual(self.app.editor.toPlainText(), "* One\nbody\n")
        self.assertTrue(self.app.document.dirty)

    def test_dirty_buffer_is_left_alone_and_can_overwrite_or_revert(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "mine ")
        self.change_on_disk(path, "* Theirs\n")
        self.assertTrue(self.app.check_disk_changes())
        self.assertEqual(self.app.editor.toPlainText(), "mine * One\n")
        self.assertIn("revert-buffer", self.app.statusBar().currentMessage())
        # Reported once per disk version, not on every focus change.
        self.assertFalse(self.app.check_disk_changes())
        errors = []
        self.app.error = lambda title, details: errors.append(details)
        self.assertFalse(self.app.save_document())
        self.assertIn("changed on disk", errors[0])
        self.assertIn("file-save-overwrite", errors[0].splitlines()[-1])
        self.app.execute("file-save-overwrite")
        self.assertEqual(path.read_text(encoding="utf-8"), "mine * One\n")
        self.assertFalse(self.app.document.dirty)

        Text(self.app.editor).replace(0, 0, "more ")
        self.change_on_disk(path, "* Theirs again\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.app.revert_buffer())
        self.assertEqual(self.app.editor.toPlainText(), "more mine * One\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            self.app.execute("revert-buffer")
        self.assertEqual(self.app.editor.toPlainText(), "* Theirs again\n")
        self.assertFalse(self.app.document.dirty)
        self.assertTrue(self.app.save_document())

    def test_reopening_a_changed_clean_file_shows_the_disk_version(self):
        path = self.write("a.org", "old\n")
        other = self.write("b.org", "other\n")
        self.app.open_document(path)
        self.app.open_document(other)
        self.change_on_disk(path, "new\n")
        self.app.open_document(path)
        self.assertEqual(self.app.editor.toPlainText(), "new\n")

    def test_folds_stay_consistent_after_a_reload(self):
        path = self.write("note.org", "intro\n* One\nbody\n* Two\nmore\n")
        self.app.open_document(path)
        self.app.set_mode("source")
        self.app.toggle_fold(1)
        self.change_on_disk(path, "new intro\n* One\nbody\n* Two\nmore\n")
        self.assertTrue(self.app.check_disk_changes())
        document = self.app.editor.document()
        visible = lambda: [document.findBlockByNumber(row).isVisible() for row in range(5)]
        self.assertEqual(self.app.folded, {1})
        self.assertEqual(visible(), [True, True, False, True, True])
        Text(self.app.editor).replace(0, 0, "x\n")
        self.events()
        self.assertEqual(self.app.folded, {2})
        self.assertEqual([document.findBlockByNumber(row).isVisible() for row in range(6)],
                         [True, True, True, False, True, True])

    def test_window_activation_checks_for_changes(self):
        path = self.write("note.org", "old\n")
        self.app.open_document(path)
        self.change_on_disk(path, "new\n")
        with patch.object(self.app, "isActiveWindow", return_value=True):
            QApplication.sendEvent(self.app, QEvent(QEvent.Type.ActivationChange))
            self.events()
        self.assertEqual(self.app.editor.toPlainText(), "new\n")

    def test_revert_without_a_file_only_reports(self):
        self.app.new_document()
        self.assertFalse(self.app.revert_buffer())
        path = self.write("gone.org", "x\n")
        self.app.open_document(path)
        path.unlink()
        self.assertFalse(self.app.revert_buffer())
        self.assertIn("does not exist", self.app.statusBar().currentMessage())
        self.assertFalse(self.app.check_disk_changes())


class RecoveryTests(AppCase):
    def recovery_files(self):
        directory = self.root / "config" / "recovery"
        return sorted(p.name for p in directory.iterdir()) if directory.exists() else []

    def orphan(self, path=None, text="recovered\n", key="file-orphan"):
        """Simulate a recovery left by a session that crashed."""
        directory = self.root / "config" / "recovery"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (key + ".txt")).write_text(text, encoding="utf-8")
        meta = {"path": str(Path(path).resolve()) if path else None, "title": "x",
                "time": "2026-12-19T10:00:00", "pid": os.getpid(), "started": -1.0}
        (directory / (key + ".json")).write_text(json.dumps(meta), encoding="utf-8")

    def test_edits_are_autosaved_and_removed_on_save(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "typed ")
        self.assertTrue(self.app.recovery.timer.isActive())
        self.app.recovery.write_all()
        files = self.recovery_files()
        self.assertEqual(len(files), 2)
        text = next(p for p in (self.root / "config" / "recovery").glob("*.txt"))
        self.assertEqual(text.read_text(encoding="utf-8"), "typed * One\n")
        self.assertEqual(path.read_text(encoding="utf-8"), "* One\n")
        self.assertTrue(self.app.save_document())
        self.assertEqual(self.recovery_files(), [])

    def test_untouched_new_buffer_and_killed_buffer_leave_no_recovery(self):
        self.app.new_document()
        self.app.recovery.write_all()
        self.assertEqual(self.recovery_files(), [])
        Text(self.app.editor).replace(0, 0, "draft ")
        self.app.recovery.write_all()
        self.assertEqual(len(self.recovery_files()), 2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.app.buffers.close())
        self.assertEqual(self.recovery_files(), [])

    def test_undo_back_to_saved_text_removes_recovery(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "typed ")
        self.app.recovery.write_all()
        self.app.editor.undo()
        self.events()
        self.app.recovery.write_all()
        self.assertEqual(self.recovery_files(), [])

    def test_live_session_recovery_is_not_offered(self):
        path = self.write("note.org", "* One\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "typed ")
        self.app.recovery.write_all()
        self.assertEqual(self.app.recovery.entries(), [])

    def test_crashed_session_recovery_for_a_file(self):
        path = self.write("note.org", "* One\n")
        self.orphan(path, "* One\nlost work\n")
        self.app.open_document(path)
        self.assertIn("recover-this-file", self.app.statusBar().currentMessage())
        self.assertEqual(self.app.editor.toPlainText(), "* One\n")
        self.app.execute("recover-this-file")
        self.assertEqual(self.app.editor.toPlainText(), "* One\nlost work\n")
        self.assertTrue(self.app.document.dirty)
        self.assertEqual(path.read_text(encoding="utf-8"), "* One\n")
        self.assertEqual(self.app.recovery.entries(), [])
        self.assertTrue(self.app.save_document())
        self.assertEqual(self.recovery_files(), [])

    def test_new_session_edits_do_not_overwrite_a_crashed_sessions_autosave(self):
        path = self.write("note.org", "* One\n")
        self.orphan(path, "* One\nlost work\n")
        self.app.open_document(path)
        Text(self.app.editor).replace(0, 0, "new ")
        self.app.recovery.write_all()
        entry = self.app.recovery.entry_for(path)
        self.assertEqual(self.app.recovery.read(entry), "* One\nlost work\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as question:
            self.assertFalse(self.app.recover_this_file())
        question.assert_called_once()
        self.assertEqual(self.app.editor.toPlainText(), "new * One\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.app.recover_this_file())
        self.assertEqual(self.app.editor.toPlainText(), "* One\nlost work\n")
        self.assertTrue(self.app.save_document())
        self.assertEqual(self.recovery_files(), [])

    def test_crashed_session_untitled_buffers_are_recovered(self):
        self.orphan(None, "untitled draft\n", key="untitled-abc")
        self.app.announce_recovery()
        self.assertIn("recover-unsaved", self.app.statusBar().currentMessage())
        self.assertEqual(self.app.recover_unsaved(), 1)
        self.assertEqual(self.app.editor.toPlainText(), "untitled draft\n")
        self.assertTrue(self.app.document.dirty)
        self.assertNotIn("untitled-abc.txt", self.recovery_files())

    def test_matching_recovery_is_dropped_on_open(self):
        path = self.write("note.org", "* Same\n")
        self.orphan(path, "* Same\n")
        self.app.open_document(path)
        self.assertEqual(self.recovery_files(), [])


class SearchFoldTests(AppCase):
    TEXT = "* One\nalpha\n* Two\nneedle here\n* Three\nbeta\n"

    def setUp(self):
        super().setUp()
        self.app.set_mode("source")
        self.app.set_buffer(self.TEXT)
        self.app.document.saved_text = self.TEXT
        self.events()
        for row in (0, 2, 4):
            self.app.toggle_fold(row)
        self.editor = self.app.editor
        self.editor.setFocus()
        self.editor.setTextCursor(QTextCursor(self.editor.document()))
        self.events()

    def visible(self, row):
        return self.editor.document().findBlockByNumber(row).isVisible()

    def search(self, query):
        QTest.keyClick(self.editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.events()
        QTest.keyClicks(self.app.editing.search.query, query)
        self.events()
        return self.app.editing.search

    def test_search_opens_only_the_fold_holding_the_match(self):
        search = self.search("needle")
        self.assertEqual(self.app.folded, {0, 4})
        self.assertTrue(self.visible(3))
        self.assertFalse(self.visible(1))
        self.assertFalse(self.visible(5))
        QTest.keyClick(search.query, Qt.Key.Key_Return)
        self.events()
        self.assertEqual(self.app.folded, {0, 4})
        self.assertEqual(self.editor.textCursor().blockNumber(), 3)

    def test_cancelled_search_restores_every_fold(self):
        search = self.search("needle")
        self.assertEqual(self.app.folded, {0, 4})
        QTest.keyClick(search.query, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertIsNone(self.app.editing.search)
        self.assertEqual(self.app.folded, {0, 2, 4})
        self.assertFalse(self.visible(3))
        self.assertEqual(self.editor.textCursor().position(), 0)

    def test_fold_closes_again_when_the_match_moves_on(self):
        search = self.search("a")
        self.assertEqual(self.app.folded, {2, 4})  # "alpha" under One
        QTest.keyClicks(search.query, "lph")
        self.events()
        self.assertEqual(self.app.folded, {2, 4})
        search.query.setText("beta")
        self.events()
        self.assertEqual(self.app.folded, {0, 2})
        search.query.setText("")
        self.events()
        self.assertEqual(self.app.folded, {0, 2, 4})

    def test_list_folds_also_survive_search(self):
        text = "- item\n  inside\n- other\n  needle\n"
        self.app.set_buffer(text)
        self.app.document.saved_text = text
        self.events()
        for row in (0, 2):
            self.editor.setTextCursor(QTextCursor(self.editor.document().findBlockByNumber(row)))
            self.editor.org_folds.cycle()
        self.events()
        self.assertFalse(self.visible(1))
        self.assertFalse(self.visible(3))
        self.editor.setTextCursor(QTextCursor(self.editor.document()))
        search = self.search("needle")
        self.assertTrue(self.visible(3))
        self.assertFalse(self.visible(1))
        search.finish(cancel=True)
        self.events()
        self.assertFalse(self.visible(3))


class KillFoldedLineTests(AppCase):
    def test_kill_line_on_folded_heading_takes_its_hidden_body(self):
        text = "* One\nbody\n** Child\nmore\n* Two\n"
        self.app.set_mode("source")
        self.app.set_buffer(text)
        self.app.document.saved_text = text
        self.events()
        self.app.toggle_fold(0)
        editor = self.app.editor
        editor.setFocus()
        editor.setTextCursor(QTextCursor(editor.document()))
        self.events()
        QTest.keyClick(editor, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertEqual(editor.toPlainText(), "\n* Two\n")
        QTest.keyClick(editor, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertEqual(editor.toPlainText(), "* Two\n")
        self.assertEqual(self.app.editing.kill_ring[0], "* One\nbody\n** Child\nmore\n")

    def test_kill_line_on_visible_lines_is_unchanged(self):
        text = "one\ntwo\n"
        self.app.set_mode("source")
        self.app.set_buffer(text)
        editor = self.app.editor
        editor.setFocus()
        editor.setTextCursor(QTextCursor(editor.document()))
        QTest.keyClick(editor, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertEqual(editor.toPlainText(), "\ntwo\n")


if __name__ == "__main__":
    unittest.main()
