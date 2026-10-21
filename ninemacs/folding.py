"""View-only folding for Org list items and matched block delimiters."""
from dataclasses import dataclass, field
import re

from PySide6.QtGui import QTextCursor
from .lists import ITEM
from .text_index import text_index

DELIMITER = re.compile(r"^[ \t]*#\+(BEGIN|END)(?:_([A-Za-z0-9_]+)|:)(?:[ \t].*)?$", re.I)
LITERAL = {"src", "example", "export", "comment"}


@dataclass
class ListFold:
    row: int
    end: int
    indent: int
    marker: object
    children: list = field(default_factory=list)


class OrgFolds:
    def __init__(self, editor):
        self.editor = editor
        self.states = {}
        self.generation = None
        self.items = {}
        self.blocks = {}
        self.block_markers = {}
        self.protected = set()

    def clear(self):
        self.states.clear()

    def prepare(self):
        index = text_index(self.editor)
        if self.generation == index.generation:
            return
        self.generation = index.generation
        self.states.clear()
        self.lines = index.text.split("\n")
        self.items, self.blocks, self.block_markers = {}, {}, {}
        stack = []
        for row, line in enumerate(self.lines):
            match = DELIMITER.fullmatch(line)
            if not match:
                continue
            action, name = match[1].lower(), (match[2] or ":").lower()
            if stack and stack[-1][1] in LITERAL:
                if action != "end" or name != stack[-1][1]:
                    continue
            if action == "begin":
                stack.append((row, name))
            elif stack and name == stack[-1][1]:
                start, _ = stack.pop()
                self.blocks[start] = row + 1
                self.block_markers[start] = self.block_markers[row] = start
        # Scan block contents as atomic list continuations. Literal source
        # cannot introduce fake list items, blank-list boundaries or headings.
        owners = {}
        protected = {**self.blocks, **{start: len(self.lines) for start, name in stack}}
        for start, end in sorted(protected.items()):
            if start in owners:
                continue
            for row in range(start, end):
                owners[row] = start
        self.protected = set(owners)
        stack, blanks = [], 0
        for row, line in enumerate(self.lines):
            if row in owners and owners[row] != row:
                continue
            marker = ITEM.match(line) if row not in owners and not re.match(r"^\*+[ \t]", line) else None
            indent = len(re.match(r"[ \t]*", line)[0].expandtabs(8))
            if marker:
                while stack and stack[-1].indent >= indent:
                    stack.pop().end = row
                item = ListFold(row, len(self.lines), indent, marker)
                if stack:
                    stack[-1].children.append(item)
                self.items[row] = item
                stack.append(item)
                blanks = 0
            elif not line.strip():
                blanks += 1
                if blanks >= 2:
                    while stack:
                        stack.pop().end = row
            else:
                while stack and indent <= stack[-1].indent:
                    stack.pop().end = row
                blanks = 0
        for item in self.items.values():
            # Blank separators remain visible after a collapsed item.
            while item.end > item.row + 1 and not self.lines[item.end - 1].strip():
                item.end -= 1

    def cycle(self):
        editor = self.editor
        if editor.editor_language != "org":
            return False
        cursor = editor.textCursor()
        if cursor.hasSelection():
            return False
        self.prepare()
        row = cursor.blockNumber()
        if row in self.block_markers:
            start = self.block_markers[row]
            if start in self.states:
                self.states.pop(start)
                state = "subtree"
            else:
                self.states[start] = "folded"
                state = "folded"
            if row != start:
                cursor = QTextCursor(editor.document().findBlockByNumber(start))
                editor.setTextCursor(cursor)
        else:
            item = self.items.get(row)
            if (item is None or item.end <= row + 1
                    or not self.lines[row][item.marker.end():].strip()):
                return False
            current = self.states.get(row)
            if current == "folded":
                state = "children" if item.children else "subtree"
            elif current == "children":
                state = "subtree"
            else:
                state = "folded"
            if state == "subtree":
                for key in list(self.states):
                    if row <= key < item.end:
                        self.states.pop(key)
            else:
                self.states[row] = state
        editor.reset_list_indent_cycle()
        editor.app.apply_folds()
        editor.ensureCursorVisible()
        editor.app.message(state.upper())
        return True

    def ranges(self):
        if not self.states:
            return []
        self.prepare()
        result = []
        for row, state in self.states.items():
            if row in self.blocks:
                result.append((row + 1, self.blocks[row]))
            elif row in self.items:
                item = self.items[row]
                if state == "folded":
                    result.append((row + 1, item.end))
                else:
                    low = row + 1
                    for child in item.children:
                        if low < child.row:
                            result.append((low, child.row))
                        low = child.row + 1
                    if low < item.end:
                        result.append((low, item.end))
        return result
