"""Native providers, real Python LSP and Qt completion behavior."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import time
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QProcess, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.languages import Languages, CompletionContext, CompletionItem, OrgProvider
from ninemacs.lsp_client import position, offset
from ninemacs.intelligence import document_key


class LanguageTests(unittest.TestCase):
    def test_document_uri_matching_normalizes_windows_casing_and_url_escaping(self):
        self.assertEqual(document_key('file:///C:/Notes/Caf%C3%A9%20%F0%9F%90%88.py'),
                         document_key('file:///c:/notes/Café 🐈.py'))
        self.assertEqual(document_key('file:///tmp/Caf%C3%A9%20notes.py'),
                         document_key('file:///tmp/Café notes.py'))
        if os.name != 'nt':
            self.assertNotEqual(document_key('file:///tmp/Note.py'), document_key('file:///tmp/note.py'))

    def test_registry_selection_validation_and_atomic_registration(self):
        languages = Languages()
        self.assertEqual(languages.resolve(Path('UPPER.PY')).name, 'python')
        self.assertEqual(languages.resolve(Path('README')).name, 'text')
        languages.register('custom', extensions=['.xyz'], filenames=['SPECIAL'], lsp=['tool', '--stdio'])
        self.assertEqual(languages.resolve(Path('file.xyz')).name, 'custom')
        self.assertEqual(languages.resolve(Path('SPECIAL')).name, 'custom')
        before = languages.snapshot()
        for arguments in ({'lsp': 'tool --stdio'}, {'extensions': ['xyz']}, {'provider': 2}, {'settings': {'bad': Path('.')}}):
            with self.assertRaises((TypeError, ValueError)):
                languages.register('bad', **arguments)
        self.assertEqual(languages.snapshot(), before)
        languages.restore(languages.defaults)
        self.assertNotIn('custom', languages.items)

    def test_protocol_positions_round_trip_utf16_utf8_and_utf32(self):
        text = 'café 🐈\u2028 words\nsecond 🦊\n'
        for encoding in ('utf-16', 'utf-8', 'utf-32'):
            for point in range(len(text) + 1):
                self.assertEqual(offset(text, position(text, point, encoding), encoding), point)
        with self.assertRaises(ValueError):
            offset(text, {'line': 0, 'character': 999})
        with self.assertRaises(UnicodeError):
            offset('🐈', {'line': 0, 'character': 1})

    def test_org_provider_uses_configured_states_properties_tags_targets_and_paths(self):
        provider = OrgProvider()
        def labels(text, **metadata):
            context = CompletionContext(text, len(text), None, 'org', metadata)
            return [item.insert_text for item in provider.complete(context)]
        self.assertIn('BLOCKED', labels('* BL', todo_states=['TODO', 'BLOCKED', 'DONE']))
        self.assertIn(':CUSTOM_FIELD:', labels(':CUSTOM_FIELD: value\n:CUST'))
        self.assertIn('work', labels('* Title :work:\n* Second :wo'))
        self.assertIn('target', labels(':CUSTOM_ID: target\n[[#tar'))
        self.assertIn('python', labels('#+begin_src py', languages=['python', 'org']))
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, 'Café.txt').write_text('text', encoding='utf-8')
            self.assertIn('Café.txt', labels('[[file:Caf', directory=temp))


class IntelligenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / 'config')
        self.errors = []
        self.app.error = lambda title, detail: self.errors.append((title, detail))
        self.app.show(); self.app.activateWindow()
        self.engine = self.app.intelligence
        self.engine.automatic = False
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            if hasattr(dialog, 'document'):
                dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject(); dialog.deleteLater()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def events(self):
        for _ in range(6):
            self.qt.processEvents()

    def wait(self, condition, timeout=12000):
        limit = time.monotonic() + timeout / 1000
        while time.monotonic() < limit:
            self.qt.processEvents()
            if condition():
                return
            QTest.qWait(10)
        logs = [(client.ready, client.last_error, getattr(client, 'log', '')[-1500:]) for client in self.engine.clients.values()]
        self.fail(f'Timed out: {self.app.statusBar().currentMessage()}; servers={logs}')

    def open(self, name, text):
        path = self.root / name
        path.write_text(text, encoding='utf-8')
        self.app.open_document(path)
        self.app.activateWindow(); self.app.editor.setFocus()
        Text(self.app.editor).select(len(text), len(text)); self.events()
        return path

    def complete(self, widget=None):
        widget = widget or self.app.editor
        self.engine.request(widget=widget)
        self.wait(lambda: self.engine.popup.isVisible() and bool(self.engine.items))
        return [item.label for item in self.engine.items]

    def choose(self, label, widget=None):
        widget = widget or self.app.editor
        row = next(index for index, item in enumerate(self.engine.items) if item.label == label)
        self.engine.popup.list.setCurrentRow(row)
        QTest.keyClick(widget, Qt.Key.Key_Tab)
        self.events()

    def test_native_popup_acceptance_is_one_undo_and_ctrl_space_still_marks(self):
        self.app.set_buffer('#+TI'); self.app.set_mode('source'); Text(self.app.editor).select(4, 4)
        self.app.editor.setFocus(); self.events()
        QTest.keyClick(self.app.editor, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        self.wait(lambda: self.engine.popup.isVisible())
        self.assertIn('#+TITLE:', [item.label for item in self.engine.items])
        self.choose('#+TITLE:')
        self.assertEqual(self.app.editor.toPlainText(), '#+TITLE:')
        self.assertFalse(self.engine.popup.isVisible())
        self.assertEqual(Text(self.app.editor).selection, (8, 8))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), '#+TI')
        QTest.keyClick(self.app.editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        self.assertIn(self.app.editor, self.app.editing.marks)

    def test_real_python_completion_docs_hover_signature_and_local_definition(self):
        code = 'def greet(name: str):\n    """Say hello to a name."""\n    return name.upper()\n\nimport os\nos.pa'
        path = self.open('example.py', code)
        self.assertIn('path', self.complete())
        self.choose('path')
        self.assertTrue(self.app.editor.toPlainText().endswith('os.path'))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), code)
        self.app.set_buffer(code[:code.index('import os')] + 'greet(')
        point = len(self.app.editor.toPlainText()); Text(self.app.editor).select(point, point)
        self.engine.request('signature', self.app.editor)
        self.wait(lambda: self.engine.popup.isVisible() and 'greet' in self.engine.popup.docs.toPlainText())
        self.assertIn('name', self.engine.popup.docs.toPlainText())
        self.engine.dismiss()
        self.app.set_buffer(code[:code.index('import os')] + 'greet("cat")')
        point = self.app.editor.toPlainText().rfind('greet') + 2
        Text(self.app.editor).select(point, point)
        self.engine.request('hover', self.app.editor)
        self.wait(lambda: self.engine.popup.isVisible())
        self.assertIn('Say hello', self.engine.popup.docs.toPlainText())
        self.engine.dismiss()
        self.engine.request('definition', self.app.editor)
        self.wait(lambda: Text(self.app.editor).position < 10)
        self.assertEqual(self.app.document.path, path)
        self.assertFalse(self.errors)

    def test_injected_app_api_and_python_dialogs_use_bundled_typing_stubs(self):
        path = self.app.config_dir / 'custom.py'
        path.write_text('app.set_n', encoding='utf-8')
        self.app.open_document(path); Text(self.app.editor).select(9, 9); self.app.editor.setFocus(); self.events()
        labels = self.complete()
        self.assertTrue(any(label.startswith('set_novelist_mode') for label in labels), labels)
        self.engine.dismiss()
        dialog = ConfigDialog(self.app, 'init.py'); self.dialogs.append(dialog)
        dialog.show(); dialog.activateWindow(); dialog.editor.setFocus()
        dialog.editor.setPlainText('app.open_doc'); Text(dialog.editor).select(12, 12); self.events()
        labels = self.complete(dialog.editor)
        self.assertTrue(any(label.startswith('open_document') for label in labels), labels)
        self.engine.dismiss()
        dialog.document.saved_text = dialog.editor.toPlainText()
        dialog.reject()
        self.app.show_console()
        console = self.app.console; self.dialogs.append(console)
        console.activateWindow(); console.input.setFocus()
        console.input.setPlainText('app.set_n'); Text(console.input).select(9, 9); self.events()
        labels = self.complete(console.input)
        self.assertTrue(any(label.startswith('set_novelist_mode') for label in labels), labels)
        self.engine.dismiss()

    def test_config_api_injection_recognizes_a_configuration_directory_alias(self):
        original_directory = self.app.config_dir
        alias = self.root / 'config-alias'
        try:
            alias.symlink_to(original_directory, target_is_directory=True)
        except OSError as error:
            self.skipTest(f'Directory aliases unavailable: {error}')
        try:
            # The document is canonicalized on open, while config retains the
            # caller's spelling (e.g. Windows RUNNER~1 versus runneradmin).
            self.app.config_dir = alias
            path = alias / 'custom.py'
            path.write_text('app.set_n', encoding='utf-8')
            self.app.open_document(path)
            Text(self.app.editor).select(9, 9)
            snapshot = self.engine.snapshot(self.app.editor)
            self.assertIn('app: __Ninemacs', snapshot.text)
        finally:
            self.app.config_dir = original_directory

    def test_embedded_python_completion_preserves_org_block_and_unicode_offsets(self):
        source = '* Café 🐈\n#+begin_src python\nimport os\nos.pa\n#+end_src\nAfter\n'
        self.open('notes.org', source)
        point = source.index('os.pa') + len('os.pa')
        Text(self.app.editor).select(point, point)
        self.assertIn('path', self.complete())
        self.choose('path')
        self.assertEqual(self.app.editor.toPlainText(), source.replace('os.pa', 'os.path'))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), source)

    def test_custom_language_provider_reload_reset_and_failure_rollback(self):
        init = self.app.config_dir / 'init.py'
        init.write_text('from ninemacs.languages import CompletionItem\n'
                        'app.languages.register("demo", extensions=[".demo"], provider=lambda c: [CompletionItem("hello", "hello", 0, c.position)])\n'
                        'app.intelligence.configure(automatic=False, delay=350)\n', encoding='utf-8')
        self.assertTrue(self.app.reload_config(show_message=False))
        self.open('file.demo', 'hel')
        self.assertIn('hello', self.complete()); self.choose('hello')
        self.assertEqual(self.app.editor.toPlainText(), 'hello')
        init.write_text('app.languages.register("broken", lsp="bad string")\n', encoding='utf-8')
        self.assertFalse(self.app.reload_config(show_message=False))
        self.assertIn('demo', self.app.languages.items)
        self.assertEqual(self.engine.delay, 350)
        init.write_text('', encoding='utf-8')
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertNotIn('demo', self.app.languages.items)

    def test_stale_results_selection_read_views_and_escape_do_not_insert(self):
        self.open('script.py', 'import os\nos.pa')
        self.engine.request(widget=self.app.editor)
        self.app.set_buffer('different')
        QTest.qWait(350); self.events()
        self.assertFalse(self.engine.popup.isVisible())
        self.assertEqual(self.app.editor.toPlainText(), 'different')
        self.app.set_buffer('import os\nos.pa'); Text(self.app.editor).select(15, 15)
        self.complete()
        QTest.keyClick(self.app.editor, Qt.Key.Key_Escape)
        self.assertFalse(self.engine.popup.isVisible())
        Text(self.app.editor).select(0, 5); self.engine.request(widget=self.app.editor)
        self.assertFalse(self.engine.popup.isVisible())
        self.app.set_mode('read'); self.engine.request(widget=self.app.preview)
        self.assertFalse(self.engine.popup.isVisible())

    def test_automatic_suggestions_can_be_disabled_and_do_not_steal_focus(self):
        self.open('script.py', 'import os\n')
        self.engine.configure(automatic=True, delay=50)
        QTest.keyClicks(self.app.editor, 'os.pa')
        self.wait(lambda: self.engine.popup.isVisible())
        self.assertTrue(self.app.editor.hasFocus())
        self.engine.configure(automatic=False)
        QTest.keyClicks(self.app.editor, 'th')
        QTest.qWait(300)
        self.assertFalse(self.engine.popup.isVisible())

    def test_additional_edits_use_one_undo_and_reject_overlap(self):
        self.app.languages.register('demo', extensions=['.demo'], provider=lambda c: [CompletionItem('done', 'done', 4, 7, additional_edits=((0, 0, '# import\n'),))])
        self.open('edits.demo', 'one\ndon')
        self.complete(); self.choose('done')
        self.assertEqual(self.app.editor.toPlainText(), '# import\none\ndone')
        self.assertEqual(Text(self.app.editor).position, len('# import\none\ndone'))
        self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), 'one\ndon')
        self.app.languages.register('demo', extensions=['.demo'], provider=lambda c: [CompletionItem('bad', 'done', 4, 7, additional_edits=((4, 5, 'overlap'),))])
        Text(self.app.editor).select(7, 7)
        self.complete(); self.choose('bad')
        self.assertEqual(self.app.editor.toPlainText(), 'one\ndon')
        self.assertIn('overlapping', self.app.statusBar().currentMessage())

    def test_missing_server_and_close_are_bounded_and_nonmodal(self):
        self.app.languages.register('missing', extensions=['.missing'], lsp=['ninemacs-no-such-server'])
        self.open('file.missing', 'hel')
        self.engine.request(widget=self.app.editor)
        self.wait(lambda: 'unavailable' in self.app.statusBar().currentMessage())
        self.assertEqual(self.app.editor.toPlainText(), 'hel')
        self.assertFalse(self.errors)
        self.engine.restart()
        self.assertFalse(self.engine.clients)

    def test_embedded_definition_maps_back_into_its_org_buffer(self):
        source = '* Heading 🐈\n#+begin_src python\ndef local(value):\n    return value\nlocal(1)\n#+end_src\n'
        path = self.open('definition.org', source)
        point = source.rfind('local') + 2
        Text(self.app.editor).select(point, point)
        self.engine.request('definition', self.app.editor)
        self.wait(lambda: Text(self.app.editor).position == source.index('local'))
        self.assertEqual(self.app.document.path, path)
        self.assertEqual(self.app.editor.toPlainText(), source)

    def test_save_as_cancels_pending_completions_for_previous_language(self):
        self.open('source.py', 'import os\nos.pa')
        self.engine.request(widget=self.app.editor)
        target = self.root / 'literal.org'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(self.app.save_document(save_as=True))
        QTest.qWait(350); self.events()
        self.assertEqual(self.app.editor.editor_language, 'org')
        self.assertFalse(self.engine.popup.isVisible())
        self.assertEqual(self.app.document.path, target)

    def test_embedded_definition_accepts_server_normalized_windows_drive_and_quoting(self):
        source = '* Café 🐈\n#+begin_src python\ndef local(value):\n    return value\nlocal(1)\n#+end_src\n'
        path = self.open('notes.org', source)
        Text(self.app.editor).select(source.rfind('local') + 2, source.rfind('local') + 2)
        snapshot = self.engine.snapshot(self.app.editor)
        snapshot.uri = 'file:///C:/Notes/Caf%C3%A9%20%F0%9F%90%88.py'
        self.engine.documents[snapshot.uri] = snapshot
        value = [{'uri': 'file:///c:/Notes/Café 🐈.py',
                  'range': {'start': {'line': 0, 'character': 4}, 'end': {'line': 0, 'character': 9}}}]
        with patch.object(self.app, 'open_document') as opened:
            self.engine._definition(value, snapshot, SimpleNamespace(encoding='utf-16'))
        opened.assert_not_called()
        self.assertEqual(Text(self.app.editor).position, source.index('local'))
        self.assertEqual(self.app.document.path, path)
        self.assertEqual(self.app.editor.toPlainText(), source)

    def test_explicit_python_environment_children_release_the_project_on_close(self):
        project = self.root / 'environment project'; project.mkdir()
        (project / 'pyproject.toml').write_text('', encoding='utf-8')
        self.app.languages.configure('python', settings={'pylsp': {'plugins': {'jedi': {'environment': sys.executable}}}})
        self.open('environment project/script.py', 'import os\nos.pa')
        self.assertIn('path', self.complete())
        clients = list(self.engine.clients.values())
        self.app.close()
        for client in clients:
            self.assertEqual(client.process.state(), QProcess.ProcessState.NotRunning)
        for path in project.iterdir(): path.unlink()
        project.rmdir()

    def test_configure_language_preserves_defaults_and_detects_project_virtualenv(self):
        (self.root / 'pyproject.toml').write_text('', encoding='utf-8')
        interpreter = self.root / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        interpreter.parent.mkdir(parents=True); interpreter.touch()
        self.app.languages.configure('python', automatic=False)
        language = self.app.languages.items['python']
        self.assertEqual(language.lsp, ('@bundled-python',))
        self.open('env.py', 'value')
        snapshot = self.engine.snapshot(self.app.editor)
        client = self.engine._client(snapshot)
        self.assertEqual(client.settings['pylsp']['plugins']['jedi']['environment'], str(interpreter))
        self.engine.restart()
