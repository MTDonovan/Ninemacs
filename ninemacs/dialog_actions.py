"""Text navigation and comment editing that preserve configuration code."""
import re
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QLineEdit
from shiboken6 import isValid
from .editing import Text
from .org_actions import filled, wrap, remap


def replacement_prompt(parent, label):
    dialog = QInputDialog(parent)
    dialog.setWindowTitle("Replace string in region")
    dialog.setLabelText(label)
    dialog.setTextValue("")
    field = dialog.findChild(QLineEdit)
    if field is not None:
        field.setProperty("orgmachine_no_pairs", True)
    try:
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return dialog.textValue(), accepted
    finally:
        dialog.deleteLater()


def replace_string(app):
    """Prompt for a literal replacement restricted to the original selection."""
    widget = app.editing.command_widget or QApplication.focusWidget()
    if not app.editing.eligible(widget):
        widget = app.editor
    if widget.isReadOnly() or (widget is app.editor and app.mode == "read"):
        app.message("Select a region in an editable view")
        return
    source = Text(widget)
    start, end = source.selection
    if start == end:
        app.message("Select a region first")
        return
    original = source.value
    try:
        old, accepted = replacement_prompt(widget.window(), "Replace:")
        if not accepted:
            return
        if not old:
            app.message("The search string cannot be empty")
            return
        new, accepted = replacement_prompt(widget.window(), "Replace with:")
        if not accepted or not isValid(widget):
            return
        if widget.isReadOnly() or source.value != original:
            app.message("The editor changed while prompting; select the region again")
            return
        region = original[start:end]
        count = region.count(old)
        if not count:
            app.message("No matches in the selected region")
            return
        if old == new:
            app.message("Replacement is identical; no changes made")
            return
        source.replace(start, end, region.replace(old, new))
        app.editing.remember_mark(widget, start)
        app.editing.marks.pop(widget, None)
        app.message(f"Replaced {count} occurrence{'s' if count != 1 else ''}")
    finally:
        if isValid(widget):
            widget.window().activateWindow()
            widget.setFocus()


def toggle_comment(widget):
    """Toggle full lines and remap the cursor; return whether the field accepts comments."""
    if isinstance(widget, QLineEdit) or widget.isReadOnly():
        return False
    language = getattr(widget, "editor_language", None)
    if language not in ("org", "python", "toml", "qss"):
        return False
    from .tabs import replace_edits
    source = Text(widget)
    text = source.value
    start, end = source.selection
    first = text.rfind("\n", 0, start) + 1
    last = end - 1 if end > start and text[end - 1:end] == "\n" else end
    lines, offset = [], first
    for line in text[first:].split("\n"):
        if offset > last:
            break
        indent = len(line) - len(line.lstrip(" \t"))
        body = line[indent:]
        # Ignore blank lines in a region; an empty current line can be commented.
        if body.strip() or start == end:
            if language == "qss":
                match = re.fullmatch(r"/\* ?(.*?) ?\*/([ \t]*)", body)
            else:
                pattern = r"#(?:[ \t]|$)" if language == "org" else r"#[ \t]?"
                match = re.match(pattern, body)
            lines.append((offset + indent, line, body, match))
        offset += len(line) + 1
    uncomment = bool(lines) and all(match for _, _, _, match in lines)
    edits = []
    for point, line, body, match in lines:
        if language == "qss":
            if uncomment:
                prefix = 3 if body.startswith("/* ") else 2
                suffix = len(body) - len(match[2]) - 2
                if suffix > prefix and body[suffix - 1] == " ":
                    suffix -= 1
                edits.extend([(point, point + prefix, ""),
                              (point + suffix, point + len(body) - len(match[2]), "")])
            else:
                edits.extend([(point, point, "/* "), (point + len(body.rstrip()), point + len(body.rstrip()), " */")])
        elif uncomment:
            edits.append((point, point + len(match[0]), ""))
        else:
            edits.append((point, point, "# "))
    replace_edits(widget, edits)
    return True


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
    if language in (None, "text"):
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
