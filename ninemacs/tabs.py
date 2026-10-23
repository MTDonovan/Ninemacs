"""Undoable indentation and newlines for code fields."""
import re
from PySide6.QtGui import QTextCursor
from .editing import Text, utf16


def newline(widget):
    source = Text(widget)
    start, end = source.selection
    prefix = ""
    if getattr(widget, "editor_language", None) == "python":
        first = source.value.rfind("\n", 0, start) + 1
        prefix = re.match(r"[ \t]*", source.value[first:start])[0]
    source.replace(start, end, "\n" + prefix)


def mapped(point, edits):
    shift = 0
    for start, end, value in edits:
        if point < start:
            break
        if point >= end:
            shift += len(value) - (end - start)
        else:
            return start + shift + min(point - start, len(value))
    return point + shift


def replace_edits(widget, edits, anchor=None, point=None):
    source = Text(widget)
    original = source.value
    anchor = source.anchor if anchor is None else anchor
    point = source.position if point is None else point
    edits = sorted((a, b, value) for a, b, value in edits if original[a:b] != value)
    if not edits or widget.isReadOnly():
        return False
    cursor = widget.textCursor()
    cursor.beginEditBlock()
    for start, end, value in reversed(edits):
        cursor.setPosition(utf16(original, start))
        cursor.setPosition(utf16(original, end), QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(value)
    cursor.endEditBlock()
    source.select(mapped(anchor, edits), mapped(point, edits))
    return True


def indent(widget, outdent=False):
    source = Text(widget)
    start, end = source.selection
    width = getattr(widget, 'tab_width', 4)
    unit = " " * width if getattr(widget, 'insert_spaces', True) else "\t"
    if start == end and not outdent:
        source.replace(start, end, unit)
        return
    text = source.value
    first = text.rfind("\n", 0, start) + 1
    # An endpoint at the beginning of a line excludes that untouched line.
    last = end - 1 if end > start and text[end - 1:end] == "\n" else end
    edits, offset = [], first
    for line in text[first:].split("\n"):
        if offset > last:
            break
        if outdent:
            prefix = re.match(r" {1," + str(width) + r"}|\t", line)
            if prefix:
                edits.append((offset, offset + len(prefix[0]), ""))
        else:
            edits.append((offset, offset, unit))
        offset += len(line) + 1
    return replace_edits(widget, edits)
