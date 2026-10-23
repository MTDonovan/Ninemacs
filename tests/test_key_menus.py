"""Reusable menu choices preserve command targets, focus, reload and undo."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton, QVBoxLayout
from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.key_menu import KeyChoices


class KeyMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name) / 'config')
        self.app.intelligence.configure(automatic=False)
        self.app.set_buffer('before Café 🐈 after')
        self.app.set_mode('source')
        self.errors, self.dialogs = [], []
        self.app.error = lambda *args: self.errors.append(args)
        self.app.show(); self.focus(self.app.editor)

    def tearDown(self):
        self.app._dismiss_key_menu()
        for dialog in self.dialogs:
            dialog.reject(); dialog.deleteLater()
        if hasattr(self.app, 'console'):
            self.app.console.reject()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events(); self.temp.cleanup()

    def events(self):
        for _ in range(3): self.qt.processEvents()

    def focus(self, widget):
        widget.window().activateWindow(); widget.setFocus(); self.events()
        self.assertIs(self.qt.focusWidget(), widget)

    def register(self, choices=None):
        self.app.key_menu('notes-menu', choices or {'d': ('Date', lambda app: app.insert_text('DATE'))}, title='Notes')
        self.app.bind('Ctrl+C, N', 'notes-menu')

    def open(self, widget=None):
        widget = widget or self.app.editor
        self.focus(widget)
        QTest.keyClick(widget, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(widget, Qt.Key_N)
        self.events()
        self.assertTrue(self.app._active_key_menu.active)
        return self.app._active_key_menu

    def choose(self, key, modifiers=Qt.NoModifier):
        QTest.keyClick(self.app._active_key_menu, key, modifiers)
        self.events()

    def test_prefix_callback_preserves_reverse_unicode_region_target_and_undo(self):
        original = self.app.editor.toPlainText()
        source = Text(self.app.editor); source.select(13, 7)
        self.app.editing.marks[self.app.editor] = True
        self.register()
        self.open(); self.choose(Qt.Key_D)
        self.assertEqual(source.value, 'before DATE after')
        self.assertEqual(source.selection, (11, 11))
        self.assertNotIn(self.app.editor, self.app.editing.marks)
        self.assertIsNone(self.app.editing.command_widget)
        self.assertTrue(self.app.editor.hasFocus())
        self.app.editor.undo(); self.assertEqual(source.value, original)
        self.assertFalse(self.errors)

    def test_named_command_and_nested_menu_keep_original_field(self):
        seen = []
        @self.app.command('named-insert', title='Named insertion')
        def insert(app):
            seen.append(app.current_editor)
            app.insert_text('NESTED')
        self.app.key_menu('child-menu', {'i': ('Insert', 'named-insert')}, title='Child')
        self.register({'c': ('Child menu', 'child-menu')})
        self.open(); self.choose(Qt.Key_C)
        self.assertTrue(self.app._active_key_menu.active)
        self.assertEqual(self.app._active_key_menu.title.text(), 'Child')
        self.choose(Qt.Key_I)
        self.assertEqual(seen, [self.app.editor])
        self.assertTrue(self.app.editor.toPlainText().startswith('NESTED'))
        self.assertFalse(self.errors)

    def test_lower_upper_modifier_and_function_keys_are_distinct(self):
        calls = []
        self.register({key: (key, lambda app, key=key: calls.append(key))
                       for key in ('d', 'D', 'Ctrl+J', 'F6')})
        for key, modifiers, expected in ((Qt.Key_D, Qt.NoModifier, 'd'),
                (Qt.Key_D, Qt.ShiftModifier, 'D'), (Qt.Key_J, Qt.ControlModifier, 'Ctrl+J'),
                (Qt.Key_F6, Qt.NoModifier, 'F6')):
            self.open(); self.choose(key, modifiers)
            self.assertEqual(calls[-1], expected)
        self.assertEqual(len(calls), 4)

    def test_mouse_and_ampersand_labels_use_the_shared_choice_grid(self):
        self.register({'s': ('Save & return', lambda app: app.insert_text('MOUSE'))})
        menu = self.open()
        self.assertIsInstance(menu.grid, KeyChoices)
        self.assertIsInstance(self.app.structure_menu.choices, KeyChoices)
        button = menu.findChild(QPushButton)
        self.assertEqual(button.text(), '[s]   Save && return')
        QTest.mouseClick(button, Qt.LeftButton); self.events()
        self.assertTrue(self.app.editor.toPlainText().startswith('MOUSE'))
        self.assertFalse(menu.active)

    def test_unknown_keys_and_cancel_do_not_mutate_selection_or_mark(self):
        self.register()
        source = Text(self.app.editor); source.select(13, 7)
        original = source.value
        self.app.editing.marks[self.app.editor] = True
        for key, modifiers in ((Qt.Key_Escape, Qt.NoModifier), (Qt.Key_G, Qt.ControlModifier)):
            self.open(); self.choose(Qt.Key_Z)
            self.assertTrue(self.app._active_key_menu.active)
            self.assertTrue(self.app._active_key_menu.feedback.isVisible())
            self.choose(key, modifiers)
            self.assertFalse(self.app._active_key_menu.active)
            self.assertEqual((source.anchor, source.position), (13, 7))
            self.assertEqual(source.value, original)
            self.assertIn(self.app.editor, self.app.editing.marks)
            self.assertTrue(self.app.editor.hasFocus())

    def test_close_prefix_closes_menu_and_leaves_app_open(self):
        self.register(); menu = self.open()
        QTest.keyClick(menu, Qt.Key_X, Qt.ControlModifier)
        QTest.keyClick(menu, Qt.Key_C, Qt.ControlModifier)
        self.events()
        self.assertFalse(menu.active)
        self.assertTrue(self.app.isVisible())
        self.assertIsNone(self.app.editing.prefix)

    def test_dialog_and_finder_callbacks_use_their_own_regions(self):
        self.register()
        self.app.file_finder.start()
        field = self.app.file_finder.input
        dialog = QDialog(self.app); dialog.setModal(True)
        other = QLineEdit(dialog); QVBoxLayout(dialog).addWidget(other)
        self.dialogs.append(dialog)
        for target in (field, other):
            if target is other: dialog.show()
            target.setText('before Café 🐈 after')
            source = Text(target); source.select(13, 7)
            self.open(target)
            self.assertIs(self.app._active_key_menu.parentWidget(), target.window())
            self.choose(Qt.Key_D)
            self.assertEqual(source.value, 'before DATE after')
            self.assertTrue(target.hasFocus())
            self.assertEqual(self.app.editor.toPlainText(), 'before Café 🐈 after')
            target.undo(); self.assertEqual(source.value, 'before Café 🐈 after')
        self.assertFalse(self.errors)

    def test_live_console_and_read_only_targets(self):
        self.register()
        self.app.show_console()
        field = self.app.console.input
        field.setPlainText('console')
        self.open(field); self.choose(Qt.Key_D)
        self.assertTrue(field.toPlainText().startswith('DATE'))
        self.app.console.hide()
        original = self.app.editor.toPlainText()
        self.app.editor.setReadOnly(True)
        self.open(); self.choose(Qt.Key_D)
        self.assertEqual(self.app.editor.toPlainText(), original)
        self.assertFalse(self.errors)

    def test_callback_error_is_reported_after_menu_closes_and_target_unwinds(self):
        def fail(app):
            raise ValueError('menu test error')
        self.register({'x': ('Fail', fail), 'u': ('Unknown', 'missing-command')})
        for key in (Qt.Key_X, Qt.Key_U):
            self.open(); self.choose(key)
            self.assertFalse(self.app._active_key_menu.active)
            self.assertIsNone(self.app.editing.command_widget)
            self.assertTrue(self.app.editor.hasFocus())
        self.assertEqual(len(self.errors), 2)
        self.assertIn('menu test error', self.errors[0][1])

    def test_registration_validation_is_atomic_and_choices_are_copied(self):
        choices = {'d': ['Date', lambda app: app.insert_text('OLD')]}
        self.register(choices)
        choices['d'][1] = lambda app: app.insert_text('NEW')
        with self.assertRaises(ValueError): self.app.key_menu('notes-menu', {'x': ('Duplicate', 'file-new')})
        for invalid in ({}, {'Esc': ('Cancel', 'file-new')}, {'Ctrl+G': ('Cancel', 'file-new')},
                {'Ctrl+X, N': ('Sequence', 'file-new')}, {' ': ('Space', 'file-new')},
                {'x': ('Missing action',)}, {'x': ('', 'file-new')}, {'x': ('Bad action', 10)},
                {'Ctrl+j': ('One', 'file-new'), 'Ctrl+J': ('Two', 'file-new')}):
            with self.subTest(choices=invalid), self.assertRaises((TypeError, ValueError)):
                self.app.key_menu('notes-menu', invalid, replace=True)
        self.open(); self.choose(Qt.Key_D)
        self.assertTrue(self.app.editor.toPlainText().startswith('OLD'))
        self.app.key_menu('notes-menu', {'x': ('Replaced', lambda app: app.insert_text('REPLACED'))}, replace=True)
        self.open(); self.choose(Qt.Key_X)
        self.assertTrue(self.app.editor.toPlainText().startswith('OLDREPLACED'))

    def test_outside_click_cancels_without_running_a_choice(self):
        self.register(); menu = self.open()
        original = self.app.editor.toPlainText()
        QTest.mouseClick(self.app.sidebar_button, Qt.LeftButton)
        self.events()
        self.assertFalse(menu.active)
        self.assertEqual(self.app.editor.toPlainText(), original)

    def test_format_refresh_does_not_dismiss_and_named_actions_resolve_at_choice(self):
        self.register({'x': ('Late command', 'late-action')})
        self.open()
        self.app.highlighter.rebuild()
        self.app.refresh_document(update_hidden=False)
        self.assertTrue(self.app._active_key_menu.active)
        self.app.commands.register('late-action', lambda app: app.insert_text('LATEST'))
        self.choose(Qt.Key_X)
        self.assertTrue(self.app.editor.toPlainText().startswith('LATEST'))

    def test_reload_resets_menus_and_failure_restores_previous_registration(self):
        path = self.app.config_dir / 'init.py'
        good = '''app.key_menu("notes-menu", {"d": ("Configured", lambda app: app.insert_text("CONFIG"))}, title="Configured menu")
app.bind("Ctrl+C, N", "notes-menu")
'''
        path.write_text(good, encoding='utf-8')
        self.assertTrue(self.app.reload_config())
        self.open(); self.choose(Qt.Key_D)
        path.write_text(good + 'app.show_key_menu("Uncommitted", {"x": ("Bad", "file-new")})\nraise ValueError("bad config")\n', encoding='utf-8')
        self.assertFalse(self.app.reload_config())
        self.assertFalse(self.app._active_key_menu.active)
        self.open(); self.choose(Qt.Key_D)
        self.assertTrue(self.app.editor.toPlainText().startswith('CONFIGCONFIG'))
        path.write_text('', encoding='utf-8')
        self.assertTrue(self.app.reload_config())
        self.assertNotIn('notes-menu', self.app.commands.items)
        self.assertNotIn('Ctrl+C, N', self.app.bindings)

    def test_buffer_switch_mode_change_and_closed_dialog_dismiss_safely(self):
        calls = []
        self.register({'d': ('Action', lambda app: calls.append(True))})
        menu = self.open()
        self.app.new_document()
        self.assertFalse(menu.active)
        menu.choose('d'); self.assertFalse(calls)
        self.open(); self.app.set_mode('read')
        self.assertFalse(self.app._active_key_menu.active)
        self.app.set_mode('source')
        dialog = QDialog(self.app); field = QLineEdit(dialog); QVBoxLayout(dialog).addWidget(field)
        self.dialogs.append(dialog); dialog.show()
        menu = self.open(field)
        dialog.reject()
        menu.choose('d')
        self.assertFalse(calls)
        self.open(); self.choose(Qt.Key_Escape)
        self.assertFalse(self.errors)

    def test_ad_hoc_menu_and_named_builtin_action(self):
        self.app.show_key_menu('Choose view', {'w': ('Write mode', 'view-source')})
        self.assertTrue(self.app._active_key_menu.active)
        self.choose(Qt.Key_W)
        self.assertEqual(self.app.mode, 'source')
        self.assertTrue(self.app.editor.hasFocus())
        self.assertFalse(self.errors)

    def test_keyboard_macro_records_and_replays_menu_choices(self):
        self.register()
        QTest.keyClick(self.app.editor, Qt.Key_F3)
        self.open(); self.choose(Qt.Key_D)
        QTest.keyClick(self.app.editor, Qt.Key_F4)
        QTest.keyClick(self.app.editor, Qt.Key_F4)
        deadline = time.monotonic() + 5
        while self.app.macros.playing and time.monotonic() < deadline: QTest.qWait(10)
        self.assertEqual(self.app.macros.outcome, 'completed', self.app.macros.diagnostic())
        self.assertTrue(self.app.editor.toPlainText().startswith('DATEDATE'))
        self.assertFalse(self.app._active_key_menu.active)
        self.assertFalse(self.errors)

    def test_live_control_g_cancels_macro_and_menu_together(self):
        from ninemacs.macros import Key
        self.register()
        menu = self.open()
        # Keep playback pending while the real user delivers C-g.
        self.app.macros.last = (Key(QEvent.KeyPress, Qt.Key_D, Qt.NoModifier, 'd', False, 1),)
        self.app.macros.play()
        self.app.macros.timer.stop()
        self.choose(Qt.Key_G, Qt.ControlModifier)
        self.assertFalse(self.app.macros.playing)
        self.assertEqual(self.app.macros.outcome, 'canceled')
        self.assertFalse(menu.active)
        self.assertTrue(self.app.editor.hasFocus())
