"""One configured fallback shared by the finder and native file dialogs."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs


class DefaultDirectoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.notes = self.root / "Café 🐈 Notes"
        self.notes.mkdir()
        self.config = self.root / "config"
        self.config.mkdir()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            for buffer in window.buffers.items:
                buffer.document.saved_text = buffer.editor.toPlainText()
            window.close()
            window.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def window(self, safe_mode=False):
        app = Ninemacs(self.config, safe_mode=safe_mode)
        self.windows.append(app)
        return app

    def write_config(self, source):
        (self.config / "init.py").write_text(source, encoding="utf-8")

    def test_startup_one_line_setting_drives_find_browse_and_new_document_save_as(self):
        self.write_config(f"app.default_directory = {str(self.notes)!r}\n")
        app = self.window()
        self.assertTrue(app.start_page_active)
        self.assertEqual(app.default_directory, self.notes)
        app.execute("file-open")
        self.assertEqual(app.file_finder.base, self.notes)
        self.assertEqual(app.file_finder.input.text(), str(self.notes) + os.sep)
        with patch("ninemacs.app.QFileDialog.getOpenFileName", return_value=("", "")) as browse:
            app.open_dialog()
        self.assertEqual(browse.call_args.args[2], str(self.notes))
        app.new_document()
        with patch("ninemacs.app.QFileDialog.getSaveFileName", return_value=("", "")) as save:
            self.assertFalse(app.save_document(save_as=True))
        self.assertEqual(save.call_args.args[2], str(self.notes / "untitled.org"))

    def test_current_file_directory_and_save_filename_take_precedence(self):
        for create in (False, True):
            with self.subTest(create=create):
                app = self.window()
                app.default_directory = self.notes
                folder = self.root / ("new" if create else "existing")
                folder.mkdir()
                path = folder / "file.py"
                if not create:
                    path.write_text('print("café 🐈")\n', encoding="utf-8")
                app.open_document(path, create=create)
                app.execute("file-open")
                self.assertEqual(app.file_finder.base, folder)
                with patch("ninemacs.app.QFileDialog.getOpenFileName", return_value=("", "")) as browse:
                    app.open_dialog()
                self.assertEqual(browse.call_args.args[2], str(folder))
                with patch("ninemacs.app.QFileDialog.getSaveFileName", return_value=("", "")) as save:
                    self.assertFalse(app.save_document(save_as=True))
                self.assertEqual(save.call_args.args[2], str(path))

    def test_path_objects_home_environment_relative_paths_and_reset_are_supported(self):
        app = self.window()
        app.default_directory = self.notes
        self.assertEqual(app.default_directory, self.notes)
        with patch.dict(os.environ, {"NINEMACS_TEST_DIRECTORY": str(self.notes)}):
            app.default_directory = "$NINEMACS_TEST_DIRECTORY"
        self.assertEqual(app.default_directory, self.notes)
        app.default_directory = "~/Notes"
        self.assertEqual(app.default_directory, (Path.home() / "Notes").resolve())
        app.default_directory = "notes"
        self.assertEqual(app.default_directory, (self.config / "notes").resolve())
        app.default_directory = None
        self.assertEqual(app.default_directory, Path.home())
        with self.assertRaises(ValueError):
            app.default_directory = ""
        with self.assertRaises(TypeError):
            app.default_directory = 123

    def test_reload_changes_removed_setting_resets_and_failed_reload_restores_previous(self):
        self.write_config(f"app.default_directory = {str(self.notes)!r}\n")
        app = self.window()
        changed = self.root / "Second"
        self.write_config(f"app.default_directory = {str(changed)!r}\n")
        self.assertTrue(app.reload_config(False))
        self.assertEqual(app.default_directory, changed)
        self.write_config('app.default_directory = "wrong"\nraise ValueError("broken config")\n')
        with patch.object(app, "error"):
            self.assertFalse(app.reload_config(False))
        self.assertEqual(app.default_directory, changed)
        self.write_config("")
        self.assertTrue(app.reload_config(False))
        self.assertEqual(app.default_directory, Path.home())

    def test_live_changes_apply_on_next_find_without_overwriting_active_path(self):
        app = self.window()
        app.file_finder.start()
        app.file_finder.input.setText("partially typed")
        app.default_directory = self.notes
        self.assertEqual(app.file_finder.input.text(), "partially typed")
        app.file_finder.start()
        self.assertEqual(app.file_finder.base, self.notes)
        self.assertEqual(app.file_finder.input.text(), str(self.notes) + os.sep)

    def test_safe_mode_ignores_config_and_preserves_home_default(self):
        self.write_config(f"app.default_directory = {str(self.notes)!r}\n")
        app = self.window(safe_mode=True)
        self.assertEqual(app.default_directory, Path.home())
        app.file_finder.start()
        self.assertEqual(app.file_finder.base, Path.home())


if __name__ == "__main__":
    unittest.main()
