"""Missing file parents are created only after an explicit Save choice."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class CreateDirectoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def find(self, name):
        finder = self.app.file_finder
        finder.start()
        finder.base = self.directory
        finder.input.setText(name)
        finder.submit()
        self.events()
        self.assertFalse(finder.isVisible())
        return self.directory / name

    def test_finder_opens_nested_org_and_python_paths_without_touching_disk(self):
        for extension in ("org", "py"):
            with self.subTest(extension=extension):
                path = self.find(f"new-{extension}/Café 🐈/deep/note.{extension}")
                self.assertEqual(self.app.document.path, path)
                self.assertFalse(path.parent.exists())
                self.assertEqual(self.app.mode, "source")
                content = "* New note 🐈\n" if extension == "org" else 'print("café 🐈")\n'
                Text(self.app.editor).replace(0, 0, content)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question:
                    self.assertTrue(self.app.save_document())
                question.assert_called_once()
                self.assertIn(str(path.parent), question.call_args.args[2])
                self.assertEqual(path.read_text(encoding="utf-8"), content)
                self.assertFalse(self.app.document.dirty)
                with patch.object(QMessageBox, "question") as repeated:
                    self.assertTrue(self.app.save_document())
                    repeated.assert_not_called()

    def test_cancel_keeps_buffer_caret_dirty_state_and_hooks_and_can_be_retried(self):
        path = self.find("missing/parents/note.org")
        source = Text(self.app.editor)
        source.replace(0, 0, "* Unsaved\n")
        source.select(2, 5)
        hooks = []
        self.app.hooks.add("before-save", lambda app: hooks.append("before"))
        self.app.hooks.add("after-save", lambda app: hooks.append("after"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.app.save_document())
        self.assertFalse((self.directory / "missing").exists())
        self.assertEqual(self.app.document.path, path)
        self.assertIsNone(self.app.document.disk_bytes)
        self.assertTrue(self.app.document.dirty)
        self.assertEqual((source.anchor, source.position), (2, 5))
        self.assertEqual(source.value, "* Unsaved\n")
        self.assertEqual(hooks, [])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.app.save_document())
        self.assertEqual(hooks, ["before", "after"])
        self.assertEqual(path.read_text(encoding="utf-8"), source.value)

    def test_save_as_missing_parents_can_cancel_or_create_and_switch_document_type(self):
        original = self.directory / "original.org"
        original.write_text("* Saved\n", encoding="utf-8")
        self.app.open_document(original)
        target = self.directory / "nested" / "scripts" / "new.py"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
                self.assertFalse(self.app.save_document(save_as=True))
            self.assertEqual(self.app.document.path, original)
            self.assertFalse(target.parent.exists())
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(self.app.save_document(save_as=True))
        self.assertEqual(self.app.document.path, target)
        self.assertEqual(self.app.editor.editor_language, "python")
        self.assertEqual(target.read_bytes(), original.read_bytes())

    def test_directory_creation_failure_reports_error_without_saving_or_losing_buffer(self):
        path = self.find("missing/deep/note.org")
        Text(self.app.editor).replace(0, 0, "* Unsaved\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch("ninemacs.app.Path.mkdir", side_effect=PermissionError("Permission denied")), \
                patch.object(self.app, "error") as error:
            self.assertFalse(self.app.save_document())
        self.assertIn("Permission denied", error.call_args.args[1])
        self.assertFalse(path.exists())
        self.assertTrue(self.app.document.dirty)
        self.assertEqual(self.app.editor.toPlainText(), "* Unsaved\n")

    def test_a_file_in_place_of_a_directory_is_not_overwritten(self):
        parent = self.directory / "blocked"
        parent.write_text("keep me", encoding="utf-8")
        path = self.find("blocked/note.org")
        with patch.object(QMessageBox, "question") as question, patch.object(self.app, "error") as error:
            self.assertFalse(self.app.save_document())
        question.assert_not_called()
        error.assert_called_once()
        self.assertEqual(parent.read_text(encoding="utf-8"), "keep me")
        self.assertFalse(path.exists())

    def test_external_creation_after_finder_open_still_prevents_overwrite(self):
        path = self.find("nested/deep/note.org")
        Text(self.app.editor).replace(0, 0, "local")
        path.parent.mkdir(parents=True)
        path.write_text("external", encoding="utf-8")
        with patch.object(QMessageBox, "question") as question, patch.object(self.app, "error") as error:
            self.assertFalse(self.app.save_document())
        question.assert_not_called()
        self.assertIn("changed on disk", error.call_args.args[1])
        self.assertEqual(path.read_text(encoding="utf-8"), "external")
        self.assertEqual(self.app.editor.toPlainText(), "local")


if __name__ == "__main__":
    unittest.main()
