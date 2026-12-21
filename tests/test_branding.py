"""Rebranding must preserve existing user configuration and document actions."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs, PythonConsole
from ninemacs.branding import configuration_directory


class BrandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name).resolve()
        self.windows = []

    def tearDown(self):
        for window in reversed(self.windows):
            if isinstance(window, Ninemacs):
                for buffer in window.buffers.items:
                    buffer.document.saved_text = buffer.editor.toPlainText()
                window.document.saved_text = window.editor.toPlainText()
            window.close()
            window.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def test_configuration_directory_precedence_and_legacy_fallback(self):
        with patch.dict(os.environ, {}, clear=True), patch("ninemacs.branding.Path.home", return_value=self.home):
            current, legacy = self.home / ".ninemacs", self.home / ".orgmachine"
            self.assertEqual(configuration_directory(), current)
            legacy.mkdir()
            self.assertEqual(configuration_directory(), legacy)
            current.mkdir()
            self.assertEqual(configuration_directory(), current)
            os.environ["ORGMACHINE_CONFIG"] = str(self.home / "legacy-env")
            self.assertEqual(configuration_directory(), self.home / "legacy-env")
            os.environ["NINEMACS_CONFIG"] = str(self.home / "new-env")
            self.assertEqual(configuration_directory(), self.home / "new-env")
            self.assertEqual(configuration_directory(self.home / "explicit"), self.home / "explicit")

    def test_existing_configuration_scripts_and_settings_load_without_moving_files(self):
        legacy = self.home / ".orgmachine"
        (legacy / "scripts").mkdir(parents=True)
        (legacy / "init.py").write_text('from ninemacs.editing import Text\napp.load_script("scripts/hotkeys.py")\n', encoding="utf-8")
        script = legacy / "scripts" / "hotkeys.py"
        script.write_text('app.branding_probe = "loaded"\napp.set_mode("source")\napp.sidebar.setVisible(False)\n', encoding="utf-8")
        (legacy / "view.json").write_text('{"line_numbers":false,"theme":"monokai"}', encoding="utf-8")
        before = {path: path.read_bytes() for path in legacy.rglob("*") if path.is_file()}
        env = {key: value for key, value in os.environ.items() if key not in ("NINEMACS_CONFIG", "ORGMACHINE_CONFIG")}
        with patch.dict(os.environ, env, clear=True), patch("ninemacs.branding.Path.home", return_value=self.home):
            app = Ninemacs()
            self.windows.append(app)
        self.assertEqual(app.config_dir, legacy)
        self.assertEqual(app.branding_probe, "loaded")
        self.assertEqual(app.mode, "source")
        self.assertEqual(app.theme.name, "monokai")
        self.assertFalse(app.line_numbers)
        self.assertFalse((self.home / ".ninemacs").exists())
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_window_console_and_about_use_the_new_name(self):
        app = Ninemacs(self.home / "config", safe_mode=True)
        self.windows.append(app)
        self.assertTrue(app.windowTitle().endswith(" — Ninemacs"))
        app.new_document()
        app.editor.insertPlainText("changed")
        app.update_status()
        self.assertTrue(app.windowTitle().endswith(" — Ninemacs"))
        self.assertIn("•", app.windowTitle())
        console = PythonConsole(app)
        self.windows.append(console)
        self.assertTrue(console.output.toPlainText().startswith("Ninemacs Python console"))
        with patch("ninemacs.app.QMessageBox.about") as about:
            app.execute("about")
        self.assertEqual(about.call_args.args[1], "About Ninemacs")
        from ninemacs import __version__
        self.assertEqual(about.call_args.args[2],
                         f"<b>Ninemacs {__version__}</b><br>Ninemacs Is Not Emacs")

    def test_new_and_legacy_reader_links_both_edit_the_active_buffer(self):
        app = Ninemacs(self.home / "config", safe_mode=True)
        self.windows.append(app)
        app.set_buffer("* TODO Heading\n- [ ] item\n")
        app.refresh_document()
        self.assertIn("ninemacs:check:1", app.preview.toHtml())
        app.handle_link(QUrl("ninemacs:check:1"))
        self.assertIn("[X] item", app.editor.toPlainText())
        app.handle_link(QUrl("orgmachine:check:1"))
        self.assertIn("[ ] item", app.editor.toPlainText())
        # The TODO link opens a state menu; pick BLOCKED from it.
        from unittest.mock import patch
        with patch.object(app, "choose_todo") as choose:
            app.handle_link(QUrl("ninemacs:todo:0"))
        choose.assert_called_once_with(0)
        next(a for a in app.state_menu(0).actions() if a.text() == "BLOCKED").trigger()
        self.assertIn("* BLOCKED Heading", app.editor.toPlainText())
        app.editor.undo()
        self.assertIn("* TODO Heading", app.editor.toPlainText())

    def test_all_launchers_report_ninemacs_and_the_same_version(self):
        from ninemacs import __version__
        for inherited_encoding in ("utf-8", "cp1252"):
            with patch.dict(os.environ, {"PYTHONIOENCODING": inherited_encoding}):
                # encoding= controls the reader, not the child process's writer.
                # Preserve the environment (including Windows SystemRoot), but
                # require both ends of these captured pipes to use UTF-8.
                child_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
                for module in ("ninemacs",):
                    with self.subTest(module=module, inherited_encoding=inherited_encoding):
                        version = subprocess.run([sys.executable, "-m", module, "--version"],
                                                 env=child_env, text=True, encoding="utf-8",
                                                 capture_output=True, check=True, timeout=20)
                        self.assertEqual(version.stdout.strip(), "Ninemacs " + __version__)
                        help_result = subprocess.run([sys.executable, "-m", module, "--help"],
                                                     env=child_env, text=True, encoding="utf-8",
                                                     capture_output=True, check=True, timeout=20)
                        self.assertIn("usage: ninemacs", help_result.stdout)
                        self.assertIn("\nNinemacs\n", help_result.stdout)
                self.assertEqual(os.environ["PYTHONIOENCODING"], inherited_encoding)


if __name__ == "__main__":
    unittest.main()
