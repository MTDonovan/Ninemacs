"""Autosave unsaved buffers to the configuration directory, for crash recovery.

Recovery files live in ``config_dir/recovery``, never beside the document, so
they do not appear in projects or Git status. Each buffer has one text file
and one JSON description. A clean save, revert, kill or exit removes them, so
files that remain belong to a session that ended without closing normally.
"""
from datetime import datetime
from pathlib import Path
import hashlib
import json
import os
import tempfile
import uuid

from PySide6.QtCore import QObject, QTimer

try:
    import psutil
except ImportError:  # pragma: no cover - psutil is a declared dependency
    psutil = None

INTERVAL_MS = 10_000


def _process_started(pid):
    if psutil is None:
        return None
    try:
        return psutil.Process(pid).create_time()
    except (psutil.Error, OSError):
        return None


def _write_atomic(path, data):
    fd, temporary = tempfile.mkstemp(prefix=".ninemacs-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Recovery(QObject):
    def __init__(self, app, interval=INTERVAL_MS):
        super().__init__(app)
        self.app = app
        self.directory = Path(app.config_dir) / "recovery"
        self.pid = os.getpid()
        self.started = _process_started(self.pid)
        # Session-specific names: a new session must never overwrite the
        # recovery a crashed one left for the same file.
        self.session = uuid.uuid4().hex[:12]
        self.written = {}  # buffer -> (key, text)
        self.untitled = {}  # buffer -> stable key for unsaved buffers
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(interval)
        self.timer.timeout.connect(self.write_all)

    # Keys and files -------------------------------------------------------
    def key(self, buffer):
        path = buffer.document.path
        if path is not None:
            digest = hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()[:24]
            return f"file-{digest}-{self.session}"
        if buffer not in self.untitled:
            self.untitled[buffer] = "untitled-" + uuid.uuid4().hex[:16]
        return self.untitled[buffer]

    def files(self, key):
        return self.directory / (key + ".txt"), self.directory / (key + ".json")

    def _remove(self, key):
        for path in self.files(key):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    # Writing --------------------------------------------------------------
    def schedule(self):
        """Autosave within INTERVAL_MS of the first change, even while typing."""
        if not self.timer.isActive():
            self.timer.start()

    def stop(self):
        self.timer.stop()

    def write_all(self):
        for buffer in list(self.app.buffers.items):
            try:
                self.write(buffer)
            except OSError as error:
                self.app.message(f"Autosave failed: {error}")
                return

    def write(self, buffer):
        if buffer.browser:
            return
        document = buffer.document
        if buffer is self.app.buffers.current:
            document.text = self.app.editor.toPlainText()
        text = document.text
        key = self.key(buffer)
        previous = self.written.get(buffer)
        if previous is not None and previous[0] != key:
            # The buffer was saved under a new name.
            self._remove(previous[0])
            self.written.pop(buffer)
            previous = None
        if not document.dirty:
            if previous is not None:
                self.discard(buffer)
            return
        baseline = previous[1] if previous else (document.saved_text if document.path else None)
        if text == baseline or (document.path is None and previous is None and not buffer.editor.document().isUndoAvailable()):
            # Nothing typed since the last autosave, load, or untouched new buffer.
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        content, meta = self.files(key)
        _write_atomic(content, text.encode("utf-8"))
        description = {
            "path": str(document.path) if document.path else None,
            "title": buffer.title.removesuffix(" •"),
            "time": datetime.now().isoformat(timespec="seconds"),
            "pid": self.pid,
            "started": self.started,
        }
        _write_atomic(meta, json.dumps(description, indent=1).encode("utf-8"))
        self.written[buffer] = (key, text)

    def discard(self, buffer, *, obsolete=False):
        """Remove this session's recovery for buffer.

        obsolete=True also removes an earlier session's recovery of the same
        file: saving or reverting replaces it. Killing a buffer keeps it.
        """
        previous = self.written.pop(buffer, None)
        if previous is not None:
            self._remove(previous[0])
        if obsolete and buffer.document.path is not None:
            for entry in self.entries():
                if entry.get("path") == str(buffer.document.path):
                    self.forget(entry)
        self.untitled.pop(buffer, None)

    def discard_all(self):
        self.stop()
        for buffer in list(self.written):
            self.discard(buffer)

    # Reading --------------------------------------------------------------
    def entries(self):
        """Recovery files left by sessions that are no longer running."""
        result = []
        if not self.directory.is_dir():
            return result
        for meta in sorted(self.directory.glob("*.json")):
            content = meta.with_suffix(".txt")
            try:
                description = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not content.is_file() or not isinstance(description, dict):
                continue
            if self._alive(description):
                continue
            description["key"] = meta.stem
            description["content"] = content
            result.append(description)
        return result

    def _alive(self, description):
        pid = description.get("pid")
        if pid == self.pid and description.get("started") == self.started:
            return True
        if not isinstance(pid, int) or psutil is None:
            return False
        started = _process_started(pid)
        return started is not None and started == description.get("started")

    def entry_for(self, path):
        """The newest recovery a finished session left for path."""
        path = str(Path(path).resolve())
        entries = [entry for entry in self.entries() if entry.get("path") == path]
        return max(entries, key=lambda entry: str(entry.get("time", "")), default=None)

    def read(self, entry):
        return Path(entry["content"]).read_text(encoding="utf-8")

    def forget(self, entry):
        self._remove(entry["key"])
