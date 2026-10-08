"""Select any installed theme without cycling through a fixed pair."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QListWidget, QListWidgetItem, QDialogButtonBox


class ThemeDialog(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setWindowTitle("Select theme")
        self.resize(460, 370)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Select an installed theme."))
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
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use theme")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.themes.itemDoubleClicked.connect(lambda *_: self.accept())
        layout.addWidget(buttons)
        self.themes.setFocus()
        self.orgmachine_save = self.accept

    def accept(self):
        item = self.themes.currentItem()
        if item is None:
            return
        try:
            if not self.app.select_theme(item.data(Qt.ItemDataRole.UserRole)):
                self.status.setText("Configuration reload failed. The previous theme is restored.")
                return
        except (OSError, ValueError, TypeError) as error:
            self.status.setText("Unable to select theme: " + str(error))
            return
        super().accept()
