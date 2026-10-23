"""Active-file Git status, real repositories and asynchronous UI updates."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import psutil

from PySide6.QtCore import QCoreApplication, QEvent, QProcess, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs


@unittest.skipUnless(shutil.which("git"), "Git is required for repository integration tests")
class GitStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        config = patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        config.start()
        self.addCleanup(config.stop)
        self.app = Ninemacs(self.root / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.repo = self.root / "project with spaces"
        self.repo.mkdir()
        self.git(self.repo, "init")
        self.git(self.repo, "symbolic-ref", "HEAD", "refs/heads/feature/status")
        nested = self.repo / "notes"
        nested.mkdir()
        self.file = nested / "chapter.org"
        self.file.write_text("* A chapter\n", encoding="utf-8")
        self.status = self.app.git_status
        self.status.timer.stop()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        limit = time.monotonic() + 3
        while self.status.process.state() != QProcess.ProcessState.NotRunning and time.monotonic() < limit:
            QTest.qWait(5)
        self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def git(self, directory, *arguments):
        result = subprocess.run(["git", "-C", str(directory), *arguments],
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def wait_status(self, expected):
        limit = time.monotonic() + 5
        while time.monotonic() < limit:
            self.qt.processEvents()
            if not self.status._busy and self.status.text() == expected:
                return
            QTest.qWait(5)
        self.fail(f"Git status {self.status.text()!r}, expected {expected!r}; busy={self.status._busy}")

    def commit(self):
        self.git(self.repo, "add", ".")
        self.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-m", "Initial")

    def test_nested_unborn_branch_is_plain_text_on_left_without_affecting_editing(self):
        self.app.open_document(self.file)
        self.wait_status("Git: feature/status")
        self.assertTrue(self.status.isVisible())
        self.assertEqual(self.status.textFormat(), Qt.TextFormat.PlainText)
        self.assertLess(self.status.mapTo(self.app, self.status.rect().topLeft()).x(),
                        self.app.cursor_status.mapTo(self.app, self.app.cursor_status.rect().topLeft()).x())
        self.assertIn(str(self.file.parent), self.status.toolTip())
        self.app.activateWindow(); self.app.editor.setFocus(); self.qt.processEvents()
        cursor = self.app.editor.textCursor()
        cursor.setPosition(2); self.app.editor.setTextCursor(cursor)
        starts = QSignalSpy(self.status.process.started)
        for _ in range(5):
            self.app.update_status()
        self.qt.processEvents()
        self.assertEqual(starts.count(), 0)
        self.assertTrue(self.app.editor.hasFocus())
        self.assertEqual(self.app.editor.textCursor().position(), 2)
        self.assertEqual(self.app.editor.toPlainText(), "* A chapter\n")
        self.assertFalse(self.app.document.dirty)
        self.status._display("feature/" + "long-name-" * 50)
        self.app.resize(900, 700); self.qt.processEvents()
        self.assertLessEqual(self.app.width(), max(900, self.app.minimumWidth()))

    def test_external_checkout_polling_detached_head_and_return_to_branch(self):
        self.commit()
        self.app.open_document(self.file)
        self.wait_status("Git: feature/status")
        self.git(self.repo, "checkout", "-b", "new-branch")
        # Exercise the real timer callback rather than cursor/status updates.
        self.status.timer.setInterval(20); self.status.timer.start()
        self.wait_status("Git: new-branch")
        self.status.timer.stop()
        self.git(self.repo, "checkout", "--detach", "HEAD")
        sha = self.git(self.repo, "rev-parse", "--short", "HEAD")
        self.status.refresh(); self.wait_status(f"Git: detached ({sha})")
        self.git(self.repo, "checkout", "feature/status")
        self.status.refresh(); self.wait_status("Git: feature/status")

    def test_switching_files_repositories_and_nonfile_views_clears_stale_results(self):
        self.app.open_document(self.file)
        other = self.root / "other"
        other.mkdir(); self.git(other, "init")
        self.git(other, "symbolic-ref", "HEAD", "refs/heads/other-branch")
        python = other / "script.py"
        python.write_text("print('hello')\n", encoding="utf-8")
        self.app.open_document(python)
        self.wait_status("Git: other-branch")
        self.app.open_document(self.file)
        self.wait_status("Git: feature/status")
        outside = self.root / "outside.org"
        outside.write_text("Outside\n", encoding="utf-8")
        self.app.open_document(outside); self.wait_status("")
        self.assertTrue(self.status.isHidden())
        self.app.open_document(self.file); self.wait_status("Git: feature/status")
        self.app.new_document(); self.wait_status("")
        self.app.open_document(self.file); self.wait_status("Git: feature/status")
        self.app.show_start_page(); self.wait_status("")
        self.app.open_document(self.file); self.wait_status("Git: feature/status")
        self.app.open_directory(self.repo); self.wait_status("")

    def test_linked_worktree_reports_its_own_branch(self):
        self.commit()
        worktree = self.root / "linked worktree"
        self.git(self.repo, "worktree", "add", "-b", "linked-branch", str(worktree))
        self.app.open_document(worktree / "notes" / "chapter.org")
        self.wait_status("Git: linked-branch")
        self.app.open_document(self.file); self.wait_status("Git: feature/status")

    def test_git_missing_fails_quietly_and_successful_close_stops_polling(self):
        with patch.dict(os.environ, {"PATH": ""}):
            self.app.open_document(self.file)
            self.wait_status("")
        self.assertTrue(self.status.isHidden())
        self.status.refresh(); self.wait_status("Git: feature/status")
        self.status.timer.start()
        with patch.object(self.app.buffers, "confirm_all", return_value=False):
            self.app.close()
        self.assertTrue(self.status.timer.isActive())
        self.assertFalse(self.status._closed)
        self.app.close()
        self.assertFalse(self.status.timer.isActive())
        self.assertTrue(self.status._closed)

    def test_close_waits_for_a_git_process_to_release_its_working_directory(self):
        self.status.process.setWorkingDirectory(str(self.file.parent))
        self.status.process.start(sys.executable, ["-c", "import time; time.sleep(30)"])
        self.assertTrue(self.status.process.waitForStarted(3000))
        self.app.close()
        self.assertEqual(self.status.process.state(), QProcess.ProcessState.NotRunning)
        self.assertFalse(self.status._busy)
        self.file.unlink()
        self.file.parent.rmdir()

    def start_wrapper(self, duration=30):
        """Model cmd/git.exe launching real Git with a different cwd."""
        marker = self.root / 'child-pid'
        done = self.root / 'child-done'
        gate = self.root / 'child-go'
        child_code = (
            "import os,sys,time\nfrom pathlib import Path\n"
            "Path(sys.argv[1]).write_text(str(os.getpid()),encoding='utf-8')\n"
            "while not Path(sys.argv[4]).exists(): time.sleep(0.005)\n"
            "time.sleep(float(sys.argv[3]))\n"
            "Path(sys.argv[2]).write_text('done',encoding='utf-8')\n"
        )
        wrapper = (
            "import subprocess,sys; "
            "child=subprocess.Popen([sys.executable,'-c',sys.argv[1],*sys.argv[3:]],cwd=sys.argv[2]); "
            "child.wait()"
        )
        self.status._stage = 'branch'
        self.status._query = self.status.directory, self.status._generation
        self.status._busy = True
        self.status.process.setWorkingDirectory(str(self.root))
        self.status.process.start(sys.executable, ['-c', wrapper, child_code, str(self.file.parent), str(marker), str(done), str(duration), str(gate)])
        limit = time.monotonic() + 5
        identity = None
        while time.monotonic() < limit:
            try:
                identity = int(marker.read_text(encoding='utf-8'))
                break
            except (OSError, ValueError):
                pass
            QTest.qWait(5)
        self.assertIsNotNone(identity, 'Wrapper did not launch the cwd-holding child')
        child = self.status._process(identity)
        def cleanup():
            try:
                if child.is_running(): child.kill()
            except psutil.Error:
                pass
        self.addCleanup(cleanup)
        gate.touch()
        return child, done

    def test_close_stops_launcher_children_but_leaves_unrelated_processes_running(self):
        child, _ = self.start_wrapper()
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        try:
            self.app.close()
            self.assertEqual(self.status.process.state(), QProcess.ProcessState.NotRunning)
            self.assertFalse(self.status._alive(child), 'The real Git child outlived its launcher')
            self.assertIsNone(unrelated.poll())
            self.file.unlink()
            self.file.parent.rmdir()  # Windows denies this while the child holds its cwd.
        finally:
            unrelated.kill(); unrelated.wait(timeout=5)

    def test_directory_release_only_drains_queries_under_the_affected_path(self):
        child, _ = self.start_wrapper()
        self.status._query = str(self.file.parent), self.status._generation
        self.status.release_directory(self.root / 'unrelated')
        self.assertEqual(self.status.process.state(), QProcess.ProcessState.Running)
        self.assertTrue(self.status._alive(child))
        self.status.release_directory(self.file.parent)
        self.assertEqual(self.status.process.state(), QProcess.ProcessState.NotRunning)
        self.assertFalse(self.status._alive(child))
        self.assertFalse(self.status._closed)
        self.assertIsNone(self.status._query)
        self.assertFalse(self.status._paused)

    def test_timeout_tracks_descendants_after_the_launcher_has_finished(self):
        from PySide6.QtCore import QTimer
        child, _ = self.start_wrapper()
        ticks = []
        QTimer.singleShot(5, lambda: ticks.append(True))
        self.status.deadline.start(20)
        self.wait_status('')
        self.assertTrue(ticks)
        self.assertEqual(self.status.process.state(), QProcess.ProcessState.NotRunning)
        self.status.stop()
        self.assertFalse(self.status._alive(child))

    def test_close_allows_a_finishing_launcher_to_reap_its_child_normally(self):
        child, done = self.start_wrapper(duration=0.01)
        self.app.close()
        self.assertEqual(self.status.process.state(), QProcess.ProcessState.NotRunning)
        self.assertEqual(self.status.process.exitStatus(), QProcess.ExitStatus.NormalExit)
        self.assertTrue(done.exists())
        self.assertFalse(self.status._alive(child))

    def test_stalled_git_is_killed_without_blocking_the_editor(self):
        self.app.open_document(self.file)
        self.wait_status("Git: feature/status")
        def stalled(stage):
            self.status._stage = stage
            self.status.deadline.start(50)
            self.status.process.start(sys.executable, ["-c", "import time; time.sleep(30)"])
        with patch.object(self.status, "_start", stalled):
            self.status.refresh()
            self.assertTrue(self.status._busy)
            QTest.keyClicks(self.app.editor, "x")
            self.assertIn("x", self.app.editor.toPlainText())
            self.wait_status("")
        self.status.deadline.setInterval(3000)
        self.status.refresh(); self.wait_status("Git: feature/status")
