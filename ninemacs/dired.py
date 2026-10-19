"""A keyboard-driven directory buffer with PowerShell-style ls columns."""
from datetime import datetime
import os
from pathlib import Path
import shutil
import stat

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel, QMessageBox, QTextEdit, QVBoxLayout, QWidget
from .text_widgets import BlockTextEdit


def within(path, parent):
    """Lexical containment: operating on a symlink must not operate on its target."""
    try:
        return Path(path).absolute().relative_to(Path(parent).absolute())
    except ValueError:
        return None


def display_name(value):
    # Each filesystem entry owns exactly one listing row, even on Unix.
    return str(value).replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")


class DirectoryListing(BlockTextEdit):
    def __init__(self, browser):
        super().__init__(browser)
        self.browser = browser
        self.editor_language = "dired"
        self.setObjectName("directoryListing")
        self.setAccessibleName("Directory listing")
        self.setReadOnly(True)
        self.setLineWrapMode(self.LineWrapMode.NoWrap)
        self.set_line_numbers(False)
        self.orgmachine_next_line = lambda: browser.move(1)
        self.orgmachine_previous_line = lambda: browser.move(-1)
        self.cursorPositionChanged.connect(self.highlight_current)

    def highlight_current(self):
        selection = QTextEdit.ExtraSelection()
        selection.cursor = self.textCursor()
        selection.cursor.clearSelection()
        selection.format.setProperty(QTextCharFormat.FullWidthSelection, True)
        selection.format.setBackground(QColor(self.browser.app.theme.get("colors.selection")))
        self.setExtraSelections([selection])

    def set_line_numbers(self, visible):
        super().set_line_numbers(False)

    def keyPressEvent(self, event):
        if not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            actions = {"n": lambda: self.browser.move(1), "p": lambda: self.browser.move(-1),
                       "m": lambda: self.browser.mark("*"), "u": lambda: self.browser.mark(""),
                       "U": self.browser.unmark_all, "t": self.browser.invert_marks,
                       "d": lambda: self.browser.mark("D"), "x": self.browser.execute_deletions,
                       "D": self.browser.delete_selected, "R": self.browser.rename,
                       "C": self.browser.copy, "+": self.browser.make_directory,
                       "g": self.browser.refresh, "^": self.browser.parent_directory,
                       "f": self.browser.open_current, "q": self.browser.close_buffer,
                       "w": self.browser.copy_paths, "?": self.browser.help}
            text = event.text()
            if event.modifiers() & Qt.ShiftModifier and text.isalpha():
                text = text.upper()
            action = actions.get(text)
            action = {Qt.Key_Return: self.browser.open_current, Qt.Key_Enter: self.browser.open_current,
                      Qt.Key_Backspace: self.browser.parent_directory,
                      Qt.Key_Delete: lambda: self.browser.mark("D"),
                      Qt.Key_F2: self.browser.rename, Qt.Key_F5: self.browser.refresh}.get(event.key(), action)
            if action:
                action()
                return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.setTextCursor(self.cursorForPosition(event.position().toPoint()))
        self.browser.open_current()


class DirectoryColors(QSyntaxHighlighter):
    def __init__(self, browser):
        super().__init__(browser.listing.document())
        self.browser = browser

    def highlightBlock(self, text):
        row = self.currentBlock().blockNumber()
        path = self.browser.rows.get(row)
        theme = self.browser.app.theme
        key = "colors.muted" if path is None else "colors.foreground"
        if path is not None:
            mark = self.browser.marks.get(path)
            key = "org.todo" if mark == "D" else "colors.accent" if mark else "org.link" if path.is_dir() else key
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(theme.get(key)))
        self.setFormat(0, len(text.encode("utf-16-le")) // 2, fmt)


class DirectoryBrowser(QWidget):
    def __init__(self, app, directory):
        super().__init__()
        self.app = app
        self.directory = Path(directory).expanduser().resolve()
        self.rows, self.marks = {}, {}
        self.buffer = None
        self.setObjectName("directoryBrowser")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 0)
        self.location = QLabel()
        self.location.setWordWrap(True)
        self.location.setTextFormat(Qt.PlainText)
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.location)
        self.hint = QLabel("RET Open   ^ Parent   m Mark   R Rename   C Copy   d Flag delete   x Execute   + New directory   g Refresh   q Quit   ? Help")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.listing = DirectoryListing(self)
        layout.addWidget(self.listing, 1)
        self.colors = DirectoryColors(self)
        self.app.style_text_widget(self.listing)
        self.initial_read = self.refresh()

    def current_path(self):
        return self.rows.get(self.listing.textCursor().blockNumber())

    def select(self, path):
        row = next((row for row, value in self.rows.items() if value == path), None)
        if row is not None:
            block = self.listing.document().findBlockByNumber(row)
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + min(43, block.length() - 1))
            self.listing.setTextCursor(cursor)
            self.listing.ensureCursorVisible()

    def move(self, direction):
        rows = list(self.rows)
        if rows:
            current = self.listing.textCursor().blockNumber()
            row = max(rows[0], min(rows[-1], current + direction))
            self.select(self.rows[row])

    def refresh(self, selected=None):
        selected = selected or self.current_path()
        scroll = self.listing.verticalScrollBar().value()
        try:
            entries = sorted(self.directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold(), p.name))
        except OSError as error:
            self.app.error("Unable to read directory", str(error))
            return False
        self.marks = {path: mark for path, mark in self.marks.items() if path in entries}
        self.rows = {}
        lines = [f"  {'Mode':<5}   {'LastWriteTime':<20} {'Length':>10}  Name",
                 f"  {'----':<5}   {'-------------':<20} {'------':>10}  ----"]
        if self.directory.parent != self.directory:
            self.rows[len(lines)] = self.directory.parent
            lines.append(f"  {'d----':<5}   {'':20} {'':>10}  ..")
        for path in entries:
            try:
                info = path.lstat()
                mode = ("l" if path.is_symlink() else "d" if path.is_dir() else "-")
                mode += "r" if not info.st_mode & stat.S_IWUSR else "-"
                mode += "h" if path.name.startswith(".") else "-"
                mode += "x" if info.st_mode & stat.S_IXUSR else "-"
                mode += "-"
                modified = datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")
                length = "" if path.is_dir() else str(info.st_size)
            except (OSError, ValueError, OverflowError):
                mode, modified, length = "?????", "unavailable", "?"
            suffix = os.sep if path.is_dir() else ""
            self.rows[len(lines)] = path
            lines.append(f"{self.marks.get(path, ' ')} {mode:<5}   {modified:<20} {length:>10}  {display_name(path.name)}{suffix}")
        self.location.setText("Directory: " + str(self.directory))
        self.listing.setPlainText("\n".join(lines))
        self.listing.setReadOnly(True)
        self.listing.document().setModified(False)
        self.colors.rehighlight()
        self.select(selected if selected in self.rows.values() else next(iter(self.rows.values()), None))
        self.listing.verticalScrollBar().setValue(scroll)
        if self.buffer and self.app.buffers.current is self.buffer:
            self.app.update_status()
        return True

    def targets(self):
        marked = [path for path, mark in self.marks.items() if mark == "*"]
        return marked or ([self.current_path()] if self.current_path() is not None and self.current_path() != self.directory.parent else [])

    def mark(self, value):
        path = self.current_path()
        if path is None or path == self.directory.parent:
            return
        if value:
            self.marks[path] = value
        else:
            self.marks.pop(path, None)
        self.refresh(path)
        self.move(1)

    def unmark_all(self):
        self.marks.clear()
        self.refresh()

    def invert_marks(self):
        for path in self.rows.values():
            if path != self.directory.parent:
                if self.marks.get(path) == "*":
                    self.marks.pop(path)
                elif self.marks.get(path) != "D":
                    self.marks[path] = "*"
        self.refresh()

    def open_current(self):
        path = self.current_path()
        if path is None:
            return
        try:
            if path.is_dir():
                opened = self.app.open_directory(path)
            else:
                opened = self.app.open_document(path)
            if opened:
                self.close_after_navigation()
        except (OSError, UnicodeError) as error:
            self.app.error("Unable to open file", str(error))

    def parent_directory(self):
        browser = self.app.open_directory(self.directory.parent)
        if browser:
            browser.select(self.directory)
            self.close_after_navigation()

    def close_after_navigation(self):
        if self.buffer in self.app.buffers.items and self.app.buffers.current is not self.buffer:
            self.app.buffers.close(self.buffer)

    def close_buffer(self):
        if self.buffer:
            self.app.buffers.close(self.buffer)

    def copy_paths(self):
        QApplication.clipboard().setText("\n".join(map(str, self.targets())))
        self.app.message("Copied file paths")

    def help(self):
        QMessageBox.information(self, "Dired keys", self.hint.text() +
                                "\n\nn/p or C-n/C-p: move; u: unmark; U: unmark all; t: invert marks;"
                                " D: delete marked/current now; w: copy paths; C-x k: kill buffer."
                                "\nR/C use marked entries, or the current entry when none are marked."
                                "\nd only flags; x confirms and deletes flagged entries. Directory deletion includes its contents.")

    def affected_buffers(self, path):
        return [buffer for buffer in self.app.buffers.items
                if buffer.document.path is not None and within(buffer.document.path, path) is not None]

    def refresh_browsers(self):
        for buffer in self.app.buffers.items:
            if buffer.browser:
                browser = buffer.browser
                while not browser.directory.exists() and browser.directory.parent != browser.directory:
                    browser.directory = browser.directory.parent
                    browser.marks.clear()
                browser.refresh()
        self.app.update_status()

    def rename(self):
        for source in self.targets():
            value, accepted = QInputDialog.getText(self, "Rename file or directory", "Rename to:", text=str(source))
            if not accepted or not value.strip():
                break
            destination = Path(value).expanduser()
            if not destination.is_absolute():
                destination = self.directory / destination
            destination = destination.parent.resolve() / destination.name
            if str(destination) == str(source):
                continue
            try:
                same_entry = (os.name == "nt" and destination == source
                              and os.path.lexists(destination) and os.path.samefile(source, destination))
                if os.path.lexists(destination) and not same_entry:
                    raise FileExistsError(f"Destination already exists: {destination}")
                if source.is_dir() and not source.is_symlink() and not same_entry and within(destination, source) is not None:
                    raise ValueError("A directory cannot be moved inside itself")
                symlink = source.is_symlink()
                affected = self.affected_buffers(source) if not symlink else []
                if any(buffer not in affected and buffer.document.path == destination for buffer in self.app.buffers.items):
                    raise ValueError("The destination already has an open file buffer")
                for buffer in affected:
                    target = destination / within(buffer.document.path, source)
                    if any(other not in affected and other.document.path == target for other in self.app.buffers.items):
                        raise ValueError(f"The destination already has an open file buffer: {target}")
                # Windows prevents moving a directory held as a subprocess cwd.
                # Analysis shutdown can dispatch process callbacks, so drain
                # Git last; its refresh is paused while the old query exits.
                self.app.intelligence.release_directory(source)
                self.app.git_status.release_directory(source)
                source.rename(destination)
                for buffer in affected:
                    buffer.document.path = destination / within(buffer.document.path, source)
                if not symlink:
                    for buffer in self.app.buffers.items:
                        if buffer.browser:
                            relative = within(buffer.browser.directory, source)
                            if relative is not None:
                                buffer.browser.directory = destination / relative
                self.marks.pop(source, None)
                self.refresh_browsers()
                self.select(destination)
            except (OSError, ValueError) as error:
                self.app.error("Unable to rename", str(error))
                break

    def copy(self):
        for source in self.targets():
            value, accepted = QInputDialog.getText(self, "Copy file or directory", "Copy to:", text=str(source))
            if not accepted or not value.strip():
                break
            destination = Path(value).expanduser()
            if not destination.is_absolute():
                destination = self.directory / destination
            destination = destination.parent.resolve() / destination.name
            try:
                if os.path.lexists(destination):
                    raise FileExistsError(f"Destination already exists: {destination}")
                if not source.is_symlink() and within(destination, source) is not None:
                    raise ValueError("A directory cannot be copied inside itself")
                if source.is_dir() and not source.is_symlink():
                    shutil.copytree(source, destination, symlinks=True)
                else:
                    shutil.copy2(source, destination, follow_symlinks=False)
                self.refresh_browsers()
                self.select(destination)
            except (OSError, ValueError) as error:
                self.app.error("Unable to copy", str(error))
                break

    def make_directory(self):
        value, accepted = QInputDialog.getText(self, "Create directory", "New directory:")
        if not accepted or not value.strip():
            return
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.directory / path
        try:
            path.mkdir(parents=True)
            self.refresh_browsers()
            self.select(path)
        except OSError as error:
            self.app.error("Unable to create directory", str(error))

    def execute_deletions(self):
        self.delete([path for path, mark in self.marks.items() if mark == "D"])

    def delete_selected(self):
        self.delete(self.targets())

    def delete(self, paths):
        if not paths:
            self.app.message("No files flagged for deletion")
            return
        modified = [buffer for path in paths if not path.is_symlink()
                    for buffer in self.affected_buffers(path) if buffer.document.dirty]
        if modified:
            self.app.error("Files have unsaved changes", "Save or close these buffers before deleting:\n" +
                           "\n".join(buffer.location for buffer in modified))
            return
        answer = QMessageBox.question(self, "Delete files?", "Permanently delete these paths?\n\n" +
                                      "\n".join(map(str, paths)) +
                                      "\n\nDirectories include all contents. Open file buffers stay unsaved; saving them recreates their files.",
                                      QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return
        failures = []
        for path in paths:
            try:
                affected = [] if path.is_symlink() else self.affected_buffers(path)
                self.app.intelligence.release_directory(path)
                self.app.git_status.release_directory(path)
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                for buffer in affected:
                    # Keep the intended filename/language, like a new Find
                    # file buffer. A later save can recreate the deleted file.
                    buffer.document.disk_bytes = None
                    buffer.document.saved_text = ""
                self.marks.pop(path, None)
            except OSError as error:
                failures.append(f"{path}: {error}")
        self.refresh_browsers()
        if failures:
            self.app.error("Some files could not be deleted", "\n".join(failures))
