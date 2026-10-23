"""Directory tabs, real file operations, and keyboard workflows on temporary files."""
import os
import sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QProcess
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog
from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.lsp_client import LspClient


class DiredTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root / "Café 🐈"
        self.directory.mkdir()
        self.org = self.directory / "notes.org"
        self.org.write_bytes(b"* Notes\r\nBody\r\n")
        self.python = self.directory / "script.py"
        self.python.write_text("print('hello')\n", encoding="utf-8")
        self.child = self.directory / "child"
        self.child.mkdir()
        (self.child / "inside.org").write_text("* Inside\n", encoding="utf-8")
        (self.directory / ".hidden").write_text("hidden", encoding="utf-8")
        self.app = Ninemacs(self.root / "config", safe_mode=True)
        self.app.default_directory = self.directory
        self.errors = []
        self.app.error = lambda title, detail: self.errors.append((title, detail))
        self.app.show(); self.app.activateWindow(); self.events()

    def tearDown(self):
        if self.app.editing.search:
            self.app.editing.search.finish(focus=False)
        self.app.buffers.switcher.reject()
        if self.app.buffers.kill_prompt:
            self.app.buffers.kill_prompt.reject()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def key(self, key, modifiers=Qt.NoModifier, widget=None):
        QTest.keyClick(widget or self.app.directory_browser().listing, key, modifiers)
        self.events()

    def browse(self, path=None):
        browser = self.app.open_directory(path)
        self.events()
        return browser

    def test_prefix_opens_from_start_page_and_active_file_directory(self):
        self.key(Qt.Key_X, Qt.ControlModifier, self.app.start_actions["file-new"])
        self.key(Qt.Key_B, Qt.ControlModifier, self.app.start_actions["file-new"])
        browser = self.app.directory_browser()
        self.assertIsNotNone(browser)
        self.assertEqual(browser.directory, self.directory)
        self.assertIs(self.app.buffer_stack.currentWidget(), browser)
        self.assertTrue(browser.listing.hasFocus())
        self.assertFalse(self.app.save_button.isVisible())
        self.assertFalse(any(b.isVisible() for b in self.app.view_buttons.values()))
        self.assertEqual(self.app.outline.topLevelItemCount(), 0)
        self.assertIn("Dired", self.app.windowTitle())
        browser.select(self.org); self.key(Qt.Key_Return)
        self.assertEqual(self.app.document.path, self.org)
        self.assertNotIn(browser.buffer, self.app.buffers.items)
        self.assertTrue(self.app.save_button.isVisible())
        self.key(Qt.Key_X, Qt.ControlModifier, self.app.editor)
        self.key(Qt.Key_B, Qt.ControlModifier, self.app.editor)
        self.assertIsNot(self.app.directory_browser(), browser)
        self.assertEqual(len([b for b in self.app.buffers.items if b.browser]), 1)
        self.assertEqual(self.app.file_start_directory(), self.directory)
        self.assertFalse(self.errors)

    def test_listing_is_read_only_metadata_and_rows_do_not_parse_filenames(self):
        strange = self.directory / "space 🦊 [file].org"
        strange.write_text("12345", encoding="utf-8")
        if os.name != "nt":
            newline = self.directory / "new\nline.org"
            newline.write_text("* Newline\n", encoding="utf-8")
        browser = self.browse()
        self.assertTrue(browser.listing.isReadOnly())
        text = browser.listing.toPlainText()
        for value in ("Mode", "LastWriteTime", "Length", "Name", ".hidden", strange.name):
            self.assertIn(value, text)
        self.assertEqual(browser.listing.document().blockCount(), len(browser.rows) + 2)
        self.assertFalse(browser.listing.line_numbers)
        self.assertEqual(list(browser.rows.values())[1], self.child)
        before = {p: p.read_bytes() for p in self.directory.iterdir() if p.is_file()}
        browser.select(strange); self.key(Qt.Key_Return)
        self.assertEqual(self.app.document.path, strange)
        browser = self.browse()
        # Ordinary typing cannot rewrite the listing or a source buffer.
        self.key(Qt.Key_A)
        self.assertEqual(browser.listing.toPlainText(), text)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_directories_parent_mru_close_and_find_file_focus(self):
        browser = self.browse()
        browser.select(self.child); self.key(Qt.Key_Return)
        child = self.app.directory_browser()
        self.assertEqual(child.directory, self.child)
        self.assertNotIn(browser.buffer, self.app.buffers.items)
        self.key(Qt.Key_AsciiCircum, Qt.ShiftModifier)
        self.assertNotIn(child.buffer, self.app.buffers.items)
        browser = self.app.directory_browser()
        self.assertEqual(browser.directory, self.directory)
        self.assertEqual(browser.current_path(), self.child)
        child = self.browse(self.child)
        self.app.file_finder.start(); self.events()
        self.assertEqual(self.app.file_finder.base, self.child)
        self.app.file_finder.dismiss(); self.events()
        self.assertTrue(child.listing.hasFocus())
        self.app.buffers.switcher.start(1)
        self.app.buffers.switcher.commit(); self.events()
        self.assertIs(self.app.directory_browser(), browser)
        self.app.buffers.activate(child.buffer)
        self.key(Qt.Key_Q)
        self.assertNotIn(child.buffer, self.app.buffers.items)
        self.assertIs(self.app.directory_browser(), browser)

    def test_failed_entry_open_keeps_directory_and_existing_file_open_preserves_edits(self):
        self.app.open_document(self.org)
        file_buffer = self.app.buffers.current
        Text(self.app.editor).replace(0, 0, "Unsaved ")
        browser = self.browse(); browser.select(self.python)
        self.python.unlink()
        self.key(Qt.Key_Return)
        self.assertIs(self.app.directory_browser(), browser)
        self.assertIn(browser.buffer, self.app.buffers.items)
        self.assertTrue(self.errors)
        browser.select(self.org); self.key(Qt.Key_Return)
        self.assertIs(self.app.buffers.current, file_buffer)
        self.assertNotIn(browser.buffer, self.app.buffers.items)
        self.assertTrue(file_buffer.document.dirty)
        self.assertTrue(file_buffer.editor.toPlainText().startswith("Unsaved "))
        file_buffer.editor.undo()
        self.assertEqual(file_buffer.editor.toPlainText(), "* Notes\nBody\n")

    def test_find_file_from_directory_closes_origin_and_root_navigation_is_noop(self):
        browser = self.browse()
        self.app.file_finder.start()
        self.app.file_finder.input.setText(str(self.python))
        self.app.file_finder.submit(); self.events()
        self.assertEqual(self.app.document.path, self.python)
        self.assertNotIn(browser.buffer, self.app.buffers.items)
        self.assertTrue(self.app.editor.hasFocus())
        root = self.browse(Path(self.directory.anchor))
        root.parent_directory(); self.events()
        self.assertIs(self.app.directory_browser(), root)
        self.assertIn(root.buffer, self.app.buffers.items)

    def test_find_file_enter_opens_directory_and_retires_previous_dired(self):
        self.app.open_document(self.org)
        file_buffer = self.app.buffers.current
        Text(self.app.editor).replace(0, 0, "Unsaved ")
        self.app.file_finder.start()
        self.app.file_finder.input.setText(str(self.directory) + os.sep)
        self.key(Qt.Key_Return, widget=self.app.file_finder.input)
        browser = self.app.directory_browser()
        self.assertEqual(browser.directory, self.directory)
        self.assertFalse(self.app.file_finder.isVisible())
        self.assertTrue(browser.listing.hasFocus())
        self.assertIn(file_buffer, self.app.buffers.items)
        self.assertTrue(file_buffer.document.dirty)
        self.app.file_finder.start()
        self.app.file_finder.input.setText("chi")
        self.app.file_finder.complete()
        self.assertEqual(self.app.file_finder.input.text(), "child" + os.sep)
        self.key(Qt.Key_Return, widget=self.app.file_finder.input)
        child = self.app.directory_browser()
        self.assertEqual(child.directory, self.child)
        self.assertNotIn(browser.buffer, self.app.buffers.items)
        self.app.file_finder.start()
        self.key(Qt.Key_Return, widget=self.app.file_finder.input)
        self.assertIs(self.app.directory_browser(), child)
        self.assertIn(child.buffer, self.app.buffers.items)
        self.assertFalse(self.errors)

    def test_mark_unmark_invert_and_copy_paths(self):
        browser = self.browse()
        browser.select(self.org); self.key(Qt.Key_M)
        self.assertEqual(browser.marks, {self.org: "*"})
        browser.select(self.python); self.key(Qt.Key_M)
        self.key(Qt.Key_W)
        self.assertEqual(set(QApplication.clipboard().text().splitlines()), {str(self.org), str(self.python)})
        browser.select(self.org); self.key(Qt.Key_U)
        self.assertNotIn(self.org, browser.marks)
        self.key(Qt.Key_U, Qt.ShiftModifier)
        self.assertFalse(browser.marks)
        self.key(Qt.Key_T)
        self.assertEqual(set(browser.marks), set(self.directory.iterdir()))
        browser.select(self.directory.parent); self.key(Qt.Key_D)
        self.assertNotIn(self.directory.parent, browser.marks)

    def test_rename_keeps_dirty_buffer_undo_and_updates_directory_tabs(self):
        self.app.open_document(self.org)
        file_buffer = self.app.buffers.current
        Text(self.app.editor).replace(0, 0, "# Edited\n")
        self.app.refresh_document()
        browser = self.browse()
        browser.select(self.org)
        destination = self.directory / "renamed.org"
        with patch.object(QInputDialog, "getText", return_value=(str(destination), True)):
            self.key(Qt.Key_R, Qt.ShiftModifier)
        self.assertFalse(self.org.exists()); self.assertTrue(destination.exists())
        self.assertEqual(destination.read_bytes(), b"* Notes\r\nBody\r\n")
        self.assertEqual(file_buffer.document.path, destination)
        self.assertTrue(file_buffer.document.dirty)
        self.app.buffers.activate(file_buffer); file_buffer.editor.undo()
        self.assertEqual(file_buffer.editor.toPlainText(), "* Notes\nBody\n")
        child_browser = self.browse(self.child)
        self.app.open_document(self.child / "inside.org")
        inside = self.app.buffers.current
        self.app.buffers.activate(browser.buffer); browser.select(self.child)
        moved = self.directory / "moved"
        with patch.object(QInputDialog, "getText", return_value=(str(moved), True)):
            browser.rename()
        self.assertFalse(self.errors, self.errors)
        self.assertTrue(moved.is_dir())
        self.assertEqual(child_browser.directory, moved)
        self.assertEqual(inside.document.path, moved / "inside.org")
        self.assertFalse(self.errors)

    def test_directory_rename_releases_a_previous_file_git_query_and_keeps_polling(self):
        browser = self.browse()
        child_browser = self.browse(self.child)
        status = self.app.git_status
        def query(stage):
            status._stage = stage
            status.deadline.start(30000)
            status.process.setWorkingDirectory(str(self.child))
            status.process.start(sys.executable, ['-I', '-S', '-c', 'import sys; sys.stdin.buffer.read()'])
        with patch.object(status, '_start', query):
            self.app.open_document(self.child / 'inside.org')
            inside = self.app.buffers.current
            self.assertTrue(status.process.waitForStarted(3000))
            self.app.buffers.activate(browser.buffer); browser.select(self.child)
            moved = self.directory / 'moved'
            original = Path.rename
            def windows_rename(source, destination):
                if source == self.child and status.process.state() != QProcess.ProcessState.NotRunning:
                    raise PermissionError('Windows cwd lock held by previous Git query')
                return original(source, destination)
            with patch.object(QInputDialog, 'getText', return_value=(str(moved), True)), patch.object(Path, 'rename', windows_rename):
                browser.rename()
        self.assertFalse(self.errors, self.errors)
        self.assertEqual(child_browser.directory, moved)
        self.assertEqual(inside.document.path, moved / 'inside.org')
        self.assertEqual(status.process.state(), QProcess.ProcessState.NotRunning)
        self.assertFalse(status._closed)
        self.assertTrue(status.timer.isActive())
        status.process.setWorkingDirectory('')  # Restore the fixture's overridden cwd.
        self.app.buffers.activate(inside)
        self.assertEqual(status.directory, str(moved))

    def test_directory_rename_releases_cached_language_server_cwd_and_documents(self):
        browser = self.browse()
        child_browser = self.browse(self.child)
        self.app.open_document(self.child / 'inside.org')
        inside = self.app.buffers.current
        engine = self.app.intelligence
        snapshot = engine.snapshot(self.app.editor)
        client = LspClient(engine, [sys.executable, '-I', '-S', '-c', 'import sys; sys.stdin.buffer.read()'], self.child)
        engine.clients[('python', str(self.child), 0)] = client
        engine.documents[snapshot.uri] = snapshot
        client.documents[snapshot.uri] = (1, snapshot.text)
        engine.active = snapshot
        self.assertTrue(client.process.waitForStarted(3000))
        self.app.buffers.activate(browser.buffer); browser.select(self.child)
        moved = self.directory / 'moved'
        original = Path.rename
        def windows_rename(source, destination):
            if source == self.child and client.process.state() != QProcess.ProcessState.NotRunning:
                raise PermissionError('Windows cwd lock held by cached language server')
            return original(source, destination)
        with patch.object(QInputDialog, 'getText', return_value=(str(moved), True)), patch.object(Path, 'rename', windows_rename):
            browser.rename()
        self.assertFalse(self.errors, self.errors)
        self.assertEqual(child_browser.directory, moved)
        self.assertEqual(inside.document.path, moved / 'inside.org')
        self.assertEqual(client.process.state(), QProcess.ProcessState.NotRunning)
        self.assertFalse(engine.clients)
        self.assertNotIn(snapshot.uri, engine.documents)
        self.assertIsNone(engine.active)

    def test_rename_and_copy_refuse_overwrite_and_cancellation_changes_nothing(self):
        browser = self.browse(); browser.select(self.org)
        original = self.org.read_bytes(); python = self.python.read_bytes()
        with patch.object(QInputDialog, "getText", return_value=(str(self.python), True)):
            browser.rename(); browser.copy()
        self.assertEqual(len(self.errors), 2)
        self.assertEqual(self.org.read_bytes(), original)
        self.assertEqual(self.python.read_bytes(), python)
        with patch.object(QInputDialog, "getText", return_value=("cancelled.org", False)):
            browser.rename(); browser.copy()
        self.assertFalse((self.directory / "cancelled.org").exists())

    def test_case_only_rename_and_user_command_overrides(self):
        self.app.open_document(self.org); file_buffer = self.app.buffers.current
        browser = self.browse(); browser.select(self.org)
        destination = self.directory / "NOTES.org"
        with patch.object(QInputDialog, "getText", return_value=(str(destination), True)):
            browser.rename()
        self.assertIn("NOTES.org", [path.name for path in self.directory.iterdir()])
        self.assertEqual(str(file_buffer.document.path), str(destination))
        called = []
        self.app.commands.register("org-user-command", lambda a: called.append("user"))
        self.app.commands.register("org-meta-return", lambda a: called.append("override"), replace=True)
        self.app.execute("org-user-command"); self.app.execute("org-meta-return")
        self.assertEqual(called, ["user", "override"])
        self.assertFalse(self.errors)

    def test_copy_and_create_nested_directory_preserve_file_bytes(self):
        browser = self.browse(); browser.select(self.org)
        destination = self.directory / "copied.org"
        with patch.object(QInputDialog, "getText", return_value=(destination.name, True)):
            browser.copy()
        self.assertEqual(destination.read_bytes(), self.org.read_bytes())
        with patch.object(QInputDialog, "getText", return_value=("nested/deep", True)):
            browser.make_directory()
        self.assertTrue((self.directory / "nested/deep").is_dir())
        browser.select(self.child)
        with patch.object(QInputDialog, "getText", return_value=("child-copy", True)):
            browser.copy()
        self.assertEqual((self.directory / "child-copy/inside.org").read_bytes(), (self.child / "inside.org").read_bytes())
        self.assertFalse(self.errors)

    def test_flag_execute_cancel_then_delete_and_keep_clean_buffers_as_unsaved(self):
        self.app.open_document(self.org); file_buffer = self.app.buffers.current
        browser = self.browse(); browser.select(self.org); self.key(Qt.Key_D)
        self.assertTrue(self.org.exists())
        self.assertEqual(browser.marks[self.org], "D")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as question:
            self.key(Qt.Key_X)
        self.assertEqual(question.call_args.args[-1], QMessageBox.Cancel)
        self.assertTrue(self.org.exists()); self.assertEqual(browser.marks[self.org], "D")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.key(Qt.Key_X)
        self.assertFalse(self.org.exists()); self.assertNotIn(self.org, browser.marks)
        self.assertEqual(file_buffer.document.path, self.org)
        self.assertTrue(file_buffer.document.dirty)
        self.assertEqual(file_buffer.editor.toPlainText(), "* Notes\nBody\n")

    def test_deleted_python_buffer_keeps_language_and_can_recreate_its_file(self):
        self.app.open_document(self.python); file_buffer = self.app.buffers.current
        browser = self.browse(); browser.select(self.python)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            browser.delete_selected()
        self.assertFalse(self.python.exists())
        self.app.buffers.activate(file_buffer); self.events()
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertTrue(self.app.document.dirty)
        self.assertTrue(self.app.save_document())
        self.assertEqual(self.python.read_text(encoding="utf-8"), "print('hello')\n")
        self.assertFalse(self.errors)

    def test_delete_protects_modified_buffers_and_reports_permission_failures(self):
        self.app.open_document(self.org)
        self.app.editor.insertPlainText("Unsaved ")
        browser = self.browse(); browser.select(self.org)
        with patch.object(QMessageBox, "question") as question:
            browser.delete_selected()
        question.assert_not_called(); self.assertTrue(self.org.exists())
        self.assertIn("unsaved", self.errors[-1][0].lower())
        browser.select(self.python); browser.mark("D")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            browser.execute_deletions()
        self.assertTrue(self.python.exists()); self.assertEqual(browser.marks[self.python], "D")
        self.assertIn("locked", self.errors[-1][1])

    def test_directory_deletion_and_symlinks_do_not_delete_link_targets(self):
        browser = self.browse(); child_browser = self.browse(self.child)
        self.app.buffers.activate(browser.buffer); browser.select(self.child)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            browser.delete_selected()
        self.assertFalse(self.child.exists())
        self.assertEqual(child_browser.directory, self.directory)
        target = self.root / "outside"; target.mkdir()
        outside = target / "keep.org"; outside.write_text("keep", encoding="utf-8")
        link = self.directory / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation requires platform support/permission")
        browser.refresh(); browser.select(link)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            browser.delete_selected()
        self.assertFalse(link.is_symlink()); self.assertEqual(outside.read_text(encoding="utf-8"), "keep")

    def test_theme_font_reload_save_guard_and_final_directory_close(self):
        browser = self.browse(); original = browser.listing.toPlainText()
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme); self.app.apply_theme(); self.events()
            self.assertEqual(browser.listing.toPlainText(), original)
            self.assertFalse(browser.listing.line_numbers)
            selections = browser.listing.extraSelections()
            self.assertEqual(selections[0].format.background().color().name(), self.app.theme.get("colors.selection"))
        self.assertFalse(self.app.save_document())
        self.app.execute("org-meta-return")
        self.assertFalse(self.app.editor.toPlainText())
        self.key(Qt.Key_Q)
        self.assertIsNone(self.app.directory_browser())
        self.assertEqual(len(self.app.buffers.items), 1)
        self.assertTrue(self.app.editor.isVisible())
        self.assertFalse(self.errors)

    def test_bulk_copy_and_delete_use_marked_entries_only(self):
        browser = self.browse()
        browser.select(self.org); browser.mark("*")
        browser.select(self.python); browser.mark("*")
        copies = [self.directory / "notes-copy.org", self.directory / "script-copy.py"]
        with patch.object(QInputDialog, "getText", side_effect=[(str(path), True) for path in copies]):
            browser.copy()
        self.assertEqual(copies[0].read_bytes(), self.org.read_bytes())
        self.assertEqual(copies[1].read_bytes(), self.python.read_bytes())
        browser.select(self.child)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as question:
            browser.delete_selected()
        self.assertIn(str(self.org), question.call_args.args[2])
        self.assertIn(str(self.python), question.call_args.args[2])
        self.assertFalse(self.org.exists()); self.assertFalse(self.python.exists())
        self.assertTrue(self.child.exists()); self.assertTrue(all(path.exists() for path in copies))

    def test_invalid_or_unreadable_directory_keeps_the_active_document(self):
        self.app.open_document(self.org)
        original = self.app.buffers.current
        self.assertIsNone(self.app.open_directory(self.directory / "missing"))
        self.assertIs(self.app.buffers.current, original)
        with patch.object(Path, "iterdir", side_effect=PermissionError("unreadable")):
            self.assertIsNone(self.app.open_directory(self.directory))
        self.assertIs(self.app.buffers.current, original)
        self.assertEqual(len(self.app.buffers.items), 1)
        self.assertTrue(self.app.editor.isVisible())
        self.assertIn("unreadable", self.errors[-1][1])

    def test_rename_refuses_open_destination_and_copy_inside_itself(self):
        destination = self.directory / "pending.org"
        self.app.open_document(destination, create=True)
        browser = self.browse(); browser.select(self.org)
        with patch.object(QInputDialog, "getText", return_value=(str(destination), True)):
            browser.rename()
        self.assertTrue(self.org.exists()); self.assertFalse(destination.exists())
        self.assertIn("open file buffer", self.errors[-1][1])
        browser.select(self.child)
        with patch.object(QInputDialog, "getText", return_value=(str(self.child / "nested"), True)):
            browser.copy(); browser.rename()
        self.assertFalse((self.child / "nested").exists())
        self.assertTrue(self.child.is_dir())
        self.assertIn("inside itself", self.errors[-1][1])
