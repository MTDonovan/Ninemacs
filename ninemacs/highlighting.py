"""Theme-aware whole-buffer highlighting for Python, QSS, and TOML."""
from PySide6.QtCore import QTimer, QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor, QFont
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token
from .text_index import text_index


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


def lexical_data(text, lexer):
    """Pure Python worker data: no widgets, Qt formats or document access."""
    spans, matches, stack = {}, {}, []
    row = column = point = 0
    pairs = dict(zip("([{", ")]}"))
    import re
    for token, value in lex(text, lexer):
        if token not in Token.String and token not in Token.Comment:
            for match in re.finditer(r"[()\[\]{}]", value):
                char, index = match[0], point + match.start()
                if char in "([{":
                    stack.append((char, index))
                elif stack and pairs[stack[-1][0]] == char:
                    _, start = stack.pop()
                    matches[start], matches[index] = index, start
                else:
                    stack.clear()
        point += len(value)
        pieces = value.split("\n")
        for i, piece in enumerate(pieces):
            length = len(piece.encode("utf-16-le")) // 2
            if length:
                spans.setdefault(row, []).append((column, length, token))
                column += length
            if i < len(pieces) - 1:
                row += 1
                column = 0
    return spans, matches


class _HighlightSignals(QObject):
    ready = Signal(object)


class _HighlightJob(QRunnable):
    def __init__(self, key, text, lexer):
        super().__init__()
        self.key, self.text, self.lexer = key, text, lexer
        self.signals = _HighlightSignals()

    def run(self):
        try:
            data = lexical_data(self.text, self.lexer)
        except Exception:
            data = None
        self.signals.ready.emit((self.key, self.text, data))


class CodeHighlighter(QSyntaxHighlighter):
    # Small buffers retain immediate public rebuild semantics. Routine edits in
    # large buffers are lexed off the GUI thread, with at most one job per view.
    background_threshold = 32768

    def __init__(self, editor, app, language):
        self.spans = {}
        self.text = None
        self.app = app
        self.language = language
        self._editor = editor
        self._key = None
        self._job = None
        self._lexed_text = None
        self._lexed_data = None
        self.match_pairs = {}
        self.lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
        super().__init__(editor.document())
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.schedule_rebuild)
        self.document().contentsChanged.connect(self.changed)
        editor.code_highlighter = self
        self.rebuild()

    def source_key(self):
        return self.document(), text_index(self._editor).generation

    def changed(self):
        if self.document() is not None and self.source_key() != self._key:
            self.timer.start()

    def schedule_rebuild(self):
        self.timer.stop()
        if self.document() is None or self.source_key() == self._key:
            return
        text = text_index(self._editor).text
        if text == self.text:
            # Frame padding and other rich-text layout changes can emit a
            # replacement-shaped content signal without changing any source.
            self._key = self.source_key()
            return
        if len(text) < self.background_threshold:
            self.rebuild()
        elif self._job is None:
            self._job = _HighlightJob(self.source_key(), text, self.lexer)
            self._job.signals.ready.connect(self._ready)
            QThreadPool.globalInstance().start(self._job)

    @Slot(object)
    def _ready(self, result):
        self._job = None
        key, text, data = result
        if self.document() is None:
            return
        if key != self.source_key():
            self.schedule_rebuild()
        elif data is not None:
            self._lexed_text, self._lexed_data = text, data
            self._apply(key, text, data)

    def rebuild(self):
        """Synchronously rebuild, including current theme overrides."""
        self.timer.stop()
        if self.document() is None:
            return
        text = text_index(self._editor).text
        if text != self._lexed_text:
            self._lexed_text, self._lexed_data = text, lexical_data(text, self.lexer)
        self._apply(self.source_key(), text, self._lexed_data)

    def _apply(self, key, text, data):
        self._key, self.text = key, text
        raw, self.match_pairs = data
        previous, self.spans = self.spans, {}
        formats = {}
        for row, spans in raw.items():
            target = []
            for start, length, token in spans:
                if token not in formats:
                    formats[token] = token_format(token, self.app.theme, self.language)
                target.append((start, length, formats[token]))
            self.spans[row] = target
        # Only rows with changed lexical formatting need an explicit repaint.
        # Qt already visits the block whose text was edited.
        with text_index(self._editor).formatting():
            for row in previous.keys() | self.spans.keys():
                if previous.get(row) != self.spans.get(row):
                    block = self.document().findBlockByNumber(row)
                    if block.isValid():
                        self.rehighlightBlock(block)
        if hasattr(self._editor, "match_delimiters"):
            self._editor._match_cache = None
            self._editor.match_delimiters()

    def highlightBlock(self, text):
        for start, length, fmt in self.spans.get(self.currentBlock().blockNumber(), []):
            self.setFormat(start, length, fmt)


class PythonHighlighter(CodeHighlighter):
    def __init__(self, editor, app):
        super().__init__(editor, app, "python")
        # Keep the public attribute used by existing Python customizations.
        editor.python_highlighter = self
