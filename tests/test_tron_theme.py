"""Theme discovery/persistence and matching editor/read syntax colors."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.theme_dialog import ThemeDialog


class TronThemeTests(unittest.TestCase):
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

    def test_search_select_and_restart_keep_the_bundled_theme(self):
        dialog = ThemeDialog(self.app)
        dialog.query.setText("LEGACY tron")
        self.assertEqual([item.text() for item in dialog.visible_themes()], ["Tron Legacy"])
        dialog.accept()
        self.assertEqual(self.app.theme.name, "tron-legacy")
        other = Ninemacs(self.app.config_dir)
        self.assertEqual(other.theme.name, "tron-legacy")
        self.assertEqual(other.theme.get("colors.background"), "#0a0d12")
        other.close(); other.deleteLater(); dialog.deleteLater()

    def test_read_source_blocks_match_the_tron_python_palette(self):
        source = ('* The Grid\n#+BEGIN_SRC python\n# Follow the light\n'
                  'def connect(name="Tron"):\n    return name, 1982, True\n#+END_SRC\n')
        self.app.theme.load("tron-legacy"); self.app.apply_theme()
        self.app.set_buffer(source)
        for word, color in [("return", "#22dde1"), ("Tron", "#56d6a8"),
                            ("1982", "#ffb365"), ("# Follow", "#6d7f8a"),
                            ("connect", "#7dbefd"), ("True", "#22dde1")]:
            self.assertEqual(self.read_color(word), color, word)
        self.assertEqual(self.app.editor.toPlainText(), source)
        self.assertFalse(self.app.editor.document().isUndoAvailable())

    def test_read_palette_follows_overrides_and_other_themes_keep_their_style(self):
        source = '* Source\n#+BEGIN_SRC python\ndef f():\n    return 1\n#+END_SRC\n'
        self.app.theme.load("tron-legacy"); self.app.apply_theme(); self.app.set_buffer(source)
        self.app.theme.set("syntax.keyword", "#abcdef")
        self.app.refresh_document()
        self.assertEqual(self.read_color("return"), "#abcdef")
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme); self.app.apply_theme()
            self.assertIsNone(self.app.theme.get("reading.syntax_style"))
            self.assertNotEqual(self.read_color("return"), "#abcdef")
        self.assertEqual(self.app.editor.toPlainText(), source)
