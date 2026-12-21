"""Shared completion UI, native providers and language-server integration."""
from dataclasses import dataclass, replace
from pathlib import Path
import copy
import json
import ntpath
import os
import re
import weakref

from PySide6.QtCore import QObject, QEvent, QPoint, QTimer, Qt, QUrl
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QTextBrowser
from shiboken6 import isValid

from .editing import Text
from .languages import CompletionContext, CompletionItem, token_range
from .lsp_client import LspClient, offset, position, project_root, python_command
from .tabs import replace_edits
from .theme import ROOT


def documentation(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("value", "")
    if isinstance(value, list):
        return "\n\n".join(filter(None, map(documentation, value)))
    return ""


def plain_snippet(value):
    # Snippets are not advertised. Some servers still send simple tab stops.
    value = re.sub(r"\$\{\d+:([^{}]*)\}", lambda m: m[1], value)
    value = re.sub(r"\$\{\d+\|([^{}]*)\|\}", lambda m: m[1].split(",")[0], value)
    return re.sub(r"\$\d+|\$\{\d+\}", "", value)


def document_key(uri):
    """Match local document URIs despite quoting or Windows drive casing."""
    url = QUrl(uri)
    if not url.isLocalFile():
        return url.toString()
    path = url.toLocalFile()
    drive = re.match(r"^/?[a-zA-Z]:[/\\]", path)
    if drive or os.name == "nt":
        if drive and path.startswith("/"):
            path = path[1:]
        return ntpath.normcase(ntpath.normpath(path))
    return os.path.normpath(path)


SRC_BEGIN = re.compile(r"^[ \t]*#\+begin_src[ \t]+([\w+-]+)[^\n]*\n", re.M | re.I)
SRC_END = re.compile(r"^[ \t]*#\+end_src\b", re.M | re.I)


@dataclass
class Snapshot:
    widget: object
    original: str
    point: int
    context: CompletionContext
    generation: int
    text: str
    uri: str
    base: int = 0
    prefix: int = 0
    end: int = 0
    file_path: Path | None = None

    def actual(self, value, encoding):
        point = offset(self.text, value, encoding) - self.prefix + self.base
        if not self.base <= point <= self.end:
            raise ValueError("Edit lies outside the active source region")
        return point


class SuggestionPopup(QFrame):
    def __init__(self, app):
        super().__init__(app, Qt.WindowType.ToolTip)
        self.setObjectName("completionPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.list = QListWidget()
        self.list.setAccessibleName("Completion suggestions")
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.docs = QTextBrowser()
        self.docs.setAccessibleName("Code documentation")
        self.docs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.docs.setOpenLinks(False)
        self.docs.setOpenExternalLinks(False)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.docs, 1)

    def place(self, widget, suggestions=True):
        self.list.setVisible(suggestions)
        self.docs.setVisible(not suggestions or bool(self.docs.toPlainText()))
        screen = widget.screen().availableGeometry()
        width = min(700 if suggestions and self.docs.isVisible() else 440, screen.width() - 20)
        height = min(280, screen.height() - 20)
        cursor = widget.cursorRect()
        point = widget.viewport().mapToGlobal(cursor.bottomLeft()) + QPoint(0, 5)
        x = min(max(screen.left(), point.x()), screen.right() - width)
        y = point.y() if point.y() + height < screen.bottom() else max(screen.top(), point.y() - height - cursor.height() - 10)
        self.resize(width, height)
        self.move(x, y)
        self.show()


class Intelligence(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.automatic = True
        self.delay = 220
        self.popup = SuggestionPopup(app)
        self.popup.list.itemClicked.connect(lambda *_: self.accept())
        self.popup.list.currentRowChanged.connect(self._selected)
        self.clients = {}
        self.documents = {}
        self.epoch = 0
        self.active = None
        self.items = []
        self.raw_items = []
        self.pending = None
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._automatic)
        self.watch(app.editor)

    def configure(self, *, automatic=True, delay=220):
        """Enable automatic suggestions and set their debounce delay in milliseconds."""
        if not isinstance(automatic, bool) or type(delay) is not int or not 50 <= delay <= 2000:
            raise ValueError("automatic must be a bool; delay must be an integer from 50 to 2000")
        self.automatic, self.delay = automatic, delay
        self.dismiss()

    def watch(self, widget):
        if not isinstance(widget, QPlainTextEdit) or getattr(widget, "_intelligence_watched", False):
            return
        widget._intelligence_watched = True
        reference = weakref.ref(widget)
        widget.textChanged.connect(lambda: self._changed(reference()))
        widget.cursorPositionChanged.connect(lambda: self._changed(reference()))

    def _changed(self, widget):
        if self.active and self.active.widget is widget:
            source = Text(widget)
            if source.value != self.active.original or source.position != self.active.point or source.anchor != self.active.point:
                self.dismiss()

    def eligible(self, widget):
        return (not self.closed and isValid(widget) if isinstance(widget, QPlainTextEdit) else False) and not widget.isReadOnly() and self.app.editing.owns(widget)

    def origin(self):
        widget = self.app.editing.command_widget or QApplication.focusWidget()
        return widget if self.eligible(widget) else None

    def snapshot(self, widget):
        source = Text(widget)
        if source.anchor != source.position:
            return None
        path = getattr(widget, "completion_path", None)
        if widget is self.app.editor:
            if self.app.start_page_active or self.app.directory_browser() or self.app.mode == "read":
                return None
            path = self.app.document.path
        fallback = getattr(widget, "editor_language", "text")
        path = Path(path).absolute() if path else None
        file_path = path
        language = self.app.languages.resolve(path, fallback)
        original, point = source.value, source.position
        base, end, prefix = 0, len(original), ""
        text = original
        # Org code is exposed as its own virtual document, never Org markup.
        if language.name == "org":
            # Search in place, and stop at the cursor: this runs per keystroke.
            for match in SRC_BEGIN.finditer(original, 0, point + 1):
                close = SRC_END.search(original, match.end())
                stop = close.start() if close else len(original)
                if match.end() <= point < stop:
                    language = self.app.languages.items.get(match[1])
                    if language is None:
                        return None
                    base, end = match.end(), stop
                    text = original[base:end]
                    path = (Path(path).parent if path else self.app.default_directory) / f".ninemacs-block-{id(widget):x}-{match.start()}.{language.extensions[0].lstrip('.') if language.extensions else language.name}"
                    break
        language = language or self.app.languages.items["text"]
        path = Path(path) if path else self.app.config_dir / f".ninemacs-buffer-{id(widget):x}.{language.extensions[0].lstrip('.') if language.extensions else 'txt'}"
        # Documents are canonicalized on open; config_dir may retain a Windows
        # short name or directory alias supplied by the caller.
        if language.name == "python" and (path.resolve().is_relative_to(self.app.config_dir.resolve()) or widget.objectName() == "consoleInput"):
            prefix = "from ninemacs.app import Ninemacs as __Ninemacs\napp: __Ninemacs\n"
        metadata = {"todo_states": tuple(self.app.parser.todo_states), "directory": self.app.file_start_directory(),
                    "languages": tuple(dict.fromkeys((*self.app.languages.items, "sh", "emacs-lisp", "json", "css", "toml")))}
        context = CompletionContext(text, point - base, path, language.name, metadata)
        return Snapshot(widget, original, point, context, self.app.languages.generation,
                        prefix + text, QUrl.fromLocalFile(str(path.absolute())).toString(), base, len(prefix), end, file_path)

    def valid(self, snapshot):
        widget = snapshot.widget
        return (self.eligible(widget) and widget.hasFocus() and self.app.languages.generation == snapshot.generation
                and (widget is not self.app.editor or self.app.document.path == snapshot.file_path)
                and Text(widget).value == snapshot.original and Text(widget).position == snapshot.point
                and Text(widget).anchor == snapshot.point)

    def dismiss(self, *_):
        self.epoch += 1
        if isValid(self.popup):
            self.popup.hide()
        self.active = None
        if self.pending:
            client, identity = self.pending
            client.cancel(identity)
            self.pending = None

    def filter_event(self, widget, event):
        macros = getattr(self.app, "macros", None)
        if self.closed or macros and (macros.recording or macros.playing):
            self.timer.stop()
            self.dismiss()
            return False
        kind = event.type()
        if kind == QEvent.Type.FocusIn and self.eligible(widget):
            self.watch(widget)
        if kind in (QEvent.Type.FocusOut, QEvent.Type.MouseButtonPress, QEvent.Type.Hide):
            if self.active and (widget is self.active.widget or kind == QEvent.Type.MouseButtonPress and self.app.editing.owns(widget) and not self.popup.isAncestorOf(widget)):
                self.dismiss()
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) or not self.eligible(widget):
            return False
        if self.popup.isVisible() and self.active and widget is self.active.widget:
            key = QKeySequence(event.keyCombination()).toString()
            # User key bindings retain precedence over popup navigation.
            baseline = getattr(self.app, "base_editing", ({}, {}))[0]
            normal_key = key not in self.app.editing.keymap or self.app.editing.keymap.get(key) == baseline.get(key)
            if key not in self.app.bindings and normal_key:
                handled = key in ("Tab", "Return", "Enter", "Down", "Up", "Ctrl+N", "Ctrl+P", "Esc", "Ctrl+G")
                if handled and (self.popup.list.isVisible() or key in ("Esc", "Ctrl+G")):
                    if kind == QEvent.Type.ShortcutOverride:
                        event.accept(); return True
                    if key in ("Esc", "Ctrl+G"):
                        self.dismiss()
                    elif key in ("Up", "Ctrl+P", "Down", "Ctrl+N"):
                        count = self.popup.list.count()
                        self.popup.list.setCurrentRow((self.popup.list.currentRow() + (-1 if key in ("Up", "Ctrl+P") else 1)) % max(1, count))
                    else:
                        self.accept()
                    event.accept(); return True
        if kind == QEvent.Type.KeyPress:
            self.watch(widget)
            modifiers = event.modifiers()
            if not modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier) and (event.text().isprintable() and event.text() or event.key() == Qt.Key.Key_Backspace):
                self._automatic_widget = weakref.ref(widget)
                self._automatic_kind = "signature" if event.text() in ("(", ",") else "complete"
                self.timer.start(self.delay)
            else:
                self.timer.stop()
                self.dismiss()
        return False

    def _automatic(self):
        widget = self._automatic_widget()
        if not self.automatic or not self.eligible(widget) or not widget.hasFocus():
            return
        snapshot = self.snapshot(widget)
        if snapshot is None:
            return
        language = self.app.languages.items[snapshot.context.language]
        before = snapshot.context.text[:snapshot.context.position]
        prefix = re.search(r"[\w-]+$", before)
        if language.automatic and (self._automatic_kind == "signature" or before[-1:] in language.trigger_characters or prefix and len(prefix[0]) >= 2):
            self.request(self._automatic_kind, widget, explicit=False)

    def _client(self, snapshot):
        language = self.app.languages.items[snapshot.context.language]
        root = project_root(snapshot.context.path, language.root_markers)
        if not root.is_dir():
            root = self.app.default_directory
        command = python_command() if language.lsp == ("@bundled-python",) else list(language.lsp)
        key = language.name, str(root), id(language)
        if key not in self.clients:
            for previous in list(self.clients):
                if previous[:2] == key[:2]:
                    self.clients.pop(previous).stop()
            settings = copy.deepcopy(language.settings)
            if language.name == "python":
                plugins = settings.setdefault("pylsp", {}).setdefault("plugins", {})
                jedi = plugins.setdefault("jedi", {})
                jedi["extra_paths"] = [str(ROOT / "config" / "typing"), *jedi.get("extra_paths", [])]
                jedi.setdefault("prioritize_extra_paths", True)
                if not jedi.get("environment"):
                    for directory in (".venv", "venv"):
                        interpreter = root / directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                        if interpreter.is_file():
                            jedi["environment"] = str(interpreter)
                            break
            self.clients[key] = LspClient(self, command, root, settings)
        return self.clients[key]

    def request(self, kind="complete", widget=None, *, explicit=True):
        widget = widget or self.origin()
        macros = getattr(self.app, "macros", None)
        if macros and (macros.recording or macros.playing):
            return
        if not self.eligible(widget):
            return
        snapshot = self.snapshot(widget)
        if snapshot is None:
            return
        self.dismiss()
        self.active = snapshot
        epoch = self.epoch
        language = self.app.languages.items[snapshot.context.language]
        if language.provider is not None:
            if kind != "complete":
                self.dismiss()
                if explicit:
                    self.app.message("This provider supplies completion only")
                return
            try:
                provider = language.provider
                items = list(provider.complete(snapshot.context) if hasattr(provider, "complete") else provider(snapshot.context))
                if not all(isinstance(item, CompletionItem) and 0 <= item.start <= item.end <= len(snapshot.context.text) for item in items):
                    raise ValueError("Providers must return CompletionItem values with valid character ranges")
                items = [CompletionItem(item.label, item.insert_text, item.start + snapshot.base, item.end + snapshot.base,
                                        item.detail, item.documentation,
                                        tuple((a + snapshot.base, b + snapshot.base, value) for a, b, value in item.additional_edits)) for item in items]
                self._show(items, snapshot, explicit)
            except Exception as error:
                self.dismiss()
                if explicit:
                    self.app.message("Completion provider failed: " + str(error))
            return
        if not language.lsp:
            self.dismiss(); return
        client = self._client(snapshot)
        def ready():
            if self.closed or self.epoch != epoch or not self.valid(snapshot):
                return
            if not client.ready:
                if explicit:
                    self.app.message("Language server unavailable: " + client.last_error)
                self.dismiss(); return
            self._synchronize_documents(client)
            client.sync(snapshot.uri, language.name, snapshot.text)
            self.documents[snapshot.uri] = snapshot
            methods = {"complete": "textDocument/completion", "hover": "textDocument/hover",
                       "signature": "textDocument/signatureHelp", "definition": "textDocument/definition"}
            params = {"textDocument": {"uri": snapshot.uri},
                      "position": position(snapshot.text, snapshot.point - snapshot.base + snapshot.prefix, client.encoding)}
            def result(value, error):
                self.pending = None
                if self.closed or self.epoch != epoch or not self.valid(snapshot):
                    return
                if error:
                    self.dismiss()
                    if explicit:
                        self.app.message("Language server: " + str(error.get("message", error)))
                    return
                try:
                    if kind == "complete":
                        raw = value.get("items", []) if isinstance(value, dict) else value or []
                        defaults = value.get("itemDefaults", {}) if isinstance(value, dict) else {}
                        pairs = [(self._completion(item, snapshot, client, defaults), item) for item in raw[:200]]
                        pairs.sort(key=lambda pair: pair[1].get("sortText", pair[0].label))
                        self._show([pair[0] for pair in pairs], snapshot, explicit, client, [pair[1] for pair in pairs])
                    elif kind == "definition":
                        self._definition(value, snapshot, client)
                    else:
                        content = documentation((value or {}).get("contents")) if kind == "hover" else self._signature(value)
                        self._help(content, snapshot, explicit)
                except (ValueError, TypeError, KeyError, IndexError) as failure:
                    self.dismiss()
                    if explicit:
                        self.app.message("Unable to use language-server result: " + str(failure))
            self.pending = client, client.request(methods[kind], params, result)
        client.when_ready(ready)

    def _completion(self, item, snapshot, client, defaults):
        start, end = token_range(snapshot.context)
        start += snapshot.base; end += snapshot.base
        edit = item.get("textEdit", {})
        value = edit.get("newText", item.get("textEditText", item.get("insertText", item["label"])))
        region = edit.get("range", edit.get("replace", defaults.get("editRange")))
        if region:
            region = region.get("replace", region)
            start, end = snapshot.actual(region["start"], client.encoding), snapshot.actual(region["end"], client.encoding)
        if item.get("insertTextFormat", defaults.get("insertTextFormat")) == 2:
            value = plain_snippet(value)
        additional = tuple((snapshot.actual(edit["range"]["start"], client.encoding),
                            snapshot.actual(edit["range"]["end"], client.encoding), edit["newText"])
                           for edit in item.get("additionalTextEdits", []))
        return CompletionItem(item["label"], value, start, end, item.get("detail", ""), documentation(item.get("documentation")), additional)

    def _show(self, items, snapshot, explicit, client=None, raw=None):
        if not self.valid(snapshot):
            self.dismiss(); return
        self.items, self.raw_items, self._resolve_client = items, raw or [], client
        self.popup.list.blockSignals(True)
        self.popup.list.clear()
        self.popup.docs.clear()
        for index, item in enumerate(items):
            row = QListWidgetItem(item.label + ("    " + item.detail if item.detail else ""))
            row.setData(Qt.ItemDataRole.UserRole, index)
            self.popup.list.addItem(row)
        self.popup.list.blockSignals(False)
        if not items:
            self.dismiss()
            if explicit:
                self.app.message("No completion at the cursor")
            return
        self.popup.list.setCurrentRow(0)
        self.popup.place(snapshot.widget)

    def _selected(self, row):
        if not 0 <= row < len(self.items) or not self.active:
            return
        item = self.items[row]
        self.popup.docs.setPlainText(item.documentation or item.detail)
        self.popup.docs.setVisible(bool(item.documentation or item.detail))
        client = getattr(self, "_resolve_client", None)
        if client and row < len(self.raw_items) and not item.documentation and client.capabilities.get("completionProvider", {}).get("resolveProvider"):
            snapshot, epoch = self.active, self.epoch
            def resolved(value, error):
                if not error and self.epoch == epoch and self.valid(snapshot) and self.popup.list.currentRow() == row:
                    self.popup.docs.setPlainText(documentation((value or {}).get("documentation")) or item.detail)
                    self.popup.place(snapshot.widget)
            client.request("completionItem/resolve", self.raw_items[row], resolved)

    def accept(self):
        snapshot = self.active
        row = self.popup.list.currentRow()
        if not snapshot or not self.valid(snapshot) or not 0 <= row < len(self.items):
            self.dismiss(); return
        item = self.items[row]
        edits = sorted([*item.additional_edits, (item.start, item.end, item.insert_text)])
        if any(a < snapshot.base or b > snapshot.end or a > b for a, b, _ in edits) or any(edits[i][1] > edits[i+1][0] for i in range(len(edits)-1)):
            self.app.message("Completion contains overlapping or out-of-range edits")
            self.dismiss(); return
        caret = item.start + len(item.insert_text) + sum(len(value) - (b-a) for a, b, value in item.additional_edits if b <= item.start)
        widget = snapshot.widget
        self.dismiss()
        replace_edits(widget, edits, anchor=caret, point=caret)
        # replace_edits maps original coordinates; explicitly place the final caret.
        Text(widget).select(caret, caret)
        self.app.editing.clear_mark(widget)
        widget.setFocus()

    def _help(self, content, snapshot, explicit):
        if not content:
            self.dismiss()
            if explicit:
                self.app.message("No documentation at the cursor")
            return
        self.popup.docs.setPlainText(content[:20000])
        self.popup.place(snapshot.widget, suggestions=False)

    def _signature(self, value):
        signatures = (value or {}).get("signatures", [])
        if not signatures:
            return ""
        signature = signatures[min((value or {}).get("activeSignature", 0), len(signatures)-1)]
        parameter = (value or {}).get("activeParameter", signature.get("activeParameter", 0))
        label = signature.get("label", "")
        return label + (f"\nParameter {parameter + 1}" if signature.get("parameters") else "") + "\n\n" + documentation(signature.get("documentation"))

    def _definition(self, value, snapshot, client):
        values = value if isinstance(value, list) else [value] if value else []
        self.dismiss()
        if not values:
            self.app.message("No definition found"); return
        value = values[0]
        uri = value.get("uri", value.get("targetUri"))
        region = value.get("range", value.get("targetSelectionRange", value.get("targetRange")))
        url = QUrl(uri)
        if not url.isLocalFile():
            self.app.message("Definition does not refer to a local file"); return
        previous = self.documents.get(uri)
        if previous is None:
            key = document_key(uri)
            previous = next((document for name, document in self.documents.items()
                             if document_key(name) == key), None)
        if previous and isValid(previous.widget) and (previous.base or previous.prefix):
            target = previous.widget
            point = previous.actual(region["start"], client.encoding)
            buffer = next((buffer for buffer in self.app.buffers.items if buffer.editor is target), None)
            if buffer:
                self.app.buffers.activate(buffer)
                self.app.set_mode("source")
            else:
                target.window().activateWindow(); target.setFocus()
        else:
            self.app.open_document(Path(url.toLocalFile()))
            self.app.set_mode("source")
            target = self.app.editor
            point = offset(target.toPlainText(), region["start"], client.encoding)
        Text(target).select(point, point)
        target.ensureCursorVisible(); target.setFocus()

    def _synchronize_documents(self, client):
        # Keep unsaved sibling Python files current before navigation requests.
        for uri, previous in list(self.documents.items()):
            if uri not in client.documents or previous.base or not isValid(previous.widget):
                continue
            text = previous.widget.toPlainText()
            if text != previous.original:
                analysis = previous.text[:previous.prefix] + text
                client.sync(uri, previous.context.language, analysis)
                self.documents[uri] = replace(previous, original=text, text=analysis, end=len(text))

    def saved(self):
        if self.eligible(self.app.editor):
            snapshot = self.snapshot(self.app.editor)
            if snapshot:
                for client in self.clients.values():
                    if snapshot.uri in client.documents:
                        client.sync(snapshot.uri, snapshot.context.language, snapshot.text)
                        client.notify("textDocument/didSave", {"textDocument": {"uri": snapshot.uri}})

    def restart(self):
        self.dismiss()
        for client in self.clients.values():
            client.stop()
        self.clients.clear(); self.documents.clear()

    def release(self, widget):
        if self.active and self.active.widget is widget:
            self.dismiss()
        for uri, snapshot in list(self.documents.items()):
            if snapshot.widget is widget:
                self.documents.pop(uri)
                for client in self.clients.values():
                    if uri in client.documents:
                        client.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
                        client.documents.pop(uri)

    def release_directory(self, path):
        """Close analysis documents and server cwds affected by a file move."""
        path = Path(path).absolute()
        if self.active and self.active.context.path and self.active.context.path.is_relative_to(path):
            self.dismiss()
        for snapshot in list(self.documents.values()):
            if snapshot.context.path and snapshot.context.path.is_relative_to(path):
                self.release(snapshot.widget)
        for key, client in list(self.clients.items()):
            if client.root.absolute().is_relative_to(path):
                for uri in client.documents:
                    self.documents.pop(uri, None)
                client.stop()
                self.clients.pop(key)

    def stop(self):
        self.closed = True
        self.timer.stop()
        self.restart()
