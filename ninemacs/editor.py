import re
from PySide6.QtCore import Qt, QUrl, QPointF, QEvent
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor, QFont, QTextCursor, QPainter
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token
from pygments.util import ClassNotFound
from .text_widgets import BlockTextEdit
from .highlighting import token_format

SOURCE_BLOCK_BACKGROUND = QTextCharFormat.Property.UserProperty + 2


def qt_offset(text, offset):
    return len(text[:offset].encode("utf-16-le")) // 2


class OrgEditor(BlockTextEdit):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.editor_language = "org"
        self.tab_width = 2
        self.insert_spaces = True
        self.setMouseTracking(True)
        self._url_text = None
        self._url_spans = []
        self.horizontal_rules = set()
        self.setObjectName("orgEditor")
        self.fill_column = 70
        # Tag alignment for C-c C-q; see ninemacs.tags.TAGS_COLUMN.
        self.tags_column = 0
        self.setTabStopDistance(32)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.list_indent_cycle = None
        from .folding import OrgFolds
        self.org_folds = OrgFolds(self)
        self.fold_markers = set()
        self.applying_list_indent_cycle = False
        self.textChanged.connect(self.reset_list_indent_cycle)
        self.cursorPositionChanged.connect(self.reset_list_indent_cycle)
        self.selectionChanged.connect(self.reset_list_indent_cycle)

    def reset_list_indent_cycle(self):
        if not self.applying_list_indent_cycle:
            self.list_indent_cycle = None

    def focusOutEvent(self, event):
        self.reset_list_indent_cycle()
        super().focusOutEvent(event)

    def set_horizontal_rules(self, rows):
        self.horizontal_rules = set(rows)
        self.viewport().update()

    def editing_horizontal_rule(self, block):
        cursor = self.textCursor()
        return (cursor.block() == block or
                cursor.selectionStart() < block.position() + len(block.text()) and
                cursor.selectionEnd() > block.position())

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.editor_language != "org" or not (self.horizontal_rules or self.fold_markers):
            return
        painter = QPainter(self.viewport())
        painter.setClipRect(event.rect())
        theme = self.app.theme
        painter.setPen(QColor(theme.get("org.rule_color", theme.get("reading.rule_color", theme.get("colors.border")))))
        block = self.firstVisibleBlock()
        while block.isValid():
            rect = self.blockBoundingGeometry(block).translated(self.contentOffset())
            if rect.top() > event.rect().bottom():
                break
            if block.isVisible() and block.blockNumber() in self.fold_markers:
                cursor = QTextCursor(block)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                end = self.cursorRect(cursor)
                painter.save()
                painter.setFont(self.font())
                painter.setPen(QColor(theme.get("colors.muted")))
                x = min(end.right() + 5, self.viewport().width() - self.fontMetrics().horizontalAdvance("…") - 3)
                painter.drawText(QPointF(x, end.top() + self.fontMetrics().ascent()), "…")
                painter.restore()
            if (block.isVisible() and rect.bottom() >= event.rect().top()
                    and block.blockNumber() in self.horizontal_rules
                    and re.fullmatch(r"[ \t]*-{5,}[ \t]*", block.text())):
                cursor = QTextCursor(block)
                left = self.cursorRect(cursor).left()
                if self.editing_horizontal_rule(block):
                    # Reveal the editable source and continue the rule after it.
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                    left = self.cursorRect(cursor).right() + 8
                line = block.layout().lineAt(0)
                if line.isValid():
                    y = rect.top() + line.y() + line.height() / 2
                    right = self.viewport().width() - self.document().documentMargin()
                    if right > left:
                        painter.drawLine(QPointF(left, y), QPointF(right, y))
            block = block.next()
        painter.end()

    def set_source_blocks(self, elements):
        # Extra selections shade whole visual rows without changing source,
        # indentation, undo history or the user's active selection.
        existing = [s for s in self.extraSelections()
                    if not s.format.property(SOURCE_BLOCK_BACKGROUND)]
        selections = []
        from .text_index import text_index
        index = text_index(self)
        for element in elements:
            end = element.end - (element.text.endswith("\n"))
            block = self.document().findBlock(index.utf16(element.start))
            last = self.document().findBlock(index.utf16(end)).blockNumber()
            while block.isValid() and block.blockNumber() <= last:
                selection = QTextEdit.ExtraSelection()
                selection.cursor = QTextCursor(block)
                if block.next().isValid():
                    selection.cursor.setPosition(block.next().position(), QTextCursor.MoveMode.KeepAnchor)
                else:
                    selection.cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                selection.format.setBackground(QColor(self.app.theme.get("colors.codebg")))
                selection.format.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
                selection.format.setProperty(SOURCE_BLOCK_BACKGROUND, True)
                selections.append(selection)
                if not block.next().isValid() and selection.cursor.hasSelection():
                    # With no final newline, Qt's range background stops at
                    # the last glyph. Shade the remainder of that visual row.
                    tail = QTextEdit.ExtraSelection()
                    tail.cursor = QTextCursor(selection.cursor)
                    tail.cursor.clearSelection()
                    tail.format = QTextCharFormat(selection.format)
                    selections.append(tail)
                block = block.next()
        # Delimiter matching and user-added selections retain priority.
        self.setExtraSelections(selections + existing)

    def visible_cursor(self, cursor, direction):
        """Keep a navigation endpoint on visible source, preserving its anchor."""
        if cursor.block().isVisible():
            return cursor
        block = cursor.block()
        while block.isValid() and not block.isVisible():
            block = block.next() if direction > 0 else block.previous()
        if not block.isValid():
            # A folded final subtree has no following visible line. Stay at
            # its heading's end (or the first visible start when moving back).
            block = cursor.block()
            while block.isValid() and not block.isVisible():
                block = block.previous() if direction > 0 else block.next()
            direction = -direction
        if block.isValid():
            position = block.position() + (block.length() - 1 if direction < 0 else 0)
            selected = cursor.hasSelection()
            cursor.setPosition(position, QTextCursor.KeepAnchor if selected else QTextCursor.MoveAnchor)
        return cursor

    def event(self, event):
        # Qt routes Tab to focus navigation before keyPressEvent in read-only
        # plain-text fields. View-only Org folding should still be available.
        if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Tab
                and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and getattr(self, "editor_language", None) == "org"
                and self.isReadOnly() and hasattr(self, "org_folds")
                and self.org_folds.cycle()):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self.editor_language != "org":
            super().keyPressEvent(event)
            return
        if event.modifiers() == Qt.KeyboardModifier.AltModifier and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            from .lists import indent_list, outdent_list
            action = indent_list if event.key() == Qt.Key.Key_Right else outdent_list
            if action(self.app):
                return
        if event.modifiers() == Qt.KeyboardModifier.AltModifier and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.app.execute("org-move-item-up" if event.key() == Qt.Key.Key_Up else "org-move-item-down")
            return
        if event.modifiers() == Qt.KeyboardModifier.ShiftModifier and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            direction = -1 if event.key() == Qt.Key.Key_Left else 1
            if self.app.shift_heading(direction):
                return
            from .lists import cycle_bullet
            if cycle_bullet(self.app, direction):
                return
        if (event.key() == Qt.Key.Key_Backtab and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
                or event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.ShiftModifier):
            from .tables import next_cell
            if next_cell(self.app, -1):
                return
            from .lists import outdent_list
            if outdent_list(self.app):
                return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            from .tables import next_row
            if next_row(self.app):
                return
        if event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            from .tables import next_cell
            if next_cell(self.app, 1):
                return
            if self.org_folds.cycle():
                return
            from .lists import tab_list
            if tab_list(self.app):
                return
            line = self.textCursor().blockNumber()
            if line in self.org_folds.headings:
                self.app.toggle_fold(line)
                return
        before = self.textCursor().position()
        super().keyPressEvent(event)
        if (event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                            Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown)
                and not event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)):
            cursor = self.textCursor()
            if not cursor.block().isVisible():
                direction = 1 if cursor.position() > before else -1
                self.setTextCursor(self.visible_cursor(cursor, direction))
                self.ensureCursorVisible()

    def url_at(self, position):
        from .editing import characters
        from .urls import target
        from .text_index import text_index
        point = text_index(self).characters(self.cursorForPosition(position).position())
        if self.editor_language == "org":
            from .links import bracket_at
            text = text_index(self).text
            raw = bracket_at(text, point)
            if raw is not None and point < len(text) and text[point] != "\n":
                return raw
        return next((target(value) for a, b, value in self.plain_urls() if a <= point < b), None)

    def plain_urls(self):
        if self.editor_language != "org":
            return []
        from .urls import urls, protected_ranges
        from .text_index import text_index
        index = text_index(self)
        text = index.text
        key = (index.generation, tuple(self.app.parser.todo_states))
        if key != self._url_text:
            from .comments import comment_ranges
            self._url_text = key
            if text == self.app.parser.text:
                comments = self.app.parser.comment_ranges
            else:
                comments, _ = comment_ranges(text, self.app.parser.todo_states)
            self._url_spans = list(urls(text, protected_ranges(text) + comments))
        return self._url_spans

    def mouseMoveEvent(self, event):
        link = self.url_at(event.position().toPoint())
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if link and event.modifiers() & Qt.KeyboardModifier.ControlModifier else Qt.CursorShape.IBeamCursor)
        self.setToolTip("Ctrl+click to open " + link if link else "")
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        self.reset_list_indent_cycle()
        self._pressed_url = None
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._pressed_url = self.url_at(event.position().toPoint())
            if self._pressed_url:
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        link = getattr(self, "_pressed_url", None)
        self._pressed_url = None
        if link and event.button() == Qt.MouseButton.LeftButton and link == self.url_at(event.position().toPoint()):
            self.app.follow_link(link)
            return
        super().mouseReleaseEvent(event)

    def goto_line(self, line):
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return
        if not block.isVisible():
            self.app.unfold_all()
        cursor = QTextCursor(block)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.setFocus()


def prepare_org_highlights(parser, text, theme, font_size, plain_urls):
    """Prepare value-type formatting data without reading any live widgets."""
    spans, decorations = {}, {}
    lines = text.split("\n")
    starts, pos = [], 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
    def add(start, end, fmt, destination=None):
        destination = spans if destination is None else destination
        import bisect
        row = max(0, bisect.bisect_right(starts, start) - 1)
        while row < len(lines) and starts[row] < end:
            a, b = max(start - starts[row], 0), min(end - starts[row], len(lines[row]))
            if b > a:
                qa, qb = qt_offset(lines[row], a), qt_offset(lines[row], b)
                destination.setdefault(row, []).append((qa, qb - qa, fmt))
            row += 1
    def format(color=None, bold=False, italic=False):
        fmt = QTextCharFormat()
        if color:
            fmt.setForeground(QColor(color))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        fmt.setFontItalic(italic)
        return fmt
    term_color = theme.get("org.description_term", theme.get("org.heading"))
    description_terms = []
    tables = []
    code_bodies = []
    source_blocks = []
    horizontal_rules = []
    for e in parser.elements:
        if e.kind == "org_table":
            tables.append(e)
        if e.kind == "heading":
            f = format(theme.get("org.heading"), True)
            f.setFontPointSize(font_size * theme.get("org.heading_size", 1.18))
            add(e.start, e.start + len(e.text.split("\n", 1)[0]), f)
            if e.attrs["todo"]:
                prefix = re.match(r"\*+[ \t]+", e.text)
                if prefix:
                    start = e.start + prefix.end()
                    key = "org.done" if e.attrs["todo"] in parser.done_states else "org.todo"
                    add(start, start + len(e.attrs["todo"]), format(theme.get(key), True))
        elif e.kind == "horizontal_rule":
            if not any(a < e.end and e.start < b for a, b in parser.comment_ranges):
                horizontal_rules.append(e.line)
                add(e.start, e.end, format(theme.get("org.directive", theme.get("colors.muted"))))
        elif e.kind == "list_item":
            from .lists import ITEM
            line = e.text.split("\n", 1)[0]
            prefix = ITEM.match(line)
            # The grammar's item_tag scanner misses some mixed-inline
            # terms. Stay within parsed list items, and use Org's last
            # whitespace-delimited :: on the item's first line.
            separators = list(re.finditer(r"[ \t]+::(?=[ \t\r]|$)", line[prefix.end():])) if prefix else []
            if separators:
                match = separators[-1]
                start = e.start + prefix.end()
                separator = start + match.end() - 2
                end = start + len(line[prefix.end():prefix.end() + match.start()].rstrip())
                if end > start:
                    description_terms.append((start, end))
                    add(start, end, format(term_color, True))
                    add(separator, separator + 2, format(theme.get("org.description_separator", theme.get("colors.muted"))))
        elif e.kind in ("strike_through", "strikethrough"):
            if not any(a < e.end and e.start < b for a, b in parser.comment_ranges):
                decoration = QTextCharFormat()
                decoration.setFontStrikeOut(True)
                add(e.start, e.end, decoration, decorations)
        elif e.kind in ("bold", "italic", "code", "verbatim", "regular_link", "completion_counter", "todo_keyword", "tags", "timestamp", "special_keyword", "property_drawer"):
            colors = {"code":"org.code", "verbatim":"org.code", "regular_link":"org.link", "todo_keyword":"org.todo"}
            color = theme.get(colors.get(e.kind, "colors.muted")) if e.kind not in ("bold", "italic") else None
            if e.kind == "todo_keyword" and e.text.strip() in parser.done_states:
                color = theme.get("org.done")
            term_emphasis = e.kind in ("bold", "italic") and any(a <= e.start and e.end <= b for a, b in description_terms)
            add(e.start, e.end, format(term_color if term_emphasis else color,
                                      term_emphasis or e.kind in ("bold", "todo_keyword"), e.kind == "italic"))
        elif e.kind == "src_block":
            if not any(a <= e.start and e.end <= b for a, b in parser.comment_ranges):
                source_blocks.append(e)
            body = next((c for c in e.children if c.kind == "src_block_body"), None)
            language = next((c.text for c in e.children if c.kind == "language"), "text")
            if body:
                code_bodies.append((body.start, body.end))
                try:
                    lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
                    tokens = lex(body.text, lexer)
                    offset = body.start
                    for token, value in tokens:
                        add(offset, offset + len(value), token_format(token, theme, lexer.aliases[0]))
                        offset += len(value)
                except ClassNotFound:
                    add(body.start, body.end, format(theme.get("org.code")))
    # Org scaffolding stays at the same quiet tone as #+TITLE. Apply this
    # after inline formats so links/emphasis do not brighten table cells.
    for table in tables:
        add(table.start, table.end, format(theme.get("org.table", theme.get("colors.muted"))))
    for row, line in enumerate(lines):
        if line.lstrip().startswith("#+") and not any(a <= starts[row] < b for a, b in code_bodies):
            add(starts[row], starts[row] + len(line), format(theme.get("org.directive", theme.get("colors.muted"))))
    for start, end, value in plain_urls:
        fmt = format(theme.get("org.link"))
        fmt.setFontUnderline(True)
        add(start, end, fmt)
    # Comments override every embedded Org style, including links/headings.
    comment = format(theme.get("org.comment", theme.get("colors.muted")), italic=True)
    comment.setFontWeight(QFont.Weight.Normal)
    comment.setFontPointSize(font_size)
    comment.setFontUnderline(False)
    for start, end in parser.comment_ranges:
        add(start, end, comment)
    return spans, decorations, source_blocks, horizontal_rules


class OrgHighlighter(QSyntaxHighlighter):
    def __init__(self, editor, app):
        super().__init__(editor.document())
        self.app = app
        self.editor = editor
        self.spans = {}
        self.decorations = {}
        self._rule_cursor = None
        self._updating_rule_formats = False
        editor.cursorPositionChanged.connect(self.rehighlight_rules)
        editor.selectionChanged.connect(self.rehighlight_rules)

    def rehighlight_rules(self):
        cursor = self.editor.textCursor()
        position = (cursor.anchor(), cursor.position())
        if self._updating_rule_formats or position == self._rule_cursor:
            return
        self._rule_cursor = position
        if self.editor.editor_language == "org" and self.document() is not None:
            self._updating_rule_formats = True
            try:
                first = self.document().findBlock(cursor.selectionStart()).blockNumber()
                last = self.document().findBlock(cursor.selectionEnd()).blockNumber()
                current = {row for row in self.editor.horizontal_rules if first <= row <= last}
                affected = current | getattr(self, "_active_rules", set())
                self._active_rules = current
                for row in affected:
                    block = self.document().findBlockByNumber(row)
                    if block.isValid():
                        self.rehighlightBlock(block)
            finally:
                self._updating_rule_formats = False
            self.editor.viewport().update()

    def rebuild(self):
        previous, self.spans = self.spans, {}
        old_decorations, self.decorations = self.decorations, {}
        if self.editor.editor_language != "org":
            self.rehighlight()
            return
        data = prepare_org_highlights(self.app.parser, self.app.document.text,
                                      self.app.theme, self.app.area_font("editor").pointSizeF(),
                                      self.editor.plain_urls())
        self.apply_prepared(data, previous, old_decorations)

    def apply_prepared(self, data, previous=None, old_decorations=None):
        previous = self.spans if previous is None else previous
        old_decorations = self.decorations if old_decorations is None else old_decorations
        self.spans, self.decorations, source_blocks, horizontal_rules = data
        self.editor.set_source_blocks(source_blocks)
        old_rules = self.editor.horizontal_rules
        self.editor.set_horizontal_rules(horizontal_rules)
        rows = (previous.keys() | self.spans.keys() | old_decorations.keys()
                | self.decorations.keys() | old_rules | self.editor.horizontal_rules)
        from .text_index import text_index
        with text_index(self.editor).formatting():
            for row in rows:
                if (previous.get(row) != self.spans.get(row)
                        or old_decorations.get(row) != self.decorations.get(row)
                        or row in old_rules or row in self.editor.horizontal_rules):
                    block = self.document().findBlockByNumber(row)
                    if block.isValid():
                        self.rehighlightBlock(block)

    def highlightBlock(self, text):
        for start, length, fmt in self.spans.get(self.currentBlock().blockNumber(), []):
            self.setFormat(start, length, fmt)
        # Add emphasis decorations without replacing the underlying heading,
        # nested emphasis, table, or hyperlink styles.
        for start, length, decoration in self.decorations.get(self.currentBlock().blockNumber(), []):
            run_start = start
            previous = self.format(start)
            previous.merge(decoration)
            for position in range(start + 1, start + length):
                current = self.format(position)
                current.merge(decoration)
                if current != previous:
                    self.setFormat(run_start, position - run_start, previous)
                    run_start, previous = position, current
            self.setFormat(run_start, start + length - run_start, previous)
        block = self.currentBlock()
        if (block.blockNumber() in self.editor.horizontal_rules
                and not self.editor.editing_horizontal_rule(block)):
            hidden = QTextCharFormat()
            hidden.setForeground(QColor(Qt.GlobalColor.transparent))
            self.setFormat(0, len(text), hidden)
