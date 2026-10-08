"""Source line gutters and bidirectional scrolling for formatted Org text."""
from bisect import bisect_right
from PySide6.QtCore import QObject, QTimer, QEvent
from PySide6.QtWidgets import QTextBrowser
from .text_widgets import LineNumberArea, paint_numbers


class NumberedBrowser(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.source_map = []
        self.block_numbers = {}
        self.source_lines = 1
        self.line_numbers = True
        self.gutter = LineNumberArea(self)
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.gutter.update())
        self.document().documentLayout().documentSizeChanged.connect(lambda *_: self.gutter.update())
        self.update_gutter_width()

    def update_source_map(self, source_lines):
        self.source_lines = source_lines
        mapping, numbers, seen = [], {}, set()
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                for name in fragment.charFormat().anchorNames():
                    if name.startswith("source-") and name[7:].isdigit():
                        line = int(name[7:])
                        if line not in seen:
                            mapping.append((line, fragment.position()))
                            numbers.setdefault(block.blockNumber(), line + 1)
                            seen.add(line)
                it += 1
            block = block.next()
        self.source_map = sorted(mapping)
        self.block_numbers = numbers
        self.update_gutter_width()

    def update_gutter_width(self):
        width = (14 + self.fontMetrics().horizontalAdvance("9") * len(str(max(1, self.source_lines)))) if self.line_numbers else 0
        self.setViewportMargins(width, 0, 0, 0)
        self.gutter.setVisible(self.line_numbers)
        self.gutter.setGeometry(self.contentsRect().left(), self.contentsRect().top(), width, self.contentsRect().height())
        self.gutter.update()

    def set_line_numbers(self, visible):
        self.line_numbers = bool(visible)
        self.update_gutter_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self.update_gutter_width()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "gutter"):
            self.update_gutter_width()

    def paint_line_numbers(self, event):
        layout = self.document().documentLayout()
        offset = self.viewport().pos().y() - self.gutter.pos().y() - self.verticalScrollBar().value()
        rows = []
        for block_number, number in self.block_numbers.items():
            block = self.document().findBlockByNumber(block_number)
            rect = layout.blockBoundingRect(block)
            rows.append((number, rect.top() + offset, rect.height()))
        paint_numbers(self, event, rows)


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

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Resize:
            self.schedule()
        return False

    def schedule(self, *_):
        self.timer.start(0)

    def refresh(self):
        editor, reading = self.app.editor, self.app.preview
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
        if self.busy or self.app.mode != "split":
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
