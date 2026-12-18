"""The bundled Serenity theme keeps grey chrome and black text panes legible."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.theme_dialog import ThemeDialog


class SerenityThemeTests(unittest.TestCase):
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

    def colors(self, widget):
        widget.ensurePolished()
        palette = widget.palette()
        return (palette.color(QPalette.ColorRole.Window).name(),
                palette.color(QPalette.ColorRole.WindowText).name())

    def test_chooser_selects_it_and_restart_keeps_it(self):
        dialog = ThemeDialog(self.app)
        dialog.query.setText("seren")
        self.assertEqual([item.text() for item in dialog.visible_themes()], ["Serenity"])
        dialog.accept()
        other = Ninemacs(self.app.config_dir)
        self.assertEqual(other.theme.name, "serenity")
        other.close(); other.deleteLater(); dialog.deleteLater()

    def test_text_panes_are_black_inside_grey_chrome(self):
        self.assertTrue(self.app.select_theme("serenity"))
        self.app.set_buffer("* TODO Heading\nBody\n")
        for pane in (self.app.editor, self.app.preview):
            self.assertEqual(self.colors(pane), ("#000000", "#eeeeec"))
        for chrome in (self.app.sidebar, self.app.menuBar(), self.app.statusBar(), self.app.view_buttons["read"]):
            self.assertEqual(self.colors(chrome)[1], "#000000")
        self.assertEqual(self.colors(self.app.sidebar)[0], "#d4d0c8")

    def test_custom_painted_chrome_uses_chrome_colors(self):
        self.assertTrue(self.app.select_theme("serenity"))
        icon = self.app.sidebar_button.icon().pixmap(32, 32).toImage()
        painted = [icon.pixelColor(x, y) for x in range(icon.width()) for y in range(icon.height())]
        opaque = [color for color in painted if color.alpha() > 200]
        self.assertTrue(opaque)
        self.assertTrue(all(color.lightness() < 40 for color in opaque))


if __name__ == "__main__":
    unittest.main()
