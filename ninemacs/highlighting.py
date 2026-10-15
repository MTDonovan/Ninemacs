"""Theme-aware whole-buffer highlighting for Python, QSS, and TOML."""
from PySide6.QtCore import QTimer
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor, QFont
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token


def reading_style(theme, language):
    """Opt-in HTML source-block palette using the editor's token formats."""
    from pygments.style import Style
    from pygments.token import STANDARD_TYPES
    styles = {}
    for token in STANDARD_TYPES:
        fmt = token_format(token, theme, language)
        parts = ["noinherit", fmt.foreground().color().name()]
        if fmt.fontWeight() >= QFont.Weight.Bold:
            parts.append("bold")
        if fmt.fontItalic():
            parts.append("italic")
        styles[token] = " ".join(parts)
    return type("EditorReadingStyle", (Style,), {
        "background_color": theme.get("colors.codebg"), "styles": styles,
    })


def token_format(token, theme, language=None):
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
    color = theme.get("syntax." + syntax, theme.get(key))
    python = language == "python"
    if python:
        # More specific settings inherit the former broad token colors.
        # Pygments decides the categories; this layer only styles them.
        category = None
        if token in Token.Keyword.Constant or token in Token.Name.Constant:
            category = "constant"
        elif token in Token.Name.Function:
            category = "function"
        elif token in Token.Name.Class:
            category = "class"
        elif token in Token.Name.Decorator:
            category = "decorator"
        elif token in Token.Name.Namespace:
            category = "namespace"
        elif token in Token.Name.Builtin.Pseudo:
            category = "self"
            color = theme.get("syntax.builtin", color)
        elif token in Token.Name.Builtin or token in Token.Name.Exception:
            category = "builtin"
        elif token in Token.Operator:
            category = "operator"
        elif token in Token.Punctuation:
            category = "punctuation"
        elif token in Token.String.Doc:
            category = "docstring"
        elif token in Token.String.Escape:
            category = "escape"
        elif token in Token.String.Interpol:
            category = "interpolation"
        if category:
            color = theme.get("syntax." + category, color)
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if token in Token.Keyword:
        fmt.setFontWeight(QFont.Weight.Bold)
    if token in Token.Comment or python and token in Token.String.Doc:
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
        formats = {}
        for token, value in lex(self.text, self.lexer):
            if token not in formats:
                formats[token] = token_format(token, self.app.theme, self.language)
            fmt = formats[token]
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
