"""Text navigation and comment editing that preserve configuration code."""
import re
from PySide6.QtWidgets import QLineEdit
from .editing import Text
from .org_actions import filled, wrap, remap


def paragraph_target(text, point, direction):
    starts = [m.start() for m in re.finditer(r"(?m)^(?![ \t]*$).+", text)
              if m.start() == 0 or re.search(r"\n[ \t]*\n$", text[:m.start()])]
    if direction < 0:
        return next((p for p in reversed(starts) if p < point), 0)
    return next((p for p in starts if p > point), len(text))


def comment_region(widget):
    source = Text(widget)
    highlighter = getattr(widget, "code_highlighter", None)
    language = highlighter.language if highlighter else None
    text, point = source.value, source.position
    if language in ("python", "toml"):
        lines = text.splitlines(keepends=True)
        row = text[:point].count("\n")
        if row >= len(lines) or not re.match(r"^[ \t]*#", lines[row]):
            return None
        # A # inside a multiline string is not a comment.
        from pygments import lex
        from pygments.token import Token
        offset, in_comment = 0, False
        marker = sum(map(len, lines[:row])) + lines[row].index('#')
        for token, value in lex(text, highlighter.lexer):
            if offset <= marker < offset + len(value):
                in_comment = token in Token.Comment
                break
            offset += len(value)
        if not in_comment:
            return None
        first = last = row
        while first > 0 and re.match(r"^[ \t]*#\s*\S", lines[first - 1]):
            first -= 1
        while last + 1 < len(lines) and re.match(r"^[ \t]*#\s*\S", lines[last + 1]):
            last += 1
        start, end = sum(map(len, lines[:first])), sum(map(len, lines[:last + 1]))
        prefix = re.match(r"^[ \t]*#[ \t]?", lines[first])[0]
        return start, end, prefix, "hash"
    if language == "css":
        from pygments import lex
        from pygments.token import Token
        offset = 0
        for token, value in lex(text, highlighter.lexer):
            if offset <= point < offset + len(value) and token in Token.Comment and value.startswith("/*") and value.endswith("*/"):
                return offset, offset + len(value), "", "css"
            offset += len(value)
        return None
    if language is None:
        start = text.rfind("\n\n", 0, point) + 2
        if start == 1:
            start = 0
        end = text.find("\n\n", point)
        return start, len(text) if end < 0 else end, "", "text"
    return None


def fill_comment(widget):
    if isinstance(widget, QLineEdit) or widget.isReadOnly():
        return
    region = comment_region(widget)
    if not region:
        return
    source = Text(widget)
    original, anchor, point = source.value, source.anchor, source.position
    start, end, prefix, kind = region
    old = original[start:end]
    column = getattr(widget, "fill_column", 70)
    if kind == "css":
        body = re.sub(r"(?m)^[ \t]*\*[ \t]?", "", old[2:-2])
        value = "/* " + wrap(body.strip(), max(10, column - 6)) + " */"
    else:
        value = filled(old, column, prefix, prefix, comment=kind == "hash")
    if value != old:
        edits = [(start, end, value)]
        source.replace(start, end, value, position=remap(point, edits, original), anchor=remap(anchor, edits, original))


def continue_comment(widget):
    if not hasattr(widget, "textCursor") or widget.isReadOnly():
        return
    region = comment_region(widget)
    if not region or region[3] == "text":
        return
    source = Text(widget)
    line_start = source.value.rfind("\n", 0, source.position) + 1
    if region[3] == "hash":
        prefix = re.match(r"[ \t]*#[ \t]?", source.value[line_start:])[0]
    else:
        if not region[0] + 2 <= source.position <= region[1] - 2:
            return
        prefix = re.match(r"[ \t]*", source.value[line_start:])[0] + " * "
    start, end = source.selection
    source.replace(start, end, "\n" + prefix)
