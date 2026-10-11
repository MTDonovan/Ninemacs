"""Simple persistent font controls; independent of user-authored theme files."""
import copy
import json
import os
import tempfile
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QGridLayout, QFontComboBox, QSpinBox,
    QDialogButtonBox, QPushButton,
)


def save_preferences(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".appearance-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(values, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class FontsDialog(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.previous = copy.deepcopy(app.appearance)
        self.setWindowTitle("Fonts & sizes")
        self.resize(660, 310)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Choose fonts and sizes. Changes preview immediately."))
        grid = QGridLayout()
        grid.addWidget(QLabel("Area"), 0, 0)
        grid.addWidget(QLabel("Font"), 0, 1)
        grid.addWidget(QLabel("Size (pt)"), 0, 2)
        self.controls = {}
        for row, (key, title) in enumerate([
            ("interface", "App interface"), ("editor", "Source, config & console"), ("reading", "Reading view")
        ], 1):
            font = app.area_font(key)
            family = QFontComboBox()
            family.setCurrentFont(font)
            size = QSpinBox()
            size.setRange(8, 48)
            size.setValue(font.pointSize())
            self.controls[key] = family, size
            grid.addWidget(QLabel(title), row, 0)
            grid.addWidget(family, row, 1)
            grid.addWidget(size, row, 2)
        layout.addLayout(grid)
        self.sample = QLabel("Aa Bb 0123 · Make yourself at home")
        self.sample.setObjectName("fontSample")
        layout.addWidget(self.sample)
        for family, size in self.controls.values():
            family.currentFontChanged.connect(self.preview)
            size.valueChanged.connect(self.preview)
        layout.addWidget(QLabel("Saved choices survive restarts, theme changes, and config reloads."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        reset = QPushButton("Theme defaults")
        buttons.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.reset_defaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.orgmachine_save = self.accept
        for family, size in self.controls.values():
            # C-x C-s anywhere in this dialog saves these choices.
            for field in (family.lineEdit(), size.lineEdit()):
                if field:
                    field.orgmachine_save = self.accept

    def preview(self, *_):
        for key, (family, size) in self.controls.items():
            self.app.appearance[key] = {"font": family.currentFont().family(), "size": size.value()}
        self.app.apply_theme()
        font = self.app.area_font("reading")
        self.sample.setStyleSheet(f"font-family: {json.dumps(font.family())}; font-size: {font.pointSize()}pt;")

    def reset_defaults(self):
        self.app.appearance = {}
        for key, (family, size) in self.controls.items():
            family.blockSignals(True)
            size.blockSignals(True)
            font = self.app.area_font(key)
            family.setCurrentFont(font)
            size.setValue(font.pointSize())
            family.blockSignals(False)
            size.blockSignals(False)
        self.app.apply_theme()

    def accept(self):
        try:
            save_preferences(self.app.config_dir / "appearance.json", self.app.appearance)
        except OSError as error:
            self.app.error("Unable to save font preferences", str(error))
            return
        super().accept()

    def reject(self):
        self.app.appearance = self.previous
        self.app.apply_theme()
        super().reject()
