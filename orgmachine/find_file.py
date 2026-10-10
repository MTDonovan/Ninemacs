"""An Emacs-style footer with completion for Org and Python documents."""
import os
from pathlib import Path
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QTextCursor, QColor
from PySide6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QTextEdit
from .editing import Text, utf16


class CompletionView(QPlainTextEdit):
    activated = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.names = []
        self.columns = 1
        self.selected_index = None
        self.reflowing = False
        self.setReadOnly(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumHeight(160)

    def set_names(self, names):
        self.names = names
        self.selected_index = None
        self.setExtraSelections([])
        self.reflow()
        self.verticalScrollBar().setValue(0)

    def reflow(self):
        if self.reflowing or not self.names:
            return
        self.reflowing = True
        try:
            metrics = self.fontMetrics()
            available = max(1, self.viewport().width() - 2 * self.document().documentMargin())
            widest = max(metrics.horizontalAdvance(name) for name in self.names)
            cell = max(1, widest + metrics.horizontalAdvance("    "))
            self.columns = max(1, min(len(self.names), int(available // cell)))
            self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth if widest > available else QPlainTextEdit.LineWrapMode.NoWrap)
            self.setTabStopDistance(cell)
            rows = ["\t".join(self.names[i:i + self.columns]) for i in range(0, len(self.names), self.columns)]
            content = "\n".join(rows)
            if content != self.toPlainText():
                scroll = self.verticalScrollBar().value()
                self.setPlainText(content)
                self.verticalScrollBar().setValue(scroll)
                if self.selected_index is not None:
                    self.select_name(self.selected_index)
        finally:
            self.reflowing = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "names"):
            self.reflow()

    def advance_page(self):
        self.selected_index = None
        self.setExtraSelections([])
        bar = self.verticalScrollBar()
        bar.setValue(0 if bar.value() >= bar.maximum() else min(bar.maximum(), bar.value() + max(1, bar.pageStep())))

    def select_name(self, index):
        if not self.names:
            return
        self.selected_index = max(0, min(len(self.names) - 1, index))
        row, column = divmod(self.selected_index, self.columns)
        block = self.document().findBlockByNumber(row)
        entries = block.text().split("\t")
        start = sum(len(s) + 1 for s in entries[:column])
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + utf16(block.text(), start))
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        cursor.setPosition(block.position() + utf16(block.text(), start + len(entries[column])), QTextCursor.MoveMode.KeepAnchor)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(QColor(self.theme.get("colors.selection")))
        selection.format.setForeground(QColor(self.theme.get("colors.foreground")))
        self.setExtraSelections([selection])

    def move_selection(self, direction):
        index = self.selected_index
        if index is None:
            index = self.firstVisibleBlock().blockNumber() * self.columns
        else:
            index += direction
        self.select_name(index)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.names:
            cursor = self.cursorForPosition(event.position().toPoint())
            rect = self.blockBoundingGeometry(cursor.block()).translated(self.contentOffset())
            if not rect.top() <= event.position().y() <= rect.bottom() or (cursor.atBlockEnd() and event.position().x() > self.cursorRect(cursor).right() + 2):
                return
            entries = cursor.block().text().split("\t")
            position, column = cursor.positionInBlock(), 0
            for value in entries[:-1]:
                length = utf16(value, len(value)) + 1
                if position <= length - 1:
                    break
                position -= length
                column += 1
            index = cursor.blockNumber() * self.columns + column
            self.select_name(index)
            self.activated.emit(self.names[self.selected_index])
            return
        super().mousePressEvent(event)


class FindPathEdit(QLineEdit):
    def event(self, event):
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and event.modifiers() == Qt.KeyboardModifier.AltModifier and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            if event.type() == QEvent.Type.KeyPress:
                self.parent().move_completion(-1 if event.key() == Qt.Key.Key_Up else 1)
            event.accept()
            return True
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Escape):
            if event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Tab:
                    self.parent().complete()
                else:
                    self.parent().dismiss()
            event.accept()
            return True
        return super().event(event)


class FindFile(QFrame):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setObjectName("findFile")
        self.base = Path.home()
        self.tab_count = 0
        self.completing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 6, 16, 12)
        self.count = QLabel(self)
        self.count.setObjectName("completionCount")
        layout.addWidget(self.count)
        self.completions = CompletionView(self)
        self.completions.setObjectName("fileCompletions")
        app.style_text_widget(self.completions)
        self.completions.activated.connect(self.choose_completion)
        layout.addWidget(self.completions)
        row = QHBoxLayout()
        row.addWidget(QLabel("Find file:", self))
        self.input = FindPathEdit(self)
        self.input.setProperty("orgmachine_no_pairs", True)
        self.input.orgmachine_cancel = self.dismiss
        self.input.orgmachine_meta_return = self.accept_completion
        self.input.returnPressed.connect(self.submit)
        self.input.textChanged.connect(self.changed)
        row.addWidget(self.input, 1)
        layout.addLayout(row)
        self.feedback = QLabel(self)
        layout.addWidget(self.feedback)
        self.hide()
        self.completions.hide()
        self.count.hide()
        self.feedback.hide()

    def start(self):
        if self.app.structure_menu.active:
            self.app.structure_menu.dismiss(focus=False)
        if self.app.editing.search:
            self.app.editing.search.finish(focus=False)
        self.base = self.app.document.path.resolve().parent if self.app.document.path else Path.home()
        self.tab_count = 0
        self.completions.hide()
        self.count.hide()
        self.feedback.hide()
        self.input.setText(str(self.base) + os.sep)
        self.show()
        self.input.setFocus()
        self.input.end(False)

    def changed(self):
        self.feedback.hide()
        if not self.completing:
            self.tab_count = 0
            self.completions.hide()
            self.count.hide()

    def dismiss(self):
        self.hide()
        (self.app.preview if self.app.mode == "read" else self.app.editor).setFocus()

    def path(self):
        path = Path(os.path.expandvars(os.path.expanduser(self.input.text())))
        return path if path.is_absolute() else self.base / path

    def report(self, message):
        self.feedback.setText(message)
        self.feedback.show()

    def candidates(self):
        raw = os.path.expandvars(os.path.expanduser(self.input.text()))
        path = self.path()
        directory, prefix = (path, "") if not raw or raw.endswith((os.sep, "/")) else (path.parent, path.name)
        def matches(child):
            name, partial = child.name, prefix
            if os.name == "nt":
                name, partial = name.casefold(), partial.casefold()
            return name.startswith(partial) and (child.is_dir() or child.suffix.lower() in (".org", ".py"))
        entries = sorted((p for p in directory.iterdir() if matches(p)), key=lambda p: (not p.is_dir(), p.name.casefold()))
        return prefix, [p.name + (os.sep if p.is_dir() else "") for p in entries]

    def complete(self):
        if self.completions.isVisible():
            self.completions.advance_page()
            return
        self.tab_count += 1
        try:
            prefix, names = self.candidates()
        except OSError as error:
            self.report(str(error))
            return
        if not names:
            self.report("No matching directories, Org or Python files")
            self.completions.hide()
            self.count.setText("0 possible completions:")
            self.count.show()
            return
        self.count.setText(f"{len(names)} possible completion{'s' if len(names) != 1 else ''}:")
        self.count.show()
        completion = os.path.commonprefix(names)
        if self.tab_count >= 2 or len(completion) <= len(prefix):
            self.completions.show()
            self.completions.set_names(names)
            return
        if len(completion) > len(prefix):
            source = Text(self.input)
            # Preserve the user's relative path / ~ spelling and input undo.
            self.completing = True
            try:
                source.replace(len(source.value) - len(prefix), len(source.value), completion)
            finally:
                self.completing = False

    def move_completion(self, direction):
        if not self.completions.isVisible():
            self.complete()
            if not self.completions.isVisible() and not self.feedback.isVisible():
                self.complete()
        if self.completions.isVisible():
            self.completions.move_selection(direction)

    def accept_completion(self):
        if not self.completions.isVisible():
            self.move_completion(1)
        if self.completions.isVisible() and self.completions.names:
            index = self.completions.selected_index
            if index is None:
                index = self.completions.firstVisibleBlock().blockNumber() * self.completions.columns
            self.choose_completion(self.completions.names[index])

    def choose_completion(self, name):
        try:
            prefix, _ = self.candidates()
            source = Text(self.input)
            source.replace(len(source.value) - len(prefix), len(source.value), name)
            self.input.setFocus()
            if not name.endswith(os.sep):
                self.submit()
        except OSError as error:
            self.report(str(error))

    def submit(self):
        try:
            path = self.path()
            if path.is_dir():
                self.input.setText(str(path) + os.sep)
                return
            if path.suffix.lower() not in (".org", ".py"):
                self.report("Choose an Org or Python file (.org, .py)")
                return
            if self.app.open_document(path, create=True):
                self.dismiss()
        except (OSError, UnicodeError) as error:
            self.report(str(error))
