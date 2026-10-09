"""Theme-aware whole-buffer highlighting for Python, QSS, and TOML."""
from PySide6.QtCore import QTimer
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor, QFont
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token


def token_format(token, theme):
    key, syntax = "colors.foreground", "foreground"
    if token in Token.Keyword:
        key, syntax = "org.code", "keyword"
    elif token in Token.String:
        key, syntax = "org.done", "string"
    elif token in Token.Comment:
        key, syntax = "colors.muted", "comment"
    elif token in Token.Number:
        key, syntax = "org.todo", "number"
    elif token in Token.Name.Function or token in Token.Name.Class or token in Token.Name.Tag or token in Token.Name.Namespace or token in Token.Name.Decorator:
        key, syntax = "org.link", "name"
    elif token in Token.Error:
        key, syntax = "org.todo", "error"
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(theme.get("syntax." + syntax, theme.get(key))))
    if token in Token.Keyword:
        fmt.setFontWeight(QFont.Weight.Bold)
    if token in Token.Comment:
        fmt.setFontItalic(True)
    return fmt


class CodeHighlighter(QSyntaxHighlighter):
    def __init__(self, editor, app, language):
        self.spans = {}
        self.text = None
        self.app = app
        self.language = language
        self.lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
        super().__init__(editor.document())
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.rebuild)
        self.document().contentsChanged.connect(self.changed)
        editor.code_highlighter = self
        self.rebuild()

    def changed(self):
        if self.document() is not None and self.document().toPlainText() != self.text:
            self.timer.start()

    def rebuild(self):
        self.timer.stop()
        if self.document() is None:
            return
        self.text = self.document().toPlainText()
        self.spans = {}
        row, column = 0, 0
        for token, value in lex(self.text, self.lexer):
            fmt = token_format(token, self.app.theme)
            pieces = value.split("\n")
            for i, piece in enumerate(pieces):
                length = len(piece.encode("utf-16-le")) // 2
                if length:
                    self.spans.setdefault(row, []).append((column, length, fmt))
                    column += length
                if i < len(pieces) - 1:
                    row += 1
                    column = 0
        self.rehighlight()

    def highlightBlock(self, text):
        for start, length, fmt in self.spans.get(self.currentBlock().blockNumber(), []):
            self.setFormat(start, length, fmt)


class PythonHighlighter(CodeHighlighter):
    def __init__(self, editor, app):
        super().__init__(editor, app, "python")
        # Keep the public attribute used by existing Python customizations.
        editor.python_highlighter = self
