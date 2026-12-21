"""Small, replaceable Python primitives shared by built-ins and user code."""
from dataclasses import dataclass
from collections import defaultdict
from pathlib import Path
import os
import tempfile
import keyword


@dataclass
class Command:
    name: str
    title: str
    callback: object


class Registry:
    def __init__(self):
        self.items = {}

    def register(self, name, value, *, replace=False):
        if name in self.items and not replace:
            raise ValueError(f"Already registered: {name}; pass replace=True")
        self.items[name] = value
        return value

    def get(self, name):
        return self.items[name]


class Commands(Registry):
    def __init__(self, app):
        super().__init__()
        self.app = app

    def register(self, name, callback, *, title=None, replace=False):
        return super().register(name, Command(name, title or name, callback), replace=replace)

    def command(self, name, *, title=None, replace=False):
        def decorate(fn):
            self.register(name, fn, title=title, replace=replace)
            return fn
        return decorate

    def execute(self, name, *, widget=None):
        editing = getattr(self.app, "editing", None)
        if editing is None:
            return self.get(name).callback(self.app)
        with editing.command_target(widget):
            return self.get(name).callback(self.app)


class ConsoleCommands(Registry):
    """Python callables exported into Live Python, with their original arguments."""
    def __init__(self, changed):
        super().__init__()
        self.changed = changed

    def register(self, name, callback, *, replace=False):
        if (not isinstance(name, str) or not name.isidentifier()
                or keyword.iskeyword(name) or name in {"app", "__name__", "__builtins__"}):
            raise ValueError("Console command names must be non-reserved Python identifiers")
        if not callable(callback):
            raise TypeError("Console commands must be callable")
        result = super().register(name, callback, replace=replace)
        self.changed()
        return result

    def command(self, name, *, replace=False):
        def decorate(fn):
            self.register(name, fn, replace=replace)
            return fn
        return decorate


class Hooks:
    def __init__(self):
        self.items = defaultdict(list)

    def add(self, name, callback):
        self.items[name].append(callback)
        return callback

    def run(self, name, *args):
        for callback in tuple(self.items[name]):
            callback(*args)


class DiskChanged(RuntimeError):
    """The file on disk no longer matches what this document last read or wrote."""


class Document:
    """The editable source is canonical. Never serialize a parser tree to save."""
    def __init__(self):
        self.path = None
        self.text = ""
        self.newline = "\n"
        self.bom = False
        self.encoding = "utf-8"
        self.encoding_bom = b""
        self.saved_text = ""
        self.disk_bytes = None
        self.disk_state = None

    @property
    def dirty(self):
        cached = getattr(self, "_dirty_cache", None)
        if cached is None or cached[0] is not self.text or cached[1] is not self.saved_text:
            cached = self._dirty_cache = (self.text, self.saved_text, self.text != self.saved_text)
        return cached[2]

    def load(self, path):
        path = Path(path).resolve()
        if path.exists() and not path.is_file():
            raise OSError(f"Not a regular text file: {path}")
        raw = path.read_bytes()
        encoding, marker = "utf-8", b""
        for prefix, codec in ((b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
                              (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"),
                              (b"\xef\xbb\xbf", "utf-8")):
            if raw.startswith(prefix):
                encoding, marker = codec, prefix
                break
        decoded = raw[len(marker):].decode(encoding)
        if any(ord(char) < 32 and char not in "\t\n\r\f\b\x1b" for char in decoded):
            raise UnicodeError("This appears to be a binary file. Ninemacs opens plain-text files.")
        self.path, self.disk_bytes = path, raw
        self.bom = raw.startswith(b"\xef\xbb\xbf")
        self.encoding, self.encoding_bom = encoding, marker
        # Retain the entire original byte stream for a no-op save, including
        # mixed line endings. Edited documents use their dominant convention.
        self.newline = "\r\n" if decoded.count("\r\n") > decoded.count("\n") / 2 else "\n"
        self.text = decoded.replace("\r\n", "\n").replace("\r", "\n")
        self.saved_text = self.text
        self.disk_state = self._stat()

    def _stat(self):
        try:
            status = self.path.stat()
        except (OSError, AttributeError):
            return None
        return status.st_mtime_ns, status.st_size

    def changed_on_disk(self):
        """True when the file differs from the bytes last loaded or saved.

        A cheap stat comes first; bytes are compared only after it changes.
        A deleted file does not count: saving recreates it.
        """
        if self.path is None or self.disk_bytes is None:
            return False
        state = self._stat()
        if state is None or state == self.disk_state:
            return False
        try:
            same = self.path.read_bytes() == self.disk_bytes
        except OSError:
            return False
        if same:
            self.disk_state = state
        return not same

    def ignore_disk_change(self):
        """Stop reporting the current disk version; saving still refuses it."""
        self.disk_state = self._stat()

    def save(self, path=None, *, overwrite=False):
        target = Path(path or self.path).resolve()
        if target == self.path and target.exists() and not overwrite:
            if target.read_bytes() != self.disk_bytes:
                raise DiskChanged("This file changed on disk.")
        raw = self.text.replace("\n", self.newline).encode(self.encoding)
        prefix = (b"\xef\xbb\xbf" if self.bom else b"") if self.encoding == "utf-8" else self.encoding_bom
        raw = prefix + raw
        if self.text == self.saved_text and self.disk_bytes is not None:
            raw = self.disk_bytes
        fd, temporary = tempfile.mkstemp(prefix=".ninemacs-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            if target.exists():
                os.chmod(temporary, target.stat().st_mode)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self.path, self.disk_bytes, self.saved_text = target, raw, self.text
        self.disk_state = self._stat()
