"""Configuration editing with repeatable save/reload and explicit closing."""
from pathlib import Path
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QDialogButtonBox, QMessageBox
from .core import Document
from .text_widgets import BlockTextEdit
from .highlighting import PythonHighlighter, CodeHighlighter


class ConfigDialog(QDialog):
    def __init__(self, app, filename):
        super().__init__(app)
        self.app = app
        self.path = app.config_dir / filename
        self.setWindowTitle(str(self.path))
        self.resize(850, 620)
        self.document = Document()
        if self.path.exists():
            self.document.load(self.path)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Save & Reload applies changes and keeps this editor open."))
        self.editor = BlockTextEdit()
        self.editor.editor_language = {".py": "python", ".qss": "qss", ".toml": "toml"}.get(self.path.suffix)
        self.editor.completion_path = self.path
        self.editor.setObjectName("configEditor")
        app.style_text_widget(self.editor)
        self.editor.setPlainText(self.document.text)
        self.editor.orgmachine_save = self.save_changes
        self.orgmachine_save = self.save_changes
        if self.path.suffix == ".py":
            self.highlighter = PythonHighlighter(self.editor, app)
        elif self.path.suffix in (".qss", ".toml"):
            self.highlighter = CodeHighlighter(self.editor, app, "css" if self.path.suffix == ".qss" else "toml")
        layout.addWidget(self.editor)
        self.status = QLabel("C-x C-s saves and reloads. C-x C-c closes this editor.")
        self.status.setObjectName("configStatus")
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("Save && Reload")
        self.buttons.accepted.connect(self.save_changes)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def save_changes(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.document.text = self.editor.toPlainText()
            self.document.save(self.path)
        except (OSError, RuntimeError) as error:
            self.status.setText("Save failed; your text remains here.")
            self.app.error("Unable to save configuration", str(error))
            return False
        reloaded = self.app.reload_config()
        self.status.setText("Saved · configuration reloaded" if reloaded and not self.app.safe_mode else "Saved · safe mode skips user configuration" if reloaded else "Saved · reload failed; see the error details")
        self.editor.setFocus()
        return True

    def reject(self):
        if self.editor.toPlainText() != self.document.saved_text:
            answer = QMessageBox.question(self, "Unsaved configuration", "Save your changes before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Save and not self.save_changes():
                return
        self.app.intelligence.release(self.editor)
        super().reject()
