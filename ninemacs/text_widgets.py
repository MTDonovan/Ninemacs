"""A block insertion cursor without Qt's destructive overwrite mode."""
from PySide6.QtCore import QTimer, QRectF, QRect, Qt, QEvent
from PySide6.QtGui import QPainter, QColor, QTextCursor, QFontMetricsF, QTextCharFormat
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget, QTextEdit
from .novelist import side_margin, update_border


class LineNumberArea(QWidget):
    def paintEvent(self, event):
        self.parent().paint_line_numbers(event)


def paint_numbers(widget, event, rows):
    painter = QPainter(widget.gutter)
    theme = getattr(widget, "theme", None)
    painter.fillRect(event.rect(), QColor(theme.get("colors.panel")) if theme else widget.palette().base().color())
    painter.setPen(QColor(theme.get("editor.line_number_color", theme.get("colors.muted"))) if theme else widget.palette().text().color())
    painter.setFont(widget.font())
    for number, top, height in rows:
        if number is not None and top + height >= event.rect().top() and top <= event.rect().bottom():
            painter.drawText(QRect(0, round(top), widget.gutter.width() - 7, round(height)),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, str(number))
    painter.end()


class BlockTextEdit(QPlainTextEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Reserve viewport space below the final line in every editor.
        self.setCenterOnScroll(True)
        self.indent_guides = False
        self.line_numbers = True
        self.gutter = LineNumberArea(self)
        self.blockCountChanged.connect(self.update_gutter_width)
        self.updateRequest.connect(self.update_gutter)
        self.update_gutter_width()
        self.block_cursor = True
        self._cursor_visible = True
        self.setCursorWidth(0)
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._blink)
        self.cursorPositionChanged.connect(self.reset_cursor_blink)
        self.selectionChanged.connect(self.reset_cursor_blink)
        self.textChanged.connect(self.reset_cursor_blink)
        self.cursorPositionChanged.connect(self.match_delimiters)
        self.textChanged.connect(self.match_delimiters)
        self.match_positions = ()
        self._match_cache = None

    def keyPressEvent(self, event):
        if getattr(self, "editor_language", None) in ("python", "qss", "toml", "text") and not self.isReadOnly():
            modifiers = event.modifiers()
            if (self.editor_language == "python"
                    and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)):
                from .tabs import newline
                newline(self)
                return
            if event.key() == Qt.Key.Key_Tab and modifiers == Qt.KeyboardModifier.NoModifier:
                from .tabs import indent
                indent(self)
                return
            if event.key() == Qt.Key.Key_Backtab and modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
                from .tabs import indent
                indent(self, outdent=True)
                return
        super().keyPressEvent(event)

    def update_gutter_width(self, *_):
        width = (14 + self.fontMetrics().horizontalAdvance("9") * len(str(max(1, self.blockCount())))) if self.line_numbers else 0
        side = side_margin(self, width)
        if (self.viewportMargins().left(), self.viewportMargins().right()) != (width + side, side):
            self.setViewportMargins(width + side, 0, side, 0)
        self.gutter.setVisible(self.line_numbers)
        self.gutter.setGeometry(self.contentsRect().left() + side, self.contentsRect().top(), width, self.contentsRect().height())
        self.gutter.update()
        update_border(self)

    def set_line_numbers(self, visible):
        self.line_numbers = bool(visible)
        self.update_gutter_width()

    def set_indent_guides(self, visible):
        self.indent_guides = bool(visible)
        self.viewport().update()

    def update_gutter(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self.update_gutter_width()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.PaletteChange) and hasattr(self, "gutter"):
            self.update_gutter_width()

    def paint_line_numbers(self, event):
        rows = []
        block = self.firstVisibleBlock()
        offset = self.viewport().pos().y() - self.gutter.pos().y()
        while block.isValid():
            top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top() + offset
            height = self.blockBoundingRect(block).height()
            if top > self.gutter.height():
                break
            if block.isVisible():
                rows.append((block.blockNumber() + 1, top, height))
            block = block.next()
        paint_numbers(self, event, rows)

    def match_delimiters(self):
        # Positions in QTextCursor are UTF-16; Python string positions are not.
        from .editing import Text
        cursor = self.textCursor()
        # Most keystrokes are not next to a delimiter. Inspect only the current
        # line before asking for a document snapshot or a lexical scan.
        line, column = cursor.block().text(), cursor.positionInBlock()
        from .text_index import text_index
        index = text_index(self)
        column = len(line.encode("utf-16-le")[:column * 2].decode("utf-16-le", errors="ignore"))
        nearby = line[column:column + 1] in "()[]{}" and column < len(line)
        nearby = nearby or column > 0 and line[column - 1] in "()[]{}"
        if not nearby:
            if self.match_positions:
                self.match_positions = ()
                self.setExtraSelections([s for s in self.extraSelections()
                                        if not s.format.property(QTextCharFormat.Property.UserProperty + 1)])
            return
        source = Text(self)
        text, pos = source.value, source.position
        highlighter = getattr(self, "code_highlighter", None)
        language = getattr(highlighter, "language", None)
        cache_key = (index.generation, language)
        if getattr(self, "_match_cache", None) != cache_key:
            if highlighter and hasattr(highlighter, "match_pairs"):
                if highlighter.source_key() != highlighter._key:
                    highlighter.schedule_rebuild()
                    if highlighter.source_key() != highlighter._key:
                        # Matching follows the same lexed snapshot as syntax
                        # colors. A large pending scan must not block a key.
                        self.match_positions = ()
                        self.setExtraSelections([s for s in self.extraSelections()
                                                if not s.format.property(QTextCharFormat.Property.UserProperty + 1)])
                        return
                matches = highlighter.match_pairs
            else:
                import re
                stack, matches = [], {}
                pairs = dict(zip("([{", ")]}"))
                for match in re.finditer(r"[()\[\]{}]", text):
                    char, i = match[0], match.start()
                    if char in "([{":
                        stack.append((char, i))
                    elif stack and pairs.get(stack[-1][0]) == char:
                        _, opening = stack.pop()
                        matches[opening], matches[i] = i, opening
                    else:
                        stack.clear()
            self._match_cache, self._match_pairs = cache_key, matches
        index = pos if pos < len(text) and text[pos] in "()[]{}" else pos - 1
        found = self._match_pairs.get(index)
        self.match_positions = (index, found) if found is not None else ()
        existing = [s for s in self.extraSelections() if not s.format.property(QTextCharFormat.Property.UserProperty + 1)]
        theme = getattr(self, "theme", None)
        for i in self.match_positions:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(self.document())
            selection.cursor.setPosition(text_index(self).utf16(i))
            selection.cursor.setPosition(text_index(self).utf16(i + 1), QTextCursor.MoveMode.KeepAnchor)
            selection.format.setBackground(QColor(theme.get("colors.selection")) if theme else QColor("#d6e9ba"))
            selection.format.setForeground(QColor(theme.get("colors.accent")) if theme else QColor("#486b12"))
            selection.format.setFontUnderline(True)
            selection.format.setProperty(QTextCharFormat.Property.UserProperty + 1, True)
            existing.append(selection)
        self.setExtraSelections(existing)

    def set_block_cursor(self, enabled):
        self.block_cursor = bool(enabled)
        self.setCursorWidth(0 if enabled else 1)
        self.reset_cursor_blink()

    def reset_cursor_blink(self):
        self._cursor_visible = True
        self._blink_timer.stop()
        duration = QApplication.styleHints().cursorFlashTime()
        if duration > 0 and self.hasFocus() and not self.isReadOnly() and self.block_cursor and not self.textCursor().hasSelection():
            self._blink_timer.start(max(100, duration // 2))
        self.viewport().update()

    def _blink(self):
        self._cursor_visible = not self._cursor_visible
        self.viewport().update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.reset_cursor_blink()

    def focusOutEvent(self, event):
        self._blink_timer.stop()
        self._cursor_visible = True
        super().focusOutEvent(event)
        self.viewport().update()

    def block_cursor_rect(self):
        cursor = self.textCursor()
        rect = QRectF(self.cursorRect(cursor))
        following = QTextCursor(cursor)
        following.movePosition(QTextCursor.MoveOperation.NextCharacter)
        next_rect = self.cursorRect(following)
        # Use the laid-out glyph's width, including Unicode, tabs and headings.
        width = next_rect.left() - rect.left() if next_rect.top() == rect.top() else 0
        if width <= 0:
            font = cursor.charFormat().font()
            font = font.resolve(self.font())
            width = QFontMetricsF(font).horizontalAdvance(" ")
        rect.setWidth(max(2.0, width))
        return rect

    def paintEvent(self, event):
        super().paintEvent(event)
        from .indent_guides import paint_guides
        paint_guides(self, event)
        if not self.block_cursor or self.isReadOnly():
            return
        rect = self.block_cursor_rect()
        if not rect.intersects(QRectF(self.viewport().rect())):
            return
        painter = QPainter(self.viewport())
        if self.hasFocus():
            if self._cursor_visible:
                # Invert the existing pixels so the character under the block
                # remains readable, including highlighted code and emoji.
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
                painter.fillRect(rect, QColor("white"))
        else:
            painter.setPen(self.palette().text().color())
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.end()
