"""Org heading tags: parse, align like Emacs, and edit them with C-c C-q."""
import os
import re
import unicodedata
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout
from shiboken6 import isValid
from .editing import Text
from .text_index import text_index

# Org's tag characters: letters, digits, _, @, # and %.
TAG = re.compile(r"[\w@#%]+")
SEPARATORS = re.compile(r"[:\s,]+")
# Heading text, then an optional trailing :tag:group:. As in Emacs, "* :a:"
# is a heading with an empty title and one tag.
HEADING = re.compile(r"^(\*+(?:[ \t]+.*?)??)(?:[ \t]+(:[^\s:]+(?::[^\s:]+)*:))?[ \t]*$")
# Like Emacs's org-tags-column: 0 leaves one space after the title, a positive
# value starts tags at that column, and a negative one (Emacs uses -77)
# right-aligns them to end there. Split view wraps long lines, so default to 0.
TAGS_COLUMN = 0


def parse_tags(text):
    """Return unique tags from ':a:b:', 'a b' or 'a, b' input."""
    tags = []
    for tag in SEPARATORS.split(text.strip()):
        if not tag:
            continue
        if not TAG.fullmatch(tag):
            raise ValueError(f"“{tag}” is not a valid tag. Use letters, digits, _, @, # or %.")
        if tag not in tags:
            tags.append(tag)
    return tags


def heading_tags(line):
    match = HEADING.match(line)
    return match[2].strip(":").split(":") if match and match[2] else []


def width(text):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in text)


def retag(line, tags, column=TAGS_COLUMN):
    """Return a heading line with its tags replaced and aligned."""
    match = HEADING.match(line)
    base = (match[1] if match else line).rstrip()
    if not tags:
        # "*" alone is not a heading; keep the space after the stars.
        return base if base.strip("*") else base + " "
    group = ":" + ":".join(tags) + ":"
    start = -column - width(group) if column < 0 else column
    return base + " " * max(1, start - width(base)) + group


def known_tags(app):
    """Tags used on this buffer's headings or declared by #+TAGS/#+FILETAGS."""
    names = set()
    for heading in app.parser.headings:
        names.update(heading.attrs["tags"].strip(":").split(":"))
    for match in re.finditer(r"^[ \t]*#\+(?:FILE)?TAGS:[ \t]*(.*)$", Text(app.editor).value, re.M | re.I):
        # Drop fast-selection keys such as @work(w).
        names.update(TAG.findall(re.sub(r"\([^)]*\)", "", match[1])))
    return sorted((name for name in names if TAG.fullmatch(name)), key=str.casefold)


def apply_tags(app, editor, block, tags):
    """Replace one heading's tags as a single undoable edit."""
    source = block.text()
    new = retag(source, tags, getattr(editor, "tags_column", TAGS_COLUMN))
    if new == source:
        return False
    # Both lines share the title; only the spacing and tags after it change.
    match = HEADING.match(source)
    title_end = len((match[1] if match else source).rstrip())
    text = Text(editor)
    line_start = text_index(editor).characters(block.position())

    def remap(point):
        # Keep a caret in the title; one in the old tags moves to the title's end.
        if point <= line_start + title_end:
            return point
        if point <= line_start + len(source):
            return line_start + title_end
        return point + len(new) - len(source)

    text.replace(line_start + title_end, line_start + len(source), new[title_end:],
                 position=remap(text.position), anchor=remap(text.anchor))
    return True


class TagEdit(QLineEdit):
    """A line edit where Tab completes the tag at the cursor."""

    def __init__(self, parent, complete):
        super().__init__(parent)
        self.complete = complete

    def event(self, event):
        if (event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride)
                and event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            if event.type() == QEvent.Type.KeyPress:
                self.complete()
            event.accept()
            return True
        return super().event(event)


class SetTagsDialog(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.editor = None
        self.anchor = None
        self.source = ""
        self.tags = []
        self.setObjectName("setTags")
        self.setWindowTitle("Set tags")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(560, 150)
        layout = QVBoxLayout(self)
        self.prompt = QLabel()
        self.prompt.setWordWrap(True)
        self.prompt.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.prompt)
        self.input = TagEdit(self, self.complete)
        self.input.setAccessibleName("Heading tags")
        self.input.setPlaceholderText("Separate tags with : or spaces · Tab completes · empty removes all")
        self.input.setProperty("orgmachine_no_pairs", True)
        self.input.orgmachine_cancel = self.reject
        self.input.returnPressed.connect(self.accept)
        self.input.textEdited.connect(lambda: self.feedback.clear())
        layout.addWidget(self.input)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Set tags")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def start(self, editor, heading):
        block = editor.document().findBlockByNumber(heading.line)
        self.editor = editor
        # A cursor follows the heading if text above it changes meanwhile.
        self.anchor = QTextCursor(block)
        self.source = block.text()
        self.tags = known_tags(self.app)
        title = heading.attrs["title"].strip() or "(untitled heading)"
        self.prompt.setText(f"Tags for “{title}”:")
        current = heading_tags(self.source)
        self.input.setText(":" + ":".join(current) + ":" if current else "")
        self.input.end(False)
        self.feedback.clear()
        self.show()
        self.activateWindow()
        self.input.setFocus()

    def complete(self):
        text = Text(self.input)
        value, point = text.value, text.position
        start = point
        while start > 0 and not SEPARATORS.fullmatch(value[start - 1]):
            start -= 1
        fragment = value[start:point]
        entered = set(SEPARATORS.split(value[:start] + " " + value[point:]))
        matches = [tag for tag in self.tags if tag.startswith(fragment) and tag not in entered]
        if not matches:
            self.feedback.setText("No matching tags in this file" if self.tags else "No other tags in this file")
            return
        if len(matches) == 1:
            prefix = ":" if start == 0 else ""
            suffix = "" if value[point:point + 1] == ":" else ":"
            text.replace(start, point, prefix + matches[0] + suffix)
            self.feedback.clear()
            return
        common = os.path.commonprefix(matches)
        if len(common) > len(fragment):
            text.replace(start, point, common)
        self.feedback.setText("Matches: " + "  ".join(matches))

    def accept(self):
        if not self.isVisible():
            return
        try:
            tags = parse_tags(self.input.text())
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        editor = self.editor
        usable = (editor is not None and isValid(editor) and editor is self.app.editor
                  and not editor.isReadOnly())
        block = self.anchor.block() if usable else None
        super().accept()
        self.app.activateWindow()
        if block is None or not block.isValid() or block.text() != self.source:
            self.app.message("The heading changed while the prompt was open; tags not set")
        elif apply_tags(self.app, editor, block, tags):
            self.app.refresh_document(update_hidden=False)
            self.app.message("Tags: " + (":" + ":".join(tags) + ":" if tags else "removed"))
        self.app.focus_content()

    def reject(self):
        super().reject()
        self.app.activateWindow()
        self.app.focus_content()
