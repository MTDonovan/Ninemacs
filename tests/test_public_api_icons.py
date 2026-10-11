"""Public import compatibility and replaceable desktop icon regression checks."""
import importlib
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialog
from ninemacs.app import Ninemacs
from ninemacs.branding import APP_ICON
from ninemacs.editing import Text

ROOT = Path(__file__).resolve().parent.parent
GENERATOR = runpy.run_path(str(ROOT / "packaging/make_icon.py"))
make_icon = GENERATOR["make_icon"]


class PublicApiIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.windows = []

    def tearDown(self):
        for window in reversed(self.windows):
            if isinstance(window, Ninemacs):
                for buffer in window.buffers.items:
                    buffer.document.saved_text = buffer.editor.toPlainText()
            window.close()
            window.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def test_every_public_submodule_is_the_same_legacy_module(self):
        import ninemacs
        import orgmachine
        self.assertEqual(ninemacs.__version__, orgmachine.__version__)
        for path in sorted((ROOT / "ninemacs").glob("*.py")):
            if path.stem.startswith("__"):
                continue
            with self.subTest(module=path.stem):
                public = importlib.import_module("ninemacs." + path.stem)
                legacy = importlib.import_module("orgmachine." + path.stem)
                self.assertIs(public, legacy)
                self.assertEqual(public.__name__, "ninemacs." + path.stem)
                self.assertIs(getattr(ninemacs, path.stem), legacy)
        self.assertEqual(Text.__module__, "ninemacs.editing")
        self.assertEqual(Ninemacs.__module__, "ninemacs.app")
        self.assertIs(Text, importlib.import_module("orgmachine.editing").Text)
        with patch("ninemacs.branding.APP_NAME", "patched"):
            self.assertEqual(orgmachine.branding.APP_NAME, "patched")

    def test_canonical_package_runs_with_legacy_imports_blocked(self):
        modules = sorted(path.stem for path in (ROOT / "ninemacs").glob("*.py")
                         if not path.stem.startswith("__"))
        code = f'''
import sys
import importlib.abc
sys.path.insert(0, {str(ROOT)!r})
class BlockLegacy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "orgmachine" or fullname.startswith("orgmachine."):
            raise ModuleNotFoundError("Legacy imports are blocked: " + fullname)
sys.meta_path.insert(0, BlockLegacy())
import ninemacs
for name in {modules!r}:
    module = importlib.import_module("ninemacs." + name)
    assert module.__name__ == "ninemacs." + name
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs, OrgMachine
from ninemacs.editing import Text
from pathlib import Path
qt = QApplication([])
app = Ninemacs(Path({str(self.root / "isolated-config")!r}), safe_mode=True)
Text(app.editor).replace(0, len(Text(app.editor).value), "* Canonical API")
assert app.editor.toPlainText() == "* Canonical API"
assert OrgMachine is Ninemacs
assert not any(name == "orgmachine" or name.startswith("orgmachine.") for name in sys.modules)
for buffer in app.buffers.items:
    buffer.document.saved_text = buffer.editor.toPlainText()
app.close()
print("canonical API works")
'''
        result = subprocess.run([sys.executable, "-I", "-c", code],
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                text=True, encoding="utf-8", capture_output=True,
                                timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "canonical API works")

    def test_new_imports_in_init_and_loaded_script_register_and_reload(self):
        (self.root / "scripts").mkdir()
        (self.root / "init.py").write_text(
            'from ninemacs.editing import Text\napp.load_script("scripts/hotkeys.py")\n',
            encoding="utf-8")
        script = self.root / "scripts/hotkeys.py"
        script.write_text('''from ninemacs.editing import Text
@app.command("public-api-probe", title="API probe")
def run(app):
    text = Text(app.editor)
    text.replace(0, len(text.value), "first café")
app.bind("Ctrl+Alt+W", "public-api-probe")
''', encoding="utf-8")
        app = Ninemacs(self.root)
        self.windows.append(app)
        app.execute("public-api-probe")
        self.assertEqual(app.editor.toPlainText(), "first café")
        script.write_text(script.read_text(encoding="utf-8").replace("first café", "second"),
                          encoding="utf-8")
        self.assertTrue(app.reload_config(show_message=False))
        app.execute("public-api-probe")
        self.assertEqual(app.editor.toPlainText(), "second")
        script.write_text('from ninemacs.editing import Text\nraise ValueError("broken")\n',
                          encoding="utf-8")
        with patch.object(app, "error"):
            self.assertFalse(app.reload_config(show_message=False))
        app.execute("public-api-probe")
        self.assertEqual(app.editor.toPlainText(), "second")
        self.assertEqual(app.bindings["Ctrl+Alt+W"], "public-api-probe")

    def test_window_and_owned_dialog_inherit_source_icon(self):
        app = Ninemacs(self.root, safe_mode=True)
        self.windows.append(app)
        dialog = QDialog(app)
        self.windows.append(dialog)
        self.assertFalse(app.windowIcon().isNull())
        self.assertEqual(dialog.windowIcon().cacheKey(), app.windowIcon().cacheKey())
        self.assertFalse(QImage(str(APP_ICON)).isNull())

    def test_icon_contains_readable_alpha_frames_at_all_sizes(self):
        # Use fixture artwork so replacing the app's icon never breaks builds.
        source = self.root / "fixture.png"
        image = QImage(64, 64, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.fillRect(8, 8, 48, 48, Qt.GlobalColor.white)
        painter.end()
        self.assertTrue(image.save(str(source)))
        icon = make_icon(source, self.root / "app.ico")
        data = icon.read_bytes()
        sizes = GENERATOR["ICON_SIZES"]
        self.assertEqual(struct.unpack_from("<HHH", data), (0, 1, len(sizes)))
        for index, size in enumerate(sizes):
            width, height, colors, reserved, planes, depth, length, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * index)
            self.assertEqual((width or 256, height or 256, planes, depth), (size, size, 1, 32))
            frame = QImage.fromData(data[offset:offset + length], "PNG")
            self.assertFalse(frame.isNull())
            self.assertEqual((frame.width(), frame.height()), (size, size))
            self.assertTrue(frame.hasAlphaChannel())
            self.assertEqual(frame.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(frame.pixelColor(size // 2, size // 2).alpha(), 255)

    def test_replacing_artwork_regenerates_icon_and_centers_nonsquare_image(self):
        source = self.root / "source.png"
        destination = self.root / "source.ico"
        image = QImage(80, 40, QImage.Format.Format_ARGB32)
        image.fill("red")
        self.assertTrue(image.save(str(source)))
        make_icon(source, destination)
        before = destination.read_bytes()
        length, offset = struct.unpack_from("<II", before, 6 + 8)
        frame = QImage.fromData(before[offset:offset + length], "PNG")
        self.assertEqual(frame.pixelColor(8, 0).alpha(), 0)
        self.assertEqual(frame.pixelColor(8, 8).name(), "#ff0000")
        image.fill("blue")
        self.assertTrue(image.save(str(source)))
        make_icon(source, destination)
        self.assertNotEqual(destination.read_bytes(), before)

    def test_invalid_artwork_preserves_previous_icon(self):
        destination = self.root / "app.ico"
        destination.write_bytes(b"previous icon")
        with self.assertRaisesRegex(ValueError, "Cannot read app icon"):
            make_icon(self.root / "missing.png", destination)
        self.assertEqual(destination.read_bytes(), b"previous icon")


if __name__ == "__main__":
    unittest.main()
