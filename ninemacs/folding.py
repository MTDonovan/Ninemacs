"""View-only folding for Org headings, list items and matched block delimiters."""
from dataclasses import dataclass, field
import re

from PySide6.QtGui import QTextBlock, QTextCursor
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
    parent_row: int | None = None


@dataclass
class _FoldAnchor:
    marker: QTextCursor
    block: QTextBlock
    kind: str


class OrgFolds:
    def __init__(self, editor):
        self.editor = editor
        self.states = {}
        self._anchors = {}
        self._heading_anchors = {}
        self._heading_generation = None
        self.generation = None
        self.headings = {}
        self.items = {}
        self.blocks = {}
        self.block_markers = {}
        self.protected = set()

    def clear(self):
        self.states.clear()
        self._anchors.clear()
        self._heading_anchors.clear()
        self._heading_generation = None

    def _anchor_row(self, anchor):
        # A surviving marker follows inserts before it. If the marker itself
        # was replaced, retain its fold only while the original block survives.
        block = (self.editor.document().findBlock(anchor.marker.selectionStart())
                 if anchor.marker.hasSelection() else anchor.block)
        if not block.isValid():
            return None
        row = block.blockNumber()
        # Removed QTextBlock handles can still report isValid().
        if block != self.editor.document().findBlockByNumber(row):
            return None
        return row

    def remember_headings(self, folded):
        self.prepare()
        folded.intersection_update(self.headings)
        self._heading_anchors = {}
        for row in folded:
            block = self.editor.document().findBlockByNumber(row)
            marker = QTextCursor(block)
            marker.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            self._heading_anchors[row] = _FoldAnchor(marker, block, 'heading')
        self._heading_generation = self.generation

    def heading_ranges(self, folded):
        if not folded:
            self._heading_anchors.clear()
            self._heading_generation = None
            return []
        self.prepare()
        if self._heading_generation != self.generation:
            rows = set()
            for row in folded:
                anchor = self._heading_anchors.get(row)
                current = self._anchor_row(anchor) if anchor is not None else row
                if current in self.headings:
                    rows.add(current)
            folded.clear()
            folded.update(rows)
            self.remember_headings(folded)
        return [(row + 1, self.headings[row]) for row in folded if row in self.headings]

    def _remember(self):
        """Qt cursors follow source edits, unlike cached source row numbers."""
        anchors = {}
        for row in self.states:
            block = self.editor.document().findBlockByNumber(row)
            marker = QTextCursor(block)
            marker.setPosition(block.position() + len(self.lines[row]) - len(self.lines[row].lstrip()))
            marker.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            anchors[row] = _FoldAnchor(marker, block, "block" if row in self.blocks else "list")
        self._anchors = anchors

    def _restore(self):
        states = {}
        for row, state in self.states.items():
            anchor = self._anchors[row]
            row = self._anchor_row(anchor)
            if row is None:
                continue
            if ((anchor.kind == "block" and row in self.blocks)
                    or (anchor.kind == "list" and row in self.items)):
                states[row] = state
        self.states = states
        # An expanded child needs an explicit override only while its parent
        # is showing children. Drop that exception if an edit reparents it.
        for row, state in list(self.states.items()):
            if state == "subtree":
                parent = self.items[row].parent_row
                if parent is None or self.states.get(parent) != "children":
                    self.states.pop(row)
        self._remember()

    def prepare(self):
        index = text_index(self.editor)
        if self.generation == index.generation:
            return
        self.generation = index.generation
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
        # Recompute subtree boundaries from current source, even while the
        # asynchronous Org parser still describes the previous document.
        self.headings, heading_stack = {}, []
        for row, line in enumerate(self.lines):
            heading = re.match(r'^(\*+)[ \t]+', line) if row not in self.protected else None
            if heading:
                level = len(heading[1])
                while heading_stack and heading_stack[-1][1] >= level:
                    self.headings[heading_stack.pop()[0]] = row
                heading_stack.append((row, level))
        final = len(self.lines) - (self.lines[-1] == '')
        for row, _ in heading_stack:
            self.headings[row] = final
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
                    item.parent_row = stack[-1].row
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
        self._restore()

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
            inherited = item.parent_row is not None and self.states.get(item.parent_row) == "children"
            current = self.states.get(row, "folded" if inherited else None)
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
                if inherited:
                    self.states[row] = state
            else:
                self.states[row] = state
        self._remember()
        editor.reset_list_indent_cycle()
        editor.app.apply_folds()
        editor.ensureCursorVisible()
        editor.app.message(state.upper())
        return True

    def _state_ranges(self, row, state):
        if row in self.blocks:
            return [(row + 1, self.blocks[row])]
        if row not in self.items:
            return []
        item = self.items[row]
        if state == "folded":
            return [(row + 1, item.end)]
        result = []
        if state == "children":
            low = row + 1
            for child in item.children:
                if low < child.row:
                    result.append((low, child.row))
                # Explicit child states handle their own descendants.
                # The parent only supplies the default collapsed view.
                low = child.end if child.row in self.states else child.row + 1
            if low < item.end:
                result.append((low, item.end))
        return result

    def ranges(self):
        if not self.states:
            return []
        self.prepare()
        return [span for row, state in self.states.items() for span in self._state_ranges(row, state)]

    def hiding(self, line):
        """List and block fold rows whose hidden ranges contain line."""
        if not self.states:
            return []
        self.prepare()
        return [row for row, state in self.states.items()
                if any(low <= line < high for low, high in self._state_ranges(row, state))]
