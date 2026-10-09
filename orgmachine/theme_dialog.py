"""Select any installed theme without cycling through a fixed pair."""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QDialogButtonBox


class ThemeDialog(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setWindowTitle("Select theme")
        self.resize(460, 370)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Select an installed theme."))
        self.query = QLineEdit(placeholderText="Search themes…")
        self.query.setClearButtonEnabled(True)
        self.query.orgmachine_previous_line = lambda: self.move_selection(-1)
        self.query.orgmachine_next_line = lambda: self.move_selection(1)
        self.query.installEventFilter(self)
        layout.addWidget(self.query)
        self.themes = QListWidget()
        for name in app.theme.available():
            item = QListWidgetItem(name.replace("_", " ").replace("-", " ").title())
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.themes.addItem(item)
            if name == app.theme.name:
                self.themes.setCurrentItem(item)
        if self.themes.currentRow() < 0:
            self.themes.setCurrentRow(0)
        layout.addWidget(self.themes)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use theme")
        for button in buttons.buttons():
            button.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.themes.itemActivated.connect(lambda *_: self.accept())
        layout.addWidget(buttons)
        self.query.textChanged.connect(self.filter_themes)
        self.query.returnPressed.connect(self.accept)
        self.filter_themes()
        self.query.setFocus()
        self.orgmachine_save = self.accept

    def visible_themes(self):
        return [self.themes.item(row) for row in range(self.themes.count())
                if not self.themes.item(row).isHidden()]

    def filter_themes(self, *_):
        words = self.query.text().casefold().split()
        for row in range(self.themes.count()):
            item = self.themes.item(row)
            searchable = (item.text() + " " + item.data(Qt.ItemDataRole.UserRole)).casefold()
            item.setHidden(not all(word in searchable for word in words))
        visible = self.visible_themes()
        current = self.themes.currentItem()
        if current not in visible:
            if visible:
                self.themes.setCurrentItem(visible[0])
            else:
                self.themes.setCurrentRow(-1)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(visible))
        self.status.setText("" if visible else "No themes match your search.")

    def move_selection(self, direction):
        visible = self.visible_themes()
        if not visible:
            return
        current = self.themes.currentItem()
        index = visible.index(current) if current in visible else 0
        item = visible[max(0, min(len(visible) - 1, index + direction))]
        self.themes.setCurrentItem(item)
        self.themes.scrollToItem(item)

    def eventFilter(self, watched, event):
        if watched is self.query and event.type() == QEvent.Type.KeyPress:
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self.move_selection(-1 if event.key() == Qt.Key.Key_Up else 1)
                return True
        return super().eventFilter(watched, event)

    def accept(self):
        item = self.themes.currentItem()
        if item is None or item.isHidden():
            return
        try:
            if not self.app.select_theme(item.data(Qt.ItemDataRole.UserRole)):
                self.status.setText("Configuration reload failed. The previous theme is restored.")
                return
        except (OSError, ValueError, TypeError) as error:
            self.status.setText("Unable to select theme: " + str(error))
            return
        super().accept()
