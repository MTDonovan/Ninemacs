"""Project sidebar settings, navigation and lazy filesystem updates."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class ProjectTreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.config = self.root / "config"
        self.config.mkdir()
        self.project = self.root / "Café 🐈 Project"
        self.project.mkdir()
        self.child = self.project / "src"
        self.child.mkdir()
        self.org = self.project / "notes.org"
        self.org.write_text("* TODO Notes\n** Child\nBody\n", encoding="utf-8")
        self.python = self.child / "hello.py"
        self.python.write_text("print('café 🐈')\n", encoding="utf-8")
        self.plain = self.project / "read me.txt"
        self.plain.write_text("Plain text\n", encoding="utf-8")
        self.windows = []
        # Branch querying is unrelated to sidebar filesystem behavior.
        self.git = patch("ninemacs.git_status.GitBranchStatus.refresh", lambda self: None)
        self.git.start()
        self.addCleanup(self.git.stop)

    def tearDown(self):
        # Drain buffer-switch callbacks while their widgets are still alive.
        self.qt.processEvents()
        for app in self.windows:
            for buffer in app.buffers.items:
                buffer.document.saved_text = buffer.editor.toPlainText()
            app.close()
            app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.qt.processEvents()
        self.temp.cleanup()

    def window(self, safe_mode=False):
        app = Ninemacs(self.config, safe_mode=safe_mode)
        app.intelligence.configure(automatic=False)
        app.default_directory = self.project
        self.windows.append(app)
        return app

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition(), "Filesystem model did not become ready")

    def index(self, app, path):
        model = app.project_sidebar.model
        self.wait(lambda: model.index(str(path)).isValid())
        return model.index(str(path))

    def test_default_outline_and_checkable_view_menu_reversible_without_losing_outline(self):
        app = self.window()
        app.open_document(self.org)
        outline = app.outline
        first = outline.topLevelItem(0)
        first.setExpanded(False)
        self.assertFalse(app.project_tree_enabled)
        self.assertIsNone(app.project_sidebar.model)
        self.assertIs(app.sidebar_stack.currentWidget(), outline)
        actions = app.menuBar().actions()
        menu = next(a.menu() for a in actions if a.text() == "View")
        self.assertIn(app.project_tree_action, menu.actions())
        self.assertEqual(app.project_tree_action.text(), "Project tree")
        self.assertTrue(app.project_tree_action.isCheckable())
        app.project_tree_action.trigger()
        self.assertTrue(app.project_tree_enabled)
        self.assertTrue(app.project_tree_action.isChecked())
        self.assertIs(app.sidebar_stack.currentWidget(), app.project_sidebar)
        app.execute("view-toggle-project-tree")
        self.assertFalse(app.project_tree_action.isChecked())
        self.assertIs(app.sidebar_stack.currentWidget(), outline)
        self.assertIs(outline.topLevelItem(0), first)
        self.assertFalse(first.isExpanded())

    def test_start_page_default_then_file_and_dired_choose_git_roots(self):
        (self.project / ".git").mkdir()
        app = self.window()
        app.project_tree_enabled = True
        self.assertTrue(app.start_page_active)
        self.assertEqual(app.project_sidebar.root, self.project)
        app.open_document(self.python)
        self.assertEqual(app.project_sidebar.root, self.project)
        self.wait(lambda: app.project_sidebar.tree.currentIndex().isValid())
        self.assertEqual(Path(app.project_sidebar.model.filePath(app.project_sidebar.tree.currentIndex())), self.python)
        other = self.root / "Other"
        other.mkdir()
        (other / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        nested = other / "nested"
        nested.mkdir()
        app.open_directory(nested)
        self.assertEqual(app.project_sidebar.root, other)
        self.assertIs(app.sidebar_stack.currentWidget(), app.project_sidebar)
        self.assertEqual(app.outline.topLevelItemCount(), 0)

    def test_worktree_file_and_nested_git_project_take_nearest_root(self):
        (self.project / ".git").write_text("gitdir: /unused\n", encoding="utf-8")
        (self.child / ".git").mkdir()
        app = self.window()
        app.open_document(self.python)
        app.project_tree_enabled = True
        self.assertEqual(app.project_sidebar.root, self.child)
        app.open_document(self.org)
        self.assertEqual(app.project_sidebar.root, self.project)

    def test_non_git_project_retains_root_for_descendants_and_new_buffers(self):
        app = self.window()
        app.open_document(self.org)
        app.project_tree_enabled = True
        app.open_document(self.python)
        self.assertEqual(app.project_sidebar.root, self.project)
        app.new_document()
        self.assertEqual(app.project_sidebar.root, self.project)
        outside = self.root / "other.txt"
        outside.write_text("outside", encoding="utf-8")
        app.open_document(outside)
        self.assertEqual(app.project_sidebar.root, self.root)

    def test_pinned_root_and_reset_with_relative_environment_and_home_paths(self):
        app = self.window()
        app.open_document(self.python)
        app.project_tree_enabled = True
        app.project_directory = self.project
        self.assertEqual(app.project_directory, self.project)
        self.assertEqual(app.project_sidebar.root, self.project)
        app.open_document(self.config / "init.py")
        self.assertEqual(app.project_sidebar.root, self.project)
        self.assertFalse(app.project_sidebar.tree.currentIndex().isValid())
        app.project_directory = None
        self.assertEqual(app.project_sidebar.root, self.config)
        with patch.dict(os.environ, {"NINEMACS_TEST_PROJECT": str(self.project)}):
            app.project_directory = "$NINEMACS_TEST_PROJECT"
        self.assertEqual(app.project_directory, self.project)
        app.project_directory = "../" + self.project.name
        self.assertEqual(app.project_directory, self.project)
        app.project_directory = "~"
        self.assertEqual(app.project_directory, Path.home().resolve())
        for value in ("", str(self.root / "missing"), str(self.org)):
            with self.assertRaises(ValueError):
                app.project_directory = value
        with self.assertRaises(TypeError):
            app.project_tree_enabled = "yes"
        with self.assertRaises(TypeError):
            app.project_directory = 123

    def test_keyboard_directory_expansion_and_text_file_opening(self):
        app = self.window()
        app.project_directory = self.project
        app.project_tree_enabled = True
        app.show()
        app.activateWindow()
        tree = app.project_sidebar.tree
        directory = self.index(app, self.child)
        tree.setCurrentIndex(directory)
        tree.setFocus()
        QTest.keyClick(tree, Qt.Key_Return)
        self.assertTrue(tree.isExpanded(directory))
        QTest.keyClick(tree, Qt.Key_Return)
        self.assertFalse(tree.isExpanded(directory))
        plain = self.index(app, self.plain)
        tree.setCurrentIndex(plain)
        QTest.keyClick(tree, Qt.Key_Return)
        self.assertEqual(app.document.path, self.plain)
        self.assertEqual(app.editor.editor_language, "text")
        self.assertEqual(app.editor.toPlainText(), "Plain text\n")
        self.assertFalse(app.start_page_active)
        self.wait(app.editor.hasFocus)

    def test_file_opening_reuses_dirty_buffers_and_undo(self):
        app = self.window()
        app.project_directory = self.project
        app.project_tree_enabled = True
        app.open_document(self.python)
        original = app.buffers.current
        Text(app.editor).replace(0, 0, "# Modified\n")
        app.open_document(self.org)
        count = len(app.buffers.items)
        app.project_sidebar.tree.activated.emit(self.index(app, self.python))
        self.assertIs(app.buffers.current, original)
        self.assertEqual(len(app.buffers.items), count)
        self.assertTrue(app.document.dirty)
        app.editor.undo()
        self.assertEqual(app.editor.toPlainText(), self.python.read_text(encoding="utf-8"))

    def test_external_files_appear_and_disappear_and_dotfiles_are_visible(self):
        hidden = self.project / ".settings"
        hidden.write_text("setting=true", encoding="utf-8")
        app = self.window()
        app.project_tree_enabled = True
        sidebar = app.project_sidebar
        root_index = sidebar.tree.rootIndex()
        self.wait(lambda: sidebar.model.rowCount(root_index) >= 4)
        self.assertTrue(self.index(app, hidden).isValid())
        created = self.project / "new.txt"
        created.write_text("new", encoding="utf-8")
        self.wait(lambda: any(sidebar.model.fileName(sidebar.model.index(row, 0, root_index)) == created.name
                              for row in range(sidebar.model.rowCount(root_index))))
        created.unlink()
        self.wait(lambda: all(sidebar.model.fileName(sidebar.model.index(row, 0, root_index)) != created.name
                              for row in range(sidebar.model.rowCount(root_index))))

    def test_closed_sidebar_configuration_and_menu_show_are_independent(self):
        app = self.window()
        app.toggle_sidebar()
        self.assertTrue(app.sidebar.isHidden())
        app.project_tree_enabled = True
        self.assertTrue(app.sidebar.isHidden())
        app.project_tree_enabled = False
        app.project_tree_action.trigger()
        self.assertFalse(app.sidebar.isHidden())
        self.assertTrue(app.project_tree_enabled)

    def test_saved_menu_choice_python_override_removal_and_safe_mode(self):
        app = self.window()
        app.execute("view-toggle-project-tree")
        self.assertTrue(json.loads((self.config / "view.json").read_text(encoding="utf-8"))["project_tree"])
        second = self.window()
        self.assertTrue(second.project_tree_enabled)
        (self.config / "init.py").write_text("app.project_tree_enabled = False\n", encoding="utf-8")
        self.assertTrue(second.reload_config(False))
        self.assertFalse(second.project_tree_enabled)
        (self.config / "init.py").write_text("", encoding="utf-8")
        self.assertTrue(second.reload_config(False))
        self.assertTrue(second.project_tree_enabled)
        safe = self.window(safe_mode=True)
        self.assertFalse(safe.project_tree_enabled)
        self.assertIsNone(safe.project_sidebar.model)
        safe.execute("view-toggle-project-tree")
        self.assertTrue(safe.project_tree_enabled)
        self.assertTrue(json.loads((self.config / "view.json").read_text(encoding="utf-8"))["project_tree"])

    def test_config_startup_rollback_removed_settings_and_theme_preserve_tree(self):
        init = self.config / "init.py"
        init.write_text(f"app.project_tree_enabled = True\napp.project_directory = {str(self.project)!r}\n", encoding="utf-8")
        app = self.window()
        self.assertTrue(app.project_tree_enabled)
        self.assertEqual(app.project_sidebar.root, self.project)
        init.write_text(f"app.project_tree_enabled = False\napp.project_directory = {str(self.config)!r}\nraise ValueError('broken')\n", encoding="utf-8")
        with patch.object(app, "error"):
            self.assertFalse(app.reload_config(False))
        self.assertTrue(app.project_tree_enabled)
        self.assertEqual(app.project_directory, self.project)
        self.assertEqual(app.project_sidebar.root, self.project)
        model = app.project_sidebar.model
        app.theme.load("monokai")
        app.apply_theme()
        self.assertIs(app.project_sidebar.model, model)
        self.assertTrue(app.project_tree_action.isChecked())
        init.write_text("", encoding="utf-8")
        self.assertTrue(app.reload_config(False))
        self.assertFalse(app.project_tree_enabled)
        self.assertIsNone(app.project_directory)
        self.assertIs(app.sidebar_stack.currentWidget(), app.outline)

    def test_cursor_movement_does_not_rescan_paths_or_reset_expansion(self):
        app = self.window()
        app.open_document(self.org)
        app.project_tree_enabled = True
        sidebar = app.project_sidebar
        child = self.index(app, self.child)
        sidebar.tree.expand(child)
        with patch.object(sidebar, "find_root", side_effect=AssertionError("Root scan on cursor movement")), \
             patch.object(sidebar.model, "setRootPath", side_effect=AssertionError("Reset on cursor movement")):
            for position in (1, 6, 10, 14, 20, 0):
                Text(app.editor).select(position, position)
                app.update_status()
        self.assertTrue(sidebar.tree.isExpanded(child))

    def test_unsaved_nested_path_uses_existing_ancestor(self):
        app = self.window()
        app.open_document(self.child / "not-created" / "deep" / "new.org", create=True)
        app.project_tree_enabled = True
        self.assertEqual(app.project_sidebar.root, self.child)
        self.assertFalse((self.child / "not-created").exists())

    def test_open_error_leaves_buffer_and_tree_usable(self):
        app = self.window()
        app.project_tree_enabled = True
        app.open_document(self.org)
        original = app.buffers.current
        errors = []
        app.error = lambda *args: errors.append(args)
        index = self.index(app, self.python)
        with patch.object(app, "open_document", side_effect=OSError("no access")):
            app.project_sidebar.open_index(index)
        self.assertEqual(len(errors), 1)
        self.assertIn("no access", errors[0][1])
        self.assertIs(app.buffers.current, original)
        app.project_sidebar.open_index(index)
        self.assertEqual(app.document.path, self.python)

    def test_returning_from_dired_restores_current_org_outline(self):
        app = self.window()
        app.open_document(self.org)
        app.project_tree_enabled = True
        app.open_directory(self.project)
        self.assertEqual(app.outline.topLevelItemCount(), 0)
        app.project_sidebar.open_index(self.index(app, self.org))
        app.project_tree_enabled = False
        self.assertIs(app.sidebar_stack.currentWidget(), app.outline)
        self.assertEqual(app.outline.topLevelItemCount(), 1)
        self.assertEqual(app.outline.topLevelItem(0).text(0), "TODO  Notes")
        self.assertEqual(app.outline.topLevelItem(0).child(0).text(0), "Child")

    def test_failed_reload_preserves_automatic_non_git_root(self):
        app = self.window()
        app.open_document(self.org)
        app.project_tree_enabled = True
        app.open_document(self.python)
        self.assertEqual(app.project_sidebar.root, self.project)
        (self.config / "init.py").write_text("app.project_tree_enabled = False\nraise ValueError('bad')\n", encoding="utf-8")
        with patch.object(app, "error"):
            self.assertFalse(app.reload_config(False))
        self.assertTrue(app.project_tree_enabled)
        self.assertEqual(app.project_sidebar.root, self.project)


if __name__ == "__main__":
    unittest.main()
