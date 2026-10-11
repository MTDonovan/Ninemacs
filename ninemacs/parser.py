"""Tree-sitter adapter. Public models use Python character offsets, not Qt/UTF-8 offsets."""
from dataclasses import dataclass, field
import re
from tree_sitter import Language, Parser
import tree_sitter_org
from .comments import comment_ranges


@dataclass
class Element:
    kind: str
    start: int
    end: int
    line: int
    text: str
    children: list = field(default_factory=list)
    attrs: dict = field(default_factory=dict)


class OrgParser:
    def __init__(self, todo_states=None, done_states=None):
        self.parser = Parser(Language(tree_sitter_org.language()))
        self.tree = None
        self.text = ""
        self._parsed_text = ""
        self.headings = []
        self.elements = []
        self.comment_ranges = []
        self.default_todo_states = list(todo_states or ["TODO", "BLOCKED", "DONE"])
        self.default_done_states = list(done_states or [self.default_todo_states[-1]])
        self.todo_states = self.default_todo_states[:]
        self.done_states = self.default_done_states[:]

    def parse(self, text):
        # This grammar can interpret unescaped headings inside comment blocks.
        # Mask only these blocks, keeping every byte and newline position.
        _, blocks = comment_ranges(text)
        data = bytearray(text.encode("utf-8"))
        for start, end in blocks:
            a, b = len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8"))
            data[a:b] = bytes(10 if value == 10 else 32 for value in data[a:b])
        data = bytes(data)
        # Compare the actual parser input: adding/removing a block delimiter
        # changes the interpretation of its entire body, not just that line.
        old, new = self._parsed_text, data.decode("utf-8")
        if self.tree is not None and old != new:
            prefix = 0
            while prefix < min(len(old), len(new)) and old[prefix] == new[prefix]:
                prefix += 1
            suffix = 0
            while suffix < min(len(old), len(new)) - prefix and old[-suffix - 1] == new[-suffix - 1]:
                suffix += 1
            old_end = len(old) - suffix
            new_end = len(new) - suffix
            def point(source, pos):
                start = source.rfind("\n", 0, pos) + 1
                return source.count("\n", 0, pos), len(source[start:pos].encode("utf-8"))
            self.tree.edit(start_byte=len(old[:prefix].encode("utf-8")),
                           old_end_byte=len(old[:old_end].encode("utf-8")),
                           new_end_byte=len(new[:new_end].encode("utf-8")),
                           start_point=point(old, prefix), old_end_point=point(old, old_end),
                           new_end_point=point(new, new_end))
        self.tree = self.parser.parse(data, self.tree) if self.tree else self.parser.parse(data)
        self._parsed_text = new
        new = text
        self.text = new
        offsets = [0] * (len(new.encode("utf-8")) + 1)
        byte = 0
        for char, value in enumerate(new):
            for _ in value.encode("utf-8"):
                offsets[byte] = char
                byte += 1
        offsets[byte] = len(new)
        self.headings, self.elements = [], []
        self.todo_states, self.done_states = self.default_todo_states[:], self.default_done_states[:]
        for match in re.finditer(r"^#\+(?:TODO|SEQ_TODO|TYP_TODO):\s*(.+)$", new, re.M | re.I):
            hidden, _ = comment_ranges(new, self.todo_states)
            if any(a <= match.start() < b for a, b in hidden):
                continue
            parts = match[1].split()
            clean = lambda s: s.split("(", 1)[0]
            self.todo_states = [clean(s) for s in parts if s != "|"]
            self.done_states = [clean(s) for s in parts[parts.index("|") + 1:]] if "|" in parts else self.todo_states[-1:]
        self.comment_ranges, _ = comment_ranges(new, self.todo_states)
        def convert(node):
            a, b = offsets[node.start_byte], offsets[node.end_byte]
            element = Element(node.type, a, b, node.start_point.row, new[a:b])
            self.elements.append(element)
            if node.type == "heading":
                line = element.text.split("\n", 1)[0]
                m = re.match(r"^(\*+)\s+(.*)$", line)
                title = m[2] if m else line
                level = len(m[1]) if m else 1
                tags = re.search(r"\s+(:[^\s:]+(?::[^\s:]+)*:)\s*$", title)
                tag_text = tags[1] if tags else ""
                if tags:
                    title = title[:tags.start()]
                word = title.split(" ", 1)[0]
                todo = word if word in self.todo_states else ""
                if todo:
                    title = title[len(todo):].lstrip()
                element.attrs = dict(level=level, title=title, todo=todo, tags=tag_text)
                self.headings.append(element)
            element.children = [convert(child) for child in node.named_children]
            return element
        root = convert(self.tree.root_node)
        # Retain editable comment bodies for M-q even though their contents
        # are masked from the structural grammar and omitted from Read.
        for start, end in blocks:
            first_newline = new.find("\n", start, end)
            body_start = end if first_newline < 0 else first_newline + 1
            closing = re.search(r"^[ \t]*#\+END_COMMENT[ \t]*(?:\n|$)", new[body_start:end], re.M | re.I)
            body_end = body_start + closing.start() if closing else end
            body = Element("comment_block_body", body_start, body_end,
                           new.count("\n", 0, body_start), new[body_start:body_end])
            block = Element("comment_block", start, end, new.count("\n", 0, start),
                            new[start:end], [body])
            self.elements.extend([block, body])
        return root
