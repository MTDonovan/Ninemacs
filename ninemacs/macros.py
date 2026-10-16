"""Session keyboard macros replayed through the normal editing dispatcher."""
from dataclasses import dataclass
import traceback

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QInputMethodEvent, QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QLineEdit
from shiboken6 import isValid

from .editing import Text


@dataclass(frozen=True)
class Key:
    kind: object
    key: int
    modifiers: object
    text: str
    repeat: bool
    count: int

    def event(self):
        return QKeyEvent(self.kind, self.key, self.modifiers, self.text, self.repeat, self.count)


@dataclass(frozen=True)
class Commit:
    text: str
    start: int
    length: int

    def event(self):
        event = QInputMethodEvent()
        event.setCommitString(self.text, self.start, self.length)
        return event


@dataclass(frozen=True)
class Counter:
    pass


class KeyboardMacros(QObject):
    controls = {"kmacro-start-macro", "kmacro-start-macro-or-insert-counter",
                "kmacro-end-macro", "kmacro-end-or-call-macro",
                "kmacro-end-and-call-macro", "call-last-kbd-macro"}

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.recording = self.playing = self.repeat_ready = False
        self.last = ()
        self.pending = []
        self.counter = 0
        self.prefix_index = self.palette_index = None
        self.key_index = 0
        self.seen_event = None
        self.sent_events = []
        self.edit_blocks = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.step)

    def status(self):
        return "REC" if self.recording else "MACRO" if self.playing else ""

    def command(self, name):
        if self.recording:
            if name == "command-palette":
                self.palette_index = self.key_index
            elif name not in self.controls:
                self.palette_index = None

    def restore_focus(self):
        origin = self.app.editing.command_widget
        if origin is not None and isValid(origin) and self.app.editing.owns(origin):
            origin.window().activateWindow()
            origin.setFocus()
        elif QApplication.focusWidget() is None or QApplication.focusWidget().window() is self.app:
            self.app.activateWindow()
            self.app.focus_content()

    def start(self):
        if self.playing or self.recording:
            self.app.message("A keyboard macro is already active")
            return
        self.recording = True
        self.pending = []
        self.saved_counter = self.counter
        self.counter = 0
        self.prefix_index = self.palette_index = None
        self.repeat_ready = False
        self.restore_focus()
        self.app.update_status()
        self.app.message("Defining keyboard macro — F4 or C-x ) to finish; C-g to cancel")

    def start_or_counter(self):
        if self.recording:
            self.pending.append(Counter())
            self.insert_counter()
        else:
            self.start()

    def insert_counter(self):
        widget = QApplication.focusWidget()
        if not self.app.editing.eligible(widget) or widget.isReadOnly():
            self.cancel("Keyboard macro stopped: counter needs a writable text field")
            return
        source = Text(widget)
        source.replace(*source.selection, str(self.counter))
        self.counter += 1
        self.app.editing.marks.pop(widget, None)

    def end(self):
        if not self.recording:
            self.app.message("No keyboard macro is being defined")
            return
        if self.palette_index is not None:
            del self.pending[self.palette_index:]
        self.recording = False
        self.prefix_index = self.palette_index = None
        if self.pending:
            self.last = tuple(self.pending)
        else:
            self.counter = self.saved_counter
        self.pending = []
        self.restore_focus()
        self.app.update_status()
        self.app.message("Keyboard macro defined" if self.last else "No keys recorded")

    def end_or_call(self):
        self.end() if self.recording else self.play()

    def end_and_call(self):
        if self.recording:
            self.end()
        self.play(repeat=True)

    def play(self, *, repeat=False):
        if self.recording or self.playing:
            self.app.message("Finish the active macro before playing another")
            return
        if not self.last:
            self.app.message("No keyboard macro has been defined")
            return
        self.restore_focus()
        self.playback = tuple(self.last)
        self.app.editing.last_kill = self.app.editing.yank = None
        # Undo inside a macro must operate on completed edit blocks.
        self.group_undo = not any(isinstance(key, Key) and
            (key.event().matches(QKeySequence.StandardKey.Undo) or
             key.event().matches(QKeySequence.StandardKey.Redo) or
             QKeySequence(key.key | key.modifiers.value).toString() in ("Ctrl+/", "Ctrl+_"))
            for key in self.playback)
        self.playing = True
        self.repeat_ready = False
        self.repeat_after = repeat
        self.index = 0
        self.focus_waits = 0
        self.app.editing.prefix = self.app.editing.prefix_widget = None
        self.app.update_status()
        self.timer.start(0)

    def finish_blocks(self):
        blocks, self.edit_blocks = self.edit_blocks, {}
        for widget, cursor in blocks.values():
            if isValid(widget) and not cursor.isNull():
                cursor.endEditBlock()

    def focus_target(self):
        # A just-opened modal/popup can own input before QApplication's global
        # focus pointer catches up. Never send its first key to the editor behind it.
        window = QApplication.activePopupWidget() or QApplication.activeModalWidget()
        if window is not None:
            if not self.app.editing.owns(window):
                return None
            if window.property("ninemacsCommandPalette"):
                return window.query
            return window.focusWidget() or window
        return QApplication.focusWidget()

    def cancel(self, message="Keyboard macro canceled"):
        self.timer.stop()
        if self.recording:
            self.counter = self.saved_counter
        self.recording = self.playing = self.repeat_ready = False
        self.pending = []
        self.prefix_index = self.palette_index = None
        self.app.editing.prefix = self.app.editing.prefix_widget = None
        self.finish_blocks()
        self.app.update_status()
        if message:
            self.app.message(message)

    def step(self):
        if not self.playing:
            return
        if self.index == len(self.playback):
            self.playing = False
            self.finish_blocks()
            self.repeat_ready = self.repeat_after
            self.app.update_status()
            self.app.message("Keyboard macro executed" + (" — e repeats" if self.repeat_ready else ""))
            return
        widget = self.focus_target()
        if widget is None or not self.app.editing.owns(widget):
            self.focus_waits += 1
            if self.focus_waits < 500:
                self.timer.start(2)
            else:
                self.cancel("Keyboard macro stopped: no active Ninemacs field")
            return
        self.focus_waits = 0
        if (self.group_undo and self.app.editing.eligible(widget) and
                not isinstance(widget, QLineEdit) and not widget.isReadOnly()):
            document = widget.document()
            if document not in self.edit_blocks:
                cursor = widget.textCursor()
                cursor.beginEditBlock()
                self.edit_blocks[document] = (widget, cursor)
        if self.app.editing.eligible(widget):
            # Open undo blocks can keep a document revision unchanged across
            # several keystrokes; rendering must not reuse old indentation.
            widget._indent_guide_cache = None
        key = self.playback[self.index]
        self.index += 1
        # Queue before dispatch: a key can open a modal dialog's nested event
        # loop, where subsequent recorded keys must still be delivered.
        self.timer.start(1)
        try:
            if isinstance(key, Counter):
                self.insert_counter()
                return
            event = key.event()
            self.sent_events.append(event)
            try:
                QApplication.sendEvent(widget, event)
            finally:
                self.sent_events.remove(event)
            if isinstance(key, Key) and key.kind == QEvent.Type.KeyPress and isValid(widget):
                release = QKeyEvent(QEvent.Type.KeyRelease, key.key, key.modifiers, key.text)
                self.sent_events.append(release)
                try:
                    QApplication.sendEvent(widget, release)
                finally:
                    self.sent_events.remove(release)
        except Exception:
            details = traceback.format_exc()
            self.cancel("Keyboard macro stopped after an editing error")
            self.app.error("Keyboard macro failed", details)

    def filter_event(self, widget, event):
        kind = event.type()
        if kind == QEvent.Type.ApplicationDeactivate and self.playing:
            self.cancel("Keyboard macro interrupted")
            return False
        if not self.app.editing.owns(widget):
            return False
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease,
                        QEvent.Type.ShortcutOverride, QEvent.Type.InputMethod):
            return False
        if kind == QEvent.Type.InputMethod:
            if self.playing and not any(event is sent for sent in self.sent_events):
                self.cancel("Keyboard macro interrupted")
            if self.recording and (event.commitString() or event.replacementLength()) and self.app.editing.eligible(widget):
                self.pending.append(Commit(event.commitString(), event.replacementStart(), event.replacementLength()))
            return False
        if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            if (kind == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_Control and
                    self.recording and self.app.buffers.switcher.active):
                self.pending.append(Key(kind, event.key(), event.modifiers(), "", False, 1))
            return False
        if kind == QEvent.Type.KeyRelease:
            return False
        key = self.app.editing.binding_key(event)
        sequence = self.app.editing.prefix + ", " + key if self.app.editing.prefix else key
        command = self.app.bindings.get(sequence)
        control = (command in self.controls and
                   getattr(self.app, "base_commands", {}).get(command) is self.app.commands.items.get(command))
        repeating = self.repeat_ready and key == "E" and "E" not in self.app.bindings
        if kind == QEvent.Type.ShortcutOverride:
            if control or repeating or self.playing and key == "Ctrl+G":
                event.accept()
                return True
            return False
        if not control and widget is not self.focus_target():
            return False
        # Qt can propagate the same ignored key from a child to its parent.
        if event is self.seen_event:
            return False
        self.seen_event = event
        synthetic = any(event is sent for sent in self.sent_events)
        if self.playing and not synthetic:
            self.cancel("Keyboard macro interrupted")
            if key == "Ctrl+G":
                if self.app.editing.eligible(widget):
                    self.app.editing.cancel(widget)
                return True
        if self.palette_index is not None and not widget.window().property("ninemacsCommandPalette"):
            self.palette_index = None
        if repeating:
            self.repeat_ready = False
            self.play(repeat=True)
            return True
        self.repeat_ready = False
        if control:
            self.app.editor.reset_list_indent_cycle()
            self.app.editing.recenter_state = None
            self.app.editing.last_kill = self.app.editing.yank = None
            if self.recording and self.app.editing.prefix and self.prefix_index is not None:
                del self.pending[self.prefix_index:]
            self.app.editing.prefix = self.app.editing.prefix_widget = None
            self.app.execute(command)
            return True
        if self.recording and key == "Ctrl+G":
            self.cancel()
            return False
        if self.recording:
            self.key_index = self.prefix_index if self.app.editing.prefix and self.prefix_index is not None else len(self.pending)
            if not self.app.editing.prefix:
                self.prefix_index = len(self.pending) if key == "Ctrl+X" or any(
                    name.startswith(key + ", ") for name in self.app.bindings) else None
            self.pending.append(Key(kind, event.key(), event.modifiers(), event.text(), event.isAutoRepeat(), event.count()))
        return False
