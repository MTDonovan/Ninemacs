from PySide6.QtCore import Qt
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor, QFont, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token
from pygments.util import ClassNotFound
from .text_widgets import BlockTextEdit
from .highlighting import token_format


def qt_offset(text, offset):
    return len(text[:offset].encode("utf-16-le")) // 2


class OrgEditor(BlockTextEdit):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("orgEditor")
        self.fill_column = 70
        self.setTabStopDistance(32)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.ShiftModifier and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if self.app.shift_heading(-1 if event.key() == Qt.Key.Key_Left else 1):
                return
        if event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            line = self.textCursor().blockNumber()
            if any(h.line == line for h in self.app.parser.headings):
                self.app.toggle_fold(line)
                return
        super().keyPressEvent(event)

    def goto_line(self, line):
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return
        if not block.isVisible():
            self.app.folded.clear()
            self.app.apply_folds()
            self.app.render_preview()
        cursor = QTextCursor(block)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.setFocus()


class OrgHighlighter(QSyntaxHighlighter):
    def __init__(self, editor, app):
        super().__init__(editor.document())
        self.app = app
        self.spans = {}

    def rebuild(self):
        self.spans = {}
        text = self.app.document.text
        lines = text.split("\n")
        starts, pos = [], 0
        for line in lines:
            starts.append(pos)
            pos += len(line) + 1
        def add(start, end, fmt):
            import bisect
            row = max(0, bisect.bisect_right(starts, start) - 1)
            while row < len(lines) and starts[row] < end:
                a, b = max(start - starts[row], 0), min(end - starts[row], len(lines[row]))
                if b > a:
                    qa, qb = qt_offset(lines[row], a), qt_offset(lines[row], b)
                    self.spans.setdefault(row, []).append((qa, qb - qa, fmt))
                row += 1
        def format(color=None, bold=False, italic=False):
            fmt = QTextCharFormat()
            if color:
                fmt.setForeground(QColor(color))
            if bold:
                fmt.setFontWeight(QFont.Weight.Bold)
            fmt.setFontItalic(italic)
            return fmt
        theme = self.app.theme
        tables = []
        code_bodies = []
        for e in self.app.parser.elements:
            if e.kind == "org_table":
                tables.append(e)
            if e.kind == "heading":
                f = format(theme.get("org.heading"), True)
                f.setFontPointSize(self.app.area_font("editor").pointSizeF() * theme.get("org.heading_size", 1.18))
                add(e.start, e.start + len(e.text.split("\n", 1)[0]), f)
                if e.attrs["todo"]:
                    import re
                    prefix = re.match(r"\*+[ \t]+", e.text)
                    if prefix:
                        start = e.start + prefix.end()
                        key = "org.done" if e.attrs["todo"] in self.app.parser.done_states else "org.todo"
                        add(start, start + len(e.attrs["todo"]), format(theme.get(key), True))
            elif e.kind in ("bold", "italic", "code", "verbatim", "regular_link", "todo_keyword", "tags", "timestamp", "special_keyword", "property_drawer"):
                colors = {"code":"org.code", "verbatim":"org.code", "regular_link":"org.link", "todo_keyword":"org.todo"}
                color = theme.get(colors.get(e.kind, "colors.muted")) if e.kind not in ("bold", "italic") else None
                if e.kind == "todo_keyword" and e.text.strip() in self.app.parser.done_states:
                    color = theme.get("org.done")
                add(e.start, e.end, format(color, e.kind in ("bold", "todo_keyword"), e.kind == "italic"))
            elif e.kind == "src_block":
                body = next((c for c in e.children if c.kind == "src_block_body"), None)
                language = next((c.text for c in e.children if c.kind == "language"), "text")
                if body:
                    code_bodies.append((body.start, body.end))
                    try:
                        tokens = lex(body.text, get_lexer_by_name(language, stripnl=False, ensurenl=False))
                        offset = body.start
                        for token, value in tokens:
                            add(offset, offset + len(value), token_format(token, theme))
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
        self.rehighlight()

    def highlightBlock(self, text):
        for start, length, fmt in self.spans.get(self.currentBlock().blockNumber(), []):
            self.setFormat(start, length, fmt)
