"""Lazy filesystem sidebar, independent of the active buffer's Org outline."""
from pathlib import Path
import traceback

from PySide6.QtCore import QDir, QModelIndex, Qt
from PySide6.QtWidgets import QFileSystemModel, QLabel, QTreeView, QVBoxLayout, QWidget

from .outline import FileTree


class ProjectTree(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.root = None
        self.model = None
        self._context = None
        self._established = False
        self._pending_file = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(4)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setObjectName("projectRoot")
        self.label.setWordWrap(True)
        self.tree = FileTree()
        self.tree.setAccessibleName("Project files")
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(16)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.tree.activated.connect(self.open_index)
        layout.addWidget(self.label)
        layout.addWidget(self.tree, 1)

    def _create_model(self):
        # QFileSystemModel populates directories in its own worker as expanded.
        # Do not start watchers or scan directories for an outline-only sidebar.
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setOption(QFileSystemModel.Option.DontUseCustomDirectoryIcons, True)
        self.model.setFilter(QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot
                             | QDir.Filter.Hidden | QDir.Filter.System)
        self.tree.setModel(self.model)
        for column in range(1, self.model.columnCount()):
            self.tree.hideColumn(column)
        self.model.directoryLoaded.connect(self._reveal_file)

    def find_root(self, directory, concrete):
        directory = directory.resolve()
        # A newly visited file may have parents that will only exist on Save.
        while not directory.is_dir() and directory.parent != directory:
            directory = directory.parent
        for parent in (directory, *directory.parents):
            if (parent / ".git").exists():
                return parent
        if self._established and self.root is not None and directory.is_relative_to(self.root):
            return self.root
        if not concrete and self._established:
            return self.root
        return directory

    def sync(self):
        if not self.app.project_tree_enabled:
            return
        app = self.app
        browser = app.directory_browser()
        # Cursor movement calls update_status; do no path resolution or disk
        # access until a buffer, directory or setting actually changes.
        context = (app.document.path, browser.directory if browser else None,
                   app.start_page_active, app.default_directory, app.project_directory)
        if context == self._context:
            return
        if self._context is not None and context[-1] != self._context[-1]:
            self._established = False
        self._context = context
        directory = browser.directory if browser else (
            app.document.path.parent if app.document.path and not app.start_page_active
            else app.default_directory)
        concrete = bool(browser or app.document.path and not app.start_page_active)
        root = app.project_directory or self.find_root(directory, concrete)
        if self.model is None:
            self._create_model()
        if root != self.root:
            self.root = root
            self._established = concrete
            self.label.setText(root.name or str(root))
            self.label.setToolTip(str(root))
            self.tree.setRootIndex(self.model.setRootPath(str(root)))
        elif concrete:
            self._established = True
        self._pending_file = app.document.path if not browser and not app.start_page_active else None
        self.tree.clearSelection()
        self.tree.setCurrentIndex(QModelIndex())
        self._reveal_file()

    def _reveal_file(self, *_):
        if self._pending_file is None or self.model is None:
            return
        path = self._pending_file.resolve()
        if not path.is_relative_to(self.root):
            self._pending_file = None
            return
        index = self.model.index(str(path))
        if not index.isValid():
            return  # Retry when the model finishes loading a directory.
        parent = index.parent()
        root_index = self.tree.rootIndex()
        while parent.isValid() and parent != root_index:
            self.tree.expand(parent)
            parent = parent.parent()
        self.tree.setCurrentIndex(index)
        self.tree.scrollTo(index)
        self._pending_file = None

    def open_index(self, index):
        if not index.isValid() or self.model is None:
            return
        if self.model.isDir(index):
            self.tree.setExpanded(index, not self.tree.isExpanded(index))
            return
        try:
            self.app.open_document(Path(self.model.filePath(index)))
        except Exception:
            self.app.error("Unable to open project file", traceback.format_exc())
