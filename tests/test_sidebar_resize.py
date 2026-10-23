"""Mouse resizing of the outline/project sidebar without disturbing buffers."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class SidebarResizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.git = patch("ninemacs.git_status.GitBranchStatus.refresh", lambda self: None)
        self.git.start()
        self.addCleanup(self.git.stop)
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.app.intelligence.configure(automatic=False)
        self.app.set_buffer("* Heading\nCafé 🐈 body\n** Child\n")
        self.app.set_mode("source")
        self.app.show()
        self.app.activateWindow()
        self.events()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def tearDown(self):
        self.events()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        self.events()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def drag(self, delta):
        handle = self.app.sidebar_splitter.handle(1)
        point = handle.rect().center()
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(handle, point + QPoint(delta, 0))
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point + QPoint(delta, 0))
        self.events()

    def test_mouse_drag_grows_and_shrinks_outline_preserving_selection_and_undo(self):
        source = Text(self.app.editor)
        source.replace(10, 10, "test ")
        source.select(12, 20)
        before = source.value, source.anchor, source.position
        outline = self.app.outline.topLevelItem(0)
        outline.setExpanded(False)
        self.assertEqual(self.app.sidebar.width(), 248)
        self.drag(120)
        self.assertAlmostEqual(self.app.sidebar.width(), 368, delta=2)
        self.drag(-70)
        self.assertAlmostEqual(self.app.sidebar.width(), 298, delta=2)
        self.assertEqual((source.value, source.anchor, source.position), before)
        self.assertFalse(outline.isExpanded())
        self.app.editor.undo()
        self.assertNotIn("test ", self.app.editor.toPlainText())

    def test_project_tree_uses_same_boundary_and_keeps_model_and_buffer(self):
        root = Path(self.temp.name).resolve()
        file = root / "notes.org"
        file.write_text("* Project\n", encoding="utf-8")
        self.app.open_document(file)
        self.app.project_tree_enabled = True
        self.events()
        model = self.app.project_sidebar.model
        buffer = self.app.buffers.current
        self.drag(100)
        self.assertAlmostEqual(self.app.sidebar.width(), 348, delta=2)
        self.assertIs(self.app.project_sidebar.model, model)
        self.assertIs(self.app.buffers.current, buffer)
        self.assertEqual(self.app.project_sidebar.root, root)
        self.app.project_tree_enabled = False
        self.events()
        self.assertAlmostEqual(self.app.sidebar.width(), 348, delta=2)
        self.assertIs(self.app.sidebar_stack.currentWidget(), self.app.outline)

    def test_hidden_sidebar_releases_handle_space_and_restores_chosen_width(self):
        self.drag(85)
        width = self.app.sidebar.width()
        self.app.toggle_sidebar()
        self.events()
        self.assertFalse(self.app.sidebar_splitter.handle(1).isVisible())
        self.assertEqual(self.app.editor.gutter.mapTo(self.app, QPoint(0, 0)).x(), 0)
        self.app.toggle_sidebar()
        self.events()
        self.assertTrue(self.app.sidebar_splitter.handle(1).isVisible())
        self.assertAlmostEqual(self.app.sidebar.width(), width, delta=2)
        self.app.resize(self.app.width() + 150, self.app.height())
        self.events()
        self.assertAlmostEqual(self.app.sidebar.width(), width, delta=2)

    def test_drag_bounds_keep_both_panes_usable(self):
        self.drag(-2000)
        self.assertEqual(self.app.sidebar.width(), self.app.sidebar.minimumWidth())
        self.assertTrue(self.app.sidebar.isVisible())
        self.drag(5000)
        main = self.app.sidebar_splitter.widget(1)
        self.assertGreaterEqual(main.width(), main.minimumWidth())
        self.assertLess(self.app.sidebar.width(), self.app.sidebar_splitter.width() - 8)
        self.assertGreater(self.app.editor.viewport().width(), 0)

    def test_handle_is_visible_and_theme_aware_with_resize_cursor(self):
        handle = self.app.sidebar_splitter.handle(1)
        self.assertEqual(handle.cursor().shape(), Qt.CursorShape.SplitHCursor)
        self.assertIn("resize", handle.toolTip().lower())
        self.assertTrue(handle.accessibleName())
        images = []
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme)
            self.app.apply_theme()
            self.events()
            QTest.mouseMove(self.app.editor.viewport(), QPoint(30, 30))
            self.events()
            img = handle.grab().toImage()
            x, y = img.width() // 2, img.height() // 2
            self.assertNotEqual(img.pixelColor(x, y), img.pixelColor(0, y))
            images.append(img.pixelColor(x, y))
        self.assertNotEqual(*images)

    def test_resizing_read_split_start_page_and_dired_uses_outer_boundary(self):
        for mode in ("read", "split", "source"):
            self.app.set_mode(mode)
            self.events()
            previous = self.app.sidebar.width()
            self.drag(20)
            self.assertAlmostEqual(self.app.sidebar.width(), previous + 20, delta=2)
            widget = self.app.preview if mode == "read" else self.app.editor.gutter
            self.assertEqual(widget.mapTo(self.app, QPoint(0, 0)).x(),
                             self.app.sidebar_splitter.handle(1).geometry().right() + 1)
        self.app.show_start_page()
        self.events()
        previous = self.app.sidebar.width()
        self.drag(20)
        self.assertAlmostEqual(self.app.sidebar.width(), previous + 20, delta=2)
        self.assertTrue(self.app.start_page_active)
        browser = self.app.open_directory(Path(self.temp.name).resolve())
        self.events()
        previous = self.app.sidebar.width()
        self.drag(-20)
        self.assertAlmostEqual(self.app.sidebar.width(), previous - 20, delta=2)
        self.assertIs(self.app.directory_browser(), browser)


if __name__ == "__main__":
    unittest.main()
