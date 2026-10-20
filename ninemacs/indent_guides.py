"""Indentation guides drawn over leading whitespace, without changing text."""
from PySide6.QtCore import QLineF
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QRegion


def indentation(text, width):
    columns = 0
    for char in text:
        if char == " ":
            columns += 1
        elif char == "\t":
            columns += width - columns % width
        else:
            break
    return columns


def depths(widget):
    width = max(1, getattr(widget, "tab_width", 4))
    document = widget.document()
    from .text_index import text_index
    index = text_index(widget)
    key = (index.generation, width)
    cached = getattr(widget, "_indent_guide_cache", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    lines = index.text.split("\n")
    columns = [indentation(line, width) for line in lines]
    blanks = [not line.strip(" \t") for line in lines]
    following, after = [None] * len(lines), None
    for index in range(len(lines) - 1, -1, -1):
        following[index] = after
        if not blanks[index]:
            after = columns[index]
    before = None
    for index, blank in enumerate(blanks):
        if not blank:
            before = columns[index]
        elif columns[index] == 0 and before is not None and following[index] is not None:
            columns[index] = min(before, following[index])
    widget._indent_guide_cache = key, columns
    return columns


def guide_lines(widget):
    if not getattr(widget, "indent_guides", False):
        return []
    columns = depths(widget)
    width = max(1, getattr(widget, "tab_width", 4))
    space = QFontMetricsF(widget.font()).horizontalAdvance(" ")
    result = []
    block = widget.firstVisibleBlock()
    while block.isValid():
        rect = widget.blockBoundingGeometry(block).translated(widget.contentOffset())
        if rect.top() > widget.viewport().height():
            break
        if block.isVisible() and block.layout().lineCount():
            line = block.layout().lineAt(0)
            top = rect.top() + line.y()
            bottom = top + line.height()
            text = block.text()
            # Only the first visual row has the block's leading indentation.
            # Continuation rows may begin with text, so do not draw over it.
            if bottom >= 0:
                prefix = []
                column = 0
                for index, char in enumerate(text):
                    if char not in " \t":
                        break
                    end = column + (1 if char == " " else width - column % width)
                    prefix.append((column, end, index))
                    column = end
                part = 0
                for target in range(0, columns[block.blockNumber()] // width * width, width):
                    if not prefix:
                        x = line.cursorToX(0)[0] + target * space
                    else:
                        while part + 1 < len(prefix) and target >= prefix[part][1]:
                            part += 1
                        start, end, index = prefix[part]
                        if index >= line.textLength():
                            break
                        left = line.cursorToX(index)[0]
                        right = line.cursorToX(index + 1)[0]
                        x = left + (right - left) * (target - start) / (end - start)
                    x = round(rect.left() + x)
                    if 0 <= x < widget.viewport().width():
                        result.append(QLineF(x, top, x, bottom))
        block = block.next()
    return result


def paint_guides(widget, event):
    lines = guide_lines(widget)
    if not lines:
        return
    theme = getattr(widget, "theme", None)
    color = QColor(theme.get("editor.indent_guide_color", theme.get("colors.border"))) if theme else widget.palette().mid().color()
    painter = QPainter(widget.viewport())
    clip = QRegion(event.rect())
    # Preserve Qt's native thin caret, which was painted by the base widget.
    if widget.hasFocus() and not widget.block_cursor:
        clip = clip.subtracted(QRegion(widget.cursorRect()))
    painter.setClipRegion(clip)
    pen = QPen(color)
    pen.setWidth(1)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.drawLines(lines)
    painter.end()
