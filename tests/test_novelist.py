"""Centered document columns, independent settings and native layout behavior."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.novelist import NovelistDialog, settings


class NovelistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = Path(self.temp.name).resolve() / "config"
        self.app = Ninemacs(self.config)
        self.errors = []
        self.app.error = lambda title, detail: self.errors.append((title, detail))
        self.app.show(); self.app.sidebar.hide(); self.app.resize(1500, 850)
        self.app.set_buffer("* TODO A chapter\n" + "A paragraph for a centered writing environment. " * 35 + "\n")
        self.app.document.saved_text = self.app.document.text
        self.windows = []
        self.events()

    def tearDown(self):
        for window in self.windows:
            if isinstance(window, Ninemacs):
                for buffer in window.buffers.items:
                    buffer.document.saved_text = buffer.editor.toPlainText()
                window.close()
            else:
                if isinstance(window, ConfigDialog):
                    window.document.saved_text = window.editor.toPlainText()
                window.reject()
            window.deleteLater()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def centered(self, widget, view):
        self.events()
        side = widget.viewportMargins().right()
        self.assertGreater(side, 0)
        gutter = widget.gutter.width() if widget.line_numbers else 0
        self.assertEqual(widget.viewportMargins().left(), side + gutter)
        self.assertEqual(widget.gutter.x(), widget.contentsRect().left() + side)
        return side

    def assert_column_resizes(self, widget, view):
        # Native menu/button metrics can require a window wider than 900px.
        # Also exercise that constraint on platforms with a smaller top bar.
        native_minimum = self.app.minimumWidth()
        narrow_width = 900
        try:
            for minimum in (native_minimum, max(native_minimum, narrow_width + 100)):
                self.app.setMinimumWidth(minimum)
                for width in (3200, narrow_width):
                    with self.subTest(view=view, minimum=minimum, requested_width=width):
                        self.app.resize(width, 850)
                        self.centered(widget, view)
                        self.assertEqual(self.app.minimumWidth(), minimum)
                        self.assertLessEqual(self.app.width(), max(width, minimum))
                        self.assertGreaterEqual(widget.viewport().width(), widget.fontMetrics().averageCharWidth() * 20)
        finally:
            self.app.setMinimumWidth(native_minimum)

    def test_write_width_resize_font_gutter_and_source_region_are_preserved(self):
        self.app.set_mode("source")
        Text(self.app.editor).select(20, 4)
        before = (self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position)
        self.app.set_novelist_mode("write", True, width=64, margin=32)
        side = self.centered(self.app.editor, "write")
        target = self.app.editor.fontMetrics().averageCharWidth() * 64 + 2 * self.app.editor.document().documentMargin()
        self.assertLessEqual(abs(self.app.editor.viewport().width() - target), 2)
        self.app.resize(1250, 850)
        self.assertLess(self.centered(self.app.editor, "write"), side)
        self.assert_column_resizes(self.app.editor, "write")
        self.app.appearance["editor"] = {"font": "monospace", "size": 18}
        self.app.apply_theme(); self.centered(self.app.editor, "write")
        self.app.set_line_numbers(False)
        self.assertEqual(self.app.editor.viewportMargins().left(), self.app.editor.viewportMargins().right())
        self.assertEqual((self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position), before)
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.app.editor.document().isUndoAvailable())
        self.app.set_novelist_mode("write", False)
        self.assertEqual(self.app.editor.viewportMargins().left(), 0)
        self.assertEqual(self.app.editor.viewportMargins().right(), 0)

    def test_read_is_independent_narrow_panes_clamp_and_default_layout_restores(self):
        self.app.set_mode("split")
        self.app.set_novelist_mode("read", True, width=40, margin=40)
        self.centered(self.app.preview, "read")
        self.assertEqual(self.app.editor.viewportMargins().right(), 0)
        for width in (280, 150, 1000):
            self.app.preview.setFixedWidth(width)
            self.events()
            self.assertGreater(self.app.preview.viewport().width(), 0)
            if width < 300:
                self.assertLessEqual(self.app.preview.viewportMargins().right(), 40)
        self.app.preview.setMinimumWidth(0); self.app.preview.setMaximumWidth(16777215)
        self.app.set_mode("read")
        self.assert_column_resizes(self.app.preview, "read")
        self.app.set_novelist_mode("read", False)
        # Org Read falls back to its centred reading column.
        margins = self.app.preview.viewportMargins()
        self.assertEqual(margins.left(), margins.right())
        self.assertFalse(self.app.preview.line_numbers)

    def test_menu_commands_persist_reload_restart_and_safe_mode(self):
        self.app.novelist_actions["write"].trigger()
        self.events()
        self.assertTrue(self.app.novelist_settings["write"]["enabled"])
        self.assertTrue(self.app.novelist_actions["write"].isChecked())
        self.assertFalse(self.app.novelist_actions["read"].isChecked())
        self.app.set_novelist_mode("read", True, width=62, margin=48, persist=True)
        saved = json.loads((self.config / "view.json").read_text(encoding="utf-8"))["novelist"]
        self.assertEqual(saved, self.app.novelist_settings)
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertEqual(self.app.novelist_settings, saved)
        restarted = Ninemacs(self.config); self.windows.append(restarted)
        self.assertEqual(restarted.novelist_settings, saved)
        restarted.show()
        for name in ("restart.py", "restart.txt"):
            path = Path(self.temp.name) / name
            path.write_text("value = 'persisted'\n", encoding="utf-8")
            restarted.open_document(path)
            self.centered(restarted.editor, "write")
            self.centered(restarted.preview, "read")
        safe = Ninemacs(self.config, safe_mode=True); self.windows.append(safe)
        self.assertFalse(safe.novelist_settings["write"]["enabled"])
        self.assertFalse(safe.novelist_settings["read"]["enabled"])
        previous = (self.config / "view.json").read_bytes()
        safe.set_novelist_mode("read", True, persist=True)
        self.assertEqual((self.config / "view.json").read_bytes(), previous)

    def test_python_configuration_precedence_removal_and_failure_rollback(self):
        self.app.set_novelist_mode("write", True, width=70, persist=True)
        init = self.config / "init.py"
        init.write_text("app.set_novelist_mode('write', False)\napp.set_novelist_mode('read', True, width=55, margin=36)\n", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertFalse(self.app.novelist_settings["write"]["enabled"])
        self.assertEqual(self.app.novelist_settings["read"], {"enabled": True, "width": 55, "margin": 36})
        previous = copy.deepcopy(self.app.novelist_settings)
        init.write_text("app.set_novelist_mode('read', False)\nraise ValueError('bad config')\n", encoding="utf-8")
        self.assertFalse(self.app.reload_config(show_message=False))
        self.assertEqual(self.app.novelist_settings, previous)
        self.assertTrue(self.app.novelist_actions["read"].isChecked())
        init.write_text("", encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertTrue(self.app.novelist_settings["write"]["enabled"])
        self.assertFalse(self.app.novelist_settings["read"]["enabled"])

    def test_dialog_preview_cancel_save_shortcuts_and_failed_save(self):
        previous = copy.deepcopy(self.app.novelist_settings)
        dialog = NovelistDialog(self.app); self.windows.append(dialog)
        dialog.show(); self.events()
        enabled, width, margin = dialog.controls["read"]
        enabled.setChecked(True); width.setValue(50); margin.setValue(60)
        self.assertEqual(self.app.novelist_settings["read"]["margin"], 60)
        with patch("ninemacs.novelist.save_preferences", side_effect=OSError("locked preferences")):
            dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertIn("locked preferences", self.errors[-1][1])
        QTest.keyClick(width.lineEdit(), Qt.Key.Key_X, Qt.ControlModifier)
        QTest.keyClick(width.lineEdit(), Qt.Key.Key_C, Qt.ControlModifier)
        self.events()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.app.novelist_settings, previous)
        saved = NovelistDialog(self.app); self.windows.append(saved)
        saved.show(); self.events()
        saved.controls["write"][0].setChecked(True)
        saved.controls["write"][1].setValue(72)
        field = saved.controls["write"][1].lineEdit()
        QTest.keyClick(field, Qt.Key.Key_X, Qt.ControlModifier)
        QTest.keyClick(field, Qt.Key.Key_S, Qt.ControlModifier)
        self.events()
        self.assertFalse(saved.isVisible())
        self.assertEqual(json.loads((self.config / "view.json").read_text(encoding="utf-8"))["novelist"]["write"]["width"], 72)
        saved.reject()
        self.assertTrue(self.app.novelist_settings["write"]["enabled"])

    def test_existing_new_python_and_dialog_buffers_get_correct_layouts(self):
        self.app.set_novelist_mode("write", True, width=40)
        self.app.set_novelist_mode("read", True, width=45)
        first = self.app.buffers.current
        self.app.new_document()
        second = self.app.buffers.current
        self.assertIsNot(second, first)
        self.centered(self.app.editor, "write")
        path = Path(self.temp.name).resolve() / "script.py"
        path.write_text("print('hello')\n", encoding="utf-8")
        self.app.open_document(path)
        self.events()
        self.assertEqual(self.app.editor.editor_language, "python")
        self.centered(self.app.editor, "write")
        self.centered(self.app.preview, "read")
        text_path = path.with_suffix(".txt")
        text_path.write_text("Plain text in another buffer.\n", encoding="utf-8")
        self.app.open_document(text_path)
        self.assertEqual(self.app.editor.editor_language, "text")
        self.centered(self.app.editor, "write")
        self.centered(self.app.preview, "read")
        config = ConfigDialog(self.app, "init.py"); self.windows.append(config)
        self.assertEqual(config.editor.viewportMargins().right(), 0)
        self.app.buffers.activate(first)
        self.centered(self.app.editor, "write")
        self.app.set_novelist_mode("write", False)
        self.assertEqual(second.editor.viewportMargins().right(), 0)
        self.assertEqual(first.editor.viewportMargins().right(), 0)

    def test_read_selection_reflow_checkbox_hit_testing_and_scroll_padding(self):
        self.app.set_mode("read")
        text = "- [ ] Label :: A preserved phrase with enough description words to wrap across a narrower column.\n" + "\nA long paragraph. " * 60
        self.app.set_buffer(text)
        self.app.set_novelist_mode("read", True, width=90)
        self.events()
        read = Text(self.app.preview)
        start = read.value.index("preserved phrase")
        read.select(start + len("preserved phrase"), start)
        for width in (30, 90):
            self.app.set_novelist_mode("read", width=width)
            self.events()
            read = Text(self.app.preview)
            self.assertEqual(read.value[slice(*read.selection)], "preserved phrase")
            self.assertGreater(read.anchor, read.position)
            self.assertEqual(self.app.preview.horizontalScrollBar().maximum(), 0)
        cursor = self.app.preview.document().find("☐")
        cursor.setPosition(cursor.selectionStart())
        first = self.app.preview.cursorRect(cursor)
        cursor.movePosition(QTextCursor.NextCharacter)
        last = self.app.preview.cursorRect(cursor)
        point = QPoint((first.x() + last.x()) // 2, first.center().y())
        self.assertEqual(self.app.preview.anchorAt(point), "ninemacs:check:0")
        QTest.mouseClick(self.app.preview.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        self.events()
        self.assertTrue(self.app.editor.toPlainText().startswith("- [X]"))
        self.app.editor.undo(); self.app.refresh_document()
        self.assertEqual(self.app.editor.toPlainText(), text)
        self.assertGreater(self.app.preview.verticalScrollBar().maximum(), 0)

    def test_invalid_settings_are_atomic_and_malformed_preferences_use_defaults(self):
        original = copy.deepcopy(self.app.novelist_settings)
        for view, options in (("bad", {"enabled": True}), ("read", {"enabled": "yes"}),
                              ("write", {"width": 0}), ("read", {"margin": -1}),
                              ("write", {"width": True})):
            with self.subTest(view=view, options=options), self.assertRaises(ValueError):
                self.app.set_novelist_mode(view, **options)
            self.assertEqual(self.app.novelist_settings, original)
        cleaned = settings({"write": {"width": True, "margin": -2, "enabled": "yes"}, "read": []})
        self.assertEqual(cleaned, original)


    def test_view_menu_toggles_center_python_and_all_plain_text_documents(self):
        menu_actions = self.app.menuBar().actions()
        view = next(action.menu() for action in menu_actions if action.text() == "View")
        view_actions = view.actions()
        novelist = next(action for action in view_actions if action.text() == "Novelist Mode")
        self.assertIsNotNone(novelist.menu())
        value = 'message = "Café 🐈"\n'
        for name in ("script.py", "notes.txt", "notes.md", "README"):
            with self.subTest(name=name):
                path = Path(self.temp.name) / name
                path.write_text(value, encoding="utf-8")
                self.app.open_document(path)
                self.app.set_mode("source")
                source = Text(self.app.editor)
                source.select(value.index("🐈") + 1, value.index("Café"))
                self.app.editing.marks[self.app.editor] = True
                before = (source.value, source.anchor, source.position)
                self.app.novelist_actions["write"].trigger()
                self.centered(self.app.editor, "write")
                self.assertTrue(self.app.editor._novelist_border.isVisible())
                self.assertTrue(self.app.novelist_actions["write"].isChecked())
                self.assertEqual(self.app.preview.viewportMargins().right(), 0)
                self.app.execute("novelist-toggle-read")
                self.app.set_mode("read")
                self.centered(self.app.preview, "read")
                self.assertTrue(self.app.preview._novelist_border.isVisible())
                self.assertEqual(self.app.preview.toPlainText(), value)
                self.assertEqual((source.value, source.anchor, source.position), before)
                self.assertIn(self.app.editor, self.app.editing.marks)
                self.assertFalse(self.app.document.dirty)
                self.assertFalse(self.app.editor.document().isUndoAvailable())
                self.app.novelist_actions["write"].trigger()
                self.app.novelist_actions["read"].trigger()
                self.app.set_mode("source")
                self.assertEqual(self.app.editor.viewportMargins().right(), 0)
                self.assertEqual(self.app.preview.viewportMargins().right(), 0)
                self.assertFalse(self.app.editor._novelist_border.isVisible())
                self.assertFalse(self.app.preview._novelist_border.isVisible())
        self.assertFalse(self.errors)

    def test_save_as_language_changes_preserve_centering_selection_and_contents(self):
        value = 'message = "Café 🐈"\n'
        self.app.set_buffer(value)
        self.app.set_novelist_mode("write", True, width=55, margin=35)
        self.app.set_novelist_mode("read", True, width=60, margin=40)
        source = Text(self.app.editor)
        source.select(value.index("🐈") + 1, value.index("Café"))
        before = (source.anchor, source.position)
        for name in ("saved.py", "saved.txt", "saved.org"):
            with self.subTest(name=name):
                path = Path(self.temp.name) / name
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                    self.assertTrue(self.app.save_document(save_as=True))
                self.app.set_mode("split")
                self.centered(self.app.editor, "write")
                self.centered(self.app.preview, "read")
                self.assertTrue(self.app.editor._novelist_options["enabled"])
                self.assertTrue(self.app.preview._novelist_options["enabled"])
                self.assertEqual((source.anchor, source.position), before)
                self.assertEqual(source.value, value)
                self.assertEqual(path.read_text(encoding="utf-8"), value)
                self.assertFalse(self.app.document.dirty)
        self.assertFalse(self.errors)
