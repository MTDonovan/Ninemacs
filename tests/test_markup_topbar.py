"""Org selection wrapping and the document controls' compact menu row."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QStyleFactory

from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class MarkupTopbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.set_mode("source")
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.events()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def tearDown(self):
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events()
        self.temp.cleanup()

    def test_each_markup_wraps_region_retains_selection_and_undo_redo(self):
        for marker in "~=/*+":
            with self.subTest(marker=marker):
                self.app.set_buffer("before selected after")
                source = Text(self.app.editor); source.select(7, 15)
                QTest.keyClicks(self.app.editor, marker)
                self.assertEqual(source.value, f"before {marker}selected{marker} after")
                self.assertEqual((source.anchor, source.position), (8, 16))
                self.app.editor.undo()
                self.assertEqual(source.value, "before selected after")
                self.app.editor.redo()
                self.assertEqual(source.value, f"before {marker}selected{marker} after")

    def test_backward_unicode_multiline_region_preserves_direction(self):
        selected = "Café 🐈\nnext"
        for marker in "~=/*+":
            self.app.set_buffer("xx " + selected + " tail")
            source = Text(self.app.editor); source.select(3 + len(selected), 3)
            QTest.keyClicks(self.app.editor, marker)
            self.assertEqual(source.value, "xx " + marker + selected + marker + " tail")
            self.assertEqual((source.anchor, source.position), (4 + len(selected), 4))
            self.app.editor.undo()
            self.assertEqual(source.value, "xx " + selected + " tail")

    def test_markup_without_region_stays_literal(self):
        self.app.set_buffer("")
        QTest.keyClicks(self.app.editor, "* TODO path/a = ~code~ + item a+b")
        self.assertEqual(self.app.editor.toPlainText(), "* TODO path/a = ~code~ + item a+b")

    def test_emacs_marked_region_and_nested_wrapping(self):
        for marker in "*+":
            with self.subTest(marker=marker):
                self.app.set_buffer("region")
                source = Text(self.app.editor); source.select(0, 0)
                QTest.keyClick(self.app.editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(self.app.editor, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(self.app.editor, marker)
                self.assertEqual(source.value, f"{marker}region{marker}")
                self.assertEqual(source.selection, (1, 7))
                self.assertNotIn(self.app.editor, self.app.editing.marks)
                QTest.keyClicks(self.app.editor, "/")
                self.assertEqual(source.value, f"{marker}/region/{marker}")
                self.app.editor.undo(); self.assertEqual(source.value, f"{marker}region{marker}")
                self.app.editor.undo(); self.assertEqual(source.value, "region")

    def test_configuration_regions_are_replaced_normally(self):
        dialog = ConfigDialog(self.app, "init.py")
        dialog.show(); dialog.activateWindow(); dialog.editor.setFocus(); self.events()
        try:
            for marker in "~=/*+":
                dialog.editor.setPlainText("value")
                Text(dialog.editor).select(0, 5)
                QTest.keyClicks(dialog.editor, marker)
                self.assertEqual(dialog.editor.toPlainText(), marker)
        finally:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater(); self.events()

    def test_python_buffer_plus_replaces_region_normally(self):
        path = Path(self.temp.name).resolve() / "script.py"
        path.write_text("value", encoding="utf-8")
        self.app.open_document(path)
        Text(self.app.editor).select(0, 5)
        QTest.keyClicks(self.app.editor, "+")
        self.assertEqual(self.app.editor.toPlainText(), "+")

    def test_controls_share_menu_row_and_editor_reaches_it_in_all_modes(self):
        self.app.set_buffer("* Heading\n")
        self.assertIs(self.app.menuBar().cornerWidget(Qt.Corner.TopRightCorner), self.app.top_controls)
        self.assertNotIn("ORG SOURCE", [label.text() for label in self.app.findChildren(QLabel)])
        self.assertNotIn("READING VIEW", [label.text() for label in self.app.findChildren(QLabel)])
        for width in (900, 1320):
            self.app.resize(width, 800)
            for sidebar in (True, False):
                self.app.sidebar.setVisible(sidebar)
                for mode in ("source", "split", "read"):
                    self.app.set_mode(mode); self.events()
                    bar = self.app.menuBar()
                    widget = self.app.preview if mode == "read" else self.app.editor
                    self.assertEqual(widget.mapTo(self.app, QPoint(0, 0)).y(),
                                     self.app.tab_bar.mapTo(self.app, QPoint(0, self.app.tab_bar.height())).y())
                    controls = self.app.top_controls
                    for button in [self.app.sidebar_button, *self.app.view_buttons.values(), self.app.save_button]:
                        self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                    last_menu = bar.actions()[-1]
                    self.assertGreaterEqual(controls.mapTo(bar, QPoint(0, 0)).x(), bar.actionGeometry(last_menu).right())
                    self.assertLessEqual(controls.mapTo(bar, QPoint(controls.width(), 0)).x(), bar.width())

    def test_start_page_transition_and_font_changes_leave_room_for_all_button_labels(self):
        self.assertTrue(self.app.start_page_active)
        self.assertFalse(self.app.save_button.isVisible())
        self.app.open_config_buffer()
        self.events()
        for theme in ("paper", "monokai"):
            self.app.theme.load(theme)
            for size in (10, 16):
                self.app.appearance["interface"] = {"font": self.app.font().family(), "size": size}
                self.app.apply_theme()
                self.events()
                controls = self.app.top_controls
                for button in [self.app.sidebar_button, *self.app.view_buttons.values(), self.app.save_button]:
                    self.assertTrue(button.isVisible())
                    self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                    self.assertGreaterEqual(button.height(), button.sizeHint().height(), button.text())
                last_menu = self.app.menuBar().actions()[-1]
                self.assertGreaterEqual(controls.x(), self.app.menuBar().actionGeometry(last_menu).right())
                self.assertLessEqual(controls.x() + controls.width(), self.app.menuBar().width())
        self.app.show_start_page()
        self.events()
        self.assertGreaterEqual(self.app.sidebar_button.width(), self.app.sidebar_button.sizeHint().width())
        self.assertFalse(self.app.save_button.isVisible())
        self.app.show_document_view()
        self.events()
        for button in [self.app.sidebar_button, *self.app.view_buttons.values(), self.app.save_button]:
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())

    def test_topbar_buttons_preserve_region_focus_and_sidebar_toggle(self):
        self.app.set_buffer("some text")
        source = Text(self.app.editor); source.select(2, 6)
        QTest.mouseClick(self.app.view_buttons["read"], Qt.MouseButton.LeftButton)
        QTest.mouseClick(self.app.view_buttons["source"], Qt.MouseButton.LeftButton)
        self.events()
        self.assertTrue(self.app.editor.hasFocus())
        self.assertEqual((source.anchor, source.position), (2, 6))
        QTest.mouseClick(self.app.sidebar_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.app.sidebar.isHidden())
        QTest.mouseClick(self.app.sidebar_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.app.sidebar.isVisible())

    def test_configured_hidden_controls_release_space_and_preserve_view_commands(self):
        self.app.set_buffer("some text")
        self.events()
        source = Text(self.app.editor)
        source.select(2, 6)
        width_with_controls = self.app.minimumWidth()
        self.app.topbar_buttons_visible = False
        self.events()
        self.assertTrue(self.app.top_controls.isHidden())
        self.assertIsNone(self.app.menuBar().cornerWidget(Qt.Corner.TopRightCorner))
        self.assertLess(self.app.minimumWidth(), width_with_controls)
        self.assertTrue(self.app.tab_bar.isVisible())
        self.app.execute("view-read")
        self.app.execute("view-source")
        self.events()
        self.assertEqual((source.anchor, source.position), (2, 6))
        self.assertTrue(self.app.editor.hasFocus())
        for theme in ("paper", "monokai", "tron-legacy"):
            self.app.theme.load(theme)
            self.app.apply_theme()
            self.app.resize(640, 800)
            self.events()
            self.assertTrue(self.app.top_controls.isHidden())
            bar = self.app.menuBar()
            for action in bar.actions():
                self.assertTrue(bar.rect().contains(bar.actionGeometry(action)))
        self.app.topbar_buttons_visible = True
        self.events()
        self.assertTrue(self.app.top_controls.isVisible())
        self.assertIs(self.app.menuBar().cornerWidget(Qt.Corner.TopRightCorner), self.app.top_controls)
        self.assert_all_topbar_labels_fit()

    def test_button_setting_startup_reload_defaults_and_rollback(self):
        path = self.app.config_dir / "init.py"
        path.write_text("app.topbar_buttons_visible = False\n", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertFalse(self.app.topbar_buttons_visible)
        errors = []
        self.app.error = lambda *args: errors.append(args)
        path.write_text("app.topbar_buttons_visible = True\nraise ValueError('rollback')\n", encoding="utf-8")
        self.assertFalse(self.app.reload_config(show_message=False))
        self.assertTrue(errors)
        self.assertFalse(self.app.topbar_buttons_visible)
        self.assertTrue(self.app.top_controls.isHidden())
        path.write_text("", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertTrue(self.app.topbar_buttons_visible)
        for invalid in ("False", 0, None):
            with self.assertRaises(TypeError):
                self.app.topbar_buttons_visible = invalid
        path.write_text("app.topbar_buttons_visible = False\n", encoding="utf-8")
        for safe in (False, True):
            window = Ninemacs(self.app.config_dir, safe_mode=safe)
            try:
                window.show()
                self.events()
                self.assertEqual(window.topbar_buttons_visible, safe)
                self.assertEqual(window.top_controls.isVisible(), safe)
            finally:
                window.document.saved_text = window.document.text
                window.close(); window.deleteLater(); self.events()

    def test_hidden_controls_remain_hidden_across_start_page_and_dired(self):
        self.app.topbar_buttons_visible = False
        self.app.show_start_page()
        self.events()
        self.assertTrue(self.app.top_controls.isHidden())
        self.app.open_directory(Path(self.temp.name).resolve())
        self.events()
        self.assertIsNotNone(self.app.directory_browser())
        self.assertTrue(self.app.top_controls.isHidden())
        self.app.open_config_buffer()
        self.events()
        self.assertIsNone(self.app.directory_browser())
        self.assertTrue(self.app.top_controls.isHidden())
        self.app.topbar_buttons_visible = True
        self.events()
        self.assertTrue(self.app.top_controls.isVisible())
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()

    def assert_all_topbar_labels_fit(self):
        bar, controls = self.app.menuBar(), self.app.top_controls
        self.assertLessEqual(bar.width(), self.app.width())
        self.assertGreaterEqual(controls.x(), bar.actionGeometry(bar.actions()[-1]).right())
        self.assertLessEqual(controls.x() + controls.width(), bar.width())
        for action in bar.actions():
            rect = bar.actionGeometry(action)
            self.assertTrue(bar.rect().contains(rect), action.text())
            self.assertIs(bar.actionAt(rect.center()), action)
        for button in [self.app.sidebar_button, *self.app.view_buttons.values(), self.app.save_button]:
            if button.isVisible():
                self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                self.assertGreaterEqual(button.height(), button.sizeHint().height(), button.text())

    def test_wide_fonts_and_native_styles_keep_all_menus_and_controls_on_one_row(self):
        self.app.open_config_buffer()
        original_style = self.qt.style().objectName()
        try:
            for style in QStyleFactory.keys():
                self.qt.setStyle(style)
                for theme in ("paper", "monokai", "tron-legacy"):
                    self.app.theme.load(theme)
                    for size in (10, 16, 20):
                        with self.subTest(style=style, theme=theme, size=size):
                            self.app.appearance["interface"] = {"font": "DejaVu Sans Mono", "size": size}
                            self.app.apply_theme()
                            self.app.resize(900, 800)
                            self.events()
                            self.assert_all_topbar_labels_fit()
        finally:
            self.qt.setStyle(original_style)

    def test_start_page_and_smaller_font_release_the_extra_width(self):
        self.app.open_config_buffer()
        self.app.appearance["interface"] = {"font": "DejaVu Sans Mono", "size": 20}
        self.app.apply_theme()
        self.app.resize(640, 800)
        self.events()
        self.assert_all_topbar_labels_fit()
        wide_document = self.app.width()
        self.app.show_start_page()
        self.app.resize(640, 800)
        self.events()
        self.assert_all_topbar_labels_fit()
        self.assertLess(self.app.width(), wide_document)
        self.app.show_document_view()
        self.events()
        self.assert_all_topbar_labels_fit()
        self.assertGreaterEqual(self.app.width(), wide_document)
        self.app.appearance["interface"]["size"] = 10
        self.app.apply_theme()
        self.app.resize(640, 800)
        self.events()
        self.assert_all_topbar_labels_fit()
        self.assertLess(self.app.width(), wide_document)


if __name__ == "__main__":
    unittest.main()
