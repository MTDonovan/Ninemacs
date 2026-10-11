"""Structural navigation over the parser's Org element tree."""
from dataclasses import dataclass, field


@dataclass
class Node:
    start: int
    end: int
    children: list = field(default_factory=list)
    kind: str = ""


def element_target(root, point, direction, text_length):
    def children(element):
        result = []
        for child in element.children:
            if child.kind in ("section", "zeroth_section"):
                result.extend(children(child))
            elif child.kind == "blank_line":
                continue
            elif element.kind in ("heading", "list_item") and child.kind not in ("heading", "list", "paragraph"):
                continue
            else:
                nested = children(child) if child.kind in ("heading", "list", "list_item") else []
                result.append(Node(child.start, child.end, nested, child.kind))
        return result

    document = Node(0, text_length, children(root))
    path = [document]
    while True:
        current = next((n for n in path[-1].children if n.start <= point < n.end), None)
        if current is None:
            break
        path.append(current)
    current = path[-1]
    if current.children and not (current.kind in ("heading", "list_item") and point < current.children[0].start):
        # Whitespace between elements: use the adjacent structural boundary.
        if direction > 0:
            return next((n.start for n in current.children if n.start > point), current.end)
        return next((n.start for n in reversed(current.children) if n.start < point), current.start)
    if direction < 0 and point > current.start:
        return current.start
    # Prefer siblings; ascend when at the first/last element of a container.
    for depth in range(len(path) - 1, 0, -1):
        current, parent = path[depth], path[depth - 1]
        index = parent.children.index(current) + direction
        if 0 <= index < len(parent.children):
            return parent.children[index].start
        if direction < 0 and parent.start < point:
            return parent.start
    return 0 if direction < 0 else text_length
