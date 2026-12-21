"""Shared, user-replaceable Emacs editing for every Qt text field in the app.

Qt uses UTF-16 cursor positions. Public helpers use Python character positions.
Search, pairing, and kill/yank never round-trip a rich text/Org parse tree.
"""
import re
import weakref
from contextlib import contextmanager
from PySide6.QtCore import QObject, QEvent, QPoint, Qt
from PySide6.QtGui import QTextCursor, QKeySequence
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QTextEdit, QLineEdit, QFrame, QHBoxLayout, QVBoxLayout, QLabel
from shiboken6 import isValid
from .text_index import text_index


def utf16(text, offset):
    return len(text[:offset].encode("utf-16-le")) // 2


def characters(text, offset):
    return len(text.encode("utf-16-le")[:offset * 2].decode("utf-16-le", errors="ignore"))


class Text:
    def __init__(self, widget):
        self.widget = widget
        self.single = isinstance(widget, QLineEdit)

    @property
    def value(self):
        return self.widget.text() if self.single else text_index(self.widget).text

    @property
    def position(self):
        offset = self.widget.cursorPosition() if self.single else self.widget.textCursor().position()
        return characters(self.value, offset) if self.single else text_index(self.widget).characters(offset)

    @property
    def anchor(self):
        if not self.single:
            return text_index(self.widget).characters(self.widget.textCursor().anchor())
        start = self.widget.selectionStart()
        if start < 0:
            return self.position
        start = characters(self.value, start)
        end = start + len(self.widget.selectedText())
        return end if self.position == start else start

    @property
    def selection(self):
        return tuple(sorted((self.position, self.anchor)))

    def select(self, anchor, position):
        text = self.value
        anchor, position = max(0, min(len(text), anchor)), max(0, min(len(text), position))
        if self.single:
            a, b = utf16(text, anchor), utf16(text, position)
        else:
            index = text_index(self.widget)
            a, b = index.utf16(anchor), index.utf16(position)
        if self.single:
            if a == b:
                self.widget.setCursorPosition(b)
            else:
                self.widget.setSelection(a, b - a)
        else:
            cursor = self.widget.textCursor()
            cursor.setPosition(a)
            cursor.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            self.widget.setTextCursor(cursor)
            self.widget.ensureCursorVisible()

    def replace(self, start, end, value, position=None, anchor=None):
        if self.widget.isReadOnly():
            return
        self.select(start, end)
        if self.single:
            self.widget.insert(value)
        else:
            cursor = self.widget.textCursor()
            cursor.beginEditBlock()
            cursor.insertText(value)
            cursor.endEditBlock()
            self.widget.setTextCursor(cursor)
        pos = start + len(value) if position is None else position
        self.select(pos if anchor is None else anchor, pos)


def word_boundary(text, pos, direction):
    is_word = lambda c: c.isalnum() or c == "_"
    if direction > 0:
        while pos < len(text) and not is_word(text[pos]):
            pos += 1
        while pos < len(text) and is_word(text[pos]):
            pos += 1
    else:
        while pos > 0 and not is_word(text[pos - 1]):
            pos -= 1
        while pos > 0 and is_word(text[pos - 1]):
            pos -= 1
    return pos


class Isearch:
    def __init__(self, editing, widget, direction):
        self.editing, self.widget, self.direction = editing, widget, direction
        source = Text(widget)
        self.original = (source.anchor, source.position)
        self.origin = source.position
        self.match = None
        self.finished = False
        app = editing.app
        # Like Emacs isearch: open only the folds hiding the current match,
        # close them again when it moves on, and restore all of them on C-g.
        self.folds = app.fold_state() if widget is app.editor else None
        self.bar = QFrame(widget.window())
        self.bar.setObjectName("isearch")
        layout = QVBoxLayout(self.bar)
        layout.setContentsMargins(12, 9, 12, 9)
        row = QHBoxLayout()
        self.label = QLabel()
        self.query = QLineEdit()
        self.query.setProperty("orgmachine_no_pairs", True)
        self.query.setPlaceholderText("Type to search this text field")
        self.result = QLabel()
        row.addWidget(self.label)
        row.addWidget(self.query, 1)
        row.addWidget(self.result)
        layout.addLayout(row)
        help_label = QLabel("C-s next · C-r previous · Enter finish · C-g cancel")
        help_label.setObjectName("eyebrow")
        layout.addWidget(help_label)
        self.query.textChanged.connect(self.update)
        self.place()
        self.bar.show()
        self.bar.raise_()
        self.query.setFocus()
        self.update()

    def place(self):
        window = self.bar.parentWidget()
        width = max(240, min(1000, window.width() - 32))
        height = self.bar.sizeHint().height()
        self.bar.setGeometry((window.width() - width) // 2, max(0, window.height() - height - 28), width, height)

    def reveal(self):
        """Scroll a match out from under the search box.

        ensureCursorVisible only keeps the match inside the viewport, and the
        box floats over its bottom. Centre the match in the space above it.
        """
        widget = self.widget
        if isinstance(widget, QLineEdit) or not self.bar.isVisible():
            return
        window = self.bar.parentWidget()
        rect = widget.cursorRect()
        top = widget.viewport().mapTo(window, rect.topLeft()).y()
        bottom = top + rect.height()
        limit = self.bar.geometry().top() - 12
        if bottom <= limit:
            return
        visible_top = widget.viewport().mapTo(window, QPoint(0, 0)).y()
        target = visible_top + max(0, (limit - visible_top - rect.height()) // 2)
        pixels = top - target
        scrollbar = widget.verticalScrollBar()
        if isinstance(widget, QPlainTextEdit):
            # QPlainTextEdit scrolls by lines, not pixels.
            line = max(1, widget.fontMetrics().lineSpacing())
            scrollbar.setValue(scrollbar.value() + -(-pixels // line))
        else:
            scrollbar.setValue(scrollbar.value() + pixels)

    def matches(self):
        query = self.query.text()
        if not query:
            return []
        flags = 0 if any(c.isupper() for c in query) else re.IGNORECASE
        return [(m.start(), m.end()) for m in re.finditer(re.escape(query), Text(self.widget).value, flags)]

    def update(self):
        if self.finished:
            return
        self.label.setText("I-search:" if self.direction > 0 else "I-search backward:")
        matches = self.matches()
        if not self.query.text():
            self.match = None
            self.show_folds()
            Text(self.widget).select(*self.original)
            self.result.setText("")
            return
        candidates = [m for m in matches if m[0] >= self.origin] if self.direction > 0 else [m for m in matches if m[1] <= self.origin]
        self.choose(candidates[0] if self.direction > 0 and candidates else candidates[-1] if candidates else None, matches)

    def choose(self, match, matches, wrapped=False):
        if match is None:
            self.match = None
            self.result.setText("Failing search")
            self.result.setProperty("failed", True)
            return
        self.match = match
        self.show_folds(match)
        Text(self.widget).select(*match)
        self.reveal()
        self.result.setProperty("failed", False)
        self.result.setText(f"{'Wrapped · ' if wrapped else ''}{matches.index(match) + 1}/{len(matches)}")

    def show_folds(self, match=None):
        if self.folds is None or not isValid(self.widget) or self.widget is not self.editing.app.editor:
            return
        app = self.editing.app
        state = self.folds
        if match is not None:
            index = text_index(self.widget)
            document = self.widget.document()
            rows = {document.findBlock(index.utf16(offset)).blockNumber() for offset in match}
            state = app.revealing(state, *rows)
        app.set_fold_state(state)

    def repeat(self, direction):
        self.direction = direction
        self.label.setText("I-search:" if direction > 0 else "I-search backward:")
        if not self.query.text():
            if self.editing.last_search:
                self.query.setText(self.editing.last_search)
            return
        matches = self.matches()
        if not matches:
            self.choose(None, matches)
            return
        at = self.match[1 if direction > 0 else 0] if self.match else self.origin
        candidates = [m for m in matches if m[0] >= at] if direction > 0 else [m for m in matches if m[1] <= at]
        match = (candidates[0] if direction > 0 else candidates[-1]) if candidates else (matches[0] if direction > 0 else matches[-1])
        self.choose(match, matches, wrapped=not candidates)
        self.origin = match[0] if direction > 0 else match[1]

    def finish(self, cancel=False, focus=True):
        if self.finished:
            return
        self.finished = True
        macros = getattr(self.editing.app, "macros", None)
        if macros and macros.playing and not cancel and self.query.text() and self.match is None:
            macros.cancel("Keyboard macro stopped: search failed")
        if self.query.text():
            self.editing.last_search = self.query.text()
        if isValid(self.widget):
            source = Text(self.widget)
            if cancel:
                self.show_folds()
                source.select(*self.original)
            elif self.match:
                point = self.match[1 if self.direction > 0 else 0]
                source.select(point, point)
            else:
                source.select(source.position, source.position)
            if focus:
                self.widget.setFocus()
        self.editing.search = None
        self.bar.hide()
        self.bar.deleteLater()


class Editing(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.marks = weakref.WeakKeyDictionary()
        # Active-region flags and saved marks have different lifetimes. A Qt
        # cursor keeps a saved multiline mark attached to the text across edits.
        self.mark_positions = weakref.WeakKeyDictionary()
        self.marked_lines = weakref.WeakSet()
        self.command_widget = None
        self.kill_ring = []
        self.last_kill = None
        self.yank = None
        self.prefix = None
        self.prefix_widget = None
        self.search = None
        self.last_search = ""
        self.recenter_state = None
        self.pairs = {"(":")", "[":"]", "{":"}", '"':'"', "'":"'", "`":"`"}
        self.keymap = {
            "Ctrl+B":lambda w:self.move(w, QTextCursor.MoveOperation.PreviousCharacter),
            "Ctrl+F":lambda w:self.move(w, QTextCursor.MoveOperation.NextCharacter),
            "Ctrl+P":lambda w:self.move(w, QTextCursor.MoveOperation.Up),
            "Ctrl+N":lambda w:self.move(w, QTextCursor.MoveOperation.Down),
            "Ctrl+A":lambda w:self.move(w, QTextCursor.MoveOperation.StartOfBlock),
            "Ctrl+E":lambda w:self.move(w, QTextCursor.MoveOperation.EndOfBlock),
            "Alt+B":lambda w:self.word(w, -1),
            "Alt+F":lambda w:self.word(w, 1),
            "Ctrl+V":lambda w:self.page(w, 1),
            "Alt+V":lambda w:self.page(w, -1),
            "Alt+<":lambda w:self.move(w, QTextCursor.MoveOperation.Start),
            "Alt+>":lambda w:self.move(w, QTextCursor.MoveOperation.End),
            "Alt+Shift+<":lambda w:self.move(w, QTextCursor.MoveOperation.Start),
            "Alt+Shift+>":lambda w:self.move(w, QTextCursor.MoveOperation.End),
            "Ctrl+Space":self.mark,
            "Ctrl+G":self.cancel,
            "Ctrl+S":lambda w:self.start_search(w, 1),
            "Ctrl+R":lambda w:self.start_search(w, -1),
            "Alt+D":lambda w:self.kill_word(w, 1),
            "Alt+Backspace":lambda w:self.kill_word(w, -1),
            "Ctrl+K":self.kill_line,
            "Alt+Q":lambda w:self.org_command(w, "org-fill-paragraph"),
            "Alt+;":self.comment,
            "Alt+Return":lambda w:self.org_command(w, "org-meta-return"),
            "Alt+Enter":lambda w:self.org_command(w, "org-meta-return"),
            "Alt+Shift+Return":lambda w:self.org_command(w, "org-insert-todo-heading"),
            "Alt+Shift+Enter":lambda w:self.org_command(w, "org-insert-todo-heading"),
            "Alt+K":self.kill_sentence,
            "Alt+Shift+K":self.kill_sentence,
            "Ctrl+L":self.recenter,
            "Alt+{":lambda w:self.element(w, -1),
            "Alt+}":lambda w:self.element(w, 1),
            "Alt+Shift+{":lambda w:self.element(w, -1),
            "Alt+Shift+}":lambda w:self.element(w, 1),
            "Ctrl+W":self.kill_region,
            "Alt+W":self.copy_region,
            "Ctrl+Y":self.yank_text,
            "Alt+Y":self.yank_pop,
            "Ctrl+D":self.delete_forward,
            "Ctrl+H":lambda w:self.delete(w, -1),
            "Ctrl+O":self.open_line,
            "Ctrl+J":self.newline,
            "Ctrl+T":self.transpose,
            "Alt+U":lambda w:self.case_word(w, "upper"),
            "Alt+L":lambda w:self.case_word(w, "lower"),
            "Alt+C":lambda w:self.case_word(w, "capitalize"),
            "Ctrl+/":self.undo,
            "Ctrl+_":self.undo,
            "Ctrl+Z":lambda w:self.app.execute("window-minimize"),
        }
        QApplication.instance().installEventFilter(self)

    def owns(self, widget):
        # Native dialogs can destroy their children while Python still holds
        # wrappers for them. Check each ancestor before calling Qt methods.
        while widget is not None and isValid(widget):
            if widget is self.app:
                return True
            widget = widget.parent()
        return False

    def eligible(self, widget):
        return isinstance(widget, (QPlainTextEdit, QTextEdit, QLineEdit)) and self.owns(widget)

    def target_widget(self):
        """The command's original text field, otherwise the currently focused one."""
        widget = self.command_widget if self.command_widget is not None else QApplication.focusWidget()
        return widget if self.eligible(widget) and widget.isVisible() else None

    @contextmanager
    def command_target(self, widget=None):
        """Keep an invocation's target stable through prompts and nested commands."""
        previous = self.command_widget
        self.command_widget = widget if widget is not None else (
            previous if previous is not None else QApplication.focusWidget())
        try:
            yield
        finally:
            self.command_widget = previous

    def binding_key(self, event):
        key = QKeySequence(event.keyCombination()).toString()
        # Shifted punctuation can arrive as Shift+( or Shift+9, depending on
        # the keyboard layout. Explicit raw bindings still take precedence.
        if (self.prefix and event.text() in ("(", ")") and
                not event.modifiers() & (Qt.KeyboardModifier.ControlModifier |
                                        Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier) and
                self.prefix + ", " + key not in self.app.bindings and
                self.prefix + ", " + event.text() in self.app.bindings):
            return event.text()
        return key

    def undo(self, widget):
        if not widget.isReadOnly():
            widget.undo()

    def redo(self, widget):
        if not widget.isReadOnly():
            widget.redo()

    def copy_region(self, widget):
        self.kill_region(widget, copy=True)

    def delete_forward(self, widget):
        self.delete(widget, 1)

    def select_all(self, widget):
        Text(widget).select(0, len(Text(widget).value))
        self.marks[widget] = True
        self.remember_mark(widget, 0)

    def context_shortcut(self, widget, name):
        """Describe a known active binding without registering extra shortcuts.

        Config callbacks are arbitrary Python: do not execute or guess at them.
        Named editing methods can safely be recognized after config remapping.
        """
        methods = {
            "edit-undo": self.undo, "edit-redo": self.redo,
            "edit-cut": self.kill_region, "edit-copy": self.copy_region,
            "edit-paste": self.yank_text, "edit-delete": self.delete_forward,
            "select-all": self.select_all,
        }

        def intercepted(key):
            return (key in self.app.bindings or key == "Ctrl+X" or
                    any(binding.startswith(key + ", ") for binding in self.app.bindings))

        for key, callback in self.keymap.items():
            if callback == methods[name] and not intercepted(key):
                return key
        if name == "select-all" and not intercepted("Ctrl+X, H") and "Ctrl+X" not in self.app.bindings:
            return "Ctrl+X, H"
        # These aliases are handled by Qt after Ninemacs's key dispatcher.
        standard = {
            "edit-undo": QKeySequence.StandardKey.Undo,
            "edit-redo": QKeySequence.StandardKey.Redo,
            "edit-cut": QKeySequence.StandardKey.Cut,
            "edit-copy": QKeySequence.StandardKey.Copy,
            "edit-paste": QKeySequence.StandardKey.Paste,
            "edit-delete": QKeySequence.StandardKey.Delete,
            "select-all": QKeySequence.StandardKey.SelectAll,
        }
        keys = [key.toString() for key in QKeySequence.keyBindings(standard[name])]
        if name == "edit-redo" and "Ctrl+Shift+Z" in keys:
            keys.insert(0, "Ctrl+Shift+Z")
        return next((key for key in keys if key not in self.keymap and not intercepted(key)), "")

    def context_menu(self, widget, position=None):
        """Build an editor menu at a position in viewport coordinates."""
        # Keep Qt's contextual actions (notably Copy Link Location in Read),
        # availability checks, translations, and platform-specific icons.
        viewport_position = position
        if isinstance(widget, QLineEdit) or position is None:
            menu = widget.createStandardContextMenu()
        else:
            if isinstance(widget, QTextEdit):
                # QTextEdit expects document coordinates, unlike cursorRect /
                # context-menu events. Preserve the clicked link after scrolling.
                position = position + QPoint(widget.horizontalScrollBar().value(),
                                             widget.verticalScrollBar().value())
            menu = widget.createStandardContextMenu(position)
        menu.setObjectName("textContextMenu")
        extend = getattr(widget, "extend_context_menu", None)
        if extend is not None and viewport_position is not None:
            # Widgets add their own entries, such as Read's heading State menu.
            extend(menu, viewport_position)
        callbacks = {
            "edit-undo": self.undo, "edit-redo": self.redo,
            "edit-cut": self.kill_region, "edit-copy": self.copy_region,
            "edit-paste": self.yank_text, "edit-delete": self.delete_forward,
            "select-all": self.select_all,
        }
        for action in menu.actions():
            name = action.objectName()
            if name not in callbacks:
                continue
            label = action.text().split("\t", 1)[0]
            shortcut = self.context_shortcut(widget, name)
            action.setText(label + ("\t" + shortcut if shortcut else ""))
            action.triggered.disconnect()
            action.triggered.connect(lambda checked=False, callback=callbacks[name]: callback(widget))
            if name == "edit-paste" and not widget.isReadOnly() and self.kill_ring:
                action.setEnabled(True)
        return menu

    def eventFilter(self, widget, event):
        # Modal dialog teardown can leave a late delivery targeting a deleted
        # C++ object. Consume it before any dispatcher touches the wrapper.
        if not isValid(widget):
            return True
        macros = getattr(self.app, "macros", None)
        if macros and macros.filter_event(widget, event):
            menu = getattr(self.app, "_active_key_menu", None)
            if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_G
                    and event.modifiers() == Qt.ControlModifier):
                if menu is not None and isValid(menu) and menu.active:
                    menu.dismiss()
                if widget.window().property("ninemacsCommandPalette"):
                    widget.window().reject()
            return True
        menu = getattr(self.app, "_active_key_menu", None)
        if menu is not None and isValid(menu) and menu.filter_event(widget, event):
            return True
        intelligence = getattr(self.app, "intelligence", None)
        if intelligence and intelligence.filter_event(widget, event):
            return True
        if hasattr(self.app, "buffers") and self.app.buffers.switcher.filter_event(widget, event):
            return True
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            reset_cycle = getattr(widget, "reset_list_indent_cycle", None)
            if reset_cycle and (event.key() != Qt.Key.Key_Tab or
                                event.modifiers() != Qt.KeyboardModifier.NoModifier or
                                "Tab" in self.app.bindings or "Tab" in self.keymap):
                reset_cycle()
        if kind == QEvent.Type.ContextMenu:
            target = widget
            # Abstract scroll areas receive context-menu events on the viewport.
            parent = widget.parentWidget() if hasattr(widget, "parentWidget") else None
            if isinstance(parent, (QPlainTextEdit, QTextEdit)) and widget is parent.viewport():
                target = parent
            if self.eligible(target) and target.contextMenuPolicy() == Qt.ContextMenuPolicy.DefaultContextMenu:
                position = event.pos()
                if target is widget and isinstance(target, (QPlainTextEdit, QTextEdit)):
                    position = target.viewport().mapFrom(target, position)
                menu = self.context_menu(target, position)
                show = getattr(target, "show_menu", None)
                try:
                    if show is not None:
                        show(menu, event.globalPos())
                    else:
                        menu.exec(event.globalPos())
                finally:
                    menu.deleteLater()
                event.accept()
                return True
        if kind in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride, QEvent.Type.MouseButtonPress):
            if self.owns(widget) and self.app.structure_menu.filter_event(widget, event):
                return True
        if self.search:
            if kind == QEvent.Type.Resize and widget is self.search.bar.parentWidget():
                self.search.place()
            elif kind in (QEvent.Type.Close, QEvent.Type.Hide) and widget is self.search.widget.window():
                self.search.finish(focus=False)
            elif kind == QEvent.Type.MouseButtonPress and self.owns(widget):
                if widget is not self.search.bar and not self.search.bar.isAncestorOf(widget):
                    self.search.finish(focus=False)
        eligible = self.eligible(widget)
        if not eligible and not self.owns(widget):
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.FocusOut):
            self.app.editor.org_completion = None
            self.prefix = None
            self.prefix_widget = None
            self.recenter_state = None
            if kind == QEvent.Type.MouseButtonPress:
                self.marks.pop(widget, None)
                self.last_kill = self.yank = None
            return False
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            return False
        if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            return False
        key = self.binding_key(event)
        if key == "Ctrl+G" and widget.window().property("ninemacsCommandPalette"):
            event.accept()
            if kind == QEvent.Type.KeyPress:
                widget.window().reject()
            return True
        if kind == QEvent.Type.KeyPress and self.app.bindings.get(key) != "org-complete":
            self.app.editor.org_completion = None
        # Close prefixes must work on dialog buttons and other non-text controls.
        if not eligible and not (self.prefix is not None or key in ("Ctrl+X", "Ctrl+Z")):
            return False
        if kind == QEvent.Type.KeyPress and key != "Ctrl+L":
            self.recenter_state = None
        search_input = self.search and widget is self.search.query
        special_search = search_input and (key in ("Ctrl+S", "Ctrl+R", "Ctrl+G", "Esc", "Return", "Enter"))
        # Explicit app.bind single-key overrides take precedence over defaults.
        custom = key in self.app.bindings and "," not in key
        # Default heading jumps become paragraph jumps in other text editors.
        dialog_navigation = eligible and (widget is not self.app.editor or widget.editor_language != "org") and self.app.bindings.get(key) in ("org-next-heading", "org-previous-heading") and key in ("Ctrl+Down", "Ctrl+Up")
        region_indent = (isinstance(widget, (QPlainTextEdit, QTextEdit)) and eligible
                         and key in ("Alt+Left", "Alt+Right") and widget.textCursor().hasSelection())
        prefix_start = key == "Ctrl+X" or any(name.startswith(key + ", ") for name in self.app.bindings)
        handled = special_search or dialog_navigation or region_indent or custom or self.prefix is not None or (not custom and ((eligible or key == "Ctrl+Z") and key in self.keymap or prefix_start))
        if kind == QEvent.Type.ShortcutOverride:
            if handled:
                event.accept()
                return True
            return False
        if eligible:
            source = Text(widget)
            if self.marks.get(widget) or (widget.hasSelectedText() if source.single else widget.textCursor().hasSelection()):
                self.remember_mark(widget, source.anchor)
        if special_search:
            if key in ("Ctrl+S", "Ctrl+R"):
                self.search.repeat(1 if key == "Ctrl+S" else -1)
            else:
                self.search.finish(cancel=key == "Ctrl+G")
            return True
        if dialog_navigation:
            self.element(widget, 1 if key == "Ctrl+Down" else -1)
            return True
        if key == "Ctrl+Z" and not custom:
            self.keymap[key](widget)
            return True
        if self.prefix:
            prefix = self.prefix
            self.prefix = None
            self.prefix_widget = None
            if key == "Ctrl+G":
                self.app.message("Canceled")
                return True
            sequence = prefix + ", " + key
            command = self.app.bindings.get(sequence)
            if command:
                save = getattr(widget, "orgmachine_save", None)
                if not save:
                    save = getattr(widget.window(), "orgmachine_save", None)
                if command == "file-save" and save:
                    save()
                else:
                    self.app.execute(command, widget=widget)
            elif eligible and prefix == "Ctrl+X" and key == "H":
                self.select_all(widget)
            else:
                self.app.message("Undefined key: " + sequence)
            return True
        if not custom and prefix_start:
            self.last_kill = self.yank = None
            self.prefix, self.prefix_widget = key, widget
            self.app.message(key.replace("Ctrl+", "C-") + " …")
            return True
        if custom:
            self.app.execute(self.app.bindings[key], widget=widget)
            return True
        if eligible and not custom and key in self.keymap:
            if key not in ("Alt+D", "Alt+Backspace", "Ctrl+K", "Ctrl+W", "Alt+K", "Alt+Shift+K"):
                self.last_kill = None
            if key not in ("Ctrl+Y", "Alt+Y"):
                self.yank = None
            self.keymap[key](widget)
            return True
        if region_indent:
            self.last_kill = self.yank = None
            self.indent_region(widget, outdent=key == "Alt+Left")
            return True
        self.last_kill = self.yank = None
        if not eligible:
            return False
        # AltGr, input-method composition, paste, and shortcuts stay with Qt.
        modifiers = event.modifiers()
        if not modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
            if not widget.isReadOnly() and not widget.property("orgmachine_no_pairs"):
                if self.pair(widget, event):
                    return True
        self.marks.pop(widget, None)
        return False

    def move(self, widget, operation):
        callback = getattr(widget, "orgmachine_previous_line" if operation == QTextCursor.MoveOperation.Up else "orgmachine_next_line" if operation == QTextCursor.MoveOperation.Down else "", None)
        if callback:
            callback()
            return
        source = Text(widget)
        if source.single:
            mapping = {QTextCursor.MoveOperation.StartOfBlock:0, QTextCursor.MoveOperation.Start:0,
                       QTextCursor.MoveOperation.EndOfBlock:len(source.value), QTextCursor.MoveOperation.End:len(source.value),
                       QTextCursor.MoveOperation.PreviousCharacter:max(0, source.position-1),
                       QTextCursor.MoveOperation.NextCharacter:min(len(source.value), source.position+1)}
            target = mapping.get(operation, source.position)
            source.select(source.anchor if self.marks.get(widget) else target, target)
        else:
            cursor = widget.textCursor()
            folded_editor = widget is self.app.editor and widget.editor_language == "org"
            before = cursor.position()
            visual_navigation = cursor.visualNavigation()
            if folded_editor:
                cursor.setVisualNavigation(True)
            cursor.movePosition(operation, QTextCursor.MoveMode.KeepAnchor if self.marks.get(widget) else QTextCursor.MoveMode.MoveAnchor)
            if folded_editor:
                cursor = widget.visible_cursor(cursor, 1 if cursor.position() > before else -1)
                cursor.setVisualNavigation(visual_navigation)
            widget.setTextCursor(cursor)
            widget.ensureCursorVisible()

    def word(self, widget, direction):
        source = Text(widget)
        target = word_boundary(source.value, source.position, direction)
        if widget is self.app.editor and widget.editor_language == "org":
            cursor = widget.textCursor()
            cursor.setPosition(utf16(source.value, target))
            target = characters(source.value, widget.visible_cursor(cursor, direction).position())
        source.select(source.anchor if self.marks.get(widget) else target, target)

    def page(self, widget, direction):
        if isinstance(widget, QLineEdit):
            return
        count = max(1, widget.viewport().height() // max(1, widget.fontMetrics().lineSpacing()) - 2)
        for _ in range(count):
            self.move(widget, QTextCursor.MoveOperation.Down if direction > 0 else QTextCursor.MoveOperation.Up)

    def comment(self, widget):
        if not self.eligible(widget):
            return
        from .dialog_actions import toggle_comment
        if toggle_comment(widget):
            source = Text(widget)
            if source.anchor != source.position or self.marks.get(widget):
                self.remember_mark(widget, source.anchor)
            source.select(source.position, source.position)
            self.marks.pop(widget, None)

    def indent_region(self, widget, *, outdent=False):
        """Shift selected lines one configured level, retaining point and mark."""
        if (not self.eligible(widget) or isinstance(widget, QLineEdit)
                or widget.isReadOnly() or not widget.textCursor().hasSelection()):
            return False
        from .tabs import indent, replace_edits
        cursor = widget.textCursor()
        cursor.beginEditBlock()
        try:
            changed = indent(widget, outdent=outdent)
            # Indenting Org list lines can change their checkbox parentage.
            if changed and widget is self.app.editor and widget.editor_language == 'org':
                from .lists import statistics
                replace_edits(widget, statistics(Text(widget).value))
        finally:
            cursor.endEditBlock()
        return changed

    def org_command(self, widget, command):
        callback = getattr(widget, "orgmachine_meta_return", None)
        if command == "org-meta-return" and callback:
            callback()
            return
        if widget is self.app.editor and widget.editor_language == "org":
            self.app.execute(command)
        elif not isinstance(widget, QLineEdit):
            from .dialog_actions import fill_comment, continue_comment
            if command == "org-fill-paragraph":
                fill_comment(widget)
            elif command == "org-meta-return":
                continue_comment(widget)

    def element(self, widget, direction):
        if isinstance(widget, QLineEdit):
            return
        source = Text(widget)
        if widget is self.app.editor and widget.editor_language == "org":
            from .navigation import element_target
            self.app._ensure_org_parsed()
            target = element_target(self.app.root, source.position, direction, len(source.value))
            self.app.unfold_all()
        else:
            from .dialog_actions import paragraph_target
            target = paragraph_target(source.value, source.position, direction)
        source.select(source.anchor if self.marks.get(widget) else target, target)

    def recenter(self, widget):
        if isinstance(widget, QLineEdit):
            return
        state = self.recenter_state
        index = (state[1] + 1) % 3 if state and state[0] is widget else 0
        self.recenter_state = (widget, index)
        rect = widget.cursorRect()
        height = widget.viewport().height()
        targets = [height / 2, rect.height() / 2 + 2, height - rect.height() / 2 - 2]
        bar = widget.verticalScrollBar()
        for _ in range(4):
            delta = widget.cursorRect().center().y() - targets[index]
            units = max(1, widget.fontMetrics().lineSpacing()) if isinstance(widget, QPlainTextEdit) else 1
            step = round(delta / units)
            if not step:
                break
            before = bar.value()
            bar.setValue(before + step)
            if bar.value() == before:
                break
        widget.viewport().update()

    def remember_mark(self, widget, position):
        source = Text(widget)
        if source.single:
            self.mark_positions[widget] = (source.value, position)
            if widget not in self.marked_lines:
                reference = weakref.ref(widget)
                widget.textChanged.connect(lambda value: self.adjust_line_mark(reference(), value))
                self.marked_lines.add(widget)
        else:
            cursor = widget.textCursor()
            cursor.setPosition(utf16(source.value, position))
            cursor.setKeepPositionOnInsert(True)
            self.mark_positions[widget] = cursor

    def adjust_line_mark(self, widget, value):
        if widget is None:
            return
        saved = self.mark_positions.get(widget)
        if saved is None:
            return
        old, point = saved
        start = 0
        while start < min(len(old), len(value)) and old[start] == value[start]:
            start += 1
        end, new_end = len(old), len(value)
        while end > start and new_end > start and old[end - 1] == value[new_end - 1]:
            end -= 1
            new_end -= 1
        if point > end:
            point += new_end - end
        elif point > start:
            point = new_end
        self.mark_positions[widget] = (value, point)

    def clear_mark(self, widget):
        self.marks.pop(widget, None)
        self.mark_positions.pop(widget, None)

    def exchange_point_and_mark(self, widget=None):
        if widget is None:
            widget = self.command_widget if self.command_widget is not None else QApplication.focusWidget()
        if not self.eligible(widget):
            return
        source = Text(widget)
        point = source.position
        if source.anchor != point or self.marks.get(widget):
            mark = source.anchor
        else:
            saved = self.mark_positions.get(widget)
            if saved is None:
                self.app.message("No mark set in this editor")
                return
            mark = saved[1] if source.single else characters(source.value, saved.position())
        if widget is self.app.editor:
            self.app.unfold_all()
        self.remember_mark(widget, point)
        source.select(point, mark)
        self.marks[widget] = True
        self.app.message("Point and mark exchanged")

    def mark(self, widget):
        active = not self.marks.get(widget, False)
        source = Text(widget)
        self.remember_mark(widget, source.position if active else source.anchor)
        source.select(source.position, source.position)
        self.marks[widget] = active
        self.app.message("Mark set" if active else "Mark deactivated")

    def cancel(self, widget):
        source = Text(widget)
        if self.marks.get(widget) or source.anchor != source.position:
            self.remember_mark(widget, source.anchor)
        source.select(source.position, source.position)
        self.marks.pop(widget, None)
        self.prefix = None
        callback = getattr(widget, "orgmachine_cancel", None)
        if callback:
            callback()
        self.app.message("Quit")

    def start_search(self, widget, direction):
        if self.search:
            self.search.finish()
        self.marks.pop(widget, None)
        self.search = Isearch(self, widget, direction)

    def record_kill(self, widget, text, backwards=False, copy=False):
        if not text:
            return
        if self.last_kill is widget and self.kill_ring and not copy:
            self.kill_ring[0] = text + self.kill_ring[0] if backwards else self.kill_ring[0] + text
        else:
            self.kill_ring.insert(0, text)
            del self.kill_ring[30:]
        QApplication.clipboard().setText(self.kill_ring[0])
        self.last_kill = None if copy else widget
        self.marks.pop(widget, None)

    def kill(self, widget, start, end, backwards=False):
        if widget.isReadOnly():
            return
        source = Text(widget)
        self.record_kill(widget, source.value[start:end], backwards)
        source.replace(start, end, "")

    def kill_word(self, widget, direction):
        source = Text(widget)
        target = word_boundary(source.value, source.position, direction)
        self.kill(widget, min(source.position, target), max(source.position, target), direction < 0)

    def kill_line(self, widget):
        source = Text(widget)
        text = source.value
        end = text.find("\n", source.position)
        end = len(text) if end < 0 else end
        if not source.single:
            # Kill to the end of the visible line, as Emacs does: a folded
            # heading, list item or block takes its hidden body with it.
            block = widget.textCursor().block().next()
            while block.isValid() and not block.isVisible():
                following = text.find("\n", end + 1)
                end = len(text) if following < 0 else following
                block = block.next()
        if end == source.position and end < len(text):
            end += 1
        self.kill(widget, source.position, end)

    def kill_sentence(self, widget):
        if widget.isReadOnly():
            return
        source = Text(widget)
        start = source.position
        rest = source.value[start:]
        if not rest:
            return
        # Treat punctuation plus closing quotes/brackets as a sentence ending.
        sentence = re.search(r"[.!?]+[\"'”’)\]}]*(?=\s|$)", rest)
        paragraph = re.search(r"\n[ \t]*\n", rest)
        ends = [len(rest)]
        if sentence:
            ends.append(sentence.end())
        if paragraph:
            ends.append(paragraph.start())
        end = min(ends)
        # At a blank paragraph boundary, advance through it on the next kill.
        if end == 0 and paragraph:
            end = paragraph.end()
        self.kill(widget, start, start + end)

    def kill_region(self, widget, copy=False):
        source = Text(widget)
        a, b = source.selection
        if copy:
            self.record_kill(widget, source.value[a:b], copy=True)
            source.select(source.position, source.position)
        else:
            self.kill(widget, a, b)

    def yank_text(self, widget):
        if widget.isReadOnly():
            return
        clipboard = QApplication.clipboard().text()
        if clipboard and (not self.kill_ring or clipboard != self.kill_ring[0]):
            self.kill_ring.insert(0, clipboard)
            del self.kill_ring[30:]
        if not self.kill_ring:
            return
        source = Text(widget)
        a,b = source.selection
        source.replace(a,b,self.kill_ring[0])
        self.yank = (widget, a, a + len(self.kill_ring[0]), 0)
        self.marks.pop(widget, None)

    def yank_pop(self, widget):
        if self.yank and self.yank[0] is widget and self.kill_ring:
            _, a, b, index = self.yank
            index = (index + 1) % len(self.kill_ring)
            Text(widget).replace(a,b,self.kill_ring[index])
            self.yank = (widget, a, a + len(self.kill_ring[index]), index)

    def delete(self, widget, direction):
        source = Text(widget)
        a,b = source.selection
        if a == b:
            if direction < 0 and 0 < a < len(source.value) and self.pairs.get(source.value[a-1]) == source.value[a]:
                a,b = a-1,b+1
            else:
                a,b = (max(0,a-1),b) if direction < 0 else (a,min(len(source.value),b+1))
        source.replace(a,b,"")
        self.marks.pop(widget, None)

    def open_line(self, widget):
        if not isinstance(widget, QLineEdit):
            source = Text(widget)
            a,b = source.selection
            source.replace(a,b,"\n",position=a)
            self.marks.pop(widget, None)

    def newline(self, widget):
        if not isinstance(widget, QLineEdit):
            from .tabs import newline
            newline(widget)
            self.marks.pop(widget, None)

    def transpose(self, widget):
        source = Text(widget)
        pos = source.position
        if pos >= len(source.value) or (pos < len(source.value) and source.value[pos] == "\n"):
            pos -= 1
        if pos > 0 and "\n" not in source.value[pos-1:pos+1]:
            source.replace(pos-1,pos+1,source.value[pos] + source.value[pos-1])

    def case_word(self, widget, method):
        source = Text(widget)
        start = source.position
        while start < len(source.value) and not (source.value[start].isalnum() or source.value[start] == "_"):
            start += 1
        end = word_boundary(source.value,start,1)
        source.replace(start,end,getattr(source.value[start:end],method)())

    def pair(self, widget, event):
        key = event.text()
        if (event.key() != Qt.Key.Key_Backspace and key not in self.pairs
                and key not in self.pairs.values()
                and not (widget is self.app.editor and widget.editor_language == "org"
                         and key in "~=/*+" and widget.textCursor().hasSelection())):
            return False
        source = Text(widget)
        a,b = source.selection
        pos, text = source.position, source.value
        key = event.text()
        if event.key() == Qt.Key.Key_Backspace and a == b and 0 < pos < len(text):
            if self.pairs.get(text[pos-1]) == text[pos]:
                source.replace(pos-1,pos+1,"")
                self.marks.pop(widget, None)
                return True
        if len(key) != 1:
            return False
        # Org emphasis is selection-only: ordinary stars, paths and operators
        # must remain literal, including in the configuration editors.
        if widget is self.app.editor and widget.editor_language == "org" and a != b and key in "~=/*+":
            anchor, position = source.anchor + 1, pos + 1
            source.replace(a, b, key + text[a:b] + key,
                           position=position, anchor=anchor)
            self.marks.pop(widget, None)
            return True
        before, after = text[pos-1:pos], text[pos:pos+1]
        backslashes = 0
        while pos > backslashes and text[pos - backslashes - 1] == "\\":
            backslashes += 1
        escaped = bool(backslashes % 2)
        if a == b and key in self.pairs.values() and after == key and not escaped:
            source.select(pos+1,pos+1)
            self.marks.pop(widget, None)
            return True
        if key not in self.pairs or escaped:
            return False
        if key == "'" and a == b and before and (before.isalnum() or before == "_"):
            return False
        if a == b and after and (after.isalnum() or after == "_"):
            return False
        selected = text[a:b]
        source.replace(a,b,key + selected + self.pairs[key],position=a+1+len(selected),anchor=a+1 if selected else None)
        self.marks.pop(widget, None)
        return True
