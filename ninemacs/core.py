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

    def execute(self, name):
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


class Document:
    """The editable source is canonical. Never serialize a parser tree to save."""
    def __init__(self):
        self.path = None
        self.text = ""
        self.newline = "\n"
        self.bom = False
        self.saved_text = ""
        self.disk_bytes = None

    @property
    def dirty(self):
        return self.text != self.saved_text

    def load(self, path):
        path = Path(path).resolve()
        raw = path.read_bytes()
        decoded = raw.decode("utf-8-sig")
        self.path, self.disk_bytes = path, raw
        self.bom = raw.startswith(b"\xef\xbb\xbf")
        # Retain the entire original byte stream for a no-op save, including
        # mixed line endings. Edited documents use their dominant convention.
        self.newline = "\r\n" if decoded.count("\r\n") > decoded.count("\n") / 2 else "\n"
        self.text = decoded.replace("\r\n", "\n").replace("\r", "\n")
        self.saved_text = self.text

    def save(self, path=None, *, overwrite=False):
        target = Path(path or self.path).resolve()
        if target == self.path and target.exists() and not overwrite:
            if target.read_bytes() != self.disk_bytes:
                raise RuntimeError("This file changed on disk. Save a copy to avoid losing those changes.")
        raw = self.text.replace("\n", self.newline).encode("utf-8")
        if self.bom:
            raw = b"\xef\xbb\xbf" + raw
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
