"""Qt-native, asynchronous stdio LSP client with bounded requests."""
import copy
import json
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QObject, QProcess, QTimer, QUrl
from lsprotocol.types import PositionEncodingKind


UTF16 = PositionEncodingKind.Utf16.value


def position(text, point, encoding=UTF16):
    line = text.count("\n", 0, point)
    column = text[text.rfind("\n", 0, point) + 1:point]
    units = len(column.encode("utf-16-le")) // 2 if encoding == "utf-16" else len(column.encode("utf-8")) if encoding == "utf-8" else len(column)
    return {"line": line, "character": units}


def offset(text, value, encoding=UTF16):
    lines = text.split("\n")
    row, units = int(value["line"]), int(value["character"])
    if row < 0 or units < 0 or row >= len(lines):
        raise ValueError("Invalid language-server position")
    line = lines[row]
    if encoding == "utf-16":
        if units * 2 > len(line.encode("utf-16-le")):
            raise ValueError("Language-server position is beyond its line")
        column = len(line.encode("utf-16-le")[:units * 2].decode("utf-16-le", errors="strict"))
    elif encoding == "utf-8":
        if units > len(line.encode("utf-8")):
            raise ValueError("Language-server position is beyond its line")
        column = len(line.encode("utf-8")[:units].decode("utf-8", errors="strict"))
    else:
        column = units
    if column > len(line):
        raise ValueError("Language-server position is beyond its line")
    return sum(len(value) + 1 for value in lines[:row]) + column


def project_root(path, markers):
    directory = Path(path).parent
    for parent in (directory, *directory.parents):
        if any((parent / marker).exists() for marker in markers):
            return parent
    return directory


def python_command():
    if getattr(sys, "frozen", False):
        suffix = ".exe" if os.name == "nt" else ""
        return [str(Path(sys.executable).with_name("ninemacs-lsp" + suffix)), "--lsp-server"]
    return [sys.executable, "-u", str(Path(__file__).with_name("lsp_host.py"))]


class LspClient(QObject):
    def __init__(self, parent, command, root, settings=None):
        super().__init__(parent)
        self.root = Path(root)
        self.settings = copy.deepcopy(settings or {})
        self.ready = False
        self.closing = False
        self.last_error = ""
        self.encoding = UTF16
        self.capabilities = {}
        self.pending = {}
        self.queue = []
        self.documents = {}
        self.buffer = bytearray()
        self.serial = 0
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(self.root))
        self.process.started.connect(self._initialize)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(self._stderr)
        self.process.errorOccurred.connect(self._error)
        self.process.finished.connect(self._exited)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._expire)
        self.timer.start()
        self.process.start(command[0], list(command[1:]))

    def _send(self, message):
        if self.closing and message.get("method") not in ("shutdown", "exit"):
            return
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.process.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload)

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method, params, callback, timeout=10):
        self.serial += 1
        identity = self.serial
        self.pending[identity] = (time.monotonic() + timeout, callback)
        self._send({"jsonrpc": "2.0", "id": identity, "method": method, "params": params})
        return identity

    def cancel(self, identity):
        if identity in self.pending:
            self.pending.pop(identity)
            self.notify("$/cancelRequest", {"id": identity})

    def _initialize(self):
        if self.closing:
            return
        self.request("initialize", {
            "processId": os.getpid(), "rootUri": QUrl.fromLocalFile(str(self.root)).toString(),
            "clientInfo": {"name": "Ninemacs"},
            "workspaceFolders": [{"uri": QUrl.fromLocalFile(str(self.root)).toString(), "name": self.root.name}],
            "capabilities": {
                "general": {"positionEncodings": ["utf-16", "utf-8", "utf-32"]},
                "workspace": {"configuration": True, "workspaceFolders": True},
                "textDocument": {
                    "completion": {"completionItem": {"snippetSupport": False, "documentationFormat": ["plaintext", "markdown"]}},
                    "hover": {"contentFormat": ["plaintext", "markdown"]},
                    "signatureHelp": {"signatureInformation": {"documentationFormat": ["plaintext", "markdown"]}},
                },
            },
        }, self._initialized, timeout=20)

    def _initialized(self, result, error):
        if error:
            self._fail(str(error.get("message", error)))
            return
        self.capabilities = (result or {}).get("capabilities", {})
        self.encoding = self.capabilities.get("positionEncoding", UTF16)
        if self.encoding not in ("utf-16", "utf-8", "utf-32"):
            self._fail("Unsupported server position encoding")
            return
        self.ready = True
        self.notify("initialized", {})
        self.notify("workspace/didChangeConfiguration", {"settings": self.settings})
        queued, self.queue = self.queue, []
        for callback in queued:
            callback()

    def when_ready(self, callback):
        if self.ready:
            callback()
        elif self.last_error or self.closing:
            callback()
        else:
            # Only the latest editor action needs to wait for initialization.
            self.queue[:] = [callback]

    def sync(self, uri, language, text):
        previous = self.documents.get(uri)
        if previous is None:
            self.documents[uri] = (1, text)
            self.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": language, "version": 1, "text": text}})
        elif previous[1] != text:
            version = previous[0] + 1
            self.documents[uri] = (version, text)
            self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": version}, "contentChanges": [{"text": text}]})

    def _read(self):
        self.buffer.extend(bytes(self.process.readAllStandardOutput()))
        try:
            while b"\r\n\r\n" in self.buffer:
                header, rest = self.buffer.split(b"\r\n\r\n", 1)
                fields = {key.strip().lower(): value.strip() for key, value in
                          (line.split(b":", 1) for line in bytes(header).split(b"\r\n"))}
                size = int(fields[b"content-length"])
                if not 0 <= size <= 16 * 1024 * 1024:
                    raise ValueError("Oversized language-server response")
                if len(rest) < size:
                    return
                message = json.loads(rest[:size])
                self.buffer = bytearray(rest[size:])
                self._message(message)
            if len(self.buffer) > 16 * 1024 * 1024:
                raise ValueError("Oversized language-server header")
        except (ValueError, KeyError, TypeError):
            self._fail("Invalid language-server response")

    def _message(self, message):
        if "method" in message:
            if "id" not in message:
                return
            method, params = message["method"], message.get("params", {})
            if method == "workspace/configuration":
                result = []
                for item in params.get("items", []):
                    value = self.settings
                    for part in item.get("section", "").split(".") if item.get("section") else ():
                        value = value.get(part, {}) if isinstance(value, dict) else {}
                    result.append(value)
            elif method == "workspace/workspaceFolders":
                result = [{"uri": QUrl.fromLocalFile(str(self.root)).toString(), "name": self.root.name}]
            elif method == "workspace/applyEdit":
                result = {"applied": False, "failureReason": "Use an explicit editor action to apply edits"}
            elif method in ("client/registerCapability", "client/unregisterCapability", "window/workDoneProgress/create"):
                result = None
            else:
                self._send({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "Unsupported client request"}})
                return
            self._send({"jsonrpc": "2.0", "id": message["id"], "result": result})
        elif message.get("id") in self.pending:
            _, callback = self.pending.pop(message["id"])
            callback(message.get("result"), message.get("error"))

    def _stderr(self):
        detail = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        self.log = (getattr(self, "log", "") + detail)[-4000:]

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(self.process.errorString())

    def _exited(self, *_):
        if not self.closing:
            self._fail("Language server exited" + (": " + self.log[-500:] if getattr(self, "log", "") else ""))

    def _expire(self):
        for identity, (deadline, callback) in list(self.pending.items()):
            if deadline <= time.monotonic():
                self.cancel(identity)
                callback(None, {"message": "Language-server request timed out"})

    def _fail(self, message):
        if self.closing:
            return
        self.last_error = message
        self.ready = False
        queued, self.queue = self.queue, []
        pending, self.pending = self.pending, {}
        for _, callback in pending.values():
            callback(None, {"message": message})
        for callback in queued:
            callback()

    def stop(self):
        if self.closing:
            return
        self.closing = True
        self.timer.stop()
        self.pending.clear(); self.queue.clear()
        # Ask servers to release their workspaces and interpreter children.
        # Flush writes and drain replies explicitly: blocking waits do not
        # deliver readyRead consistently on every Qt platform backend.
        if self.process.state() == QProcess.ProcessState.Starting:
            self.process.waitForStarted(250)
        if self.process.state() == QProcess.ProcessState.Running:
            if self.ready:
                def exited(*_):
                    self.notify("exit", {})
                    self.process.closeWriteChannel()
                self.request("shutdown", {}, exited)
            else:
                self.process.closeWriteChannel()
            deadline = time.monotonic() + 1.5
            while self.process.state() == QProcess.ProcessState.Running:
                remaining = int((deadline - time.monotonic()) * 1000)
                if remaining <= 0:
                    break
                if self.process.bytesToWrite():
                    self.process.waitForBytesWritten(min(remaining, 50))
                if self.process.bytesAvailable():
                    self._read()
                if self.process.state() != QProcess.ProcessState.Running:
                    break
                remaining = int((deadline - time.monotonic()) * 1000)
                if remaining <= 0:
                    break
                self.process.waitForReadyRead(min(remaining, 50))
                self._read()
                self.process.waitForFinished(0)
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(2000)
        self.pending.clear()
        self.ready = False
