"""Empty startup, welcome actions, config buffers and explicit CLI file paths."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs import app as application
from ninemacs.app import Ninemacs
from ninemacs.highlighting import PythonHighlighter


class StartPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            for buffer in window.buffers.items:
                buffer.document.saved_text = buffer.editor.toPlainText()
            window.close()
            window.deleteLater()
        self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def window(self, safe_mode=False):
        window = Ninemacs(self.root / "config", safe_mode=safe_mode)
        window.error = lambda title, details: self.fail(title + ": " + details)
        self.windows.append(window)
        window.show()
        window.activateWindow()
        self.events()
        return window

    def test_empty_startup_is_clean_with_only_requested_actions_and_no_document_controls(self):
        window = self.window()
        self.assertTrue(window.start_page_active)
        self.assertIs(window.buffer_stack.currentWidget(), window.start_page)
        self.assertEqual(window.start_heading.text(), "Ninemacs")
        self.assertEqual([b.text() for b in window.start_actions.values()],
                         ["New File...", "Open File...", "Open ~/.ninemacs/init.py"])
        self.assertIsNone(window.document.path)
        self.assertFalse(window.document.dirty)
        self.assertEqual(window.document.text, "")
        self.assertEqual(window.outline.topLevelItemCount(), 0)
        self.assertFalse(window.tab_bar.isVisible())
        self.assertFalse(window.editor.isVisible())
        self.assertFalse(window.save_button.isVisible())
        self.assertNotIn("Ln ", window.cursor_status.text())
        self.assertEqual(window.windowTitle(), "Welcome — Ninemacs")
        self.assertTrue(window.start_actions["file-new"].hasFocus())
        window.theme.load("monokai")
        window.apply_theme()
        self.events()
        self.assertTrue(window.start_page_active)
        self.assertIs(window.buffer_stack.currentWidget(), window.start_page)
        self.assertEqual(window.cursor_status.text(), "Monokai")
        with patch.object(application.QFileDialog, "getSaveFileName") as save:
            self.assertFalse(window.save_document())
            save.assert_not_called()

    def test_new_action_opens_one_unsaved_write_buffer_with_typing_focus(self):
        window = self.window()
        window.start_actions["file-new"].click()
        self.events()
        self.assertFalse(window.start_page_active)
        self.assertEqual(len(window.buffers.items), 1)
        self.assertEqual(window.mode, "source")
        self.assertIsNone(window.document.path)
        self.assertTrue(window.document.dirty)
        self.assertTrue(window.editor.hasFocus())
        self.assertTrue(window.tab_bar.isVisible())
        self.assertTrue(window.save_button.isVisible())
        self.assertIn("#+TITLE: Untitled", window.editor.toPlainText())

    def test_open_action_find_file_cancel_restores_page_and_open_reuses_first_buffer(self):
        window = self.window()
        path = self.root / "note.org"
        path.write_text("* Café 🐈\n", encoding="utf-8")
        window.start_actions["file-open"].click()
        self.events()
        self.assertTrue(window.file_finder.isVisible())
        self.assertTrue(window.file_finder.input.hasFocus())
        self.assertTrue(window.start_page_active)
        window.file_finder.dismiss()
        self.events()
        self.assertTrue(window.start_actions["file-new"].hasFocus())
        window.start_actions["file-open"].click()
        window.file_finder.input.setText(str(path))
        window.file_finder.submit()
        self.events()
        self.assertFalse(window.start_page_active)
        self.assertEqual(window.document.path, path.resolve())
        self.assertEqual(len(window.buffers.items), 1)
        self.assertEqual(window.editor.toPlainText(), "* Café 🐈\n")
        self.assertFalse(window.document.dirty)

    def test_config_action_uses_active_config_directory_and_does_not_execute_opened_python(self):
        directory = self.root / "config"
        directory.mkdir()
        path = directory / "init.py"
        source = 'app.config_run_count = getattr(app, "config_run_count", 0) + 1\n'
        path.write_text(source, encoding="utf-8")
        window = self.window()
        self.assertEqual(window.config_run_count, 1)
        window.start_actions["config-open"].click()
        self.events()
        self.assertEqual(window.document.path, path.resolve())
        self.assertEqual(window.editor.toPlainText(), source)
        self.assertEqual(window.config_run_count, 1)
        self.assertEqual(window.editor.editor_language, "python")
        self.assertIsInstance(window.highlighter, PythonHighlighter)
        self.assertEqual(window.mode, "source")
        self.assertFalse(window.start_page_active)
        self.assertFalse(window.document.dirty)
        window.open_config_buffer()
        self.assertEqual(len(window.buffers.items), 1)

    def test_safe_mode_starts_on_page_and_missing_config_opens_unsaved_without_writing(self):
        window = self.window(safe_mode=True)
        self.assertTrue(window.start_page_active)
        window.start_actions["config-open"].click()
        self.events()
        self.assertEqual(window.document.path, (window.config_dir / "init.py").resolve())
        self.assertFalse(window.document.path.exists())
        self.assertEqual(window.editor.editor_language, "python")
        self.assertIsNone(window.document.disk_bytes)
        self.assertFalse(window.start_page_active)

    def test_config_can_open_a_file_on_launch_and_view_preferences_survive_start_page(self):
        directory = self.root / "config"
        directory.mkdir()
        (directory / "init.py").write_text('app.set_mode("source")\napp.sidebar.hide()\n', encoding="utf-8")
        window = self.window()
        self.assertTrue(window.start_page_active)
        self.assertFalse(window.sidebar.isVisible())
        path = self.root / "notes.org"
        path.write_text("* Heading\n", encoding="utf-8")
        window.open_document(path)
        self.assertEqual(window.mode, "source")
        self.assertFalse(window.sidebar.isVisible())
        self.assertTrue(window.editor.hasFocus())
        (directory / "init.py").write_text(f'from pathlib import Path\napp.open_document(Path({str(path)!r}))\n', encoding="utf-8")
        opened = self.window()
        self.assertFalse(opened.start_page_active)
        self.assertEqual(opened.document.path, path.resolve())
        self.assertEqual(len(opened.buffers.items), 1)

    def test_keyboard_find_file_prefix_and_sidebar_toggle_keep_start_page_usable(self):
        window = self.window()
        button = window.start_actions["file-new"]
        QTest.keyClick(button, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(button, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.events()
        self.assertTrue(window.file_finder.isVisible())
        window.file_finder.dismiss()
        window.toggle_sidebar()
        self.events()
        self.assertTrue(window.start_page_active)
        self.assertTrue(button.hasFocus())

    def test_cli_positional_and_file_flag_open_directly_without_extra_welcome_buffer(self):
        for arguments in (["notes.org"], ["--file", "script.py"], []):
            with self.subTest(arguments=arguments):
                window, qt = Mock(), Mock()
                qt.exec.return_value = 0
                with patch.object(application.sys, "argv", ["ninemacs", *arguments]), \
                        patch.object(application, "configure_windows_taskbar"), \
                        patch.object(application, "QApplication", return_value=qt), \
                        patch.object(application, "Ninemacs", return_value=window):
                    self.assertEqual(application.main(), 0)
                if arguments:
                    window.open_document.assert_called_once_with(Path(arguments[-1]))
                else:
                    window.open_document.assert_not_called()


if __name__ == "__main__":
    unittest.main()
