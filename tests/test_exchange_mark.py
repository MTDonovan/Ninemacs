"""Exchange point and mark through real prefix keys and shared Qt editors."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton, QTextEdit, QVBoxLayout

from ninemacs.app import Ninemacs, Palette
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class ExchangeMarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.set_mode("source")
        self.app.show()
        self.reset(self.app.editor)
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            if isinstance(dialog, ConfigDialog):
                dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app, "console"):
            self.app.console.reject()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def key(self, widget, key, modifiers=Qt.KeyboardModifier.ControlModifier):
        QTest.keyClick(widget, key, modifiers)
        self.qt.processEvents()

    def exchange(self, widget):
        self.key(widget, Qt.Key.Key_X)
        self.key(widget, Qt.Key.Key_X)

    def reset(self, widget, text="A🐈 café tail", position=2):
        self.app.editing.clear_mark(widget)
        if widget in (self.app.editor, self.app.preview):
            # Load through the app so its source, parser and preview agree.
            # Direct setPlainText on the source leaves the 100-ms refresh
            # pending, which can reset Read's selection during slow keys.
            self.app.set_buffer(text)
        elif isinstance(widget, QLineEdit):
            widget.setText(text)
        else:
            widget.setPlainText(text)
        widget.window().show()
        widget.window().activateWindow()
        widget.setFocus()
        Text(widget).select(position, position)
        self.qt.processEvents()

    def fields(self):
        widgets = [self.app.editor]
        for filename in ("init.py", "custom.qss", "theme.toml"):
            dialog = ConfigDialog(self.app, filename)
            self.dialogs.append(dialog)
            widgets.append(dialog.editor)
        self.app.show_console()
        widgets.append(self.app.console.input)
        dialog = QDialog(self.app)
        layout = QVBoxLayout(dialog)
        line, rich = QLineEdit(), QTextEdit()
        layout.addWidget(line)
        layout.addWidget(rich)
        self.dialogs.append(dialog)
        return widgets + [line, rich]

    def test_swap_repeatedly_and_extend_other_endpoint_in_all_fields(self):
        for widget in self.fields():
            with self.subTest(widget=type(widget).__name__):
                self.reset(widget)
                source = Text(widget)
                original = source.value
                self.key(widget, Qt.Key.Key_Space)
                self.key(widget, Qt.Key.Key_E)
                self.exchange(widget)
                self.assertEqual((source.anchor, source.position), (len(original), 2))
                self.key(widget, Qt.Key.Key_F)
                self.assertEqual((source.anchor, source.position), (len(original), 3))
                self.exchange(widget)
                self.assertEqual((source.anchor, source.position), (3, len(original)))
                self.exchange(widget)
                self.assertEqual((source.anchor, source.position), (len(original), 3))
                self.assertEqual(source.value, original)
                if not isinstance(widget, QLineEdit):
                    self.assertFalse(widget.document().isUndoAvailable())

    def test_cancel_retains_mark_and_exchange_reactivates_it(self):
        for widget in self.fields():
            self.reset(widget)
            source = Text(widget)
            self.key(widget, Qt.Key.Key_Space)
            self.key(widget, Qt.Key.Key_E)
            self.key(widget, Qt.Key.Key_G)
            self.key(widget, Qt.Key.Key_B)
            point = source.position
            self.assertEqual(source.anchor, point)
            self.exchange(widget)
            self.assertEqual((source.anchor, source.position), (point, 2))
            self.assertTrue(self.app.editing.marks.get(widget))

    def test_second_set_mark_deactivates_without_losing_original_mark(self):
        widget = self.app.editor
        source = Text(widget)
        self.key(widget, Qt.Key.Key_Space)
        self.key(widget, Qt.Key.Key_E)
        self.key(widget, Qt.Key.Key_Space)
        self.key(widget, Qt.Key.Key_B)
        self.exchange(widget)
        self.assertEqual(source.position, 2)
        self.assertEqual(source.anchor, len(source.value) - 1)

    def test_native_selection_becomes_mark_and_read_only_selection_works(self):
        for widget in (self.app.editor, self.app.preview):
            self.app.set_mode("read" if widget is self.app.preview else "source")
            self.reset(widget)
            source = Text(widget)
            source.select(7, 1)
            self.exchange(widget)
            self.assertEqual((source.anchor, source.position), (1, 7))
            self.key(widget, Qt.Key.Key_G)
            self.key(widget, Qt.Key.Key_B)
            self.exchange(widget)
            self.assertEqual((source.anchor, source.position), (6, 1))
            self.assertEqual(source.value, "A🐈 café tail")

    def test_read_only_exchange_with_keys_slower_than_preview_refresh(self):
        widget = self.app.preview
        self.app.set_mode("read")
        self.reset(widget)
        self.assertFalse(self.app.timer.isActive())
        self.assertTrue(widget.isReadOnly())
        source = Text(widget)
        source.select(7, 1)
        def slow_key(key):
            self.key(widget, key)
            QTest.qWait(self.app.timer.interval() + 20)
        slow_key(Qt.Key.Key_X)
        slow_key(Qt.Key.Key_X)
        self.assertEqual((source.anchor, source.position), (1, 7))
        slow_key(Qt.Key.Key_G)
        slow_key(Qt.Key.Key_B)
        slow_key(Qt.Key.Key_X)
        slow_key(Qt.Key.Key_X)
        self.assertEqual((source.anchor, source.position), (6, 1))
        self.assertEqual(source.value, "A🐈 café tail")
        self.assertEqual(self.app.document.text, source.value)
        self.assertFalse(widget.document().isUndoAvailable())

    def test_saved_mark_tracks_insert_delete_and_undo_in_multiline_and_line_fields(self):
        for widget in self.fields():
            self.reset(widget, "A🐈 café tail", 7)
            source = Text(widget)
            self.key(widget, Qt.Key.Key_Space)
            self.key(widget, Qt.Key.Key_G)
            source.replace(0, 0, "xx")
            self.exchange(widget)
            self.assertEqual(source.position, 9)
            self.key(widget, Qt.Key.Key_G)
            self.key(widget, Qt.Key.Key_Space)
            self.key(widget, Qt.Key.Key_G)
            source.replace(0, 2, "")
            self.exchange(widget)
            self.assertEqual(source.position, 7)
            self.key(widget, Qt.Key.Key_G)
            self.key(widget, Qt.Key.Key_Space)
            self.key(widget, Qt.Key.Key_G)
            widget.undo()
            source.select(source.position, source.position)
            self.exchange(widget)
            self.assertEqual(source.position, 9)

    def test_no_mark_and_non_text_focus_are_safe_and_new_buffer_clears_mark(self):
        widget = self.app.editor
        self.exchange(widget)
        self.assertEqual(Text(widget).selection, (2, 2))
        self.assertIn("No mark set", self.app.statusBar().currentMessage())
        self.key(widget, Qt.Key.Key_Space)
        self.key(widget, Qt.Key.Key_E)
        self.app.set_buffer("new buffer")
        self.exchange(widget)
        self.assertEqual(Text(widget).selection, (0, 0))
        button = QPushButton("Button", self.app)
        button.show()
        button.setFocus()
        self.exchange(button)
        self.assertEqual(Text(widget).selection, (0, 0))
        self.assertIsNone(self.app.editing.prefix)

    def test_marks_are_independent_and_custom_prefix_binding_takes_precedence(self):
        widgets = self.fields()
        for widget in widgets:
            self.reset(widget)
            self.key(widget, Qt.Key.Key_Space)
            self.key(widget, Qt.Key.Key_G)
        for widget in widgets:
            widget.window().activateWindow()
            widget.setFocus()
            self.qt.processEvents()
            self.key(widget, Qt.Key.Key_E)
            self.exchange(widget)
            self.assertEqual(Text(widget).position, 2)
        calls = []
        self.app.commands.register("custom-exchange", lambda app: calls.append(True))
        self.app.bind("Ctrl+X, Ctrl+X", "custom-exchange")
        self.exchange(widgets[-1])
        self.assertEqual(calls, [True])

    def test_named_command_works_from_python_and_modal_palette(self):
        widget = self.app.editor
        source = Text(widget)
        source.select(2, 7)
        self.app.execute("exchange-point-and-mark")
        self.assertEqual((source.anchor, source.position), (7, 2))
        def choose():
            palette = self.app.findChild(Palette)
            palette.query.setText("exchange-point-and-mark")
            self.assertEqual(palette.results.count(), 1)
            palette.run()
        QTimer.singleShot(10, choose)
        self.app.execute("command-palette")
        self.qt.processEvents()
        self.assertEqual((source.anchor, source.position), (2, 7))


if __name__ == "__main__":
    unittest.main()
