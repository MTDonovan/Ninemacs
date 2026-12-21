"""Org table editing: align, move between cells, add rows.

Tab aligns the table and moves to the next cell, adding a row after the last
one. Shift+Tab moves back. Enter moves down a row in the same column, adding a
row at the end of the table or before a rule. C-c C-c only aligns. A line
that starts with "|-" becomes a rule spanning every column.
"""
from dataclasses import dataclass
import re
import unicodedata

from .editing import Text

ROW = re.compile(r"^[ \t]*\|")
RULE = re.compile(r"^[ \t]*\|(?=[-+:| \t]*$)[-+:| \t]*-")
NUMBER = re.compile(r"^[-+]?(?:\d[\d,]*(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?%?$")


def width(text):
    total = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        total += 2 if unicodedata.east_asian_width(char) in "WF" else 1
    return total


def cells(line):
    body = line.strip()[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [cell.strip() for cell in body.split("|")]


@dataclass
class Table:
    start: int          # first row of the table in the document
    lines: list         # source lines
    indent: str

    @property
    def end(self):
        return self.start + len(self.lines)


def table_at(text, row):
    lines = text.split("\n")
    if not 0 <= row < len(lines) or not ROW.match(lines[row]):
        return None
    first = row
    while first > 0 and ROW.match(lines[first - 1]):
        first -= 1
    last = row
    while last + 1 < len(lines) and ROW.match(lines[last + 1]):
        last += 1
    block = lines[first:last + 1]
    return Table(first, block, re.match(r"[ \t]*", block[0])[0])


def column_at(line, column):
    """The cell index under a cursor column (0 before the first separator)."""
    return max(0, line[:column].count("|") - 1)


def layout(table, extra_rows=()):
    """Aligned lines, plus each data row's cell content offsets within its line."""
    rows = [None if RULE.match(line) else cells(line) for line in table.lines]
    # Keep ":" alignment markers in rule cells, such as |:---+---:|.
    markers = [re.split(r"[+|]", line.strip().strip("|")) if RULE.match(line) else None
               for line in table.lines]
    for index, values in extra_rows:
        rows.insert(index, values)
        markers.insert(index, None)
    count = max([len(r) for r in rows if r is not None] or [1])
    rows = [r if r is None else r + [""] * (count - len(r)) for r in rows]
    widths = [max([width(r[c]) for r in rows if r is not None] + [1]) for c in range(count)]
    numeric = []
    for c in range(count):
        values = [r[c] for r in rows if r is not None and r[c]]
        numeric.append(bool(values) and sum(bool(NUMBER.match(v)) for v in values) * 2 > len(values))
    lines, offsets = [], []
    for r, marker in zip(rows, markers):
        if r is None:
            chunks = []
            for c, w in enumerate(widths):
                chunk = "-" * (w + 2)
                cell = marker[c].strip() if c < len(marker) else ""
                if cell.startswith(":"):
                    chunk = ":" + chunk[1:]
                if cell.endswith(":"):
                    chunk = chunk[:-1] + ":"
                chunks.append(chunk)
            lines.append(table.indent + "|" + "+".join(chunks) + "|")
            offsets.append(None)
            continue
        line, starts = table.indent + "|", []
        for c, value in enumerate(r):
            pad = widths[c] - width(value)
            left = pad if numeric[c] else 0
            starts.append(len(line) + 1 + left)
            line += " " + " " * left + value + " " * (pad - left) + " |"
        lines.append(line)
        offsets.append(starts)
    return lines, offsets, count


def _editor(app):
    editor = app.editor
    if (app.current_editor is not editor or editor.editor_language != "org" or editor.isReadOnly()
            or app.mode == "read"):
        return None
    return editor


def _apply(app, table, lines, row, cell, offsets):
    editor = app.editor
    source = Text(editor)
    text = source.value
    document_lines = text.split("\n")
    start = sum(len(line) + 1 for line in document_lines[:table.start])
    end = start + len("\n".join(table.lines))
    new = "\n".join(lines)
    position = start + sum(len(line) + 1 for line in lines[:row]) + offsets[row][cell]
    if text[start:end] == new:
        source.select(position, position)
    else:
        source.replace(start, end, new, position=position)
    editor.ensureCursorVisible()
    return True


def _context(app):
    editor = _editor(app)
    if editor is None:
        return None
    cursor = editor.textCursor()
    if cursor.hasSelection():
        return None
    text = Text(editor).value
    table = table_at(text, cursor.blockNumber())
    if table is None:
        return None
    row = cursor.blockNumber() - table.start
    line = table.lines[row]
    column = Text(editor).position - (sum(len(l) + 1 for l in text.split("\n")[:cursor.blockNumber()]))
    return table, row, column_at(line, column)


def _data_rows(lines):
    return [index for index, line in enumerate(lines) if not RULE.match(line)]


def next_cell(app, direction=1):
    context = _context(app)
    if context is None:
        return False
    table, row, cell = context
    on_rule = bool(RULE.match(table.lines[row]))
    lines, offsets, count = layout(table)
    data = _data_rows(lines)
    if direction > 0:
        if not on_rule and cell + 1 < count:
            return _apply(app, table, lines, row, cell + 1, offsets)
        later = [r for r in data if r > row]
        if later:
            return _apply(app, table, lines, later[0], 0, offsets)
        # Past the last cell: add an empty row below this one.
        lines, offsets, count = layout(table, [(row + 1, [""] * count)])
        return _apply(app, table, lines, row + 1, 0, offsets)
    if not on_rule and cell > 0:
        return _apply(app, table, lines, row, min(cell, count) - 1, offsets)
    earlier = [r for r in data if r < row]
    if earlier:
        return _apply(app, table, lines, earlier[-1], count - 1, offsets)
    if not on_rule:
        _apply(app, table, lines, row, 0, offsets)
    app.message("Cannot move to previous table field")
    return True


def next_row(app):
    context = _context(app)
    if context is None:
        return False
    table, row, cell = context
    lines, offsets, count = layout(table)
    cell = min(cell, count - 1)
    below = row + 1
    if below < len(lines) and not RULE.match(lines[below]):
        return _apply(app, table, lines, below, cell, offsets)
    lines, offsets, count = layout(table, [(below, [""] * count)])
    return _apply(app, table, lines, below, cell, offsets)


def align(app):
    context = _context(app)
    if context is None:
        return False
    table, row, cell = context
    lines, offsets, count = layout(table)
    if offsets[row] is None:
        data = _data_rows(lines)
        if not data:
            return False
        row, cell = min(data, key=lambda r: abs(r - row)), 0
    _apply(app, table, lines, row, min(cell, count - 1), offsets)
    app.message("Table aligned")
    return True
