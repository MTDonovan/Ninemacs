"""Explicit, buffer-local Org completion with repeat-to-cycle behavior."""
import re

from PySide6.QtWidgets import QApplication
from .editing import Text


KEYWORDS = (
    "TITLE", "AUTHOR", "DATE", "EMAIL", "DESCRIPTION", "KEYWORDS", "LANGUAGE",
    "OPTIONS", "STARTUP", "TODO", "SEQ_TODO", "TYP_TODO", "FILETAGS", "PROPERTY",
    "CATEGORY", "SETUPFILE", "INCLUDE", "CAPTION", "NAME", "RESULTS",
    "ATTR_HTML", "ATTR_LATEX", "HEADER", "TBLFM",
)
BLOCKS = ("src", "example", "quote", "verse", "center", "comment", "export")
DRAWERS = ("PROPERTIES", "END", "LOGBOOK", "ID", "CUSTOM_ID", "CREATED")
WORD = r"[^\W\d][\w'-]*"


def candidates(text, point, states):
    """Return the replacement range and ordered matches, using character offsets."""
    line = text[text.rfind("\n", 0, point) + 1:point]
    keyword = re.fullmatch(r"[ \t]*(#\+[\w]*)", line)
    drawer = re.fullmatch(r"[ \t]*(:[\w]*)", line)
    heading = re.fullmatch(r"\*+[ \t]+([\w]*)", line)
    planning = re.fullmatch(r"[ \t]*[A-Za-z]*", line)
    if keyword:
        prefix = keyword[1]
        values = ["#+" + value + ":" for value in KEYWORDS]
        values += ["#+" + edge + name for edge in ("begin_", "end_") for name in BLOCKS]
        if any(c.isalpha() for c in prefix) and prefix == prefix.upper():
            values = [value.upper() for value in values]
        elif any(c.isalpha() for c in prefix) and prefix == prefix.lower():
            values = [value.lower() for value in values]
    elif drawer:
        prefix = drawer[1]
        values = [":" + value + ":" for value in DRAWERS]
    else:
        match = re.search(WORD + r"$", line)
        if not match:
            return point, point, []
        prefix = match[0]
        start = point - len(prefix)
        values = list(states) if heading else []
        if planning:
            values += ["SCHEDULED:", "DEADLINE:", "CLOSED:"]
        values += [m[0] for m in re.finditer(WORD, text)
                   if not m.start() <= start < m.end()]
    start = point - len(prefix)
    # Replace the rest of the token too when invoked inside an existing word.
    suffix = re.match(r"[\w'-]*", text[point:])[0]
    if (keyword or drawer or planning and (prefix + suffix).upper() in
            ("SCHEDULED", "DEADLINE", "CLOSED")) and text[point + len(suffix):].startswith(":"):
        suffix += ":"
    end = point + len(suffix)
    matches = []
    for value in values:
        if (value.casefold().startswith(prefix.casefold()) and value != text[start:end]
                and value not in matches):
            matches.append(value)
    return start, end, matches


def complete(app):
    editor = app.editor
    origin = app.editing.command_widget or QApplication.focusWidget()
    if (origin is not editor or editor.editor_language != "org"
            or editor.isReadOnly() or app.mode == "read"):
        app.message("Completion is available in the Org source editor")
        return
    source = Text(editor)
    if source.anchor != source.position:
        app.message("Move the cursor to a word to complete it")
        return
    state = getattr(editor, "org_completion", None)
    if state and state["text"] == source.value and state["point"] == source.position:
        start, end = state["start"], source.position
        values = state["values"]
        index = (state["index"] + 1) % len(values)
    else:
        app.refresh_document()
        start, end, values = candidates(source.value, source.position, app.parser.todo_states)
        if not values:
            editor.org_completion = None
            app.message("No completion at the cursor")
            return
        # Include the original token so cycling can restore it without undo.
        values.append(source.value[start:end])
        index = 0
    source.replace(start, end, values[index])
    app.editing.clear_mark(editor)
    editor.org_completion = dict(text=source.value, point=source.position,
                                 start=start, values=values, index=index)
    app.message(f"Completion {index + 1}/{len(values)}: {values[index]} · Alt+/ for next (includes original)")
