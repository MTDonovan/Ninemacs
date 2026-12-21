"""Asynchronous Git branch status for the active file."""
from pathlib import Path
import time

import psutil

from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy


class GitBranchStatus(QLabel):
    _process = staticmethod(psutil.Process)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("gitBranchStatus")
        self.setAccessibleName("Git branch")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.hide()
        self.directory = None
        self._generation = 0
        self._query = None
        self._busy = False
        self._closed = False
        self._paused = False
        self._children = []
        self._terminate_on_start = False
        self.process = QProcess(self)
        self.process.started.connect(self._started)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.setInterval(3000)
        self.deadline.timeout.connect(self._terminate)
        self._head = None          # (directory, HEAD file) found for the directory
        self._signature = None     # HEAD signature when git last ran
        self._skipped = 0
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)
        self.timer.start()

    def set_file(self, path):
        directory = str(Path(path).parent) if path is not None else None
        if directory == self.directory:
            return
        self.directory = directory
        self._generation += 1
        self._display("")
        self.refresh()

    # Starting git costs ~40 ms of UI time on Windows. Polls run git only
    # when .git/HEAD changed (a checkout, or a commit on a detached HEAD),
    # and every FULL_POLL ticks for setups this check cannot see.
    FULL_POLL = 15

    def _head_file(self):
        if self.directory is None:
            return None
        if self._head is not None and self._head[0] == self.directory:
            return self._head[1]
        head = None
        folder = Path(self.directory)
        for candidate in (folder, *folder.parents):
            dotgit = candidate / ".git"
            try:
                if dotgit.is_dir():
                    head = dotgit / "HEAD"
                elif dotgit.is_file():
                    text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
                    if text.startswith("gitdir:"):
                        gitdir = Path(text[7:].strip())
                        head = (gitdir if gitdir.is_absolute() else candidate / gitdir) / "HEAD"
                else:
                    continue
            except OSError:
                pass
            break
        self._head = self.directory, head
        return head

    def _head_signature(self):
        head = self._head_file()
        if head is None:
            self._head = None  # Look again next time: a repository may be created.
            return None
        try:
            status = head.stat()
            return str(head), status.st_mtime_ns, status.st_size, head.read_bytes()
        except OSError:
            self._head = None
            return None

    def _poll(self):
        if not self.window().isVisible():
            return
        self._skipped += 1
        if self._skipped < self.FULL_POLL and self._head_signature() == self._signature:
            return
        self.refresh()

    def refresh(self):
        if self._closed or self._paused or self._busy or self.directory is None:
            return
        self._skipped = 0
        self._signature = self._head_signature()
        self._query = self.directory, self._generation
        self._busy = True
        self._start("branch")

    def _start(self, stage):
        self._stage = stage
        self._terminate_on_start = False
        arguments = (["symbolic-ref", "--quiet", "--short", "HEAD"] if stage == "branch"
                     else ["rev-parse", "--short", "HEAD"])
        self.deadline.start()
        self.process.start("git", ["-C", self._query[0], *arguments])

    def _started(self):
        if self._terminate_on_start:
            self._terminate_on_start = False
            self._terminate()

    @staticmethod
    def _alive(process):
        try:
            # POSIX zombies have already released their cwd and open files.
            return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            return True

    def _terminate(self):
        """Kill this query's launcher and descendants, retaining exit handles.

        Git for Windows' cmd/git.exe spawns the real Git executable. Killing
        only QProcess leaves that child alive with its -C directory locked.
        Freezing the tree first prevents the launcher from spawning a child
        between enumeration and termination. No process-name matching is used.
        """
        identity = self.process.processId()
        if not identity:
            self._terminate_on_start = self.process.state() == QProcess.ProcessState.Starting
            return
        frozen = []
        children = []
        try:
            parent = self._process(identity)
            parent.suspend()
            frozen.append(parent)
            seen = {parent}
            while True:
                new = [child for child in parent.children(recursive=True) if child not in seen]
                if not new:
                    break
                for child in new:
                    seen.add(child)
                    children.append(child)
                    try:
                        child.suspend()
                        frozen.append(child)
                    except psutil.Error:
                        pass
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.Error:
                    pass
        except psutil.Error:
            pass
        finally:
            self._children = [child for child in self._children if self._alive(child)] + children
            # Qt owns/reaps the launcher; psutil only waits for descendants.
            self.process.kill()
            for process in reversed(frozen):
                try:
                    process.resume()
                except psutil.Error:
                    pass

    def _finished(self, code, status):
        self.deadline.stop()
        output = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        self.process.readAllStandardError()
        current = self._query == (self.directory, self._generation)
        if (not self._closed and not self._paused and current and self._stage == "branch" and code == 1
                and status == QProcess.ExitStatus.NormalExit):
            # symbolic-ref exits 1 for detached HEAD; unborn branches succeed.
            self._start("detached")
            return
        text = ""
        if code == 0 and status == QProcess.ExitStatus.NormalExit and output:
            text = output if self._stage == "branch" else f"detached ({output})"
        self._complete(text)

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._complete("")

    def _complete(self, text):
        self.deadline.stop()
        self._busy = False
        if self._closed or self._paused:
            return
        if self._query == (self.directory, self._generation):
            self._display(text)
        else:
            # Never show the result of a previously active buffer.
            self.refresh()

    def _display(self, branch):
        self.setText(f"Git: {branch}" if branch else "")
        self.setToolTip(f"{self.text()}\n{self.directory}" if branch else "")
        self.setVisible(bool(branch))

    def stop(self):
        self._closed = True
        self.timer.stop()
        self._drain()

    def release_directory(self, path):
        """Release a query cwd before moving/removing its directory."""
        query = Path(self._query[0]).absolute() if self._query and self._query[0] else None
        if not self._children and (query is None or not query.is_relative_to(Path(path).absolute())):
            return
        self._paused = True
        try:
            self._drain()
            self._query = None
            self._generation += 1
        finally:
            self._paused = False

    def _drain(self):
        self.deadline.stop()
        if self.process.state() == QProcess.ProcessState.Starting:
            self.process.waitForStarted(1000)
        if self.process.state() != QProcess.ProcessState.NotRunning:
            # Normal completion lets launchers reap their own children.
            if not self.process.waitForFinished(250):
                self._terminate()
                self.process.waitForFinished(2000)
        # A timeout may have killed the launcher before stop() was called.
        # Retain and wait for those children too, even if QProcess is finished.
        until = time.monotonic() + 2
        while True:
            self._children = [child for child in self._children if self._alive(child)]
            if not self._children or time.monotonic() >= until:
                break
            time.sleep(0.01)
        self._busy = False
