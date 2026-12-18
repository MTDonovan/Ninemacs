"""Reusable keyboard-choice panels for config-defined commands."""
from collections.abc import Mapping
from dataclasses import dataclass
import traceback
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid


@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    action: object
    identity: tuple


def key_identity(key):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Menu keys must be printable characters or single Qt shortcuts")
    if len(key) == 1 and key.isprintable() and not key.isspace():
        return ("text", key)
    sequence = QKeySequence(key, QKeySequence.SequenceFormat.PortableText)
    if (sequence.count() != 1 or sequence[0].key() in
            (Qt.Key.Key_unknown, Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta)):
        raise ValueError(f"Invalid menu key: {key!r}; use one keystroke")
    canonical = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    if canonical in ("Esc", "Ctrl+G"):
        raise ValueError(f"{canonical} is reserved for canceling the menu")
    return ("key", sequence[0].toCombined())


def menu_choices(choices):
    if not isinstance(choices, Mapping) or not choices:
        raise ValueError("Menu choices must be a nonempty mapping of key: (label, command or callback)")
    result, seen = [], set()
    for key, value in choices.items():
        identity = key_identity(key)
        if identity in seen:
            raise ValueError(f"Duplicate menu key: {key}")
        seen.add(identity)
        if (not isinstance(value, (tuple, list)) or len(value) != 2
                or not isinstance(value[0], str) or not value[0].strip()):
            raise ValueError(f"Menu choice {key!r} needs a label and an action")
        label, action = value
        if not callable(action) and not (isinstance(action, str) and action.strip()):
            raise TypeError(f"Menu choice {key!r} action must be a command name or callable")
        result.append(Choice(key, label, action, identity))
    return tuple(result)


class KeyChoices(QFrame):
    """The same compact key/label grid used by Org structure templates."""
    def __init__(self, parent, choices, choose):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        for index, (key, label) in enumerate(choices):
            button = QPushButton(f"[{key}]   {label}".replace("&", "&&"), self)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setStyleSheet("QPushButton { text-align: left; background: transparent; border: none; padding: 3px; }")
            button.clicked.connect(lambda checked=False, key=key: choose(key))
            grid.addWidget(button, index % 5, index // 5)


class KeyMenu(QFrame):
    def __init__(self, app, parent):
        super().__init__(parent, Qt.WindowType.Popup)
        self.app = app
        self.active = False
        self.origin = None
        self.grid = None
        self.setObjectName("keyMenu")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 10, 16, 10)
        self.title = QLabel(self)
        self._layout.addWidget(self.title)
        self.hint = QLabel("Select a key    ·    C-g / Esc: cancel", self)
        self.hint.setWordWrap(True)
        self._layout.addWidget(self.hint)
        self.feedback = QLabel(self)
        self.feedback.setWordWrap(True)
        self._layout.addWidget(self.feedback)

    def start(self, title, choices, origin):
        self.origin = origin
        self.buffer = self.app.buffers.current
        self.entries = {choice.key: choice for choice in choices}
        self.keys = {choice.identity: choice.key for choice in choices}
        if self.grid is not None:
            self._layout.removeWidget(self.grid)
            self.grid.hide()
            self.grid.deleteLater()
        self.grid = KeyChoices(self, ((c.key, c.label) for c in choices), self.choose)
        self._layout.insertWidget(1, self.grid)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setText(title)
        self.setWindowTitle(title)
        self.feedback.hide()
        background = self.app.theme.get("chrome.background", self.app.theme.get("colors.background"))
        self.setStyleSheet(f"QFrame#keyMenu {{ background: {background}; border: 1px solid {self.app.theme.get('colors.muted')}; }}")
        self.adjustSize()
        window = self.parentWidget()
        bounds = window.screen().availableGeometry()
        self.resize(min(max(360, self.sizeHint().width()), bounds.width()), min(self.sizeHint().height(), bounds.height()))
        corner = window.mapToGlobal(QPoint(0, window.height()))
        x = min(max(bounds.left(), corner.x()), bounds.right() - self.width() + 1)
        y = min(max(bounds.top(), corner.y() - self.height()), bounds.bottom() - self.height() + 1)
        self.move(x, y)
        self.active = True
        self.show()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def restore_origin(self):
        origin = self.origin
        if origin is not None and isValid(origin) and origin.isVisible():
            origin.window().activateWindow()
            origin.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self, *, focus=True):
        self.active = False
        self.app.editing.prefix = self.app.editing.prefix_widget = None
        self.hide()
        if focus:
            self.restore_origin()

    def hideEvent(self, event):
        self.active = False
        self.app.editing.prefix = self.app.editing.prefix_widget = None
        super().hideEvent(event)

    def choose(self, key):
        if not self.active:
            return
        origin, choice = self.origin, self.entries[key]
        # Do not apply a delayed choice to a closed dialog or switched buffer.
        if (origin is None or not isValid(origin) or not origin.isVisible()
                or self.buffer is not self.app.buffers.current):
            self.dismiss(focus=False)
            return
        self.dismiss()
        if isinstance(choice.action, str):
            return self.app.execute(choice.action, widget=origin)
        try:
            with self.app.editing.command_target(origin):
                return choice.action(self.app)
        except Exception:
            if self.app.macros.playing:
                self.app.macros.cancel("Keyboard macro stopped: menu action failed")
            self.app.error("Menu action failed", traceback.format_exc())

    def filter_event(self, widget, event):
        if not self.active:
            return False
        if event.type() not in (QEvent.Type.MouseButtonPress, QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        if not isinstance(widget, QWidget):
            return False
        inside = widget is self or self.isAncestorOf(widget)
        if event.type() == QEvent.Type.MouseButtonPress and not inside:
            self.dismiss(focus=False)
            return False
        if event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        if not inside:
            return False
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        cancel = event.key() == Qt.Key.Key_Escape or (event.key() == Qt.Key.Key_G and modifiers == Qt.ControlModifier)
        identity = ("key", (event.keyCombination().toCombined() & ~Qt.KeyboardModifier.KeypadModifier.value))
        key = self.keys.get(identity)
        if key is None and modifiers in (Qt.NoModifier, Qt.ShiftModifier):
            text = event.text().upper() if modifiers & Qt.ShiftModifier else event.text()
            key = self.keys.get(("text", text))
        # Let global control/prefix bindings (e.g. C-x C-c) keep working.
        if not cancel and key is None and modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        event.accept()
        if event.type() == QEvent.Type.KeyPress:
            if cancel:
                self.dismiss()
            elif key is not None:
                self.choose(key)
            elif event.key() not in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
                self.feedback.setText("Choose one of the listed keys, or use C-g / Esc to cancel.")
                self.feedback.show()
        return True
