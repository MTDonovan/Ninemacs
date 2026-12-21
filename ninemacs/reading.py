"""Source line gutters and bidirectional scrolling for formatted Org text."""
from bisect import bisect_right
from PySide6.QtCore import QObject, QPointF, QTimer, QEvent, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QTextCursor, QTextDocument, QTextFormat, QTextTable
from PySide6.QtWidgets import QTextBrowser, QWidget
from .images import fitted, load_image
from .text_widgets import LineNumberArea, paint_numbers
from .novelist import side_margin, update_border
from .read_patch import ReadPatcher, heading_line

class FoldChevrons(QWidget):
    """Fold chevrons in the margin left of Read's text, like Wikipedia's.

    A chevron shows on a folded heading, and on an open one while the mouse
    is over it. Clicking it folds or unfolds the heading.
    """

    SIZE = 4.5  # half the chevron's width, in pixels

    def __init__(self, browser):
        super().__init__(browser)
        self.browser = browser
        self.hovered = None
        self.setMouseTracking(True)
        self.hide()

    def rows(self):
        """(line, centre y, half height) of heading rows visible in the viewport."""
        browser = self.browser
        scroll = browser.verticalScrollBar().value()
        height = browser.viewport().height()
        rows = []
        for block in browser.heading_blocks():
            text_layout = block.layout()
            if not text_layout.lineCount():
                continue
            first = text_layout.lineAt(0)
            centre = text_layout.position().y() + first.y() + first.height() / 2 - scroll
            if centre < -first.height():
                continue
            if centre > height + first.height():
                break
            rows.append((heading_line(block), centre, first.height() / 2))
        return rows

    def row_at(self, y):
        return next((line for line, centre, half in self.rows() if abs(y - centre) <= half), None)

    def folded(self):
        return getattr(self.browser.window(), "folded", set())

    def set_hovered(self, line):
        if line != self.hovered:
            self.hovered = line
            self.update()

    def paintEvent(self, event):
        theme = getattr(self.browser, "theme", None)
        muted = QColor(theme.get("colors.muted")) if theme else self.palette().mid().color()
        strong = QColor(theme.get("colors.foreground")) if theme else self.palette().text().color()
        folded = self.folded()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = self.width() - 10 - self.SIZE
        for line, centre, _half in self.rows():
            closed = line in folded
            if not closed and line != self.hovered:
                continue
            pen = QPen(strong if line == self.hovered else muted, 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            s = self.SIZE
            if closed:   # >
                points = [QPointF(x - s / 2, centre - s), QPointF(x + s / 2, centre), QPointF(x - s / 2, centre + s)]
            else:        # v
                points = [QPointF(x - s, centre - s / 2), QPointF(x, centre + s / 2), QPointF(x + s, centre - s / 2)]
            painter.drawPolyline(points)

    def mouseMoveEvent(self, event):
        line = self.row_at(event.position().y())
        self.set_hovered(line)
        self.setCursor(Qt.CursorShape.PointingHandCursor if line is not None else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, event):
        self.set_hovered(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        line = self.row_at(event.position().y())
        app = self.browser.window()
        if line is not None and event.button() == Qt.MouseButton.LeftButton and hasattr(app, "toggle_fold"):
            app.toggle_fold(line)
            event.accept()
            return
        super().mousePressEvent(event)


SOURCE_BLOCK_STATE = 1001
DESCRIPTION_BLOCK_STATE = 1002


class NumberedBrowser(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.source_map = []
        self.block_numbers = {}
        self.source_lines = 1
        self.description_layouts = []
        self.image_widths = []
        self._image_viewport = 0
        self.line_numbers = False
        self.gutter = LineNumberArea(self)
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.gutter.update())
        self.document().documentLayout().documentSizeChanged.connect(lambda *_: self.gutter.update())
        self.update_gutter_width()
        self.padding_timer = QTimer(self)
        self.padding_timer.setSingleShot(True)
        self.padding_timer.timeout.connect(self.update_scroll_padding)
        self.document().documentLayout().documentSizeChanged.connect(lambda *_: self.padding_timer.start(0))
        # The Read document is never edited by hand, so recording undo steps
        # for patches is wasted work.
        self.document().setUndoRedoEnabled(False)
        self.patcher = ReadPatcher(self.document(), prepare_document)
        self.reading_column = False
        self._heading_blocks = None
        self.chevrons = FoldChevrons(self)
        self.document().contentsChanged.connect(self._headings_changed)
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.chevrons.update())
        self.document().documentLayout().documentSizeChanged.connect(lambda *_: self.chevrons.update())
        self.viewport().setMouseTracking(True)

    def _headings_changed(self):
        self._heading_blocks = None
        self.chevrons.update()

    def heading_blocks(self):
        """The document's heading blocks, in order (cached until it changes)."""
        if self._heading_blocks is None:
            blocks, block = [], self.document().begin()
            while block.isValid():
                if heading_line(block) is not None:
                    blocks.append(block)
                block = block.next()
            self._heading_blocks = blocks
        return self._heading_blocks

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if self.chevrons.isVisible():
            self.chevrons.set_hovered(self.heading_line_at(event.position().toPoint()))

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Leave and not self.chevrons.underMouse():
            self.chevrons.set_hovered(None)
        return super().viewportEvent(event)

    def contextMenuEvent(self, event):
        # The editor's event filter normally builds this menu; this covers
        # widgets it does not manage.
        menu = self.createStandardContextMenu(event.pos())
        self.extend_context_menu(menu, event.pos())
        self.show_menu(menu, event.globalPos())

    def extend_context_menu(self, menu, position):
        """Put a State submenu first when right-clicking an Org heading."""
        line = self.heading_line_at(position)
        app = self.window()
        if line is None or not hasattr(app, "state_menu"):
            return
        states = app.state_menu(line, menu)
        if states is None:
            return
        first = menu.actions()[0] if menu.actions() else None
        menu.insertMenu(first, states)
        if first is not None:
            menu.insertSeparator(first)

    def show_menu(self, menu, position):
        """Run a popup menu at a global position (tests replace this)."""
        menu.exec(position)
        menu.deleteLater()

    def heading_line_at(self, position):
        """Source line of the Read heading at a viewport position, or None."""
        return heading_line(self.cursorForPosition(position).block())

    def setHtml(self, html):
        self.patcher.forget()
        super().setHtml(html)

    def setPlainText(self, text):
        self.patcher.forget()
        super().setPlainText(text)

    def clear(self):
        self.patcher.forget()
        super().clear()

    def show_html(self, html):
        """Show html, replacing only the sections that changed when possible.

        Returns True when the document was patched in place.
        """
        if self.patcher.patch(html):
            return True
        self.setHtml(html)
        prepare_document(self.document())
        self.patcher.shown(html)
        return False

    def loadResource(self, kind, url):
        # setHtml runs on every edit; reuse decoded images until the file changes.
        if kind != QTextDocument.ResourceType.ImageResource or not url.isLocalFile():
            return super().loadResource(kind, url)
        return load_image(url.toLocalFile())

    def refit_images(self):
        """Resize displayed images to the pane's width without re-rendering.

        Returns False when the last render happened while the pane was too
        narrow to measure, so the caller re-renders once it has room.
        """
        if not self.image_widths:
            return True
        viewport = self.viewport().width()
        if any(margin is None for _, margin, _ in self.image_widths):
            # Rendered while too narrow to measure; re-render once it has room.
            return viewport == self._image_viewport
        fragments = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and fmt.toImageFormat().name().startswith("file:"):
                    fragments.append(fragment)
                it += 1
            block = block.next()
        if len(fragments) != len(self.image_widths):
            # A custom renderer added or removed images; leave them as rendered.
            self.image_widths = []
            return True
        cursor = None
        for fragment, (wanted, margin, ratio) in zip(fragments, self.image_widths):
            fmt = fragment.charFormat().toImageFormat()
            width = fitted(wanted, viewport - margin)
            if round(fmt.width()) == width:
                continue
            fmt.setHeight(max(1, round(width * ratio)))
            fmt.setWidth(width)
            if cursor is None:
                cursor = QTextCursor(self.document())
                cursor.beginEditBlock()
            cursor.setPosition(fragment.position())
            cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(fmt)
        if cursor is not None:
            cursor.endEditBlock()
        return True

    def pad_source_blocks(self):
        pad_source_blocks(self.document())

    def pad_description_tables(self):
        pad_description_tables(self.document())

    def update_source_map(self, source_lines):
        self.source_lines = source_lines
        mapping, numbers, seen = [], {}, set()
        block = self.document().begin()
        while block.isValid():
            # Empty horizontal-rule blocks retain anchors in their block char
            # format rather than a text fragment.
            anchors = [(name, block.position()) for name in block.charFormat().anchorNames()]
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                anchors.extend((name, fragment.position()) for name in fragment.charFormat().anchorNames())
                it += 1
            for name, position in anchors:
                if name.startswith("source-") and name[7:].isdigit():
                    line = int(name[7:])
                    if line not in seen:
                        mapping.append((line, position))
                        numbers.setdefault(block.blockNumber(), line + 1)
                        seen.add(line)
            block = block.next()
        self.source_map = sorted(mapping)
        self.block_numbers = numbers
        self.update_gutter_width()

    def update_code_source_map(self):
        mapping = []
        block = self.document().begin()
        while block.isValid():
            mapping.append((block.blockNumber(), block.position()))
            block = block.next()
        self.source_map = mapping
        self.source_lines = len(mapping)
        self.block_numbers = {line: line + 1 for line, _ in mapping}
        self.update_gutter_width()

    def update_gutter_width(self):
        width = (14 + self.fontMetrics().horizontalAdvance("9") * len(str(max(1, self.source_lines)))) if self.line_numbers else 0
        side = side_margin(self, width)
        if (self.viewportMargins().left(), self.viewportMargins().right()) != (width + side, side):
            self.setViewportMargins(width + side, 0, side, 0)
        self.gutter.setVisible(self.line_numbers)
        self.gutter.setGeometry(self.contentsRect().left() + side, self.contentsRect().top(), width, self.contentsRect().height())
        self.gutter.update()
        # Fold chevrons sit in the margin just left of the text column.
        chevrons = getattr(self, "chevrons", None)
        if chevrons is None:  # still in __init__
            update_border(self)
            return
        room = side + width
        show = getattr(self, "reading_column", False) and room >= 18
        if show:
            chevrons.setGeometry(self.contentsRect().left(), self.contentsRect().top(), room, self.viewport().height())
            chevrons.raise_()
        chevrons.setVisible(show)
        if not show:
            chevrons.hovered = None
        update_border(self)

    def set_line_numbers(self, visible):
        # Keep the former method for user configurations; Read has no gutter.
        self.line_numbers = False
        self.update_gutter_width()

    def update_scroll_padding(self):
        frame = self.document().rootFrame()
        fmt = frame.frameFormat()
        block = self.document().lastBlock()
        while not block.text() and block.previous().isValid():
            block = block.previous()
        layout = block.layout()
        line = layout.lineAt(layout.lineCount() - 1) if layout.lineCount() else None
        top = self.document().documentLayout().blockBoundingRect(block).top() + (line.y() if line else 0)
        body_height = self.document().documentLayout().documentSize().height() - fmt.bottomMargin()
        extra = max(self.document().documentMargin(), self.viewport().height() + top - self.document().documentMargin() - body_height)
        if abs(fmt.bottomMargin() - extra) > 0.5:
            fmt.setBottomMargin(extra)
            frame.setFrameFormat(fmt)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self.update_gutter_width()
        if hasattr(self, "padding_timer"):
            self.padding_timer.start(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "gutter"):
            self.update_gutter_width()
            if hasattr(self, "padding_timer"):
                self.padding_timer.start(0)

    def paint_line_numbers(self, event):
        layout = self.document().documentLayout()
        offset = self.viewport().pos().y() - self.gutter.pos().y() - self.verticalScrollBar().value()
        rows = []
        for block_number, number in self.block_numbers.items():
            block = self.document().findBlockByNumber(block_number)
            rect = layout.blockBoundingRect(block)
            rows.append((number, rect.top() + offset, rect.height()))
        paint_numbers(self, event, rows)


def prepare_document(document):
    """Apply the padding Qt's HTML import cannot express to a Read document."""
    # One edit block: each frame format change otherwise relays out the whole
    # document, which cost ~100 ms on a 100 KB README.
    batch = QTextCursor(document)
    batch.beginEditBlock()
    try:
        _pad_source_blocks(document)
        _pad_description_tables(document)
        _use_heading_sizes(document)
    finally:
        batch.endEditBlock()


def _use_heading_sizes(document):
    """Let headings use the sizes in the rendered HTML.

    Qt's import scales all text in an <hN> by a heading-level adjustment
    that overrides font-size, so a TODO keyword, tags and the fold arrow
    came out as large as the title.
    """
    adjustment = QTextFormat.Property.FontSizeAdjustment
    cursor = QTextCursor(document)
    block = document.begin()
    while block.isValid():
        if block.blockFormat().headingLevel():
            changes = []
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.hasProperty(adjustment):
                    fmt.clearProperty(adjustment)
                    changes.append((fragment.position(), fragment.length(), fmt))
                it += 1
            for start, length, fmt in changes:
                cursor.setPosition(start)
                cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
                cursor.setCharFormat(fmt)
            fmt = block.charFormat()
            if fmt.hasProperty(adjustment):
                fmt.clearProperty(adjustment)
                QTextCursor(block).setBlockCharFormat(fmt)
        block = block.next()


def pad_source_blocks(document):
    batch = QTextCursor(document)
    batch.beginEditBlock()
    try:
        _pad_source_blocks(document)
    finally:
        batch.endEditBlock()


def pad_description_tables(document):
    batch = QTextCursor(document)
    batch.beginEditBlock()
    try:
        _pad_description_tables(document)
    finally:
        batch.endEditBlock()


def _pad_source_blocks(document):
    frames = list(document.rootFrame().childFrames())
    while frames:
        frame = frames.pop()
        frames.extend(frame.childFrames())
        if frame.firstCursorPosition().block().userState() == SOURCE_BLOCK_STATE:
            fmt = frame.frameFormat()
            fmt.setPadding(12)
            frame.setFrameFormat(fmt)


def _pad_description_tables(document):
    frames = list(document.rootFrame().childFrames())
    found = False
    while frames:
        table = frames.pop()
        frames.extend(table.childFrames())
        if (not isinstance(table, QTextTable) or
                table.firstCursorPosition().block().userState() != DESCRIPTION_BLOCK_STATE):
            continue
        found = True
        fmt = table.format()
        fmt.setBorder(0)
        fmt.setCellPadding(0)
        fmt.setCellSpacing(0)
        fmt.setTopMargin(6)
        fmt.setBottomMargin(8)
        table.setFormat(fmt)
        for row in range(table.rows()):
            for column in range(table.columns()):
                cell = table.cellAt(row, column)
                if cell.column() != column:
                    continue
                cell_format = cell.format().toTableCellFormat()
                cell_format.setTopPadding(0)
                cell_format.setBottomPadding(8)
                cell_format.setLeftPadding(0)
                cell_format.setRightPadding(8 if column == 0 else
                                           16 if column == 1 and table.columns() == 3 else 0)
                cell.setFormat(cell_format)
                cursor = cell.firstCursorPosition()
                if cursor.currentList():
                    cursor.currentList().remove(cursor.block())
                block_format = cursor.blockFormat()
                block_format.setTopMargin(0)
                block_format.setBottomMargin(0)
                cursor.setBlockFormat(block_format)
    # Qt can carry a preceding HTML list onto empty blocks around a table.
    # Those importer artifacts must not acquire visible list numbers.
    if not found:
        return
    block = document.begin()
    while block.isValid():
        if not block.text() and block.textList():
            names = block.charFormat().anchorNames()
            if not any(name.startswith('source-') for name in names):
                block.textList().remove(block)
        block = block.next()


class ScrollSync(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.busy = False
        self.last_source = app.editor
        self.points = []
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        for widget in (app.editor, app.preview):
            widget.verticalScrollBar().valueChanged.connect(lambda value, w=widget: self.scrolled(w, value))
            widget.verticalScrollBar().rangeChanged.connect(self.schedule)
            widget.installEventFilter(self)
            widget.viewport().installEventFilter(self)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Resize:
            self.schedule()
        return False

    def schedule(self, *_):
        if self is not self.app.scroll_sync:
            return
        self.timer.start(0)

    def refresh(self):
        if self is not self.app.scroll_sync:
            return
        editor, reading = self.app.editor, self.app.preview
        refit = reading.refit_images()
        if not refit or any((reading.viewport().width() < boundary) != stacked
               for boundary, stacked in reading.description_layouts):
            # Qt has no CSS media queries. Reflow at the recorded table
            # breakpoints, retaining the selected words and scroll position.
            from .editing import Text
            from .org_actions import remap
            source = Text(reading)
            before, anchor, point = source.value, source.anchor, source.position
            scroll = reading.verticalScrollBar().value()
            self.app.render_preview()
            after = reading.toPlainText()
            edits = [(0, len(before), after)]
            def endpoint(position):
                mapped = remap(position, edits, before)
                if position < len(before) and not before[position].isspace():
                    while mapped < len(after) and after[mapped].isspace():
                        mapped += 1
                return mapped
            self.busy = True
            try:
                source.select(endpoint(anchor), endpoint(point))
                reading.verticalScrollBar().setValue(scroll)
            finally:
                self.busy = False
        source_max, read_max = editor.verticalScrollBar().maximum(), reading.verticalScrollBar().maximum()
        points = [(0, 0)]
        for line, position in reading.source_map:
            source_block = editor.document().findBlockByNumber(line)
            if not source_block.isValid() or not source_block.isVisible():
                continue
            read_block = reading.document().findBlock(position)
            layout = read_block.layout()
            text_line = layout.lineForTextPosition(position - read_block.position())
            y = reading.document().documentLayout().blockBoundingRect(read_block).top()
            if text_line.isValid():
                y += text_line.y()
            x = source_block.firstLineNumber()
            y = max(0, min(read_max, y - reading.document().documentMargin()))
            if 0 < x < source_max and 0 < y < read_max and x > points[-1][0] and y > points[-1][1]:
                points.append((x, y))
        if source_max > 0 and read_max > 0:
            points.append((source_max, read_max))
        self.points = points
        self.scrolled(self.last_source, self.last_source.verticalScrollBar().value())

    def scrolled(self, widget, value):
        if self is not self.app.scroll_sync or self.busy or self.app.mode != "split":
            return
        self.last_source = widget
        if len(self.points) < 2:
            return
        forward = widget is self.app.editor
        pairs = self.points if forward else [(y, x) for x, y in self.points]
        index = max(0, min(len(pairs) - 2, bisect_right([p[0] for p in pairs], value) - 1))
        a, b = pairs[index], pairs[index + 1]
        target = a[1] + (value - a[0]) * (b[1] - a[1]) / max(1, b[0] - a[0])
        other = self.app.preview if forward else self.app.editor
        if value == widget.verticalScrollBar().maximum():
            target = other.verticalScrollBar().maximum()
        elif value == 0:
            target = 0
        self.busy = True
        try:
            other.verticalScrollBar().setValue(round(target))
        finally:
            self.busy = False
