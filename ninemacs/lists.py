"""Source-preserving list structure, movement, indentation, and statistics."""
from dataclasses import dataclass, field
import re
from .editing import Text
from .tabs import replace_edits

ITEM = re.compile(r"^(?P<indent>[ \t]*)(?P<bullet>[-+*]|\d+[.)]|[A-Za-z][.)])(?P<space>[ \t]+|(?=\[))(?:\[@[^\]]+\][ \t]+)?(?P<checkbox>\[[ Xx-]\][ \t]*)?")
COOKIE = re.compile(r"\[(?:\d*/\d*|\d*%)\]")


@dataclass(eq=False)
class Item:
    start: int
    end: int
    row: int
    indent: int
    match: object
    group: int
    parent: object = None
    children: list = field(default_factory=list)
    checkbox: object = None
    cookies: list = field(default_factory=list)


def scan(text):
    from .org_actions import block_ranges
    protected = block_ranges(text)
    protected += [m.span() for m in re.finditer(r"^[ \t]*:PROPERTIES:.*?^[ \t]*:END:.*(?:\n|$)", text, re.M | re.S | re.I)]
    items, stack, offset, group, blanks = [], [], 0, 0, 0
    for row, line in enumerate(text.splitlines(keepends=True)):
        content = line.rstrip("\n")
        marker = ITEM.match(content)
        excluded = any(a <= offset < b for a, b in protected) or bool(re.match(r"^\*+[ \t]", content))
        if excluded:
            marker = None
        if marker:
            indentation = len(marker["indent"].expandtabs(8))
            while stack and stack[-1].indent >= indentation:
                stack.pop().end = offset
            parent = stack[-1] if stack else None
            item = Item(offset, len(text), row, indentation, marker, group, parent)
            if marker["checkbox"]:
                item.checkbox = offset + marker.start("checkbox") + 1
            # Cookies inside literal Org code/verbatim spans are just examples.
            literal = [m.span() for m in re.finditer(r"(?<!\S)([~=])[^\n]*?\1", content)]
            item.cookies = [(offset + m.start(), offset + m.end(), m[0]) for m in COOKIE.finditer(content)
                            if not any(a <= m.start() < b for a, b in literal)]
            if parent:
                parent.children.append(item)
            items.append(item); stack.append(item); blanks = 0
        elif not content.strip():
            blanks += 1
            if blanks >= 2:
                while stack:
                    stack.pop().end = offset
                group += 1
        else:
            indentation = len(re.match(r"[ \t]*", content)[0].expandtabs(8))
            while stack and (excluded or indentation <= stack[-1].indent):
                stack.pop().end = offset
            if not stack:
                group += 1
            blanks = 0
        offset += len(line)
    return items


def at_point(items, point, text):
    return next((item for item in reversed(items)
                 if item.start <= point < item.end or point == len(text) == item.end), None)


def statistics(text, items=None, overrides=None):
    items = scan(text) if items is None else items
    states = {item.start: text[item.checkbox] for item in items if item.checkbox is not None}
    states.update(overrides or {})
    edits = []
    for item in reversed(items):
        children = [child for child in item.children if child.checkbox is not None]
        total = len(children)
        done = sum(states[child.start].upper() == "X" for child in children)
        if total and item.checkbox is not None:
            states[item.start] = "X" if done == total else "-" if any(states[child.start] != " " for child in children) else " "
        if item.checkbox is not None and states[item.start] != text[item.checkbox]:
            edits.append((item.checkbox, item.checkbox + 1, states[item.start]))
        for start, end, cookie in item.cookies:
            value = f"[{done * 100 // total if total else 0}%]" if "%" in cookie else f"[{done}/{total}]"
            if value != cookie:
                edits.append((start, end, value))
    return edits


def refresh_statistics(app):
    changed = replace_edits(app.editor, statistics(app.editor.toPlainText()))
    if changed:
        app.refresh_document(update_hidden=False)
    return changed


def toggle(app, row):
    if app.editor.isReadOnly():
        return
    text = app.editor.toPlainText()
    items = scan(text)
    item = next((item for item in items if item.row == row), None)
    if not item:
        return
    overrides = {}
    if item.checkbox is not None:
        state = " " if text[item.checkbox].upper() == "X" else "X"
        overrides = {child.start: state for child in items
                     if item.start <= child.start < item.end and child.checkbox is not None}
    elif not item.cookies:
        return
    if replace_edits(app.editor, statistics(text, items, overrides)):
        app.refresh_document(update_hidden=False)


def indent_item(app, item):
    # Move the item and its complete subtree together.
    text = app.editor.toPlainText()
    edits, offset = [], item.start
    for line in text[item.start:item.end].splitlines(keepends=True):
        if line.strip():
            edits.append((offset, offset, " " * app.editor.tab_width))
        offset += len(line)
    cursor = app.editor.textCursor()
    cursor.beginEditBlock()
    replace_edits(app.editor, edits)
    replace_edits(app.editor, statistics(app.editor.toPlainText()))
    cursor.endEditBlock()
    app.refresh_document(update_hidden=False)


def indent_list(app):
    if app.editor.isReadOnly():
        return False
    source = Text(app.editor)
    item = at_point(scan(source.value), source.position, source.value)
    if not item:
        return False
    indent_item(app, item)
    return True


def item_cycle_levels(item, items, width):
    """Org's empty-item cycle: descend, try ancestors, restore the origin.

    Follow existing child levels under the preceding sibling, using the
    configured step (or bullet width) only when creating a new child list.
    Outdenting must not capture following siblings or abandon children.
    """
    def siblings(node):
        return [other for other in items if other.parent is node.parent and
                other.group == node.group and other.indent == node.indent]

    peers = siblings(item)
    index = peers.index(item)
    previous = peers[index - 1] if index else None
    levels = []
    while previous:
        if previous.children:
            previous = previous.children[-1]
            levels.append(previous.indent)
        else:
            bullet_width = len(previous.match[0][:previous.match.end("space")].expandtabs(8)) - previous.indent
            levels.append(previous.indent + max(width, bullet_width))
            break
    ancestor = item
    while ancestor.parent and siblings(ancestor)[-1] is ancestor:
        ancestor = ancestor.parent
        levels.append(ancestor.indent)
    return levels + [item.indent] if levels else []


def cycle_empty_item(app, item, items, source):
    editor = app.editor
    text = source.value
    end = text.find("\n", item.start)
    end = len(text) if end < 0 else end
    if (source.anchor != source.position or source.position != end or
            text[item.start + item.match.end():item.end].strip()):
        editor.reset_list_indent_cycle()
        return False
    state = editor.list_indent_cycle
    if state is None:
        levels = item_cycle_levels(item, items, editor.tab_width)
        if not levels:
            # A first/blocked item has no valid structural move. Consume Tab
            # without inserting meaningless trailing whitespace or moving focus.
            app.message("No other indentation level for this list item")
            return True
        state = {"levels": levels, "index": 0, "prefix": item.match["indent"],
                 "body": text[item.start + len(item.match["indent"]):end]}
    target = state["levels"][state["index"]]
    restoring = state["index"] == len(state["levels"]) - 1
    prefix = state["prefix"] if restoring else " " * target
    body = state["body"]
    if target == 0 and body.startswith("*"):
        # At column zero, a star is a heading rather than a list bullet.
        body = "-" + body[1:]
    editor.applying_list_indent_cycle = True
    cursor = editor.textCursor()
    cursor.beginEditBlock()
    try:
        source.replace(item.start, end, prefix + body)
        replace_edits(editor, statistics(source.value))
        app.refresh_document(update_hidden=False)
    finally:
        cursor.endEditBlock()
        editor.applying_list_indent_cycle = False
    state["index"] += 1
    editor.list_indent_cycle = None if restoring else state
    return True


def tab_list(app):
    if app.editor.isReadOnly():
        return False
    source = Text(app.editor); text = source.value
    items = scan(text)
    item = at_point(items, source.position, text)
    if not item:
        app.editor.reset_list_indent_cycle()
        return False
    if cycle_empty_item(app, item, items, source):
        return True
    line_start = text.rfind("\n", 0, source.position) + 1
    if source.position <= item.start + item.match.end("bullet") and line_start == item.start:
        indent_item(app, item)
    else:
        source.replace(*source.selection, " " * app.editor.tab_width if app.editor.insert_spaces else "\t")
    return True


def outdent_list(app):
    if app.editor.isReadOnly():
        return False
    source = Text(app.editor)
    item = at_point(scan(source.value), source.position, source.value)
    if not item:
        return False
    # At the outermost level, consume the outdent key without changing focus.
    amount = min(app.editor.tab_width, item.indent)
    if not amount:
        return True
    edits, offset = [], item.start
    for line in source.value[item.start:item.end].splitlines(keepends=True):
        if line.strip():
            prefix = re.match(r"[ \t]*", line)[0]
            # A leading tab may represent more columns than the outdent step.
            width = len(prefix.expandtabs(8))
            if "\t" in prefix:
                edits.append((offset, offset + len(prefix), " " * max(0, width - amount)))
            else:
                edits.append((offset, offset + min(amount, len(prefix)), ""))
        offset += len(line)
    cursor = app.editor.textCursor()
    cursor.beginEditBlock()
    replace_edits(app.editor, edits)
    replace_edits(app.editor, statistics(app.editor.toPlainText()))
    cursor.endEditBlock()
    app.refresh_document(update_hidden=False)
    return True


def cycle_bullet(app, direction):
    if app.editor.isReadOnly():
        return False
    source = Text(app.editor)
    items = scan(source.value)
    item = at_point(items, source.position, source.value)
    if not item:
        return False
    styles = ("-", "+", "1.", "1)")
    marker = item.match["bullet"]
    if re.fullmatch(r"\d+[.)]", marker):
        marker = "1" + marker[-1]
    # Normalize other Org markers into the requested four-style cycle.
    index = styles.index(marker) if marker in styles else (-1 if direction > 0 else 0)
    style = styles[(index + direction) % len(styles)]
    siblings = [node for node in items if node.parent is item.parent
                and node.group == item.group and node.indent == item.indent]
    edits = []
    for number, node in enumerate(siblings, 1):
        replacement = str(number) + style[-1] if style.startswith("1") else style
        edits.append((node.start + node.match.start("bullet"),
                      node.start + node.match.end("bullet"), replacement))
    replace_edits(app.editor, edits)
    app.refresh_document(update_hidden=False)
    return True


def move_item(app, direction):
    if app.editor.isReadOnly():
        return False
    source = Text(app.editor); text = source.value
    items = scan(text)
    item = at_point(items, source.position, text)
    if not item:
        return False
    siblings = [node for node in items if node.parent is item.parent and node.group == item.group and node.indent == item.indent]
    index = siblings.index(item)
    target = index + direction
    if not 0 <= target < len(siblings):
        app.message("Already at the edge of this list")
        return True
    first, second = sorted((item, siblings[target]), key=lambda node: node.start)
    a, b = first.start, second.end
    left, right = text[a:second.start], text[second.start:b]
    # Keep a missing EOF newline missing, while retaining the item boundary.
    if not right.endswith("\n"):
        left, right = left[:-1], right + "\n"
    def moved(point):
        if a <= point < second.start:
            return a + len(right) + min(point - a, len(left))
        if second.start <= point < b or point == len(text) == b:
            return a + point - second.start
        return point
    anchor, point = moved(source.anchor), moved(source.position)
    cursor = app.editor.textCursor(); cursor.beginEditBlock()
    source.replace(a, b, right + left, anchor=anchor, position=point)
    # Ordered lists keep their numerical sequence after moving their contents.
    reordered = scan(source.value)
    edits = []
    ordered = [node for node in reordered if a <= node.start < b and node.indent == item.indent and re.fullmatch(r"\d+[.)]", node.match["bullet"])]
    original_numbers = [int(node.match["bullet"][:-1]) for node in (first, second) if re.fullmatch(r"\d+[.)]", node.match["bullet"])]
    if len(ordered) == len(original_numbers) == 2:
        for node, number in zip(ordered, original_numbers):
            edits.append((node.start + node.match.start("bullet"), node.start + node.match.end("bullet"), str(number) + node.match["bullet"][-1]))
    replace_edits(app.editor, edits)
    replace_edits(app.editor, statistics(source.value))
    cursor.endEditBlock()
    app.refresh_document(update_hidden=False); app.editor.setFocus()
    return True
