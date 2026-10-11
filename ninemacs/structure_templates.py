"""Keyboard-first Org block selection and single-edit insertion."""
import re
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QFrame, QVBoxLayout, QGridLayout, QLabel, QPushButton, QLineEdit
from .editing import Text, characters


TEMPLATES = {"a": "export ascii", "c": "center", "C": "comment",
             "e": "example", "E": "export", "h": "export html",
             "l": "export latex", "q": "quote", "s": "src", "v": "verse"}
BLOCK_NAME = r"[A-Za-z][A-Za-z0-9_-]*(?:[ \t]+[^\r\n]+)?"


def insert_template(app, specification, cursor=None):
    specification = specification.strip()
    if not re.fullmatch(BLOCK_NAME, specification):
        raise ValueError("Enter a block name, optionally followed by a language or arguments.")
    parts = specification.split(None, 1)
    kind, arguments = parts[0], parts[1] if len(parts) > 1 else None
    editor = app.editor
    source = Text(editor)
    text = source.value
    cursor = cursor or editor.textCursor()
    a, b = sorted((characters(text, cursor.anchor()), characters(text, cursor.position())))
    start = text.rfind("\n", 0, a) + 1
    line_end = text.find("\n", a)
    line_end = len(text) if line_end < 0 else line_end
    indent = re.match(r"[ \t]*", text[start:line_end])[0]
    region = a != b
    tail_indent = ""
    if region:
        # Keep neighboring words outside the selected region. Leading
        # whitespace can stay with the body when the opening moves to BOL.
        if not text[start:a].strip():
            a = start
        body = text[a:b]
        if not body.endswith("\n"):
            body += "\n"
        if b < len(text) and text[b] == "\n" and (not b or text[b - 1] != "\n"):
            b += 1
    else:
        body = indent + "\n"
        if not text[start:line_end].strip():
            a, b = start, line_end + (line_end < len(text))
        elif not text[start:a].strip():
            a, b = start, start + len(indent)
            tail_indent = indent
        elif a == line_end and line_end < len(text):
            b += 1
    lead = "\n" if a and text[a - 1] != "\n" else ""
    begin, end = ("#+BEGIN_", "#+END_") if kind.isupper() else ("#+begin_", "#+end_")
    header_entry = kind.lower() in ("src", "export") and not arguments
    opening = indent + begin + kind + (" " + arguments if arguments else " " if header_entry else "")
    value = lead + opening + "\n" + body + indent + end + kind + "\n" + tail_indent
    body_indent = len(re.match(r"[ \t]*", body)[0])
    position = a + len(lead) + len(opening) if header_entry else a + len(lead) + len(opening) + 1 + body_indent
    app.unfold_all()
    source.replace(a, b, value, position=position)
    app.editing.clear_mark(editor)
    editor.setFocus()


class StructureTemplates(QFrame):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.active = False
        self.cursor = None
        self.setObjectName("structureTemplates")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 10)
        self.title = QLabel("Insert structure template · Select a key", self)
        layout.addWidget(self.title)
        self.choices = QFrame(self)
        grid = QGridLayout(self.choices)
        grid.setContentsMargins(0, 0, 0, 0)
        for index, (key, name) in enumerate(TEMPLATES.items()):
            button = QPushButton(f"[{key}]   {name}", self.choices)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setStyleSheet("QPushButton { text-align: left; background: transparent; border: none; padding: 3px; }")
            button.clicked.connect(lambda checked=False, value=name: self.choose(value))
            grid.addWidget(button, index % 5, index // 5)
        layout.addWidget(self.choices)
        self.hint = QLabel("Tab / Enter / Space: type a block name    ·    C-g / Esc: cancel", self)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.input = QLineEdit(self)
        self.input.setPlaceholderText("Block name, e.g. src python or export html")
        self.input.setProperty("orgmachine_no_pairs", True)
        self.input.orgmachine_cancel = self.dismiss
        self.input.returnPressed.connect(lambda: self.choose(self.input.text()))
        layout.addWidget(self.input)
        self.feedback = QLabel(self)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.hide()
        self.input.hide()
        self.feedback.hide()
        app.editor.textChanged.connect(self.source_changed)

    def source_changed(self):
        # Syntax highlighting also emits textChanged. A pending highlight or
        # preview refresh must not dismiss a newly opened template prompt.
        if self.active and (self.app.document is not self.source_document
                            or self.app.editor.toPlainText() != self.source_text):
            self.dismiss(focus=False)

    def start(self):
        self.cursor = QTextCursor(self.app.editor.textCursor())
        self.source_text = self.app.editor.toPlainText()
        self.source_document = self.app.document
        self.active = True
        self.input.clear()
        self.input.hide()
        self.feedback.hide()
        self.choices.show()
        self.title.setText("Insert structure template · Select a key")
        self.hint.setText("Tab / Enter / Space: type a block name    ·    C-g / Esc: cancel")
        self.app.file_finder.hide()
        self.show()
        self.app.editor.ensureCursorVisible()
        self.app.activateWindow()
        self.setFocus()
        self.app.message("Select a structure template")

    def custom(self):
        self.choices.hide()
        self.title.setText("Insert structure template · Enter a block name")
        self.hint.setText("Block name (optional language / arguments)    ·    Enter: insert    ·    C-g / Esc: cancel")
        self.input.show()
        self.input.setFocus()
        self.app.message("Enter a structure block name")

    def dismiss(self, *, focus=True):
        if self.active:
            self.app.statusBar().clearMessage()
        self.active = False
        self.source_document = None
        self.source_text = ""
        self.app.editing.prefix = None
        self.app.editing.prefix_widget = None
        self.hide()
        if focus:
            self.app.editor.setFocus()

    def choose(self, specification):
        if not self.active:
            return
        if self.app.editor.editor_language != "org" or self.app.editor.isReadOnly() or self.app.mode == "read":
            self.dismiss()
            return
        if not re.fullmatch(BLOCK_NAME, specification.strip()):
            self.feedback.setText("Enter a block name, optionally followed by a language or arguments.")
            self.feedback.show()
            return
        cursor = self.cursor
        self.dismiss()
        insert_template(self.app, specification, cursor)

    def filter_event(self, widget, event):
        if not self.active:
            return False
        inside = widget is self or self.isAncestorOf(widget)
        if event.type() == QEvent.Type.MouseButtonPress and not inside:
            self.dismiss(focus=False)
        if not inside or event.type() not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            return False
        modifiers = event.modifiers()
        cancel = event.key() == Qt.Key.Key_Escape or (event.key() == Qt.Key.Key_G and modifiers == Qt.KeyboardModifier.ControlModifier)
        selecting = self.input.isHidden() and modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.KeypadModifier)
        if not cancel and not selecting:
            return False
        event.accept()
        if event.type() == QEvent.Type.ShortcutOverride:
            return True
        if cancel:
            self.dismiss()
        elif event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.custom()
        else:
            key = event.text().upper() if modifiers & Qt.KeyboardModifier.ShiftModifier else event.text()
            if key in TEMPLATES:
                self.choose(TEMPLATES[key])
            elif event.key() not in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
                self.feedback.setText("Choose one of the listed keys, or press Tab to enter a block name.")
                self.feedback.show()
        return True
