"""Focus-aware commands in single-line, multiline, modal and read-only fields."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTextEdit, QVBoxLayout
from ninemacs.app import Ninemacs, Palette
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text


class CommandTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.git = patch('ninemacs.git_status.GitBranchStatus.refresh', lambda self: None)
        self.git.start()
        self.addCleanup(self.git.stop)
        self.app = Ninemacs(Path(self.temp.name).resolve() / 'config')
        self.app.intelligence.configure(automatic=False)
        self.app.set_buffer('Primary document')
        self.app.set_mode('source')
        self.app.show()
        self.dialogs, self.errors, self.targets = [], [], []
        self.app.error = lambda *args: self.errors.append(args)
        @self.app.command('insert-date', title='Insert date in active field')
        def insert_date(app):
            self.targets.append(app.current_editor)
            return app.insert_text('2026-10-20')
        self.app.bind('Ctrl+C, D', 'insert-date')
        self.focus(self.app.editor)

    def events(self):
        for _ in range(5): self.qt.processEvents()

    def focus(self, field):
        field.window().show()
        field.window().activateWindow()
        field.setFocus()
        self.events()
        self.assertIs(self.qt.focusWidget(), field)

    def tearDown(self):
        self.events()
        for dialog in self.dialogs:
            if isinstance(dialog, ConfigDialog): dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app, 'console'): self.app.console.reject()
        for buffer in self.app.buffers.items: buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close()
        self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events()
        self.temp.cleanup()

    def reset(self, field):
        self.focus(field)
        if isinstance(field, QLineEdit): field.setText('before Café 🐈 after')
        else: field.setPlainText('before Café 🐈 after')
        Text(field).select(7, 13)
        self.app.editing.marks[field] = True
        return Text(field)

    def hotkey(self, field):
        QTest.keyClick(field, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(field, Qt.Key_D)
        self.events()

    def fields(self):
        self.app.file_finder.start()
        fields = [self.app.file_finder.input]
        for filename in ('init.py', 'custom.qss', 'theme.toml'):
            dialog = ConfigDialog(self.app, filename)
            self.dialogs.append(dialog)
            fields.append(dialog.editor)
        self.app.show_console()
        fields.append(self.app.console.input)
        dialog = QDialog(self.app)
        rich = QTextEdit()
        QVBoxLayout(dialog).addWidget(rich)
        self.dialogs.append(dialog)
        fields.append(rich)
        return fields

    def test_prefix_in_finder_config_console_and_rich_text_replaces_region_and_undoes(self):
        for field in self.fields():
            with self.subTest(field=field.objectName()):
                text = self.reset(field)
                self.hotkey(field)
                self.assertEqual(text.value, 'before 2026-10-20 after')
                self.assertEqual((text.anchor, text.position), (17, 17))
                self.assertNotIn(field, self.app.editing.marks)
                self.assertIs(self.targets[-1], field)
                self.assertIsNone(self.app.editing.command_widget)
                self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
                self.assertTrue(field.hasFocus())
                field.undo()
                self.assertEqual(text.value, 'before Café 🐈 after')
        self.assertFalse(self.errors)

    def test_single_shortcut_and_default_example_in_main_editor(self):
        self.app.bind('Ctrl+Alt+I', 'insert-date')
        QTest.keyClick(self.app.editor, Qt.Key_I, Qt.ControlModifier | Qt.AltModifier)
        self.events()
        self.assertEqual(self.app.editor.toPlainText(), '2026-10-20Primary document')
        self.app.editor.undo()
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
        self.app.execute('insert-today')
        self.assertTrue(self.app.editor.toPlainText().startswith('<'))

    def test_single_shortcut_in_dialog(self):
        self.app.show_console()
        field = self.app.console.input
        self.focus(field)
        field.clear()
        self.app.bind('Ctrl+Alt+I', 'insert-date')
        QTest.keyClick(field, Qt.Key_I, Qt.ControlModifier | Qt.AltModifier)
        self.events()
        self.assertEqual(field.toPlainText(), '2026-10-20')
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')

    def test_palette_uses_finder_and_console_origin_instead_of_its_query(self):
        self.app.file_finder.start()
        finder = self.app.file_finder.input
        self.app.show_console()
        for field in (finder, self.app.console.input):
            text = self.reset(field)
            palette = Palette(self.app)
            self.dialogs.append(palette)
            palette.query.setText('insert-date')
            self.assertEqual(palette.results.count(), 1)
            QTimer.singleShot(0, palette.run)
            palette.exec()
            self.events()
            self.assertEqual(text.value, 'before 2026-10-20 after')
            self.assertEqual(palette.query.text(), 'insert-date')
            self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
            self.assertIsNone(self.app.editing.command_widget)

    def test_explicit_nested_target_survives_focus_changes(self):
        self.app.show_console()
        field = self.app.console.input
        text = self.reset(field)
        @self.app.command('outer')
        def outer(app):
            self.focus(app.editor)
            self.assertIs(app.current_editor, field)
            return app.execute('insert-date')
        self.assertTrue(self.app.execute('outer', widget=field))
        self.assertEqual(text.value, 'before 2026-10-20 after')
        self.assertIsNone(self.app.editing.command_widget)
        self.assertIs(self.app.current_editor, self.app.editor)

    def test_origin_is_retained_during_modal_prompt(self):
        self.app.show_console()
        field = self.app.console.input
        text = self.reset(field)
        captured = []
        @self.app.command('prompt-insert')
        def command(app):
            dialog = QDialog(app)
            query = QLineEdit()
            QVBoxLayout(dialog).addWidget(query)
            def accept():
                query.setFocus()
                captured.append(app.current_editor)
                dialog.accept()
            QTimer.singleShot(0, accept)
            dialog.exec()
            dialog.deleteLater()
            return app.insert_text('PROMPT')
        self.assertTrue(self.app.execute('prompt-insert'))
        self.assertEqual(captured, [field])
        self.assertEqual(text.value, 'before PROMPT after')
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')

    def test_registry_execute_captures_origin_and_returns_value(self):
        self.app.show_console()
        field = self.app.console.input
        text = self.reset(field)
        @self.app.command('direct')
        def direct(app):
            self.focus(app.editor)
            return app.insert_text('DIRECT')
        self.assertTrue(self.app.commands.execute('direct'))
        self.assertEqual(text.value, 'before DIRECT after')
        self.assertIsNone(self.app.editing.command_widget)

    def test_read_only_fields_do_not_fall_back_to_main_editor(self):
        self.app.show_console()
        field = self.app.console.output
        self.focus(field)
        before = field.toPlainText()
        self.hotkey(field)
        self.assertEqual(field.toPlainText(), before)
        self.assertIn('read-only', self.app.statusBar().currentMessage())
        self.app.console.reject()
        self.app.set_mode('read')
        self.focus(self.app.preview)
        self.assertFalse(self.app.insert_text('wrong'))
        self.assertIs(self.app.current_editor, self.app.preview)
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')

    def test_non_text_hidden_deleted_and_foreign_targets_are_ignored(self):
        self.focus(self.app.save_button)
        self.assertIsNone(self.app.current_editor)
        self.assertFalse(self.app.insert_text('wrong'))
        field = QLineEdit(self.app)
        self.assertFalse(self.app.execute('insert-date', widget=field))
        field.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(self.app.execute('insert-date', widget=field))
        foreign = QLineEdit()
        foreign.show()
        self.assertFalse(self.app.execute('insert-date', widget=foreign))
        foreign.close()
        foreign.deleteLater()
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
        self.assertIsNone(self.app.editing.command_widget)

    def test_callback_error_restores_outer_context(self):
        self.app.file_finder.start()
        field = self.app.file_finder.input
        text = self.reset(field)
        @self.app.command('bad')
        def bad(app): raise RuntimeError('broken command')
        @self.app.command('recover')
        def recover(app):
            app.execute('bad', widget=app.editor)
            self.assertIs(app.current_editor, field)
            return app.insert_text('RECOVER')
        self.assertTrue(self.app.execute('recover'))
        self.assertEqual(text.value, 'before RECOVER after')
        self.assertEqual(len(self.errors), 1)
        self.assertIn('broken command', self.errors[0][1])
        self.assertIsNone(self.app.editing.command_widget)

    def test_intentional_main_editor_access_keeps_its_meaning(self):
        self.app.show_console()
        self.focus(self.app.console.input)
        @self.app.command('main-only')
        def command(app): app.editor.insertPlainText('MAIN')
        self.app.execute('main-only')
        self.assertEqual(self.app.editor.toPlainText(), 'MAINPrimary document')
        self.assertEqual(self.app.console.input.toPlainText(), '')
        with self.assertRaises(TypeError): self.app.insert_text(None)

    def test_palette_deleted_or_missing_origin_never_targets_main(self):
        for deleted in (True, False):
            field = QLineEdit(self.app)
            field.show()
            self.focus(field)
            palette = Palette(self.app)
            self.dialogs.append(palette)
            palette.query.setText('insert-date')
            if deleted:
                field.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            else:
                palette.origin_widget = None
            self.focus(self.app.editor)
            palette.run()
            self.events()
            self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
            self.assertIsNone(self.targets[-1])
            self.assertIsNone(self.app.editing.command_widget)
        self.assertFalse(self.errors)


    def cancel_palette(self, palette, target, key=Qt.Key_G, modifiers=Qt.ControlModifier, *, prefix=False):
        closed = []
        def cancel():
            target.setFocus()
            if prefix:
                QTest.keyClick(target, Qt.Key_X, Qt.ControlModifier)
            QTest.keyClick(target, key, modifiers)
            closed.append(not palette.isVisible())
        watchdog = QTimer(palette)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(palette.reject)
        watchdog.start(1000)
        QTimer.singleShot(0, cancel)
        result = palette.exec()
        watchdog.stop()
        self.events()
        self.assertEqual(closed, [True], "Cancellation key did not close the palette")
        self.assertEqual(result, QDialog.DialogCode.Rejected)

    def test_palette_control_g_and_escape_cancel_from_query_and_results(self):
        source = self.reset(self.app.editor)
        original = source.value
        for results in (False, True):
            for key, modifiers in ((Qt.Key_G, Qt.ControlModifier), (Qt.Key_Escape, Qt.NoModifier)):
                with self.subTest(results=results, key=key):
                    palette = Palette(self.app)
                    self.dialogs.append(palette)
                    palette.query.setText('insert-date')
                    self.cancel_palette(palette, palette.results if results else palette.query, key, modifiers)
                    self.assertEqual(source.value, original)
                    self.assertEqual((source.anchor, source.position), (7, 13))
                    self.assertIn(self.app.editor, self.app.editing.marks)
                    self.assertTrue(self.app.editor.hasFocus())
        self.assertFalse(self.targets)
        self.assertFalse(self.errors)

    def test_palette_control_g_cancels_pending_prefix_and_restores_finder_console(self):
        self.app.file_finder.start()
        finder = self.app.file_finder.input
        self.app.show_console()
        for field in (finder, self.app.console.input):
            source = self.reset(field)
            original = source.value
            palette = Palette(self.app)
            self.dialogs.append(palette)
            palette.query.setText('insert-date')
            self.cancel_palette(palette, palette.query, prefix=True)
            self.assertIsNone(self.app.editing.prefix)
            self.assertIsNone(self.app.editing.prefix_widget)
            self.assertEqual(source.value, original)
            self.assertEqual((source.anchor, source.position), (7, 13))
            self.assertTrue(field.hasFocus())
            self.assertIn(field, self.app.editing.marks)
            self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
        self.assertFalse(self.targets)
        self.assertFalse(self.errors)

    def test_palette_cancel_with_deleted_or_missing_origin_is_safe(self):
        for deleted in (True, False):
            field = QLineEdit(self.app)
            field.show(); self.focus(field)
            palette = Palette(self.app)
            self.dialogs.append(palette)
            if deleted:
                field.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            else:
                palette.origin_widget = None
                field.hide()
            self.cancel_palette(palette, palette.query)
            self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
        self.assertFalse(self.targets)
        self.assertFalse(self.errors)

    def test_live_control_g_cancels_macro_and_palette_together(self):
        from ninemacs.macros import Key
        palette = Palette(self.app)
        self.dialogs.append(palette)
        def start_playback():
            palette.query.setFocus()
            self.app.macros.last = (Key(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, 'a', False, 1),)
            self.app.macros.play()
            self.app.macros.timer.stop()
        QTimer.singleShot(0, start_playback)
        self.cancel_palette(palette, palette.query)
        self.assertEqual(self.app.macros.outcome, 'canceled')
        self.assertFalse(self.app.macros.playing)
        self.assertTrue(self.app.editor.hasFocus())
        self.assertEqual(self.app.editor.toPlainText(), 'Primary document')
