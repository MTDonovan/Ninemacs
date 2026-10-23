"""Themed text menus, real context events, and active Emacs shortcut hints."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit, QTextBrowser, QVBoxLayout

from ninemacs.app import Ninemacs
from ninemacs.editing import Text


class ContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.app.show()
        self.app.set_buffer("one two")
        self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.app.findChildren(QDialog):
            dialog.close()
        if hasattr(self.app, "console"):
            self.app.console.close()
        self.app.close()
        self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def actions(self, menu):
        return {a.objectName(): a for a in menu.actions() if a.objectName()}

    def hint(self, menu, name):
        return self.actions(menu)[name].text().partition("\t")[2]

    def test_default_hints_in_main_dialog_console_and_finder_fields(self):
        dialog = QDialog(self.app)
        layout = QVBoxLayout(dialog)
        config, single = QPlainTextEdit(), QLineEdit()
        layout.addWidget(config); layout.addWidget(single)
        self.app.show_console()
        for widget in (self.app.editor, config, self.app.console.input, single):
            with self.subTest(widget=type(widget).__name__):
                menu = self.app.editing.context_menu(widget)
                for name, key in (("edit-undo", "Ctrl+/"), ("edit-redo", "Ctrl+Shift+Z"),
                                  ("edit-cut", "Ctrl+W"), ("edit-copy", "Alt+W"),
                                  ("edit-paste", "Ctrl+Y"), ("edit-delete", "Ctrl+D"),
                                  ("select-all", "Ctrl+X, H")):
                    self.assertEqual(self.hint(menu, name), key)
                menu.deleteLater()

    def test_hints_follow_known_remaps_and_do_not_advertise_shadowed_keys(self):
        editing = self.app.editing
        editing.keymap["Ctrl+U"] = editing.undo
        editing.keymap["Ctrl+/"] = editing.keymap["Ctrl+_"] = lambda w: None
        editing.keymap["Ctrl+V"] = editing.yank_text
        editing.keymap["Ctrl+Y"] = lambda w: None
        self.app.bind("Ctrl+W", "window-minimize")
        self.app.bind("Ctrl+X, H", "window-minimize")
        menu = editing.context_menu(self.app.editor)
        self.assertEqual(self.hint(menu, "edit-undo"), "Ctrl+U")
        self.assertEqual(self.hint(menu, "edit-paste"), "Ctrl+V")
        self.assertNotEqual(self.hint(menu, "edit-cut"), "Ctrl+W")
        self.assertEqual(self.hint(menu, "select-all"), "")
        menu.deleteLater()
        # Arbitrary Python callbacks cannot be inferred; never label them Paste.
        editing.keymap["Ctrl+V"] = lambda w: w.insertPlainText("custom")
        menu = editing.context_menu(self.app.editor)
        self.assertNotIn(self.hint(menu, "edit-paste"), ("Ctrl+V", "Ctrl+Y"))
        menu.deleteLater()

    def test_menu_edits_share_the_kill_ring_marks_undo_and_keyboard_bindings(self):
        widget, editing = self.app.editor, self.app.editing
        widget.setFocus()
        Text(widget).select(0, 3)
        editing.marks[widget] = True
        menu = editing.context_menu(widget)
        self.actions(menu)["edit-cut"].trigger()
        self.assertEqual(widget.toPlainText(), " two")
        self.assertEqual(editing.kill_ring[0], "one")
        self.assertEqual(self.qt.clipboard().text(), "one")
        self.assertNotIn(widget, editing.marks)
        QTest.keyClick(widget, Qt.Key.Key_Y, Qt.ControlModifier)
        self.assertEqual(widget.toPlainText(), "one two")
        QTest.keyClick(widget, Qt.Key.Key_Slash, Qt.ControlModifier)
        self.assertEqual(widget.toPlainText(), " two")
        QTest.keyClick(widget, Qt.Key.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(widget.toPlainText(), "one two")
        menu.deleteLater()
        menu = editing.context_menu(widget)
        self.actions(menu)["select-all"].trigger()
        self.assertEqual(Text(widget).selection, (0, 7))
        self.assertTrue(editing.marks[widget])
        menu.deleteLater()
        menu = editing.context_menu(widget)
        self.actions(menu)["edit-copy"].trigger()
        self.assertEqual(editing.kill_ring[0], "one two")
        self.assertEqual(Text(widget).selection, (7, 7))
        self.assertNotIn(widget, editing.marks)
        menu.deleteLater()
        Text(widget).select(0, 3)
        menu = editing.context_menu(widget)
        self.actions(menu)["edit-delete"].trigger()
        self.assertEqual(widget.toPlainText(), " two")
        self.assertEqual(editing.kill_ring[0], "one two")
        menu.deleteLater()

    def test_real_context_events_use_shared_menu_and_cancel_keeps_selection(self):
        single = QLineEdit("one two", self.app)
        for widget in (self.app.editor, self.app.preview, single):
            receiver = widget if isinstance(widget, QLineEdit) else widget.viewport()
            Text(widget).select(1, 4)
            for reason in (QContextMenuEvent.Mouse, QContextMenuEvent.Keyboard):
                seen = []

                def dismiss():
                    menu = self.qt.activePopupWidget()
                    seen.append(menu.objectName() if menu else None)
                    if menu:
                        menu.close()

                QTimer.singleShot(0, dismiss)
                event = QContextMenuEvent(reason, QPoint(12, 12), receiver.mapToGlobal(QPoint(12, 12)))
                self.qt.sendEvent(receiver, event)
                self.assertEqual(seen, ["textContextMenu"])
                self.assertEqual(Text(widget).selection, (1, 4))

    def test_read_only_menus_preserve_link_copy_and_disallow_mutations(self):
        widget = self.app.preview
        widget.setHtml('<a href="https://example.com/notes">Notes</a>')
        Text(widget).select(0, 5)
        # The selection endpoint is just outside the link with some fonts.
        # Target an interior character without moving the real selection.
        cursor = widget.textCursor()
        cursor.setPosition(2)
        position = widget.cursorRect(cursor).center()
        self.assertEqual(widget.anchorAt(position), "https://example.com/notes")
        self.qt.clipboard().setText("unchanged")
        menu = self.app.editing.context_menu(widget, position)
        actions = self.actions(menu)
        self.assertIn("link-copy", actions)
        self.assertTrue(actions["link-copy"].isEnabled())
        actions["link-copy"].trigger()
        self.assertEqual(self.qt.clipboard().text(), "https://example.com/notes")
        self.assertEqual(self.hint(menu, "edit-copy"), "Alt+W")
        self.assertNotIn("edit-cut", actions)
        menu.deleteLater()
        line = QLineEdit("secret", self.app)
        line.setReadOnly(True)
        Text(line).select(0, 6)
        menu = self.app.editing.context_menu(line)
        for name in ("edit-undo", "edit-redo", "edit-cut", "edit-paste", "edit-delete"):
            action = self.actions(menu).get(name)
            self.assertTrue(action is None or not action.isEnabled(), name)
        self.assertTrue(self.actions(menu)["edit-copy"].isEnabled())
        menu.deleteLater()

    def test_link_copy_targets_the_clicked_link_after_scrolling_with_different_fonts(self):
        widget = QTextBrowser(self.app)
        widget.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        widget.resize(280, 150)
        widget.show()
        url = "https://example.com/scrolled"
        for family, size in (("Arial", 10), ("Courier New", 14)):
            with self.subTest(family=family, size=size):
                widget.setStyleSheet(f'QTextBrowser {{ font-family: "{family}"; font-size: {size}pt; }}')
                widget.setHtml('<p>Before the link</p>' * 40 +
                               '<p>' + 'Leading text ' * 30 +
                               f'<a href="{url}">Notes</a> after the link</p>')
                cursor = widget.document().find("Notes")
                widget.setTextCursor(cursor)
                widget.ensureCursorVisible()
                self.qt.processEvents()
                cursor.setPosition(cursor.selectionStart() + 2)
                point = widget.cursorRect(cursor).center()
                self.assertGreater(widget.verticalScrollBar().value(), 0)
                self.assertGreater(widget.horizontalScrollBar().value(), 0)
                self.assertEqual(widget.anchorAt(point), url)
                before = (Text(widget).anchor, Text(widget).position)
                self.qt.clipboard().setText("unchanged")
                seen = []

                def copy_link():
                    menu = self.qt.activePopupWidget()
                    if menu:
                        action = self.actions(menu).get("link-copy")
                        seen.append((menu.objectName(), action is not None and action.isEnabled()))
                        if action:
                            action.trigger()
                        menu.close()

                QTimer.singleShot(0, copy_link)
                event = QContextMenuEvent(QContextMenuEvent.Mouse, point, widget.viewport().mapToGlobal(point))
                self.qt.sendEvent(widget.viewport(), event)
                self.assertEqual(seen, [("textContextMenu", True)])
                self.assertEqual(self.qt.clipboard().text(), url)
                self.assertEqual((Text(widget).anchor, Text(widget).position), before)
                self.assertTrue(widget.isReadOnly())

    def test_items_have_outer_and_vertical_padding_in_each_bundled_theme(self):
        for theme in self.app.theme.available():
            self.app.theme.load(theme); self.app.apply_theme()
            menu = self.app.editing.context_menu(self.app.editor)
            menu.ensurePolished(); menu.adjustSize()
            actions = [a for a in menu.actions() if not a.isSeparator()]
            first, last = menu.actionGeometry(actions[0]), menu.actionGeometry(actions[-1])
            self.assertGreaterEqual(first.left(), 6, theme)
            self.assertGreaterEqual(first.top(), 6, theme)
            self.assertGreaterEqual(menu.height() - last.bottom() - 1, 6, theme)
            self.assertGreaterEqual(first.height(), menu.fontMetrics().height() + 12, theme)
            menu.deleteLater()


if __name__ == "__main__":
    unittest.main()
