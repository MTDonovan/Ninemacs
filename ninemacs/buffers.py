"""Independent document views and a Ctrl-held, most-recently-used switcher."""
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QListWidget, QListWidgetItem, QSplitter, QApplication, QToolButton, QTabBar, QComboBox, QDialogButtonBox
from .core import Document
from .editor import OrgEditor, OrgHighlighter
from .reading import NumberedBrowser, ScrollSync


FIELDS = ("document", "editor", "preview", "splitter", "org_highlighter", "highlighter",
          "main_python_highlighter", "read_python_highlighter", "scroll_sync", "folded", "root", "mode")


@dataclass(eq=False)
class Buffer:
    number: int
    state: dict = field(default_factory=dict)
    expanded: set = field(default_factory=set)
    scroll: tuple = (0, 0, 0)
    org_mode: str = "split"
    browser: object = None

    @property
    def document(self):
        return self.state["document"]

    @property
    def editor(self):
        return self.state["editor"]

    @property
    def title(self):
        if self.browser:
            return (self.browser.directory.name or str(self.browser.directory)) + " /"
        name = self.document.path.name if self.document.path else f"Untitled-{self.number}.org"
        return name + (" •" if self.document.dirty else "")

    @property
    def location(self):
        if self.browser:
            return str(self.browser.directory)
        return str(self.document.path) if self.document.path else "Unsaved document"


class Buffers:
    def __init__(self, app):
        self.app = app
        self.items = []
        self.recent = []
        self.serial = 1
        self.current = Buffer(self.serial)
        self.store()
        self.items.append(self.current)
        self.recent.append(self.current)
        self.add_tab(self.current)
        app.tab_bar.currentChanged.connect(self.select_index)
        app.tab_bar.tabCloseRequested.connect(self.close_index)
        app.tab_bar.tabMoved.connect(self.move_tab)
        self.switcher = BufferSwitcher(self)
        self.kill_prompt = None

    def kill(self):
        app = self.app
        origin = app.editing.command_widget or QApplication.focusWidget()
        if origin is not None and origin.window() is not app:
            return
        if app.editing.search:
            app.editing.search.finish(focus=False)
        app.structure_menu.dismiss(focus=False)
        app.file_finder.hide()
        if self.kill_prompt is None:
            self.kill_prompt = KillBufferDialog(self)
        self.kill_prompt.start()

    def add_tab(self, buffer):
        bar = self.app.tab_bar
        index = bar.addTab(buffer.title)
        bar.setTabData(index, buffer)
        close = QToolButton(bar)
        close.setObjectName("tabClose")
        close.setText("×")
        close.setAutoRaise(True)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close.setFixedSize(24, 18)
        close.clicked.connect(lambda: bar.tabCloseRequested.emit(self.tab_index(buffer)))
        bar.setTabButton(index, QTabBar.ButtonPosition.RightSide, close)

    def store(self):
        app, buffer = self.app, self.current
        buffer.state = {name: getattr(app, name) for name in FIELDS}
        buffer.org_mode = getattr(app, "_org_mode", "split")
        buffer.scroll = (app.editor.verticalScrollBar().value(), app.editor.horizontalScrollBar().value(),
                         app.preview.verticalScrollBar().value())
        buffer.expanded = set()
        def collect(item):
            if item.isExpanded():
                buffer.expanded.add(item.data(0, Qt.ItemDataRole.UserRole))
            for index in range(item.childCount()):
                collect(item.child(index))
        for index in range(app.outline.topLevelItemCount()):
            collect(app.outline.topLevelItem(index))

    def find(self, path):
        path = Path(path).expanduser().resolve()
        return next((buffer for buffer in self.items if buffer.document.path == path), None)

    def changed(self, editor):
        for buffer in self.items:
            if buffer.editor is editor:
                from .editing import Text
                buffer.document.text = Text(editor).value
                buffer.state["preview"]._source_dirty = True
                break
        self.update_labels()
        self.app.recovery.schedule()

    def update_labels(self):
        self.current.state["document"] = self.app.document
        for index in range(self.app.tab_bar.count()):
            buffer = self.app.tab_bar.tabData(index)
            if buffer is None:
                continue
            self.app.tab_bar.setTabText(index, buffer.title.replace("&", "&&"))
            self.app.tab_bar.setTabToolTip(index, buffer.location)
            close = self.app.tab_bar.tabButton(index, QTabBar.ButtonPosition.RightSide)
            close.setToolTip("Close " + buffer.title.removesuffix(" •"))
            close.setAccessibleName(close.toolTip())

    def select_index(self, index):
        if 0 <= index < self.app.tab_bar.count():
            buffer = self.app.tab_bar.tabData(index)
            if buffer in self.items:
                self.activate(buffer)

    def close_index(self, index):
        if 0 <= index < self.app.tab_bar.count():
            buffer = self.app.tab_bar.tabData(index)
            if buffer in self.items:
                self.close(buffer)

    def tab_index(self, buffer):
        return next((index for index in range(self.app.tab_bar.count())
                     if self.app.tab_bar.tabData(index) is buffer), -1)

    def move_tab(self, source, destination):
        # QTabBar has already moved its buttons/data. Current-index signals
        # can run during a move, so identity, not an old index, is canonical.
        self.items[:] = [self.app.tab_bar.tabData(index)
                         for index in range(self.app.tab_bar.count())]
        self.update_labels()

    def prepare_switch(self):
        app = self.app
        app._dismiss_key_menu()
        app.timer.stop()
        app.scroll_sync.timer.stop()
        if app.editing.search:
            app.editing.search.finish(focus=False)
        app.editing.prefix = app.editing.prefix_widget = None
        app.editing.yank = None
        app.editing.last_kill = None
        app.editing.recenter_state = None
        app.structure_menu.dismiss(focus=False)
        app.file_finder.hide()
        app.editor.org_completion = None
        self.store()

    def activate(self, buffer):
        if buffer not in self.items:
            return
        app = self.app
        app.show_document_view()
        if buffer is not self.current:
            self.prepare_switch()
            self.current = buffer
            for name, value in buffer.state.items():
                setattr(app, name, value)
            app._org_mode = buffer.org_mode
            app.buffer_stack.setCurrentWidget(app.splitter)
            app.outline.clear()
            if not buffer.browser:
                app.refresh_document()
            def expand(item):
                item.setExpanded(item.data(0, Qt.ItemDataRole.UserRole) in buffer.expanded)
                for index in range(item.childCount()):
                    expand(item.child(index))
            for index in range(app.outline.topLevelItemCount()):
                expand(app.outline.topLevelItem(index))
            if not buffer.browser:
                app.set_mode(buffer.state["mode"])
            def restore_scroll():
                if self.current is not buffer:
                    return
                app.scroll_sync.timer.stop()
                app.scroll_sync.busy = True
                try:
                    app.editor.verticalScrollBar().setValue(buffer.scroll[0])
                    app.editor.horizontalScrollBar().setValue(buffer.scroll[1])
                    app.preview.verticalScrollBar().setValue(buffer.scroll[2])
                    app.scroll_sync.refresh()
                finally:
                    app.scroll_sync.busy = False
            restore_scroll()
            QTimer.singleShot(0, restore_scroll)
        elif not buffer.browser:
            (app.preview if app.mode == "read" else app.editor).setFocus()
        if buffer.browser:
            app.show_directory_view(buffer.browser)
        if buffer in self.recent:
            self.recent.remove(buffer)
        self.recent.insert(0, buffer)
        app.tab_bar.blockSignals(True)
        app.tab_bar.setCurrentIndex(self.tab_index(buffer))
        app.tab_bar.blockSignals(False)
        app.update_status()
        if not buffer.browser:
            app.check_disk_changes()

    def add(self, document, text):
        app = self.app
        # Reuse startup's empty view for the first actual document.
        if (len(self.items) == 1 and not self.current.browser and not app.document.path and not app.editor.toPlainText()
                and not app.document.dirty and not app.editor.document().isUndoAvailable()):
            app.document = document
            app.set_buffer(text)
            self.store()
            self.update_labels()
            return
        self.prepare_switch()
        new_mode = getattr(app, "_org_mode", "split") if app.editor.editor_language != "org" else app.mode
        self.serial += 1
        buffer = Buffer(self.serial)
        self.current = buffer
        self.items.append(buffer)
        self.recent.insert(0, buffer)
        app.document = document
        app.splitter = QSplitter(Qt.Orientation.Horizontal)
        app.editor = OrgEditor(app)
        app.preview = NumberedBrowser()
        app.preview.setObjectName("readingView")
        app.preview.setOpenLinks(False)
        app.preview.setOpenExternalLinks(False)
        app.preview.anchorClicked.connect(app.handle_link)
        app.org_highlighter = app.highlighter = OrgHighlighter(app.editor, app)
        app.main_python_highlighter = app.read_python_highlighter = None
        app.folded, app.root = set(), None
        app.mode = new_mode
        app._org_mode = "split"
        app.splitter.addWidget(app.editor)
        app.splitter.addWidget(app.preview)
        app.splitter.setSizes([470, 580])
        app.buffer_stack.addWidget(app.splitter)
        app.buffer_stack.setCurrentWidget(app.splitter)
        app.scroll_sync = ScrollSync(app)
        buffer.state = {name: getattr(app, name) for name in FIELDS}
        app.editor.textChanged.connect(app.on_text_changed)
        app.editor.cursorPositionChanged.connect(app.update_status)
        app.editor.textChanged.connect(lambda editor=app.editor: app.structure_menu.source_changed()
                                       if editor is app.editor else None)
        app.tab_bar.blockSignals(True)
        self.add_tab(buffer)
        app.tab_bar.setCurrentIndex(len(self.items) - 1)
        app.tab_bar.blockSignals(False)
        app.style_text_widget(app.editor)
        app.preview.theme = app.theme
        app.set_buffer(text)
        app.set_mode(app.mode)
        self.store()
        self.update_labels()

    def close(self, buffer=None):
        buffer = buffer or self.current
        previous = self.current
        self.activate(buffer)
        if not self.app.confirm_unsaved():
            self.activate(previous)
            return False
        self.app.recovery.discard(buffer)
        if len(self.items) == 1:
            # Create the replacement before destroying the final view.
            self.add(Document(), "")
            if self.current is buffer:
                self.app.document = Document()
                self.app.set_buffer("")
                self.store()
                return True
        target = previous if previous is not buffer else next(item for item in self.recent if item is not buffer)
        self.activate(target)
        index = self.items.index(buffer)
        self.items.remove(buffer)
        self.recent.remove(buffer)
        self.app.tab_bar.blockSignals(True)
        self.app.tab_bar.removeTab(index)
        self.app.tab_bar.setCurrentIndex(self.items.index(self.current))
        self.app.tab_bar.blockSignals(False)
        page = buffer.state["splitter"]
        self.app.intelligence.release(buffer.editor)
        if buffer.browser:
            self.app.editing.clear_mark(buffer.browser.listing)
            self.app.buffer_stack.removeWidget(buffer.browser)
            buffer.browser.deleteLater()
        self.app.buffer_stack.removeWidget(page)
        buffer.state["scroll_sync"].timer.stop()
        buffer.state["scroll_sync"].deleteLater()
        for name in ("main_python_highlighter", "read_python_highlighter"):
            highlighter = buffer.state[name]
            if highlighter:
                highlighter.timer.stop()
        self.app.editing.clear_mark(buffer.editor)
        self.app.babel.cancel(buffer)
        page.deleteLater()
        self.update_labels()
        return True

    def confirm_all(self):
        self.switcher.reject()
        for buffer in list(self.items):
            buffer.document.text = buffer.editor.toPlainText()
            if buffer.document.dirty:
                self.activate(buffer)
                if not self.app.confirm_unsaved():
                    return False
        return True


class KillBufferDialog(QDialog):
    def __init__(self, buffers):
        super().__init__(buffers.app)
        self.buffers = buffers
        self.setWindowTitle("Kill buffer")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(620, 160)
        layout = QVBoxLayout(self)
        self.prompt = QLabel()
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.input = QComboBox()
        self.input.setEditable(True)
        self.input.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.input.setAccessibleName("Buffer to close")
        self.input.lineEdit().setProperty("orgmachine_no_pairs", True)
        self.input.lineEdit().orgmachine_cancel = self.reject
        self.input.lineEdit().returnPressed.connect(self.accept)
        layout.addWidget(self.input)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Kill buffer")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def start(self):
        self.default = self.buffers.current
        name = self.default.title.removesuffix(" •")
        self.prompt.setText(f"Kill buffer (default {name}):")
        self.choices = {}
        for buffer in self.buffers.recent:
            label = buffer.title.removesuffix(" •")
            if buffer.document.path:
                label += " — " + buffer.location
            self.choices[label] = buffer
        self.input.clear()
        self.input.addItems(self.choices)
        self.input.setCurrentIndex(-1)
        self.input.lineEdit().setPlaceholderText(name + " · Enter to close")
        self.feedback.clear()
        self.show()
        self.activateWindow()
        self.input.setFocus()

    def accept(self):
        if not self.isVisible():
            return
        text = self.input.currentText().strip()
        target = self.default if not text else self.choices.get(text)
        if target is None:
            matches = [buffer for buffer in self.buffers.items
                       if text in (buffer.title.removesuffix(" •"), buffer.location)]
            if len(matches) == 1:
                target = matches[0]
            else:
                self.feedback.setText("Choose the full path from the list." if matches else "No open buffer with that name.")
                return
        if target not in self.buffers.items:
            self.feedback.setText("That buffer is no longer open.")
            return
        super().accept()
        self.buffers.app.activateWindow()
        self.buffers.close(target)

    def reject(self):
        super().reject()
        app = self.buffers.app
        app.activateWindow()
        app.focus_content()


class BufferSwitcher(QDialog):
    def __init__(self, buffers):
        super().__init__(buffers.app, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.buffers = buffers
        self.active = False
        self.order = []
        self.setWindowTitle("Switch open files")
        self.setObjectName("bufferSwitcher")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Open files · most recently used"))
        self.list = QListWidget()
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setAccessibleName("Open files, most recently used first")
        self.list.itemClicked.connect(lambda *_: self.commit())
        layout.addWidget(self.list)
        hint = QLabel("Ctrl+Tab / Ctrl+Shift+Tab · Release Ctrl to switch · Esc to cancel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.resize(660, 330)

    def start(self, direction):
        if self.active:
            self.step(direction)
            return
        app = self.buffers.app
        origin = app.editing.command_widget or QApplication.focusWidget()
        if origin is not None and origin.window() is not app:
            return
        if len(self.buffers.items) < 2:
            return
        self.order = list(self.buffers.recent)
        self.list.clear()
        for buffer in self.order:
            item = QListWidgetItem(buffer.title + "\n" + buffer.location)
            item.setToolTip(buffer.location)
            self.list.addItem(item)
        self.list.setCurrentRow(direction % len(self.order))
        self.active = True
        center = self.buffers.app.geometry().center()
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self.show()
        self.raise_()
        self.activateWindow()
        self.list.setFocus()

    def step(self, direction):
        self.list.setCurrentRow((self.list.currentRow() + direction) % len(self.order))

    def commit(self):
        if not self.active:
            return
        buffer = self.order[self.list.currentRow()]
        self.active = False
        self.hide()
        self.buffers.app.activateWindow()
        self.buffers.activate(buffer)

    def reject(self):
        was_active = self.active
        self.active = False
        super().reject()
        if was_active:
            app = self.buffers.app
            app.focus_content()

    def filter_event(self, widget, event):
        kind = event.type()
        if self.active and (kind == QEvent.Type.ApplicationDeactivate or
                            kind == QEvent.Type.WindowDeactivate and widget is self):
            self.reject()
            return False
        app = self.buffers.app
        if not app.editing.owns(widget):
            return False
        if self.active and kind == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_Control:
            if not event.isAutoRepeat():
                self.commit()
            return True
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            return False
        key, modifiers = event.key(), event.modifiers()
        tab = key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and modifiers & Qt.KeyboardModifier.ControlModifier
        if tab and not modifiers & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
            reverse = key == Qt.Key.Key_Backtab or bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            name = "Ctrl+Shift+Tab" if reverse else "Ctrl+Tab"
            command = app.bindings.get(name)
            expected = "buffer-previous-recent" if reverse else "buffer-next-recent"
            if not self.active and (widget.window() is not app or command != expected):
                return False
            event.accept()
            if kind == QEvent.Type.KeyPress:
                self.start(-1 if reverse else 1)
            return True
        if self.active:
            event.accept()
            if kind == QEvent.Type.KeyPress:
                if key == Qt.Key.Key_Escape or key == Qt.Key.Key_G and modifiers & Qt.KeyboardModifier.ControlModifier:
                    self.reject()
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.commit()
                elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                    self.step(-1 if key == Qt.Key.Key_Up else 1)
            return True
        return False
