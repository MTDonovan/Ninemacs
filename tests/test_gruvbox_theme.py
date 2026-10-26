"""The bundled Gruvbox Dark Hard theme loads, persists and colors code."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.theme_dialog import ThemeDialog


class GruvboxThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def read_color(self, word):
        doc = self.app.preview.document()
        cursor = QTextCursor(doc)
        cursor.setPosition(doc.toPlainText().index(word))
        cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
        return cursor.charFormat().foreground().color().name()

    def test_new_install_starts_with_gruvbox_and_saved_choices_still_win(self):
        self.assertEqual(self.app.theme.name, "gruvbox-dark-hard")
        self.assertIn("#1d2021", self.app.styleSheet())
        self.app.config_dir.mkdir(parents=True, exist_ok=True)
        view = self.app.config_dir / "view.json"
        for saved, expected in (("paper", "paper"), ("removed-theme", "gruvbox-dark-hard")):
            view.write_text('{"theme": "%s"}' % saved, encoding="utf-8")
            other = Ninemacs(self.app.config_dir)
            self.assertEqual(other.theme.name, expected, saved)
            other.close(); other.deleteLater()

    def test_chooser_finds_selects_and_restart_keeps_it(self):
        dialog = ThemeDialog(self.app)
        dialog.query.setText("gruv")
        self.assertEqual([item.text() for item in dialog.visible_themes()], ["Gruvbox Dark Hard"])
        dialog.accept()
        self.assertEqual(self.app.theme.name, "gruvbox-dark-hard")
        self.assertIn("#1d2021", self.app.styleSheet())
        other = Ninemacs(self.app.config_dir)
        self.assertEqual(other.theme.name, "gruvbox-dark-hard")
        self.assertEqual(other.theme.get("colors.background"), "#1d2021")
        other.close(); other.deleteLater(); dialog.deleteLater()

    def test_read_source_blocks_use_gruvbox_code_colors(self):
        source = ('* TODO Puzzles\n#+BEGIN_SRC python\n# Solve it\n'
                  'def solve(name="grid"):\n    return name, 15, None\n#+END_SRC\n')
        self.app.theme.load("gruvbox-dark-hard"); self.app.apply_theme()
        self.app.set_buffer(source)
        for word, color in [("return", "#fb4934"), ("grid", "#b8bb26"), ("15", "#d3869b"),
                            ("# Solve", "#928374"), ("solve", "#b8bb26")]:
            self.assertEqual(self.read_color(word), color, word)
        self.assertEqual(self.app.editor.toPlainText(), source)


if __name__ == "__main__":
    unittest.main()
