from pathlib import Path
from collections import defaultdict
import code
import contextlib
import io
import os
import re
import sys
import time
import traceback
import tomllib
import json
from shiboken6 import isValid

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, QRectF, QSize
from PySide6.QtGui import QAction, QCursor, QFont, QFontMetricsF, QKeySequence, QShortcut, QDesktopServices, QTextCursor, QIcon, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QButtonGroup, QSplitter, QTreeWidget, QTreeWidgetItem,
    QTextBrowser, QFileDialog, QMessageBox, QDialog, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QTextEdit, QDialogButtonBox, QTabBar, QStackedWidget, QMenu,
)
from .core import Commands, ConsoleCommands, Registry, Hooks, Document, DiskChanged
from .recovery import Recovery
from . import __version__
from .branding import APP_NAME, APP_MEANING, APP_ICON, configuration_directory, configure_windows_taskbar
from .parser import OrgParser
from .render import Renderer
from .theme import Theme, ROOT, DEFAULT_THEME
from .editor import OrgEditor, OrgHighlighter, qt_offset
from .editing import Editing, Text
from .appearance import FontsDialog, save_preferences
from .novelist import NovelistDialog, settings as novelist_settings, configure as configure_novelist, configure_widget
from .theme_dialog import ThemeDialog
from .text_widgets import BlockTextEdit
from .highlighting import PythonHighlighter
from .config_dialog import ConfigDialog
from .reading import NumberedBrowser, ScrollSync, prepare_document
from .find_file import FindFile
from .structure_templates import StructureTemplates
from .key_menu import KeyMenu, menu_choices
from .macros import KeyboardMacros
from .git_status import GitBranchStatus
from .languages import Languages
from .intelligence import Intelligence
from .outline import LEVEL_ROLE, TODO_ROLE, OutlineDelegate, OutlineTree
from .project_tree import ProjectTree
from .sidebar import SidebarSplitter
from .babel import Babel


class Palette(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.origin_widget = (app.editing.command_widget if app.editing.command_widget is not None
                              else QApplication.focusWidget())
        self.setWindowTitle("Command palette")
        self.setProperty("ninemacsCommandPalette", True)
        self.resize(600, 420)
        layout = QVBoxLayout(self)
        self.query = QLineEdit(placeholderText="What would you like to do?")
        self.results = QListWidget()
        self.query.orgmachine_previous_line = lambda: self.results.setCurrentRow(max(0, self.results.currentRow() - 1))
        self.query.orgmachine_next_line = lambda: self.results.setCurrentRow(min(self.results.count() - 1, self.results.currentRow() + 1))
        layout.addWidget(self.query)
        layout.addWidget(self.results)
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.run)
        self.results.itemActivated.connect(self.run)
        self.refresh()

    def refresh(self):
        self.results.clear()
        query = self.query.text().lower().split()
        for command in self.app.commands.items.values():
            if all(word in (command.title + " " + command.name).lower() for word in query):
                keys = [k for k,v in self.app.bindings.items() if v == command.name]
                item = QListWidgetItem(command.title + ("    " + " / ".join(keys) if keys else ""))
                item.setData(Qt.ItemDataRole.UserRole, command.name)
                self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            delta = 1 if event.key() == Qt.Key.Key_Down else -1
            self.results.setCurrentRow(max(0, min(self.results.count()-1, self.results.currentRow()+delta)))
            return
        super().keyPressEvent(event)

    def reject(self):
        self.app.editing.prefix = self.app.editing.prefix_widget = None
        super().reject()
        # Native modal focus restoration can lag behind rejecting the dialog.
        def restore_focus():
            origin = self.origin_widget
            if (isValid(self.app) and origin is not None and isValid(origin)
                    and self.app.editing.owns(origin) and origin.isVisible()):
                origin.window().activateWindow()
                origin.setFocus()
        QTimer.singleShot(0, restore_focus)

    def run(self, *_):
        item = self.results.currentItem()
        if item:
            name = item.data(Qt.ItemDataRole.UserRole)
            self.accept()
            # Close the modal first; commands may open another dialog.
            def execute():
                editing = self.app.editing
                previous = editing.command_widget
                # Native focus restoration can lag behind closing the modal.
                # Editing commands still target the field that opened it.
                editing.command_widget = self.origin_widget
                try:
                    if (editing.command_widget is not None and isValid(editing.command_widget)
                            and editing.command_widget.isVisible()):
                        editing.command_widget.window().activateWindow()
                        editing.command_widget.setFocus()
                    # A missing/deleted origin must not retarget insertion to
                    # whatever Qt happens to focus after the palette closes.
                    self.app.execute(name, widget=self.origin_widget if self.origin_widget is not None else self)
                finally:
                    editing.command_widget = previous
            QTimer.singleShot(0, execute)


class PythonConsole(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setWindowTitle("Live Python · app is your running application")
        self.resize(780, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Write Python, then Ctrl+Enter to run. This is trusted code with access to your computer."))
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setObjectName("consoleOutput")
        self.output.setPlainText(f"{APP_NAME} Python console\nUse clear() to clear output; variables are preserved.\nTry: app.theme.set('org.heading', '#ac7045'); app.apply_theme()\n")
        self.input = BlockTextEdit()
        self.input.editor_language = "python"
        self.input.setObjectName("consoleInput")
        self.input.setPlaceholderText("app.commands.execute('insert-today')")
        app.style_text_widget(self.output)
        app.style_text_widget(self.input)
        self.highlighter = PythonHighlighter(self.input, app)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.output)
        splitter.addWidget(self.input)
        splitter.setSizes([300, 140])
        layout.addWidget(splitter)
        run = QPushButton("Run Python  ·  Ctrl+Enter")
        run.clicked.connect(self.run)
        buttons = QHBoxLayout()
        buttons.addWidget(run)
        clear = QPushButton("Clear output")
        clear.clicked.connect(self.clear)
        buttons.addWidget(clear)
        layout.addLayout(buttons)
        self.interpreter = code.InteractiveInterpreter({"app": app, "__name__": "__console__"})
        self._registered_commands = {}
        self._output_capture = None
        self._clear_requested = False
        self.sync_commands()
        self.shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.shortcut.activated.connect(self.run)

    def sync_commands(self):
        namespace = self.interpreter.locals
        for name, callback in self._registered_commands.items():
            if namespace.get(name) is callback:
                namespace.pop(name, None)
        self._registered_commands = self.app.console_commands.items.copy()
        namespace.update(self._registered_commands)

    def clear(self):
        """Clear output, including the current command echo, retaining locals/input."""
        self.output.clear()
        if self._output_capture is not None:
            self._output_capture.seek(0)
            self._output_capture.truncate()
            self._clear_requested = True

    def run(self):
        source = self.input.toPlainText()
        output = io.StringIO()
        self._output_capture = output
        self._clear_requested = False
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                more = self.interpreter.runsource(source, symbol="exec")
        finally:
            self._output_capture = None
        result = output.getvalue() + ("Incomplete Python block." if more else "")
        if not self._clear_requested:
            result = ">>> " + source + "\n" + result
        if result:
            self.output.appendPlainText(result)
        self.app.apply_theme()

    def reject(self):
        self.app.intelligence.release(self.input)
        super().reject()


class Ninemacs(QMainWindow):
    def __init__(self, config_dir=None, *, safe_mode=False):
        super().__init__()
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(1320, 870)
        self.config_dir = configuration_directory(config_dir)
        self._default_directory = Path.home()
        self._topbar_buttons_visible = True
        self._project_directory = None
        self._project_tree_enabled = False
        self._script_stack = []
        self._active_key_menu = None
        self._tags_prompt = None
        # Add a CLOSED timestamp when a heading becomes done (org-log-done).
        self.org_log_done = True
        self.safe_mode = safe_mode
        self.document = Document()
        self.commands = Commands(self)
        self.console_commands = ConsoleCommands(self._sync_console_commands)
        self.console_commands.register("clear", self.clear_console)
        self.base_console_commands = self.console_commands.items.copy()
        self.services = Registry()
        self.renderers = Registry()
        self.hooks = Hooks()
        self.view_preferences = {}
        if not safe_mode:
            try:
                preferences = json.loads((self.config_dir / "view.json").read_text(encoding="utf-8"))
                if isinstance(preferences, dict):
                    if isinstance(preferences.get("line_numbers"), bool):
                        self.view_preferences["line_numbers"] = preferences["line_numbers"]
                    if isinstance(preferences.get("indent_guides"), bool):
                        self.view_preferences["indent_guides"] = preferences["indent_guides"]
                    if isinstance(preferences.get("project_tree"), bool):
                        self.view_preferences["project_tree"] = preferences["project_tree"]
                    if isinstance(preferences.get("theme"), str):
                        self.view_preferences["theme"] = preferences["theme"]
                    if isinstance(preferences.get("novelist"), dict):
                        self.view_preferences["novelist"] = novelist_settings(preferences["novelist"])
            except (OSError, ValueError):
                pass
        directories = [ROOT / "themes"] + ([] if safe_mode else [self.config_dir / "themes"])
        self.theme = Theme(directories)
        try:
            self.theme.load(self.view_preferences.get("theme", DEFAULT_THEME))
        except (OSError, ValueError, TypeError):
            # A saved theme that was removed or broken falls back to the default.
            self.theme.load(DEFAULT_THEME)
        self.line_numbers = self.view_preferences.get("line_numbers", True)
        self._project_tree_enabled = self.view_preferences.get("project_tree", False)
        self.indent_guides = self.view_preferences.get("indent_guides", True)
        self.novelist_settings = novelist_settings(self.view_preferences.get("novelist"))
        self.appearance = {}
        self.tab_settings = {language: {"width": 2 if language == "org" else 4, "insert_spaces": True}
                             for language in ("org", "python", "qss", "toml", "text")}
        appearance_path = self.config_dir / "appearance.json"
        if appearance_path.exists() and not safe_mode:
            try:
                values = json.loads(appearance_path.read_text(encoding="utf-8"))
                for area in ("interface", "editor", "reading"):
                    value = values.get(area, {})
                    if isinstance(value, dict) and isinstance(value.get("font"), str) and isinstance(value.get("size"), int) and 8 <= value["size"] <= 48:
                        self.appearance[area] = value
            except (OSError, ValueError, AttributeError):
                pass
        self.services.register("org.parser", OrgParser())
        self.bindings, self.shortcuts = {}, {}
        self.folded = set()
        self.root = None
        self.languages = Languages()
        self.mode = "split"
        self.start_page_active = False
        self.build_ui()
        self.scroll_sync = ScrollSync(self)
        self.editing = Editing(self)
        self.intelligence = Intelligence(self)
        self.macros = KeyboardMacros(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        from .org_analysis import OrgAnalysis
        self.org_analysis = OrgAnalysis(self)
        self.timer.timeout.connect(self.org_analysis.refresh)
        self.editor.textChanged.connect(self.on_text_changed)
        self.editor.cursorPositionChanged.connect(self.update_status)
        from .buffers import Buffers
        self.buffers = Buffers(self)
        self.recovery = Recovery(self)
        self._checking_disk = False
        self.babel = Babel(self)
        self.install_builtins()
        self.base_commands = self.commands.items.copy()
        self.base_services = self.services.items.copy()
        self.base_renderers = self.renderers.items.copy()
        self.base_bindings = self.bindings.copy()
        self.base_editing = (self.editing.keymap.copy(), self.editing.pairs.copy())
        self.base_tabs = {language: values.copy() for language, values in self.tab_settings.items()}
        self.prepare_config()
        self.reload_config(show_message=False)
        if self.root is None and self.document.path is None and not self.editor.toPlainText():
            self.refresh_document()
            self.buffers.store()
            self.show_start_page()

    @property
    def parser(self):
        return self.services.get("org.parser")

    @property
    def default_directory(self):
        """Fallback for Find file, Browse and new-document Save As prompts."""
        return self._default_directory

    @default_directory.setter
    def default_directory(self, value):
        if value is None:
            self._default_directory = Path.home()
            return
        if value == "":
            raise ValueError("Default directory cannot be empty")
        path = Path(os.path.expandvars(os.fspath(value))).expanduser()
        if not path.is_absolute():
            path = self.config_dir.resolve() / path
        self._default_directory = path.resolve()

    @property
    def topbar_buttons_visible(self) -> bool:
        """Show Sidebar, Write/Split/Read and Save buttons beside the menus."""
        return self._topbar_buttons_visible

    @topbar_buttons_visible.setter
    def topbar_buttons_visible(self, visible: bool):
        if not isinstance(visible, bool):
            raise TypeError("topbar_buttons_visible must be True or False")
        self._topbar_buttons_visible = visible
        if hasattr(self, "top_controls"):
            self.refresh_document_controls()

    def file_start_directory(self):
        """Prefer the current buffer's directory, otherwise the configured default."""
        browser = self.directory_browser()
        if browser:
            return browser.directory
        # Document paths are resolved when loaded or saved; resolve() is slow on Windows.
        return self.document.path.parent if self.document.path else self.default_directory

    @property
    def project_tree_enabled(self) -> bool:
        """Replace the Org outline with a filesystem tree in the sidebar."""
        return self._project_tree_enabled

    @project_tree_enabled.setter
    def project_tree_enabled(self, enabled: bool):
        if not isinstance(enabled, bool):
            raise TypeError("project_tree_enabled must be True or False")
        self._project_tree_enabled = enabled
        if hasattr(self, "project_sidebar") and not getattr(self, "_reloading_config", False):
            self.refresh_sidebar()

    @property
    def project_directory(self):
        """Pinned tree root, or None to follow the current file's project."""
        return self._project_directory

    @project_directory.setter
    def project_directory(self, value):
        if value is None:
            path = None
        else:
            if value == "":
                raise ValueError("Project directory cannot be empty")
            path = Path(os.path.expandvars(os.fspath(value))).expanduser()
            if not path.is_absolute():
                path = self.config_dir.resolve() / path
            path = path.resolve()
            if not path.is_dir():
                raise ValueError("Project directory does not exist: " + str(path))
        self._project_directory = path
        if hasattr(self, "project_sidebar") and not getattr(self, "_reloading_config", False):
            self.project_sidebar._context = None
            self.project_sidebar._established = False
            self.refresh_sidebar()

    def refresh_sidebar(self):
        self.sidebar_stack.setCurrentWidget(self.project_sidebar if self.project_tree_enabled else self.outline)
        self.project_tree_action.setChecked(self.project_tree_enabled)
        self.project_sidebar.sync()

    def toggle_project_tree(self):
        enabled = not self.project_tree_enabled
        if not self.safe_mode:
            preferences = {**self.view_preferences, "project_tree": enabled}
            save_preferences(self.config_dir / "view.json", preferences)
            self.view_preferences = preferences
        self.project_tree_enabled = enabled
        if enabled and self.sidebar.isHidden():
            self.toggle_sidebar()

    def directory_browser(self):
        return self.buffers.current.browser if hasattr(self, "buffers") else None

    def open_directory(self, path=None):
        from .dired import DirectoryBrowser
        directory = Path(path if path is not None else self.file_start_directory()).expanduser().resolve()
        if not directory.is_dir():
            self.error("Unable to open directory", f"Not a directory: {directory}")
            return None
        for buffer in self.buffers.items:
            if buffer.browser and buffer.browser.directory == directory:
                self.buffers.activate(buffer)
                buffer.browser.refresh()
                return buffer.browser
        browser = DirectoryBrowser(self, directory)
        if not browser.initial_read:
            browser.deleteLater()
            return None
        self.buffers.add(Document(), "")
        self.buffers.current.browser = browser
        browser.buffer = self.buffers.current
        self.buffer_stack.addWidget(browser)
        self.show_directory_view(browser)
        self.buffers.update_labels()
        return browser

    def show_directory_view(self, browser):
        self.start_page_active = False
        self.timer.stop()
        self.scroll_sync.timer.stop()
        self.tab_bar.show()
        self.buffer_stack.setCurrentWidget(browser)
        self.outline.clear()
        for button in self.view_buttons.values():
            button.hide()
        self.save_button.hide()
        self.refresh_document_controls()
        self.update_status()
        browser.listing.setFocus()

    def directory_action(self, action):
        browser = self.directory_browser()
        if browser:
            return getattr(browser, action)()
        self.message("Open Dired first (C-x C-b)")

    def command(self, name, **kwargs):
        return self.commands.command(name, **kwargs)

    def key_menu(self, name, choices, *, title=None, replace=False):
        """Register a command opening key: (label, command name or callback) choices.

        Callbacks receive app; app.current_editor is the menu's original field.
        Bind the registered name with app.bind. Reload resets registrations.
        """
        title = name if title is None else title
        if not isinstance(title, str) or not title.strip():
            raise ValueError("A key menu needs a nonempty title")
        entries = menu_choices(choices)
        return self.commands.register(name, lambda app: app._open_key_menu(title, entries),
                                      title=title, replace=replace)

    def show_key_menu(self, title, choices):
        """Open an ad hoc key menu, preserving the current command's origin."""
        if not isinstance(title, str) or not title.strip():
            raise ValueError("A key menu needs a nonempty title")
        return self._open_key_menu(title, menu_choices(choices))

    def _dismiss_key_menu(self):
        menu = self._active_key_menu
        if menu is not None and isValid(menu):
            menu.dismiss(focus=False)

    def _open_key_menu(self, title, choices):
        origin = self.editing.command_widget or QApplication.focusWidget() or self
        if not isValid(origin) or not self.editing.owns(origin):
            return False
        # Capture the origin before an existing menu is hidden or replaced.
        menu = self._active_key_menu
        if menu is not None and isValid(menu) and menu.active and origin is menu:
            origin = menu.origin
        self._dismiss_key_menu()
        self.structure_menu.dismiss(focus=False)
        if origin is None or not isValid(origin) or not origin.isVisible():
            return False
        parent = origin.window()
        if menu is None or not isValid(menu) or menu.parentWidget() is not parent:
            if menu is not None and isValid(menu):
                menu.deleteLater()
            menu = self._active_key_menu = KeyMenu(self, parent)
        menu.start(title, choices, origin)
        return True

    @property
    def current_editor(self) -> QPlainTextEdit | QTextEdit | QLineEdit | None:
        """Command-origin/focused text widget, or None for a non-text control."""
        return self.editing.target_widget()

    def insert_text(self, value: str) -> bool:
        """Replace the focused field's region, or insert at its cursor. Undoable."""
        if not isinstance(value, str):
            raise TypeError("insert_text expects a string")
        widget = self.current_editor
        if widget is None:
            self.message("No text field is focused")
            return False
        if widget.isReadOnly():
            self.message("This text field is read-only")
            return False
        source = Text(widget)
        source.replace(*source.selection, value)
        self.editing.marks.pop(widget, None)
        self.editing.last_kill = self.editing.yank = None
        return True

    def console_command(self, name, *, replace=False):
        """Export a config function into Live Python; call it with normal arguments."""
        return self.console_commands.command(name, replace=replace)

    def _sync_console_commands(self):
        if hasattr(self, "console") and not getattr(self, "_reloading_config", False):
            self.console.sync_commands()

    def clear_console(self):
        """Clear an existing Live Python console without opening it."""
        if hasattr(self, "console"):
            self.console.clear()

    def load_script(self, path):
        """Run a trusted Python script, relative to config_dir, with app available.

        Each call rereads the file into its own namespace and returns that
        namespace. Errors propagate to the configuration reload's rollback.
        """
        path = Path(path).expanduser()
        if not path.is_absolute():
            path = self.config_dir.resolve() / path
        path = path.resolve()
        if path in self._script_stack:
            chain = " -> ".join(str(item) for item in [*self._script_stack, path])
            raise ValueError("Recursive script loading: " + chain)
        namespace = {"app": self, "__file__": str(path), "__name__": "ninemacs_user_script"}
        self._script_stack.append(path)
        try:
            source = path.read_text(encoding="utf-8-sig")
            exec(compile(source, str(path), "exec"), namespace)
        finally:
            self._script_stack.pop()
        return namespace

    def bind(self, key, command):
        canonical = QKeySequence(key).toString()
        if not canonical:
            raise ValueError(f"Invalid shortcut: {key}")
        if canonical in self.shortcuts:
            self.shortcuts[canonical].setEnabled(False)
            self.shortcuts[canonical].deleteLater()
        self.bindings[canonical] = command
        # Multi-key sequences share the text-field prefix dispatcher, so C-x
        # cannot become a native Cut shortcut in a child editor or dialog.
        if "," in canonical:
            self.shortcuts.pop(canonical, None)
            return
        shortcut = QShortcut(QKeySequence(canonical), self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(lambda name=command: self.execute(name))
        self.shortcuts[canonical] = shortcut

    def execute(self, name, *, widget=None):
        try:
            self.macros.command(name)
            builtin = getattr(self, "base_commands", {}).get(name)
            if (self.directory_browser() and builtin is self.commands.items.get(name) and builtin is not None
                    and (name.startswith("org-") or name in ("view-source", "view-read", "view-split"))):
                self.message("Open a file to use document commands")
                return
            return self.commands.execute(name, widget=widget)
        except Exception:
            if self.macros.playing:
                self.macros.cancel("Keyboard macro stopped: command failed")
            self.error("Command failed", traceback.format_exc())

    def message(self, text):
        self.statusBar().showMessage(str(text), 6000)

    def error(self, title, details):
        box = QMessageBox(QMessageBox.Icon.Warning, title, details.splitlines()[-1] if details else title, parent=self)
        box.setDetailedText(details)
        box.exec()

    def button(self, label, command):
        button = QPushButton(label)
        button.clicked.connect(lambda: self.execute(command))
        return button

    def build_ui(self):
        self.sidebar_splitter = center = SidebarSplitter(self)
        self.sidebar = sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(140)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(8, 0, 8, 8)
        self.outline = OutlineTree()
        self.outline.setHeaderHidden(True)
        self.outline.setIndentation(12)
        self.outline.setItemDelegate(OutlineDelegate(self, self.outline))
        self.outline.itemClicked.connect(self.outline_jump)
        self.sidebar_stack = QStackedWidget()
        self.sidebar_stack.addWidget(self.outline)
        self.project_sidebar = ProjectTree(self)
        self.sidebar_stack.addWidget(self.project_sidebar)
        left.addWidget(self.sidebar_stack, 1)
        center.addWidget(sidebar)
        main = QWidget()
        main.setMinimumWidth(240)
        right = QVBoxLayout(main)
        self.document_layout = right
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.top_controls = QWidget()
        self.top_controls.setObjectName("documentControls")
        top = QHBoxLayout(self.top_controls)
        top.setContentsMargins(8, 0, 4, 0)
        top.setSpacing(6)
        self.sidebar_button = self.button("Sidebar", "view-toggle-sidebar")
        self.sidebar_button.setObjectName("sidebarToggle")
        self.sidebar_button.setIconSize(QSize(16, 16))
        self.sidebar_button.setToolTip("Hide sidebar")
        top.addWidget(self.sidebar_button)
        self.view_buttons = {}
        self.view_group = QButtonGroup(self)
        for name, label in (("source", "Write"), ("split", "Split"), ("read", "Read")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(name == "split")
            button.clicked.connect(lambda checked, n=name: self.set_mode(n))
            self.view_group.addButton(button)
            self.view_buttons[name] = button
            top.addWidget(button)
        top.addSpacing(4)
        self.save_button = save_button = self.button("Save", "file-save")
        save_button.setToolTip("Save (C-x C-s)")
        top.addWidget(save_button)
        self.menuBar().setNativeMenuBar(False)
        self.menuBar().setCornerWidget(self.top_controls, Qt.Corner.TopRightCorner)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.editor = OrgEditor(self)
        self.org_highlighter = self.highlighter = OrgHighlighter(self.editor, self)
        self.main_python_highlighter = None
        self.read_python_highlighter = None
        self.preview = NumberedBrowser()
        self.preview.setObjectName("readingView")
        self.preview.setOpenLinks(False)
        self.preview.setOpenExternalLinks(False)
        self.preview.anchorClicked.connect(self.handle_link)
        self.splitter.addWidget(self.editor)
        self.splitter.addWidget(self.preview)
        self.splitter.setSizes([470, 580])
        self.tab_bar = QTabBar()
        self.tab_bar.setObjectName("fileTabs")
        self.tab_bar.setExpanding(False)
        self.tab_bar.setMovable(True)
        # Buffers supplies plain close buttons instead of native boxed icons.
        self.tab_bar.setTabsClosable(False)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tab_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        right.addWidget(self.tab_bar)
        self.buffer_stack = QStackedWidget()
        self.buffer_stack.addWidget(self.splitter)
        self.start_page = QWidget()
        self.start_page.setObjectName("startPage")
        welcome_layout = QVBoxLayout(self.start_page)
        welcome_layout.setContentsMargins(36, 32, 36, 32)
        welcome_layout.addStretch(1)
        welcome_content = QWidget()
        welcome_content.setMaximumWidth(560)
        welcome = QVBoxLayout(welcome_content)
        welcome.setContentsMargins(0, 0, 0, 0)
        welcome.setSpacing(8)
        self.start_heading = QLabel(APP_NAME)
        self.start_heading.setObjectName("startHeading")
        welcome.addWidget(self.start_heading)
        welcome.addSpacing(16)
        self.start_actions = {}
        for name, label in (("file-new", "New File..."),
                            ("file-open", "Open File..."),
                            ("config-open", "Open ~/.ninemacs/init.py")):
            button = self.button(label, name)
            button.setObjectName("startAction")
            button.setAccessibleName(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.start_actions[name] = button
            welcome.addWidget(button)
        self.start_actions["config-open"].setToolTip(str(self.config_dir / "init.py"))
        welcome_layout.addWidget(welcome_content, 0, Qt.AlignmentFlag.AlignHCenter)
        welcome_layout.addStretch(2)
        self.buffer_stack.addWidget(self.start_page)
        right.addWidget(self.buffer_stack, 1)
        self.file_finder = FindFile(self)
        self.structure_menu = StructureTemplates(self)
        right.addWidget(self.structure_menu)
        right.addWidget(self.file_finder)
        center.addWidget(main)
        center.setStretchFactor(0, 0)
        center.setStretchFactor(1, 1)
        self.setCentralWidget(center)
        center.resize(self.width(), self.height())
        center.setSizes([248, max(240, self.width() - 248 - center.handleWidth())])
        self.cursor_status = QLabel()
        self.macro_status = QLabel()
        self.macro_status.setObjectName("macroStatus")
        self.macro_status.setAccessibleName("Keyboard macro status")
        self.macro_status.hide()
        self.statusBar().setSizeGripEnabled(False)
        self.git_status = GitBranchStatus(self)
        self.statusBar().addWidget(self.git_status, 1)
        self.statusBar().addPermanentWidget(self.macro_status)
        self.statusBar().addPermanentWidget(self.cursor_status)
        for title, entries in (
            ("File", [("New", "file-new"), ("Find file…", "file-open"), ("Dired…", "dired"), ("Browse…", "file-open-dialog"), ("Save", "file-save"), ("Save as…", "file-save-as"), ("Revert from disk", "revert-buffer"), ("Recover unsaved…", "recover-unsaved"), ("Close tab", "buffer-close")]),
            ("View", [("Toggle sidebar", "view-toggle-sidebar"), ("Project tree", "view-toggle-project-tree"), ("Toggle line numbers", "view-toggle-line-numbers"), ("Toggle indentation guides", "view-toggle-indent-guides"), ("Write", "view-source"), ("Split", "view-split"), ("Read", "view-read")]),
            ("Macros", [("Start recording", "kmacro-start-macro"), ("Finish recording", "kmacro-end-macro"), ("Play last macro", "call-last-kbd-macro"), ("Cancel macro", "kmacro-cancel")]),
            ("Org", [("Insert structure template…", "org-insert-structure-template"), ("Execute Python block", "org-babel-execute-src-block"), ("Cancel Python block", "org-babel-cancel"), ("Fill paragraph", "org-fill-paragraph"), ("Insert heading or list item", "org-meta-return"), ("Insert TODO heading or checkbox", "org-insert-todo-heading"), ("Next heading", "org-next-heading"), ("Previous heading", "org-previous-heading"), ("Cycle TODO", "org-todo"), ("Set tags…", "org-set-tags"), ("Toggle checkbox", "org-check"), ("Fold subtree", "org-fold"), ("Expand all", "org-unfold-all")]),
            ("Code", [("Complete at cursor", "completion-at-point"), ("Documentation", "code-documentation"), ("Signature help", "code-signature"), ("Go to definition", "code-definition"), ("Restart language servers", "language-servers-restart")]),
            ("Help", [("About " + APP_NAME, "about")]),
            ("Customize", [("Command palette", "command-palette"), ("Live Python", "python-console"), ("Font && sizes", "appearance-fonts"), ("Edit Python configuration", "config-edit"), ("Edit widget QSS", "qss-edit"), ("Edit Org theme values", "theme-edit"), ("Reload configuration", "config-reload"), ("Switch theme", "theme-toggle")]),
        ):
            menu = self.menuBar().addMenu(title)
            for text, command in entries:
                action = QAction(text, self)
                if command == "view-toggle-project-tree":
                    self.project_tree_action = action
                    action.setCheckable(True)
                    action.setChecked(self.project_tree_enabled)
                action.triggered.connect(lambda checked=False, n=command: self.execute(n))
                menu.addAction(action)
            if title == "View":
                menu.addSeparator()
                novelist = menu.addMenu("Novelist Mode")
                self.novelist_actions = {}
                for view in ("write", "read"):
                    action = novelist.addAction(view.title() + " view")
                    action.setCheckable(True)
                    action.triggered.connect(lambda checked=False, v=view: self.execute("novelist-toggle-" + v))
                    self.novelist_actions[view] = action
                novelist.addSeparator()
                action = novelist.addAction("Adjust margins…")
                action.triggered.connect(lambda: self.execute("novelist-margins"))

    def install_builtins(self):
        entries = [
            ("novelist-toggle-write", "Novelist Mode: toggle Write", lambda a: a.set_novelist_mode("write", not a.novelist_settings["write"]["enabled"], persist=True)),
            ("novelist-toggle-read", "Novelist Mode: toggle Read", lambda a: a.set_novelist_mode("read", not a.novelist_settings["read"]["enabled"], persist=True)),
            ("novelist-margins", "Novelist Mode: adjust margins", lambda a: NovelistDialog(a).exec()),
            ("kmacro-start-macro", "Start keyboard macro recording", lambda a: a.macros.start()),
            ("kmacro-start-macro-or-insert-counter", "Start macro / insert macro counter", lambda a: a.macros.start_or_counter()),
            ("kmacro-end-macro", "Finish keyboard macro recording", lambda a: a.macros.end()),
            ("kmacro-end-or-call-macro", "Finish recording / play keyboard macro", lambda a: a.macros.end_or_call()),
            ("kmacro-end-and-call-macro", "Finish and play keyboard macro", lambda a: a.macros.end_and_call()),
            ("call-last-kbd-macro", "Play last keyboard macro", lambda a: a.macros.play()),
            ("kmacro-cancel", "Cancel keyboard macro", lambda a: a.macros.cancel()),
            ("about", "About " + APP_NAME, lambda a: a.about()),
            ("context-close", "Close dialog or application", lambda a: a.close_context()),
            ("exchange-point-and-mark", "Exchange point and mark", lambda a: a.editing.exchange_point_and_mark()),
            ("completion-at-point", "Complete at cursor", lambda a: a.intelligence.request()),
            ("code-documentation", "Documentation at cursor", lambda a: a.intelligence.request("hover")),
            ("code-signature", "Function signature", lambda a: a.intelligence.request("signature")),
            ("code-definition", "Go to definition", lambda a: a.intelligence.request("definition")),
            ("language-servers-restart", "Restart language servers", lambda a: a.intelligence.restart()),
            ("file-new", "New Org document", lambda a: a.new_document()),
            ("dired", "Dired: browse current directory", lambda a: a.open_directory()),
            ("buffer-close", "Close current tab", lambda a: a.buffers.close()),
            ("kill-buffer", "Kill buffer…", lambda a: a.buffers.kill()),
            ("buffer-next-recent", "Switch to recent tab", lambda a: a.buffers.switcher.start(1)),
            ("buffer-previous-recent", "Switch backward through recent tabs", lambda a: a.buffers.switcher.start(-1)),
            ("file-open", "Find a file", lambda a: a.file_finder.start()),
            ("file-open-dialog", "Browse for a text file", lambda a: a.open_dialog()),
            ("window-minimize", "Minimize application", lambda a: a.showMinimized()),
            ("file-save", "Save document", lambda a: a.save_document()),
            ("file-save-as", "Save document as…", lambda a: a.save_document(save_as=True)),
            ("file-save-overwrite", "Save, replacing a file that changed on disk", lambda a: a.save_document(overwrite=True)),
            ("revert-buffer", "Revert buffer: reload the file from disk", lambda a: a.revert_buffer()),
            ("recover-this-file", "Recover this file's unsaved changes from autosave", lambda a: a.recover_this_file()),
            ("recover-unsaved", "Recover all unsaved buffers from an earlier session", lambda a: a.recover_unsaved()),
            ("command-palette", "Open command palette", lambda a: Palette(a).exec()),
            ("python-console", "Open live Python console", lambda a: a.show_console()),
            ("org-fill-paragraph", "Fill Org paragraph", lambda a: a.fill_paragraph()),
            ("org-complete", "Complete Org syntax or buffer word", lambda a: a.complete_org()),
            ("org-meta-return", "Insert Org heading or list item", lambda a: a.meta_return()),
            ("org-insert-todo-heading", "Insert TODO heading or checkbox", lambda a: a.meta_return(todo=True)),
            ("org-insert-structure-template", "Insert Org structure template", lambda a: a.insert_structure_template()),
            ("org-move-item-up", "Move list item up", lambda a: a.move_list_item(-1)),
            ("org-move-item-down", "Move list item down", lambda a: a.move_list_item(1)),
            ("org-update-checkbox-counts", "Update checkbox counters", lambda a: a.update_checkbox_counts()),
            ("view-toggle-sidebar", "Toggle sidebar", lambda a: a.toggle_sidebar()),
            ("view-toggle-project-tree", "Toggle project tree sidebar", lambda a: a.toggle_project_tree()),
            ("view-toggle-line-numbers", "Toggle line numbers", lambda a: a.set_line_numbers(not a.line_numbers, persist=True)),
            ("view-toggle-indent-guides", "Toggle indentation guides", lambda a: a.set_indent_guides(not a.indent_guides, persist=True)),
            ("org-next-heading", "Next heading", lambda a: a.goto_heading(1)),
            ("org-previous-heading", "Previous heading", lambda a: a.goto_heading(-1)),
            ("org-todo", "Cycle TODO state", lambda a: a.cycle_todo()),
            ("org-check", "Toggle checkbox", lambda a: a.toggle_checkbox() if QApplication.focusWidget() is a.editor else None),
            ("org-ctrl-c-ctrl-c", "Execute Python block, set heading tags, or toggle checkbox", lambda a: a.org_context_action()),
            ("org-set-tags", "Set heading tags", lambda a: a.org_set_tags()),
            ("org-babel-execute-src-block", "Execute Python source block", lambda a: a.babel.execute_current()),
            ("org-babel-cancel", "Cancel Python source block", lambda a: a.babel.cancel()),
            ("org-fold", "Fold or expand Org element", lambda a: a.fold_current()),
            ("org-open-at-point", "Follow the link at the cursor", lambda a: a.open_at_point()),
            ("org-unfold-all", "Expand all headings, lists and blocks", lambda a: a.unfold_all()),
            ("theme-toggle", "Select an installed theme", lambda a: ThemeDialog(a).exec()),
            ("config-reload", "Reload Python and theme configuration", lambda a: a.reload_config()),
            ("config-edit", "Edit Python configuration", lambda a: a.edit_config("init.py")),
            ("config-open", "Open Python configuration in main editor", lambda a: a.open_config_buffer()),
            ("qss-edit", "Edit widget QSS", lambda a: a.edit_config("custom.qss")),
            ("theme-edit", "Edit Org theme values", lambda a: a.edit_config("theme.toml")),
            ("view-source", "Write mode", lambda a: a.set_mode("source")),
            ("view-read", "Reading mode", lambda a: a.set_mode("read")),
            ("view-split", "Split writing and reading", lambda a: a.set_mode("split")),
            ("find", "Find text in source", lambda a: a.find_text()),
            ("replace-string", "Replace string in region", lambda a: a.replace_string()),
            ("appearance-fonts", "Choose fonts and sizes", lambda a: FontsDialog(a).exec()),
        ]
        for name, title, callback in entries:
            self.commands.register(name, callback, title=title)
        for action, title in (("refresh", "Refresh directory"), ("rename", "Rename marked/current files"),
                              ("copy", "Copy marked/current files"), ("execute_deletions", "Delete flagged files"),
                              ("make_directory", "Create directory"), ("open_current", "Open current entry"),
                              ("parent_directory", "Parent directory"), ("delete_selected", "Delete marked/current files")):
            self.commands.register("dired-" + action.replace("_", "-"),
                                   lambda a, action=action: a.directory_action(action), title="Dired: " + title)
        for key, name in {
            "F3":"kmacro-start-macro-or-insert-counter", "F4":"kmacro-end-or-call-macro",
            "Ctrl+X, (":"kmacro-start-macro", "Ctrl+X, )":"kmacro-end-macro",
            "Ctrl+X, E":"kmacro-end-and-call-macro",
            "Ctrl+X, N":"file-new", "Ctrl+X, Ctrl+F":"file-open", "Ctrl+X, Ctrl+S":"file-save", "Ctrl+X, Ctrl+W":"file-save-as",
            "Ctrl+C, Ctrl+C":"org-ctrl-c-ctrl-c", "Ctrl+C, Ctrl+O":"org-open-at-point", "Ctrl+C, Ctrl+Q":"org-set-tags", "Ctrl+X, Ctrl+C":"context-close",
            "Ctrl+C, Ctrl+,":"org-insert-structure-template",
            "Alt+/":"org-complete",
            "Ctrl+Alt+I":"completion-at-point", "F1":"code-documentation",
            "Ctrl+Shift+Space":"code-signature", "Alt+.":"code-definition",
            "Ctrl+Tab":"buffer-next-recent", "Ctrl+Shift+Tab":"buffer-previous-recent",
            "Ctrl+F4":"buffer-close",
            "Ctrl+X, K":"kill-buffer",
            "Ctrl+X, Ctrl+B":"dired",
            "Ctrl+X, Ctrl+X":"exchange-point-and-mark",
            "Alt+X":"command-palette", "Ctrl+Shift+P":"command-palette", "Ctrl+Down":"org-next-heading",
            "Ctrl+Up":"org-previous-heading", "Ctrl+Alt+T":"org-todo", "Ctrl+Alt+X":"org-check",
            "Ctrl+Alt+R":"config-reload",
        }.items():
            self.bind(key, name)

    def prepare_config(self):
        if self.safe_mode:
            return
        self.config_dir.mkdir(parents=True, exist_ok=True)
        defaults = {
            "init.py":(ROOT / "config" / "init.example.py").read_text(encoding="utf-8"),
            "custom.qss":"/* Your widget overrides. Reload with Ctrl+Alt+R. */\n/* QLabel#brand { color: #ac7045; } */\n",
            "theme.toml":"# Your semantic style overrides. Reload with Ctrl+Alt+R.\n# [org]\n# heading = \"#ac7045\"\n",
        }
        for filename, contents in defaults.items():
            path = self.config_dir / filename
            if not path.exists():
                path.write_text(contents, encoding="utf-8")

    def reload_config(self, show_message=True):
        self._dismiss_key_menu()
        previous_babel = self.babel.snapshot()
        previous_languages = self.languages.snapshot()
        previous_intelligence = (self.intelligence.automatic, self.intelligence.delay)
        previous_directory = self.default_directory
        previous_topbar = self.topbar_buttons_visible
        previous_log_done = self.org_log_done
        previous_project = self.project_tree_enabled, self.project_directory
        previous_novelist = novelist_settings(self.novelist_settings)
        previous_console_commands = self.console_commands.items.copy()
        self._reloading_config = True
        previous = (self.commands.items.copy(), self.services.items.copy(), self.renderers.items.copy(),
                    {k:v[:] for k,v in self.hooks.items.items()}, self.bindings.copy(), self.theme.snapshot(),
                    (self.editing.keymap.copy(), self.editing.pairs.copy()),
                    {language: values.copy() for language, values in self.tab_settings.items()})
        try:
            self._default_directory = Path.home()
            self._topbar_buttons_visible = True
            self.org_log_done = True
            self._project_tree_enabled = self.view_preferences.get("project_tree", False)
            self._project_directory = None
            self.languages.restore(self.languages.defaults)
            self.intelligence.configure()
            self.babel.configure()
            self.novelist_settings = novelist_settings(self.view_preferences.get("novelist"))
            self.console_commands.items = self.base_console_commands.copy()
            self.commands.items = self.base_commands.copy()
            self.services.items = self.base_services.copy()
            self.renderers.items = self.base_renderers.copy()
            self.hooks.items = defaultdict(list)
            self.reset_bindings(self.base_bindings)
            self.editing.keymap, self.editing.pairs = (value.copy() for value in self.base_editing)
            self.tab_settings = {language: values.copy() for language, values in self.base_tabs.items()}
            self.theme.load(self.theme.name)
            if not self.safe_mode:
                path = self.config_dir / "theme.toml"
                if path.exists():
                    values = tomllib.loads(path.read_text(encoding="utf-8"))
                    def merge(data, prefix=""):
                        for key, value in data.items():
                            name = prefix + key
                            if isinstance(value, dict):
                                merge(value, name + ".")
                            else:
                                self.theme.set(name, value)
                    merge(values)
                path = self.config_dir / "init.py"
                if path.exists():
                    namespace = {"app":self, "__file__":str(path), "__name__":"ninemacs_user_config"}
                    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)
            self.apply_theme()
            if self.root:
                self.refresh_document()
            if show_message:
                self.message("Configuration reloaded" + (" · safe mode" if self.safe_mode else ""))
            return True
        except Exception:
            details = traceback.format_exc()
            self._dismiss_key_menu()
            self.languages.restore(previous_languages)
            self.intelligence.configure(automatic=previous_intelligence[0], delay=previous_intelligence[1])
            self.babel.configure(**previous_babel)
            commands, services, renderers, hooks, bindings, theme, editing, tabs = previous
            self.commands.items, self.services.items, self.renderers.items = commands, services, renderers
            self.hooks.items = defaultdict(list, hooks)
            self.reset_bindings(bindings)
            self.theme.restore(theme)
            self.editing.keymap, self.editing.pairs = editing
            self.tab_settings = tabs
            self.console_commands.items = previous_console_commands
            self._default_directory = previous_directory
            self._topbar_buttons_visible = previous_topbar
            self.org_log_done = previous_log_done
            self._project_tree_enabled, self._project_directory = previous_project
            self.novelist_settings = previous_novelist
            self.apply_theme()
            self.error("Configuration failed; previous registrations restored", details)
            return False
        finally:
            self.intelligence.restart()
            self._reloading_config = False
            self._sync_console_commands()

    def reset_bindings(self, bindings):
        for shortcut in self.shortcuts.values():
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self.shortcuts, self.bindings = {}, {}
        for key, name in bindings.items():
            self.bind(key, name)

    def apply_theme(self):
        self.org_analysis.invalidate()
        self.line_numbers = bool(self.theme.get("editor.line_numbers", self.view_preferences.get("line_numbers", True)))
        self.indent_guides = bool(self.theme.get("editor.indent_guides", self.view_preferences.get("indent_guides", True)))
        path = self.config_dir / "custom.qss"
        custom = path.read_text(encoding="utf-8") if path.exists() and not self.safe_mode else ""
        ui_font = self.area_font("interface")
        stylesheet = self.theme.stylesheet().replace("font-size: 13px;", f"font-size: {ui_font.pointSize()}pt; font-family: {json.dumps(ui_font.family())};", 1)
        self.setStyleSheet(stylesheet + "\n" + custom)
        self.setFont(ui_font)
        self.update_sidebar_icon()
        for widget in self.findChildren(QPlainTextEdit):
            self.style_text_widget(widget)
            if hasattr(widget, "code_highlighter"):
                widget.code_highlighter.rebuild()
        if hasattr(self, "buffers"):
            for buffer in self.buffers.items:
                if buffer.browser:
                    buffer.browser.colors.rehighlight()
                    buffer.browser.listing.highlight_current()
        reading_font = self.area_font("editor" if self.editor.editor_language != "org" else "reading")
        self.preview.theme = self.theme
        self.preview.set_line_numbers(False)
        self.preview.setFont(reading_font)
        self.preview.setStyleSheet(f"QTextBrowser {{ font-family: {json.dumps(reading_font.family())}; font-size: {reading_font.pointSize()}pt; }}")
        if self.editor.editor_language == "python" and self.read_python_highlighter:
            self.read_python_highlighter.rebuild()
        self.highlighter.rebuild()
        self.apply_novelist_layout(all_buffers=True)
        if self.root:
            self.render_preview()
        self.refresh_document_controls()
        self.refresh_sidebar()
        self.update_status()

    def area_font(self, area):
        defaults = {"interface": (QApplication.font().family(), 10),
                    "editor": (self.theme.get("editor.font", "monospace"), self.theme.get("editor.size", 12)),
                    "reading": (self.theme.get("reading.font", QApplication.font().family()), self.theme.get("reading.size", 11))}
        family, size = defaults[area]
        if area == "interface":
            family, size = self.theme.get("interface.font", family), self.theme.get("interface.size", size)
        values = self.appearance.get(area, {})
        font = QFont(values.get("font", family), int(values.get("size", size)))
        if area == "editor":
            font.setStyleHint(QFont.StyleHint.Monospace)
        return font

    def style_text_widget(self, widget):
        if hasattr(self, "intelligence"):
            self.intelligence.watch(widget)
        widget.theme = self.theme
        font = self.area_font("editor")
        widget.setFont(font)
        self.style_tabs(widget)
        color = f"color: {self.theme.get('org.link', self.theme.get('colors.foreground'))};" if widget.objectName() == "fileCompletions" else ""
        widget.setStyleSheet(f"QPlainTextEdit {{ font-family: {json.dumps(font.family())}; font-size: {font.pointSize()}pt; {color} }}")
        if hasattr(widget, "set_line_numbers"):
            widget.set_line_numbers(self.line_numbers)
        if hasattr(widget, "set_indent_guides"):
            widget.set_indent_guides(self.indent_guides and getattr(widget, "editor_language", None) in self.tab_settings)
        if hasattr(widget, "match_delimiters"):
            widget.match_delimiters()
            widget.gutter.update()

    def toggle_theme(self):
        self.theme.load("monokai" if self.theme.name == "paper" else "paper")
        self.reload_config()

    def set_novelist_mode(self, view, enabled=None, *, width=None, margin=None, persist=False):
        """Center a document view; width is in characters, margin in pixels per side."""
        if view not in ("write", "read"):
            raise ValueError("Novelist Mode view must be 'write' or 'read'")
        values = novelist_settings(self.novelist_settings)
        for key, value in (("enabled", enabled), ("width", width), ("margin", margin)):
            if value is not None:
                values[view][key] = value
        configure_novelist(self, values, persist=persist)

    def apply_novelist_layout(self, *, all_buffers=False):
        pairs = [(self.editor, self.preview)]
        if all_buffers and hasattr(self, "buffers"):
            pairs += [(buffer.editor, buffer.state["preview"]) for buffer in self.buffers.items]
        for editor, preview in pairs:
            for view, widget in (("write", editor), ("read", preview)):
                configure_widget(widget, self.novelist_settings[view])
        for view, action in getattr(self, "novelist_actions", {}).items():
            action.setChecked(self.novelist_settings[view]["enabled"])
        # Remove the normal asymmetric Read inset in a centered column.
        font = self.area_font("editor" if self.editor.editor_language != "org" else "reading")
        # Org Read centres its text in a column, so it needs no extra inset.
        self.preview.reading_column = self.editor.editor_language == "org"
        padding = 0
        style = f"QTextBrowser {{ font-family: {json.dumps(font.family())}; font-size: {font.pointSize()}pt; padding-left: {padding}px; }}"
        if self.preview.styleSheet() != style:
            self.preview.setStyleSheet(style)
        if hasattr(self, "scroll_sync"):
            self.scroll_sync.schedule()

    def set_line_numbers(self, visible, *, persist=False):
        visible = bool(visible)
        if persist and not self.safe_mode:
            preferences = {**self.view_preferences, "line_numbers": visible}
            save_preferences(self.config_dir / "view.json", preferences)
            self.view_preferences = preferences
        self.line_numbers = visible
        self.theme.set("editor.line_numbers", visible)
        for widget in self.findChildren(QPlainTextEdit):
            if hasattr(widget, "set_line_numbers"):
                widget.set_line_numbers(visible)
        self.scroll_sync.schedule()

    def configure_tabs(self, language, *, width=4, insert_spaces=True):
        """Configure indentation in init.py; existing and future editors follow it."""
        if language not in self.tab_settings:
            raise ValueError("Tab language must be org, python, toml, qss, or text")
        if not isinstance(width, int) or isinstance(width, bool) or not 1 <= width <= 32:
            raise ValueError("Tab width must be an integer from 1 to 32")
        if not isinstance(insert_spaces, bool):
            raise TypeError("insert_spaces must be a bool")
        self.tab_settings[language] = {"width": width, "insert_spaces": insert_spaces}
        for widget in self.findChildren(QPlainTextEdit):
            self.style_tabs(widget)

    def set_indent_guides(self, visible, *, persist=False):
        visible = bool(visible)
        if persist and not self.safe_mode:
            preferences = {**self.view_preferences, "indent_guides": visible}
            save_preferences(self.config_dir / "view.json", preferences)
            self.view_preferences = preferences
        self.indent_guides = visible
        self.theme.set("editor.indent_guides", visible)
        for widget in self.findChildren(QPlainTextEdit):
            if hasattr(widget, "set_indent_guides"):
                widget.set_indent_guides(visible and getattr(widget, "editor_language", None) in self.tab_settings)

    def style_tabs(self, widget):
        settings = self.tab_settings.get(getattr(widget, "editor_language", None))
        if settings:
            widget.tab_width = settings["width"]
            widget.insert_spaces = settings["insert_spaces"]
            widget.setTabStopDistance(QFontMetricsF(widget.font()).horizontalAdvance(" ") * widget.tab_width)
            widget.viewport().update()

    def select_theme(self, name):
        previous = self.theme.snapshot()
        self.theme.load(name)
        if not self.reload_config(show_message=False):
            self.theme.restore(previous)
            self.apply_theme()
            self.update_status()
            return False
        if not self.safe_mode:
            preferences = {**self.view_preferences, "theme": self.theme.name}
            save_preferences(self.config_dir / "view.json", preferences)
            self.view_preferences = preferences
        self.message("Theme: " + self.theme.name.replace("-", " ").title())
        return True

    def edit_config(self, filename):
        self.prepare_config()
        dialog = ConfigDialog(self, filename)
        dialog.exec()
        dialog.deleteLater()

    def open_config_buffer(self):
        self.prepare_config()
        return self.open_document(self.config_dir / "init.py", create=True)

    def refresh_document_controls(self):
        # QMenuBar caches its corner widget's size. Invalidate that cache when
        # the start page hides/shows buttons or a new font changes their sizes.
        self.top_controls.layout().activate()
        self.top_controls.setVisible(self.topbar_buttons_visible)
        controls = self.top_controls if self.topbar_buttons_visible else None
        self.menuBar().setCornerWidget(controls, Qt.Corner.TopRightCorner)
        self.menuBar().updateGeometry()
        # QMainWindow permits a smaller width than the menu's full size hint.
        # Keep every menu and corner button on this row, using current native
        # font/style metrics rather than a platform-specific fixed width.
        self.setMinimumWidth(self.menuBar().sizeHint().width())

    def show_start_page(self):
        self.start_page_active = True
        self.buffer_stack.setCurrentWidget(self.start_page)
        self.tab_bar.hide()
        for button in self.view_buttons.values():
            button.hide()
        self.save_button.hide()
        self.refresh_document_controls()
        self.outline.clear()
        self.update_status()
        self.focus_content()

    def show_document_view(self):
        was_start_page = self.start_page_active
        self.start_page_active = False
        self.buffer_stack.setCurrentWidget(self.splitter)
        self.tab_bar.show()
        for button in self.view_buttons.values():
            button.show()
        self.save_button.show()
        self.refresh_document_controls()
        if was_start_page:
            # Lay out the revealed editor before loading text, so wrapping
            # and scroll ranges use the visible document viewport's size.
            self.document_layout.activate()
            self.buffer_stack.layout().activate()

    def focus_content(self):
        if self.start_page_active:
            self.start_actions["file-new"].setFocus()
        elif self.directory_browser():
            self.directory_browser().listing.setFocus()
        else:
            (self.preview if self.mode == "read" else self.editor).setFocus()

    def show_console(self):
        if not hasattr(self, "console"):
            self.console = PythonConsole(self)
        self.console.show()
        self.console.raise_()
        self.console.input.setFocus()

    def replace_string(self):
        from .dialog_actions import replace_string
        return replace_string(self)

    def close_context(self):
        menu = self._active_key_menu
        if menu is not None and isValid(menu) and menu.active:
            menu.dismiss()
            return
        active = QApplication.activeWindow()
        if self.structure_menu.active and not (isinstance(active, QDialog) and active.isVisible() and self.editing.owns(active)):
            self.structure_menu.dismiss()
            return
        dialog = QApplication.activeModalWidget()
        if not dialog or not self.editing.owns(dialog):
            active = QApplication.activeWindow()
            dialog = active if isinstance(active, QDialog) and self.editing.owns(active) else None
        if dialog is None:
            dialogs = [d for d in self.findChildren(QDialog) if d.isVisible()]
            dialog = dialogs[-1] if dialogs else None
        (dialog or self).close()

    def confirm_unsaved(self):
        if not self.document.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved document", f"Save changes to {self.document.path or 'Untitled.org'} before closing?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return self.save_document()
        return True

    def closeEvent(self, event):
        self._dismiss_key_menu()
        self.macros.cancel(message=None)
        if self.buffers.confirm_all():
            self.recovery.discard_all()
            self.babel.stop()
            self.git_status.stop()
            self.org_analysis.stop()
            self.intelligence.stop()
            event.accept()
        else:
            event.ignore()

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open document", str(self.file_start_directory()), "All files (*);;Org documents (*.org);;Python files (*.py);;Text files (*.txt)")
        if path:
            try:
                self.open_document(path)
            except (OSError, UnicodeError):
                self.error("Unable to open file", traceback.format_exc())

    def open_document(self, path, check_unsaved=True, *, create=False):
        """Open or select a buffer; keep check_unsaved for existing Python callers."""
        if Path(path).expanduser().is_dir():
            return self.open_directory(path) is not None
        existing = self.buffers.find(path)
        if existing is not None:
            self.buffers.activate(existing)
            return True
        document = Document()
        path = Path(path)
        if create and not path.exists() and not path.is_symlink():
            # Keep the intended filename without touching disk. A later save
            # still detects a file created externally in the meantime.
            document.path = path.resolve()
        else:
            document.load(path)
        self.buffers.add(document, document.text)
        if document.disk_bytes is None or self.editor.editor_language != "org":
            self.set_mode("source")
        self.hooks.run("document-opened", self)
        entry = self.recovery.entry_for(document.path) if document.path else None
        if entry is not None:
            if self.recovery.read(entry) == document.text:
                self.recovery.forget(entry)
            else:
                self.message(f"{document.path.name} has unsaved changes from {entry.get('time', 'an earlier session')}:"
                             " M-x recover-this-file to restore them")
        return True

    def new_document(self):
        self.buffers.add(Document(), "#+TITLE: Untitled\n\n* A new beginning\n")
        self.document.saved_text = ""
        self.set_mode("source")
        self.update_status()

    def set_buffer(self, text):
        self._dismiss_key_menu()
        self.show_document_view()
        self.editor.org_completion = None
        if self.structure_menu.active:
            self.structure_menu.dismiss(focus=False)
        self.timer.stop()
        self.editing.clear_mark(self.editor)
        self.folded.clear()
        self.editor.org_folds.clear()
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        self.editor.update_gutter_width()
        self.editor.match_delimiters()
        self.editor.reset_cursor_blink()
        self.document.text = text
        self.refresh_document()
        # QPlainTextEdit lays out offscreen blocks lazily. Measure the final
        # block so the first document has its full scroll-past-bottom range.
        self.editor.document().documentLayout().blockBoundingRect(self.editor.document().lastBlock())

    def save_document(self, save_as=False, *, overwrite=False):
        if self.directory_browser():
            self.message("Dired file operations take effect directly; the listing is not a document")
            return False
        if self.start_page_active:
            self.message("Create or open a file before saving")
            return False
        path = self.document.path
        if save_as or path is None:
            filters = {"python": "Python files (*.py);;Org documents (*.org);;All files (*)",
                       "org": "Org documents (*.org);;Python files (*.py);;All files (*)"}
            path, _ = QFileDialog.getSaveFileName(self, "Save document", str(path or self.default_directory / "untitled.org"), filters.get(self.editor.editor_language, "All files (*);;Text files (*.txt);;Org documents (*.org);;Python files (*.py)"))
            if not path:
                return False
        try:
            existing = self.buffers.find(path)
            if existing is not None and existing is not self.buffers.current:
                self.message("That file is already open in another tab. Switch to it or choose a different name.")
                return False
            parent = Path(path).resolve().parent
            if not parent.exists():
                answer = QMessageBox.question(
                    self, "Create parent directories?",
                    f"The parent directory does not exist:\n{parent}\n\n"
                    "Create this directory and any missing parent directories, then save the file?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return False
                parent.mkdir(parents=True, exist_ok=True)
            self.hooks.run("before-save", self)
            self.document.text = self.editor.toPlainText()
            previous_path = self.document.path
            self.document.save(path, overwrite=overwrite)
        except DiskChanged:
            self.error("Unable to save", traceback.format_exc().rstrip()
                       + " Use M-x revert-buffer to load the disk version, or"
                       " M-x file-save-overwrite to replace it with this buffer.")
            return False
        except Exception:
            self.error("Unable to save", traceback.format_exc())
            return False
        # The file is written. Failures below must not report a failed save.
        self.recovery.discard(self.buffers.current, obsolete=True)
        if previous_path != self.document.path:
            self.intelligence.release(self.editor)
        try:
            self.intelligence.saved()
            self.hooks.run("after-save", self)
        except Exception:
            self.message("Saved " + str(self.document.path) + ", but an after-save hook failed")
            self.error("After-save hook failed", traceback.format_exc())
            self.refresh_document()
            return True
        self.refresh_document()
        self.message("Saved " + str(self.document.path))
        return True

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(0, self.check_disk_changes)

    def check_disk_changes(self):
        """Reload a clean buffer whose file changed; only report a dirty one.

        Runs on window activation and buffer switches, so it never opens a
        dialog: the user decides with revert-buffer or file-save-overwrite.
        """
        if self._checking_disk or not isValid(self) or self.start_page_active:
            return False
        buffer = self.buffers.current
        if buffer.browser or not buffer.document.changed_on_disk():
            return False
        self._checking_disk = True
        try:
            document = self.document
            document.text = self.editor.toPlainText()
            name = document.path.name
            if document.dirty:
                document.ignore_disk_change()
                self.message(f"{name} changed on disk. M-x revert-buffer to load it, or"
                             " M-x file-save-overwrite to keep your version")
            else:
                self.reload_from_disk()
                self.message(f"Reloaded {name}: it changed on disk")
        except (OSError, UnicodeError) as error:
            self.message(f"Unable to reload {document.path.name}: {error}")
        finally:
            self._checking_disk = False
        return True

    def revert_buffer(self):
        if self.directory_browser():
            return self.directory_action("refresh")
        document = self.document
        if self.start_page_active or document.path is None:
            self.message("This buffer has no file to revert to")
            return False
        if not document.path.exists():
            self.message(f"{document.path.name} does not exist on disk")
            return False
        document.text = self.editor.toPlainText()
        if document.dirty:
            answer = QMessageBox.question(
                self, "Revert buffer",
                f"Discard your changes and reload {document.path.name} from disk?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Discard:
                return False
        try:
            self.reload_from_disk()
        except (OSError, UnicodeError):
            self.error("Unable to revert", traceback.format_exc())
            return False
        self.message("Reverted " + str(document.path))
        return True

    def reload_from_disk(self):
        """Replace the buffer's text with the file as one undoable edit."""
        document, editor = self.document, self.editor
        old = editor.toPlainText()
        folds = self.fold_state()
        cursor = editor.textCursor()
        position = cursor.position()
        scroll = editor.verticalScrollBar().value()
        document.load(document.path)
        if document.text != old:
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(document.text)
            cursor.endEditBlock()
            cursor.setPosition(min(position, editor.document().characterCount() - 1))
            editor.setTextCursor(cursor)
            # on_text_changed ignores text that already matches the document.
            self.set_fold_state(folds, force=True)
            self.refresh_document()
            editor.verticalScrollBar().setValue(scroll)
        self.recovery.discard(self.buffers.current, obsolete=True)
        self.buffers.update_labels()
        self.update_status()

    def recover_this_file(self):
        document = self.document
        if self.start_page_active or document.path is None:
            self.message("This buffer has no file; use M-x recover-unsaved")
            return False
        entry = self.recovery.entry_for(document.path)
        if entry is None:
            self.message(f"No autosave for {document.path.name}")
            return False
        if not self.confirm_replace_with_recovery():
            return False
        self.restore_recovery(entry)
        self.message(f"Recovered unsaved changes from {entry.get('time', 'autosave')}. Save to keep them.")
        return True

    def confirm_replace_with_recovery(self):
        self.document.text = self.editor.toPlainText()
        if not self.document.dirty:
            return True
        answer = QMessageBox.question(
            self, "Recover unsaved changes",
            f"{self.buffers.current.title.removesuffix(' •')} has unsaved edits. Replace them with the autosaved text?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Discard

    def restore_recovery(self, entry):
        text = self.recovery.read(entry)
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.setPosition(0)
        self.editor.setTextCursor(cursor)
        self.recovery.forget(entry)
        # Write this session's copy now, so a second crash keeps the text.
        self.recovery.write(self.buffers.current)

    def recover_unsaved(self):
        entries = self.recovery.entries()
        if not entries:
            self.message("No unsaved buffers to recover")
            return 0
        recovered = 0
        for entry in entries:
            path = entry.get("path")
            if not Path(entry["content"]).is_file():
                continue  # Already recovered or dropped.
            try:
                if path:
                    if not Path(path).exists():
                        self.open_document(path, create=True)
                    else:
                        self.open_document(path)
                    if not Path(entry["content"]).is_file() or not self.confirm_replace_with_recovery():
                        continue
                else:
                    self.new_document()
                self.restore_recovery(entry)
                recovered += 1
            except (OSError, UnicodeError):
                self.error("Unable to recover " + (path or entry.get("title", "buffer")), traceback.format_exc())
        self.message(f"Recovered {recovered} unsaved buffer{'s' if recovered != 1 else ''}. Save to keep them.")
        return recovered

    def announce_recovery(self):
        count = len(self.recovery.entries())
        if count:
            self.statusBar().showMessage(
                f"Unsaved work from an earlier session: {count} buffer{'s' if count != 1 else ''}."
                " M-x recover-unsaved to restore", 20000)

    def on_text_changed(self):
        sender = self.sender()
        if isinstance(sender, OrgEditor) and sender is not self.editor:
            self.buffers.changed(sender)
            return
        from .editing import Text
        text = Text(self.editor).value
        # Qt also emits textChanged for syntax-formatting updates. Do not let
        # rehighlight() continuously schedule another parse and render.
        if text == self.document.text:
            return
        if self.start_page_active:
            self.show_document_view()
            self.set_mode("source")
        self.document.text = text
        self.org_analysis.preview_timer.stop()
        self.apply_folds()
        self.update_status()
        self.timer.start()
        self.recovery.schedule()

    def update_editor_language(self):
        suffix = self.document.path.suffix.lower() if self.document.path else ".org"
        language = {".org": "org", ".py": "python"}.get(suffix, "text")
        if language == self.editor.editor_language:
            return
        self.highlighter.setDocument(None)
        if self.editor.editor_language == "org":
            self._org_mode = self.mode
        if self.main_python_highlighter:
            self.main_python_highlighter.timer.stop()
            self.read_python_highlighter.timer.stop()
            self.main_python_highlighter.setDocument(None)
            self.read_python_highlighter.setDocument(None)
        if hasattr(self.editor, "code_highlighter"):
            del self.editor.code_highlighter
        self.editor.set_source_blocks([])
        self.editor.set_horizontal_rules([])
        self.editor.editor_language = language
        self.folded.clear()
        self.editor.org_folds.clear()
        if language == "python":
            if self.main_python_highlighter is None:
                self.main_python_highlighter = PythonHighlighter(self.editor, self)
                self.read_python_highlighter = PythonHighlighter(self.preview, self)
            else:
                self.main_python_highlighter.setDocument(self.editor.document())
                self.read_python_highlighter.setDocument(self.preview.document())
            self.editor.code_highlighter = self.main_python_highlighter
            self.highlighter = self.main_python_highlighter
            self.set_mode("source")
        else:
            self.org_highlighter.setDocument(self.editor.document())
            self.highlighter = self.org_highlighter
            self.set_mode(getattr(self, "_org_mode", "split") if language == "org" else "source")
        self.style_tabs(self.editor)
        self.editor.match_delimiters()

    def _ensure_org_parsed(self):
        """Update command offsets without rebuilding presentation on navigation."""
        text = Text(self.editor).value if self.editor.editor_language == "org" else ""
        if (self.root is None or self.parser.text != text or type(self.parser) is not OrgParser
                or "parse" in self.parser.__dict__ or getattr(self.parser, "_settings", None) !=
                (tuple(self.parser.default_todo_states), tuple(self.parser.default_done_states))):
            # An older analysis worker must not replace this command's snapshot.
            self.org_analysis.invalidate()
            self.document.text = Text(self.editor).value
            self.root = self.parser.parse(text)
            self.preview._source_dirty = True
            self.org_analysis.command_pending = True
            self.timer.start()

    def refresh_document(self, *, update_hidden=True):
        self.org_analysis.invalidate()
        self.timer.stop()
        try:
            self.document.text = self.editor.toPlainText()
            self.update_editor_language()
            self.root = self.parser.parse(self.document.text if self.editor.editor_language == "org" else "")
            if self.editor.editor_language == "python":
                self.highlighter.schedule_rebuild()
            else:
                self.highlighter.rebuild()
            self.org_analysis.command_pending = False
            self.build_outline()
            self.apply_folds()
            if self.mode != "source" or update_hidden:
                self.render_preview()
            else:
                self.preview._source_dirty = True
            self.update_status()
        except Exception:
            # Keep editing available if an experimental parser/renderer fails.
            self.preview.setPlainText("Rendering failed. Your source is still editable.\n\n" + traceback.format_exc())
            self.message("Rendering failed — see reading view for details")

    def render_preview(self):
        started = time.perf_counter()
        try:
            self._render_preview()
        finally:
            self.last_render_ms = (time.perf_counter() - started) * 1000

    def _render_preview(self):
        self.apply_novelist_layout()
        scroll = self.preview.verticalScrollBar().value()
        self.scroll_sync.busy = True
        try:
            if self.editor.editor_language != "org":
                self.preview.description_layouts = []
                self.preview.image_widths = []
                self.preview.reading_column = False
                font = self.area_font("editor")
                self.preview.setFont(font)
                self.preview.setStyleSheet(f"QTextBrowser {{ font-family: {json.dumps(font.family())}; font-size: {font.pointSize()}pt; padding-left: 0px; }}")
                self.preview.setTabStopDistance(self.editor.fontMetrics().horizontalAdvance(" ") * self.editor.tab_width)
                self.preview.setPlainText(self.document.text)
                if self.editor.editor_language == "python":
                    self.read_python_highlighter.rebuild()
                self.preview.update_code_source_map()
            else:
                font = self.area_font("reading")
                self.preview.setFont(font)
                self.preview.reading_column = True
                self.preview.setStyleSheet(f"QTextBrowser {{ font-family: {json.dumps(font.family())}; font-size: {font.pointSize()}pt; padding-left: 0px; }}")
                renderer = Renderer(self)
                html = renderer.document(self.root)
                if self.renderers.items:
                    # Custom renderers may emit markup the section patcher
                    # cannot split safely.
                    self.preview.setHtml(html)
                    prepare_document(self.preview.document())
                else:
                    self.preview.show_html(html)
                self.preview.description_layouts = renderer.description_layouts
                self.preview.image_widths = renderer.image_widths
                self.preview._image_viewport = renderer.viewport_width
                self.preview.update_source_map(self.editor.blockCount())
            self.preview.update_scroll_padding()
            self.preview.verticalScrollBar().setValue(scroll)
        finally:
            self.scroll_sync.busy = False
        self.preview._source_dirty = False
        self.scroll_sync.schedule()

    def build_outline(self):
        signature = (self.editor, tuple((h.line, h.attrs["level"], h.attrs["title"], h.attrs["todo"])
                                       for h in self.parser.headings))
        if (signature == getattr(self, "_outline_signature", None)
                and (not self.parser.headings or self.outline.topLevelItemCount())):
            return
        self._outline_signature = signature
        # Preserve the expanded/collapsed outline state while typing.
        expanded = set()
        def collect(item):
            if item.isExpanded():
                expanded.add(item.data(0, Qt.ItemDataRole.UserRole))
            for i in range(item.childCount()):
                collect(item.child(i))
        for i in range(self.outline.topLevelItemCount()):
            collect(self.outline.topLevelItem(i))
        first = not self.outline.topLevelItemCount()
        self.outline.clear()
        stack = []
        for heading in self.parser.headings:
            level = heading.attrs["level"]
            while stack and stack[-1][0] >= level:
                stack.pop()
            title = heading.attrs["title"]
            todo = heading.attrs["todo"]
            if not todo:
                # Keywords from #+TODO lines can stay in the parsed title.
                word = title.split(" ", 1)[0]
                if word in self.parser.todo_states or word in self.parser.done_states:
                    todo, title = word, title[len(word):].lstrip()
            if todo:
                title = todo + "  " + title
            item = QTreeWidgetItem([title])
            item.setData(0, Qt.ItemDataRole.UserRole, heading.line)
            item.setData(0, LEVEL_ROLE, level)
            if todo:
                item.setData(0, TODO_ROLE, (todo, todo in self.parser.done_states))
            item.setToolTip(0, title)
            if stack:
                stack[-1][1].addChild(item)
            else:
                self.outline.addTopLevelItem(item)
            item.setExpanded(first or heading.line in expanded)
            stack.append((level, item))

    def outline_jump(self, item, _column):
        line = item.data(0, Qt.ItemDataRole.UserRole)
        self.editor.goto_line(line)
        self.preview.scrollToAnchor(f"line-{line}")

    def goto_heading(self, direction):
        self._ensure_org_parsed()
        line = self.editor.textCursor().blockNumber()
        candidates = [h.line for h in self.parser.headings if (h.line - line) * direction > 0]
        if candidates:
            self.editor.goto_line(min(candidates) if direction > 0 else max(candidates))

    def heading_at(self, line):
        return next((h for h in reversed(self.parser.headings) if h.line <= line), None)

    def fold_current(self):
        self._ensure_org_parsed()
        if self.editor.org_folds.cycle():
            return
        heading = self.heading_at(self.editor.textCursor().blockNumber())
        if heading:
            self.editor.goto_line(heading.line)
            self.toggle_fold(heading.line)

    def toggle_fold(self, line):
        if self.timer.isActive():
            self._ensure_org_parsed()
        if line in self.folded:
            self.folded.remove(line)
        else:
            self.folded.add(line)
        self.editor.org_folds.remember_headings(self.folded)
        self.apply_folds()
        cursor = self.editor.textCursor()
        if not cursor.block().isVisible():
            cursor.clearSelection()
            self.editor.setTextCursor(self.editor.visible_cursor(cursor, -1))
            self.editor.ensureCursorVisible()
        if self.mode != "source":
            self.render_preview()
        else:
            self.preview._source_dirty = True

    def unfold_all(self):
        if (not self.folded and not self.editor.org_folds.states
                and not getattr(self.editor, "_has_hidden_blocks", False)):
            return
        self.folded.clear()
        self.editor.org_folds.clear()
        self.apply_folds()
        if self.mode != "source":
            self.render_preview()
        else:
            self.preview._source_dirty = True

    def fold_state(self):
        """A snapshot of heading, list and block folds for set_fold_state."""
        folds = self.editor.org_folds
        folds.heading_ranges(self.folded)  # Re-anchor heading rows after edits.
        return frozenset(self.folded), dict(folds.states)

    def set_fold_state(self, state, *, force=False):
        """Apply a fold_state snapshot; force re-anchors after the text was replaced."""
        folded, states = state
        folds = self.editor.org_folds
        folds.prepare()
        folded = {row for row in folded if row in folds.headings}
        states = {row: value for row, value in states.items() if row in folds.blocks or row in folds.items}
        if not force and self.folded == folded and folds.states == states:
            return False
        self.folded.clear()
        self.folded.update(folded)
        folds.states = states
        folds._remember()
        folds.remember_headings(self.folded)
        self.apply_folds()
        if self.mode != "source":
            self.render_preview()
        else:
            self.preview._source_dirty = True
        return True

    def revealing(self, state, *rows):
        """state with only the folds that hide any of rows opened."""
        folded, states = state
        folds = self.editor.org_folds
        folds.prepare()
        current = folds.states
        folds.states = dict(states)
        try:
            hiding = {key for row in rows for key in folds.hiding(row)}
        finally:
            folds.states = current
        folded = frozenset(heading for heading in folded
                           if not any(heading < row < folds.headings.get(heading, -1) for row in rows))
        return folded, {key: value for key, value in states.items() if key not in hiding}

    def apply_folds(self):
        hidden = self.editor.org_folds.ranges()
        hidden.extend(self.editor.org_folds.heading_ranges(self.folded))
        if not hidden and not getattr(self.editor, "_has_hidden_blocks", False):
            self.editor.fold_markers.clear()
            return
        merged = []
        for low, high in sorted(hidden):
            if low >= high:
                continue
            if merged and low <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(high, merged[-1][1]))
            else:
                merged.append((low, high))
        self.editor._has_hidden_blocks = bool(merged)
        self.editor.fold_markers = {low - 1 for low, high in merged}
        intervals = iter(merged)
        interval = next(intervals, None)
        block = self.editor.document().firstBlock()
        while block.isValid():
            row = block.blockNumber()
            while interval is not None and row >= interval[1]:
                interval = next(intervals, None)
            visible = interval is None or row < interval[0]
            block.setVisible(visible)
            if not visible:
                block.setLineCount(0)
            block = block.next()
        self.editor.document().markContentsDirty(0, self.editor.document().characterCount())
        self.editor.viewport().update()

    def replace_line(self, line, transform):
        block = self.editor.document().findBlockByNumber(line)
        if not block.isValid():
            return
        old = block.text()
        new = transform(old)
        if new != old:
            cursor = QTextCursor(block)
            cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            # BlockUnderCursor includes the previous paragraph separator.
            cursor.setPosition(block.position())
            cursor.setPosition(block.position() + qt_offset(old, len(old)), QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(new)
            self.refresh_document(update_hidden=False)

    def shift_heading(self, direction):
        """Shift-arrow: level on stars, state elsewhere; never edit body text."""
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            return False
        self._ensure_org_parsed()
        heading = next((h for h in self.parser.headings if h.line == cursor.blockNumber()), None)
        if not heading:
            return False
        level = heading.attrs["level"]
        column = cursor.positionInBlock()
        if column < level:
            if direction < 0 and level == 1:
                return True
            edit = QTextCursor(cursor.block())
            edit.beginEditBlock()
            if direction > 0:
                edit.insertText("*")
            else:
                edit.deleteChar()
            edit.endEditBlock()
            point = QTextCursor(self.editor.document().findBlockByNumber(heading.line))
            point.setPosition(point.position() + min(column, level + direction - 1))
            self.editor.setTextCursor(point)
            self.refresh_document(update_hidden=False)
        else:
            self.cycle_todo(heading.line, direction)
        return True

    def cycle_todo(self, line=None, direction=1):
        self._ensure_org_parsed()
        line = self.editor.textCursor().blockNumber() if line is None else line
        heading = self.heading_at(line)
        if not heading:
            return
        states = [""] + self.parser.todo_states
        current = heading.attrs["todo"]
        new = states[(states.index(current) + direction) % len(states)] if current in states else states[1 if direction > 0 else -1]
        self.set_todo(heading.line, new)

    def state_menu(self, line, parent=None):
        """A menu of the heading's possible TODO states; None if line is no heading."""
        self._ensure_org_parsed()
        heading = self.heading_at(line)
        if not heading or heading.line != line:
            return None
        menu = QMenu("State", parent or self)
        current = heading.attrs["todo"]
        done = self.parser.done_states
        groups = [[s for s in self.parser.todo_states if s not in done], [s for s in self.parser.todo_states if s in done]]
        for group in groups:
            if group and not menu.isEmpty():
                menu.addSeparator()
            for state in group:
                action = menu.addAction(state)
                action.setCheckable(True)
                action.setChecked(state == current)
                action.triggered.connect(lambda _=False, s=state: self.set_todo(line, s))
        menu.addSeparator()
        action = menu.addAction("No state")
        action.setCheckable(True)
        action.setChecked(not current)
        action.triggered.connect(lambda _=False: self.set_todo(line, ""))
        return menu

    def choose_todo(self, line, position=None):
        """Let the user pick a heading's state from a menu (Read's TODO links)."""
        menu = self.state_menu(line)
        if menu is not None:
            self.preview.show_menu(menu, position or QCursor.pos())

    def set_todo(self, line, new):
        """Set the TODO state of the heading on line; "" removes it."""
        self._ensure_org_parsed()
        heading = self.heading_at(line)
        if not heading or heading.line != line:
            return
        current = heading.attrs["todo"]
        if new == current:
            return
        block = self.editor.document().findBlockByNumber(heading.line)
        source = block.text()
        prefix = re.match(r"^\*+[ \t]+", source).end()
        end = prefix
        if current:
            match = re.match(re.escape(current) + r"[ \t]*", source[prefix:])
            end += match.end()
        edit = QTextCursor(block)
        edit.setPosition(block.position() + qt_offset(source, prefix))
        edit.setPosition(block.position() + qt_offset(source, end), QTextCursor.MoveMode.KeepAnchor)
        edit.beginEditBlock()
        edit.insertText((new + " ") if new else "")
        done = self.parser.done_states
        # Like Emacs: stamp on entering a done state, clear on leaving all of them.
        if self.org_log_done and (new not in done or current not in done):
            from .planning import update_closed
            update_closed(self.editor, block, new in done)
        edit.endEditBlock()
        self.refresh_document(update_hidden=False)

    def org_context_action(self):
        """C-c C-c runs Python source blocks, sets a heading's tags, or toggles checkboxes."""
        if self.current_editor is self.editor and self.editor.editor_language == "org" and not self.editor.isReadOnly():
            if self.babel.execute_current(quiet=True):
                return
            from .tables import align
            if align(self):
                return
            cursor = self.editor.textCursor()
            # Parse only when the line looks like a heading, so checkbox toggles stay fast.
            if re.match(r"\*+[ \t]", cursor.block().text()):
                self._ensure_org_parsed()
                if any(h.line == cursor.blockNumber() for h in self.parser.headings):
                    self.org_set_tags()
                    return
            self.toggle_checkbox()

    def org_set_tags(self):
        """C-c C-q: prompt for the tags of the heading at or above the cursor."""
        editor = self.editor
        if self.current_editor is not editor or editor.editor_language != "org" or editor.isReadOnly():
            self.message("Tags can be set in an editable Org buffer")
            return
        self._ensure_org_parsed()
        heading = self.heading_at(editor.textCursor().blockNumber())
        if heading is None:
            self.message("Not under a heading")
            return
        from .tags import SetTagsDialog
        if self._tags_prompt is None or not isValid(self._tags_prompt):
            self._tags_prompt = SetTagsDialog(self)
        self._tags_prompt.start(editor, heading)

    def toggle_checkbox(self, line=None):
        if self.editor.editor_language != "org":
            return
        line = self.editor.textCursor().blockNumber() if line is None else line
        from .lists import toggle
        toggle(self, line)

    def update_checkbox_counts(self):
        if self.editor.editor_language != "org":
            return
        from .lists import refresh_statistics
        refresh_statistics(self)

    def move_list_item(self, direction):
        if self.editor.editor_language != "org":
            return
        from .lists import move_item
        move_item(self, direction)

    def handle_link(self, url):
        text = url.toString()
        if text.startswith(("ninemacs:", "orgmachine:")):
            parts = text.split(":")
            if len(parts) != 3 or not parts[2].isdigit():
                return
            action, line = parts[1], int(parts[2])
            if action == "fold":
                self.toggle_fold(line)
            elif action == "todo":
                # Cycling ran through every state and then removed it, with no
                # way back from Read; a menu shows all of them instead.
                self.choose_todo(line)
            elif action == "check":
                self.toggle_checkbox(line)
        elif url.scheme() in ("https", "http", "mailto"):
            QDesktopServices.openUrl(url)
        else:
            from . import links
            if url.scheme() in ("", "file"):
                # toString() keeps %25 and %23 encoded; path() decodes them.
                raw = ("file:" if url.scheme() else "") + url.path()
                if url.hasFragment():
                    raw += "#" + url.fragment(QUrl.ComponentFormattingOption.FullyDecoded)
            else:
                raw = url.toString(QUrl.ComponentFormattingOption.FullyDecoded)
            link = links.parse(raw)
            local = not link.search and link.kind in ("file", "fuzzy") and (url.isLocalFile() or not url.scheme())
            # QUrl handles encoded separators, spaces, Unicode, drives and UNC
            # paths; slicing its display string leaves percent escapes intact.
            relative = (url.toLocalFile() if url.isLocalFile() else url.path()) if local else ""
            if local and (link.kind == "file" or self._link_path(relative).is_file()):
                self._open_link_file(Path(relative))
            else:
                self.follow_link(raw)

    def _link_path(self, value):
        path = Path(value).expanduser() if value.startswith("~") else Path(value)
        if not path.is_absolute():
            path = (self.document.path.parent if self.document.path else Path.cwd()) / path
        return path

    def _open_link_file(self, path):
        if not path.is_absolute():
            path = self._link_path(str(path))
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".pdf",
                                   ".docx", ".xlsx", ".pptx", ".zip", ".mp3", ".mp4"} and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return True
        try:
            self.open_document(path)
        except Exception:
            self.error("Unable to open link", traceback.format_exc())
            return False
        return True

    def follow_link(self, raw):
        """Follow an Org link given as its raw target text (what is inside [[...]])."""
        from . import links
        link = links.parse(raw)
        todo = getattr(self.parser, "todo_states", ())
        if link.kind == "external":
            QDesktopServices.openUrl(QUrl(link.target))
            return True
        if link.kind == "unsupported":
            self.message(f"Unsupported link type: {link.target}")
            return False
        text = self.editor.toPlainText()
        if link.kind == "heading":
            return self._jump_in_buffer(links.find_heading(text, link.target, todo), raw)
        if link.kind == "custom_id":
            return self._jump_in_buffer(links.find_property(text, "CUSTOM_ID", link.target), raw)
        if link.kind == "id":
            return self._follow_id(link.target)
        if link.kind == "fuzzy":
            row = links.find_fuzzy(text, link.target, todo)
            if row is not None:
                return self._jump_in_buffer(row, raw)
            if self._link_path(link.target).is_file():
                return self._open_link_file(self._link_path(link.target))
            self.message(f"No target for link: {raw}")
            return False
        # A file link, possibly with a search after ::.
        target = link.target
        if target.startswith("//"):
            target = QUrl("file:" + target).toLocalFile()
        path = self._link_path(target) if target else self.document.path
        if path is None:
            self.message(f"No file for link: {raw}")
            return False
        if not self._open_link_file(path):
            return False
        if not link.search:
            return True
        row = links.find(self.editor.toPlainText(), link.search, getattr(self.parser, "todo_states", ()))
        return self._jump_in_buffer(row, raw)

    def _follow_id(self, value):
        from . import links
        for buffer in [self.buffers.current] + [b for b in self.buffers.items if b is not self.buffers.current]:
            if buffer.browser:
                continue
            text = buffer.editor.toPlainText() if buffer is not self.buffers.current else self.editor.toPlainText()
            row = links.find_property(text, "ID", value)
            if row is not None:
                self.buffers.activate(buffer)
                return self._jump_in_buffer(row, "id:" + value)
        directory = self.document.path.parent if self.document.path else None
        if directory is not None:
            for path in sorted(directory.glob("*.org"))[:500]:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if value not in text:
                    continue
                row = links.find_property(text, "ID", value)
                if row is not None and self._open_link_file(path):
                    return self._jump_in_buffer(row, "id:" + value)
        self.message(f"No heading with ID {value} in open buffers or this folder")
        return False

    def _jump_in_buffer(self, row, raw):
        if row is None:
            self.message(f"No target for link: {raw}")
            return False
        editor = self.editor
        self.editing.remember_mark(editor, Text(editor).position)
        self.set_fold_state(self.revealing(self.fold_state(), row))
        editor.goto_line(row)
        self.preview.scrollToAnchor(f"line-{row}")
        if self.mode == "read":
            self.preview.setFocus()
        self.message("Mark saved where the link was followed (C-x C-x to return)")
        return True

    def open_at_point(self):
        """C-c C-o: follow the Org link or web address at the cursor."""
        from . import links
        editor = self.current_editor
        if editor is not self.editor or editor.editor_language != "org":
            self.message("No link at point")
            return False
        source = Text(editor)
        raw = links.bracket_at(source.value, source.position)
        if raw is None:
            from .urls import target
            point = source.position
            raw = next((target(value) for a, b, value in editor.plain_urls() if a <= point <= b), None)
        if raw is None:
            self.message("No link at point")
            return False
        return self.follow_link(raw)

    def fill_paragraph(self):
        if self.editor.editor_language != "org":
            from .dialog_actions import fill_comment
            fill_comment(self.editor)
            return
        from .org_actions import fill_paragraph
        fill_paragraph(self)

    def complete_org(self):
        from .completion import complete
        complete(self)

    def meta_return(self, todo=False):
        if self.editor.editor_language == "text":
            if not todo:
                from .tabs import newline
                newline(self.editor)
            return
        if self.editor.editor_language == "python":
            if not todo:
                from .dialog_actions import continue_comment
                continue_comment(self.editor)
            return
        from .org_actions import meta_return
        meta_return(self, todo)

    def insert_structure_template(self, block_type=None):
        origin = self.editing.command_widget or QApplication.focusWidget()
        if origin is not None and not origin.isVisible():
            origin = None
        if (self.editor.editor_language != "org" or self.editor.isReadOnly() or self.mode == "read"
                or (origin is not None and (not self.editing.owns(origin) or isinstance(origin.window(), QDialog)
                    or isinstance(origin, (QPlainTextEdit, QTextEdit, QLineEdit)) and origin is not self.editor))):
            self.message("Structure templates are available in Org Write")
            return
        if block_type is None:
            self.structure_menu.start()
        else:
            from .structure_templates import insert_template
            insert_template(self, block_type)

    def update_sidebar_icon(self):
        # Draw a theme-colored panel icon without platform font dependencies.
        pixmap = QPixmap(32, 32)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(self.theme.get("chrome.foreground", self.theme.get("colors.foreground"))), 1.3))
        painter.drawRoundedRect(QRectF(1.5, 2.5, 13, 11), 1.5, 1.5)
        painter.drawLine(6, 3, 6, 13)
        painter.end()
        self.sidebar_button.setIcon(QIcon(pixmap))

    def toggle_sidebar(self):
        visible = self.sidebar.isHidden()
        self.sidebar.setVisible(visible)
        self.sidebar_button.setToolTip("Hide sidebar" if visible else "Show sidebar")
        if self.start_page_active or self.directory_browser():
            self.focus_content()
        elif self.mode != "read":
            self.editor.setFocus()

    def set_mode(self, mode):
        self._dismiss_key_menu()
        if self.directory_browser():
            self.focus_content()
            return
        if self.structure_menu.active:
            self.structure_menu.dismiss(focus=False)
        self.mode = mode
        self.editor.setVisible(mode != "read")
        self.preview.setVisible(mode != "source")
        self.view_buttons[mode].setChecked(True)
        if mode != "source":
            if hasattr(self, "timer") and self.timer.isActive():
                self.refresh_document()
            elif (getattr(self.preview, "_source_dirty", False)
                  or self.editor.editor_language == "org" and self.document.text != self.parser.text):
                if self.editor.editor_language == "org" and self.document.text != self.parser.text:
                    self.refresh_document()
                else:
                    self.render_preview()
        if self.start_page_active:
            self.focus_content()
            return
        if mode != "read":
            self.activateWindow()
            self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
            self.editor.ensureCursorVisible()
        else:
            self.preview.setFocus(Qt.FocusReason.OtherFocusReason)
        if mode == "split":
            self.scroll_sync.last_source = self.editor
            self.scroll_sync.schedule()

    def update_status(self):
        self.project_sidebar.sync()
        if hasattr(self, "macros"):
            status = self.macros.status()
            self.macro_status.setText(status)
            self.macro_status.setVisible(bool(status))
        if hasattr(self, "buffers"):
            self.buffers.update_labels()
        self.git_status.set_file(None if self.start_page_active or self.directory_browser() else self.document.path)
        if self.start_page_active:
            self.setWindowTitle("Welcome — " + APP_NAME)
            self.cursor_status.setText(self.theme.name.title())
            return
        browser = self.directory_browser()
        if browser:
            self.setWindowTitle("Dired: " + str(browser.directory) + " — " + APP_NAME)
            count = len(browser.rows) - (browser.directory.parent != browser.directory)
            self.cursor_status.setText(f"Dired    {count} entries    {len(browser.marks)} marked    {self.theme.name.title()}")
            return
        name = self.document.path.name if self.document.path else "Untitled.org"
        label = name + ("  •" if self.document.dirty else "")
        self.setWindowTitle(label + " — " + APP_NAME)
        cursor = self.editor.textCursor()
        self.cursor_status.setText(f"Ln {cursor.blockNumber()+1}, Col {cursor.positionInBlock()+1}    {self.document.encoding.upper()}    {self.theme.name.title()}")

    def about(self):
        QMessageBox.about(self, "About " + APP_NAME,
                          f"<b>{APP_NAME} {__version__}</b><br>{APP_MEANING}")

    def find_text(self):
        if self.directory_browser():
            self.editing.start_search(self.directory_browser().listing, 1)
            return
        self.set_mode("source" if self.mode == "read" else self.mode)
        self.editing.start_search(self.editor, 1)


def main():
    import argparse
    parser = argparse.ArgumentParser(prog="ninemacs", description=APP_NAME)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--file", dest="file_option", type=Path, help="Open this file instead of the start page")
    parser.add_argument("--safe-mode", action="store_true", help="Skip all user Python, QSS, and theme overrides")
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--screenshot", type=Path, help="Save a startup screenshot and exit (also works with QT_QPA_PLATFORM=offscreen)")
    args = parser.parse_args()
    if args.file is not None and args.file_option is not None:
        parser.error("Specify a file either positionally or with --file")
    startup_file = args.file_option or args.file
    configure_windows_taskbar()
    qt_app = QApplication(sys.argv[:1])
    qt_app.setWindowIcon(QIcon(str(APP_ICON)))
    qt_app.setApplicationName(APP_NAME)
    qt_app.setApplicationDisplayName(APP_NAME)
    window = Ninemacs(args.config_dir, safe_mode=args.safe_mode)
    if startup_file:
        try:
            window.open_document(startup_file)
        except Exception:
            window.error("Unable to open file", traceback.format_exc())
    window.show()
    if not window.statusBar().currentMessage():
        window.announce_recovery()
    if args.screenshot:
        def capture():
            window.grab().save(str(args.screenshot))
            qt_app.quit()
        QTimer.singleShot(700, capture)
    return qt_app.exec()
