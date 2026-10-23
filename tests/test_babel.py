"""Babel execution through real keys/processes and source-preserving async edits."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
import venv
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QProcess, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs, Palette
from ninemacs.babel import LIMIT, RUNNER, check_headers, source_block, venv_interpreter
from ninemacs.editing import Text


def block(code, headers=':results output', indent=''):
    return indent + '#+begin_src python ' + headers + '\n' + ''.join(indent + line + '\n' for line in code.splitlines()) + indent + '#+end_src'


class BabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='babel-')
        self.root = Path(self.temp.name).resolve()
        guard = patch('ninemacs.git_status.GitBranchStatus.refresh', lambda self: None)
        guard.start(); self.addCleanup(guard.stop)
        self.app = Ninemacs(self.root / 'config')
        self.app.error = lambda title, detail: self.fail(title + ': ' + detail)
        self.app.intelligence.configure(automatic=False)
        self.app.babel.configure(python=sys.executable, timeout=5)
        self.app.show(); self.app.activateWindow(); self.app.set_mode('source')
        self.messages = []
        self.app.message = self.messages.append

    def events(self):
        for _ in range(4): self.qt.processEvents()

    def wait(self):
        until = time.monotonic() + 8
        while self.app.babel.jobs and time.monotonic() < until:
            QTest.qWait(10)
        self.assertFalse(self.app.babel.jobs, self.messages)
        self.events()

    def load(self, text):
        self.app.set_buffer(text)
        self.app.document.saved_text = text
        self.editor = self.app.editor
        self.editor.setFocus(); self.events()
        return Text(self.editor)

    def run_current(self):
        QTest.keyClick(self.editor, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(self.editor, Qt.Key_C, Qt.ControlModifier)
        self.events()

    def tearDown(self):
        self.app.babel.stop()
        for buffer in self.app.buffers.items: buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events()
        self.temp.cleanup()

    def test_real_hotkey_inserts_stdout_results_without_moving_point_and_undoes_once(self):
        original = '* Header 🐈\n\n' + block('for n in range(3):\n    print(f"Result: {n}")') + '\n\nAfter\n'
        source = self.load(original)
        point = original.index('print')
        source.select(point, point)
        self.run_current(); self.wait()
        expected = original.replace('#+end_src', '#+end_src\n\n#+RESULTS:\n: Result: 0\n: Result: 1\n: Result: 2\n')
        self.assertEqual(source.value, expected)
        self.assertEqual((source.anchor, source.position), (point, point))
        self.assertTrue(self.app.document.dirty)
        self.editor.undo(); self.assertEqual(source.value, original)
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.editor.redo(); self.assertEqual(source.value, expected)

    def test_rerun_replaces_named_cached_fixed_width_results_and_preserves_neighbor(self):
        original = block('print("new 🐈")') + '\n\n#+RESULTS[abc]: named\n: old\n: old2\n\n* Neighbor\n: leave me\n'
        source = self.load(original)
        for _ in range(2):
            self.run_current(); self.wait()
            self.assertEqual(source.value.count('#+RESULTS:'), 1)
            self.assertNotIn('old', source.value)
            self.assertIn(': new 🐈\n\n* Neighbor\n: leave me\n', source.value)

    def test_stderr_and_traceback_report_org_filename_and_line(self):
        path = self.root / 'Café 🐈.org'
        original = '* Notes\n\n' + block('print("before", flush=True)\nraise RuntimeError("oops 🐈")')
        path.write_text(original, encoding='utf-8')
        self.app.open_document(path, check_unsaved=False); self.app.editor.setFocus()
        self.editor = self.app.editor
        source = Text(self.editor); source.select(original.index('raise'), original.index('raise'))
        self.run_current(); self.wait()
        self.assertIn(': before\n', source.value)
        self.assertIn('RuntimeError: oops 🐈', source.value)
        self.assertIn(str(path), source.value)
        self.assertIn('line 5', source.value)
        self.assertEqual(path.read_text(encoding='utf-8'), original)

    def test_document_directory_and_virtualenv_style_command_with_spaces(self):
        directory = self.root / 'Café 🐈 folder'; directory.mkdir()
        (directory / 'data.txt').write_text('local data 🐈', encoding='utf-8')
        path = directory / 'note.org'
        original = block('from pathlib import Path\nprint(Path("data.txt").read_text(encoding="utf-8"))\nprint(Path(__file__).name)')
        path.write_text(original, encoding='utf-8')
        self.app.open_document(path, check_unsaved=False)
        self.editor = self.app.editor; self.editor.setFocus()
        self.app.babel.configure(python=[sys.executable, '-I'], timeout=5)
        self.run_current(); self.wait()
        self.assertIn(': local data 🐈\n: note.org\n', self.editor.toPlainText())

    def test_runner_normalizes_legacy_stdio_even_with_environment_ignored(self):
        # Reproduce Windows redirected-pipe defaults on every test platform.
        legacy_stdio = ('import sys\n'
                        'for stream in (sys.stdin, sys.stdout, sys.stderr):\n'
                        '    stream.reconfigure(encoding="cp1252", errors="strict")\n')
        original = block('import sys\nprint("out café 🐈", flush=True)\n'
                         'print("err café 🐈", file=sys.stderr, flush=True)\n'
                         'raise RuntimeError("failure café 🐈")')
        for flags in ([], ['-E'], ['-I']):
            with self.subTest(flags=flags):
                source = self.load(original)
                self.app.babel.configure(python=[sys.executable, *flags], timeout=5)
                with patch('ninemacs.babel.RUNNER', legacy_stdio + RUNNER):
                    self.run_current(); self.wait()
                self.assertIn(': out café 🐈\n', source.value)
                self.assertIn(': err café 🐈\n', source.value)
                self.assertIn('RuntimeError: failure café 🐈', source.value)
                self.assertNotIn('UnicodeEncodeError', source.value)
                self.assertEqual(self.app.babel.python, [sys.executable, *flags])

    def test_venv_header_runs_real_environment_relative_to_saved_or_unsaved_buffer(self):
        directory = self.root / 'Café 🐈 notes'; directory.mkdir()
        environment = directory / '.venv with spaces'
        venv.EnvBuilder(with_pip=False).create(environment)
        site = next(environment.rglob('site-packages'))
        (site / 'ninemacs_venv_marker.py').write_text('value = "venv only"\n', encoding='utf-8')
        code = ('import json, os, sys, ninemacs_venv_marker\n'
                'print(json.dumps([sys.prefix, sys.base_prefix, os.environ["VIRTUAL_ENV"], '
                'os.environ["PATH"].split(os.pathsep)[0], os.getcwd(), ninemacs_venv_marker.value]))')
        original = block(code, ':venv ".venv with spaces" :results output')
        path = directory / 'notes.org'; path.write_text(original, encoding='utf-8')
        configured = [str(self.root / 'missing-global-python'), '-I']
        self.app.babel.configure(python=configured)
        before = dict(os.environ)
        for saved in (True, False):
            with self.subTest(saved=saved):
                if saved:
                    self.app.default_directory = self.root
                    self.app.open_document(path, check_unsaved=False)
                else:
                    self.app.default_directory = directory
                    self.app.new_document()
                    self.load(original)
                self.editor = self.app.editor; self.editor.setFocus(); self.events()
                self.run_current(); self.wait()
                data = json.loads(self.app.babel.last_output)
                self.assertEqual(Path(data[0]).resolve(), environment.resolve())
                self.assertNotEqual(Path(data[0]).resolve(), Path(data[1]).resolve())
                self.assertEqual(Path(data[2]), environment.resolve())
                self.assertEqual(Path(data[3]), environment.resolve() / ('Scripts' if os.name == 'nt' else 'bin'))
                self.assertEqual(Path(data[4]), directory.resolve())
                self.assertEqual(data[5], 'venv only')
                self.assertIn('#+RESULTS:', self.editor.toPlainText())
                self.assertEqual(self.app.babel.python, configured)
                self.assertEqual(dict(os.environ), before)
        # A following block without :venv still uses the global interpreter.
        self.app.babel.configure(python=sys.executable)
        self.load(block('import sys\nprint(sys.prefix)'))
        self.run_current(); self.wait()
        self.assertEqual(self.app.babel.last_output.strip(), sys.prefix)

    def test_venv_header_preserves_literal_windows_paths_and_quotes(self):
        for value, expected in ((r'"C:\Users\Café 🐈\my env"', r'C:\Users\Café 🐈\my env'),
                                (r'C:\venvs\notes', r'C:\venvs\notes'),
                                (r'".venv\"', '.venv\\'),
                                ("'../my env'", '../my env')):
            with self.subTest(value=value):
                source = source_block(block('pass', ':venv ' + value), 0)
                self.assertEqual(check_headers(source)[':venv'], [expected])

    def test_venv_resolves_absolute_home_and_platform_layout_without_resolving_python(self):
        environment = self.root / 'env'; environment.mkdir()
        for platform, relative in (('win32', 'Scripts/python.exe'), ('linux', 'bin/python'), ('darwin', 'bin/python')):
            with self.subTest(platform=platform):
                executable = environment / relative
                executable.parent.mkdir(exist_ok=True); executable.touch()
                with patch('ninemacs.babel.sys.platform', platform):
                    self.assertEqual(venv_interpreter('env', self.root), (environment.resolve(), executable))
                    self.assertEqual(venv_interpreter(str(environment), self.root / 'other'), (environment.resolve(), executable))
                    home_variable = 'USERPROFILE' if os.name == 'nt' else 'HOME'
                    with patch.dict(os.environ, {home_variable: str(self.root)}):
                        self.assertEqual(venv_interpreter('~/env', self.root / 'other'), (environment.resolve(), executable))

    def test_venv_missing_or_malformed_path_does_not_launch_or_change_source(self):
        for headers, message in ((':venv missing', 'Virtual environment Python not found:'),
                                 (':venv', ':venv requires'), (':venv ""', ':venv requires'),
                                 (':venv two paths', ':venv requires'),
                                 (':venv one :venv two', 'Duplicate Babel header:'),
                                 (':venv "unclosed', 'No closing quotation')):
            with self.subTest(headers=headers):
                original = block('raise RuntimeError("must not execute")', headers)
                self.load(original); self.messages.clear()
                with patch('ninemacs.babel.QProcess.start') as start:
                    self.run_current(); self.wait()
                start.assert_not_called()
                self.assertEqual(self.editor.toPlainText(), original)
                self.assertTrue(any(message in entry for entry in self.messages), self.messages)

    def test_async_heartbeat_edits_before_block_and_inactive_buffer_receive_results(self):
        original = block('import time\ntime.sleep(0.4)\nprint("done")') + '\nAfter'
        source = self.load(original)
        first = self.app.buffers.current
        self.run_current()
        beat = []; QTimer.singleShot(0, lambda: beat.append(True)); self.events()
        self.assertTrue(beat)
        self.assertTrue(self.app.babel.jobs)
        source.replace(0, 0, 'Before 🐈\n')
        self.app.new_document()
        current = self.app.editor; current_value = current.toPlainText()
        self.wait()
        self.assertIs(self.app.editor, current)
        self.assertEqual(current.toPlainText(), current_value)
        self.assertIn('#+RESULTS:\n: done', first.editor.toPlainText())
        self.assertTrue(first.editor.toPlainText().startswith('Before 🐈\n'))
        self.assertTrue(first.document.dirty)

    def test_changed_source_results_or_replaced_document_do_not_receive_stale_output(self):
        for change in ('source', 'results', 'document'):
            with self.subTest(change=change):
                original = block('import time\ntime.sleep(0.2)\nprint("new")') + '\n\n#+RESULTS:\n: old\n'
                source = self.load(original)
                self.run_current()
                if change == 'source':
                    point = source.value.index('new'); source.replace(point, point + 3, 'changed')
                elif change == 'results':
                    point = source.value.index(': old'); source.replace(point, point + 5, ': edited')
                else:
                    self.app.set_buffer('replacement document')
                expected = source.value
                self.wait()
                self.assertEqual(source.value, expected)
                self.assertIn('new', self.app.babel.last_output)

    def test_timeout_cancel_and_close_drain_process_without_stale_insertion(self):
        original = block('import time\ntime.sleep(30)')
        source = self.load(original)
        self.app.babel.configure(python=sys.executable, timeout=0.15)
        self.run_current(); self.wait()
        self.assertIn('Python execution timed out.', source.value)
        self.load(original); self.app.babel.configure(python=sys.executable, timeout=30)
        self.run_current()
        self.app.execute('org-babel-cancel'); self.wait()
        self.assertEqual(self.editor.toPlainText(), original)
        self.run_current()
        self.app.babel.stop(); self.wait()
        self.assertEqual(self.editor.toPlainText(), original)

    def test_closed_buffer_cancels_its_job_and_does_not_modify_replacement(self):
        source = self.load(block('import time\ntime.sleep(30)'))
        self.run_current()
        buffer = self.app.buffers.current
        self.assertTrue(self.app.buffers.close(buffer))
        self.wait()
        self.assertNotIn('#+RESULTS:', self.app.editor.toPlainText())

    def test_missing_interpreter_and_output_limit_are_reported_as_results(self):
        source = self.load(block('print(1)'))
        self.app.babel.configure(python=str(self.root / 'missing-python'), timeout=5)
        self.run_current(); self.wait()
        self.assertIn('Unable to start Python:', source.value)
        self.load(block('print("x" * 1500000)'))
        self.app.babel.configure(python=sys.executable, timeout=5)
        self.run_current(); self.wait()
        self.assertIn('Output exceeded 64 KiB', self.app.babel.last_output)
        self.assertLess(len(self.app.babel.last_output), LIMIT + 200)

    def test_empty_output_syntax_error_eof_and_indented_block(self):
        for code, expected in (('pass', '#+RESULTS:\n:'), ('if :', 'SyntaxError:'), ('print("ok")', ': ok')):
            with self.subTest(code=code):
                source = self.load(block(code, indent='  '))
                self.run_current(); self.wait()
                self.assertIn(expected if code != 'pass' else '  #+RESULTS:\n  :', source.value)
                self.assertTrue(source.value.endswith('\n'))

    def test_context_restrictions_headers_and_checkbox_fallback(self):
        for value in ('#+begin_example\n' + block('print("no")') + '\n#+end_example',
                      '#+begin_comment\n' + block('print("no")') + '\n#+end_comment',
                      '* COMMENT Hidden\n' + block('print("no")'),
                      block('print("no")', ':eval never'), block('return 2', ':results value'),
                      block('print("no")', ':session shared'), block('print("no")').replace('python', 'javascript'),
                      '#+begin_src python\nprint("unclosed")'):
            with self.subTest(value=value):
                source = self.load(value)
                point = value.index('print') if 'print' in value else value.index('return')
                source.select(point, point)
                self.run_current(); self.wait()
                self.assertEqual(source.value, value)
        source = self.load('- [ ] item')
        self.run_current()
        self.assertEqual(source.value, '- [X] item')
        source = self.load(block('print("no")'))
        self.editor.setReadOnly(True); self.run_current(); self.wait()
        self.assertNotIn('#+RESULTS:', source.value)
        self.editor.setReadOnly(False)
        self.app.file_finder.start(); before = self.app.file_finder.input.text()
        self.app.execute('org-ctrl-c-ctrl-c', widget=self.app.file_finder.input)
        self.assertEqual(self.app.file_finder.input.text(), before)
        self.assertFalse(self.app.babel.jobs)

    def test_command_menu_palette_and_duplicate_execution_use_same_runner(self):
        source = self.load(block('import time\ntime.sleep(0.2)\nprint("palette")'))
        palette = Palette(self.app)
        palette.query.setText('org-babel-execute-src-block')
        QTimer.singleShot(10, palette.run); palette.exec(); self.events()
        first = next(iter(self.app.babel.jobs.values()))
        self.app.execute('org-babel-execute-src-block', widget=self.editor)
        self.assertIs(next(iter(self.app.babel.jobs.values())), first)
        self.wait(); self.assertIn(': palette', source.value)
        actions = self.app.menuBar().actions()
        menu = next(a.menu() for a in actions if a.text() == 'Org')
        next(a for a in menu.actions() if a.text() == 'Execute Python block').trigger()
        self.wait(); self.assertEqual(source.value.count('#+RESULTS:'), 1)

    def test_config_reload_reset_and_rollback(self):
        path = self.app.config_dir / 'init.py'
        path.write_text('app.babel.configure(python=["custom python", "-I"], timeout=7)\n', encoding='utf-8')
        self.assertTrue(self.app.reload_config(False))
        self.assertEqual(self.app.babel.snapshot(), {'python': ['custom python', '-I'], 'timeout': 7})
        errors = []; self.app.error = lambda *args: errors.append(args)
        path.write_text('app.babel.configure(timeout=0)\n', encoding='utf-8')
        self.assertFalse(self.app.reload_config(False))
        self.assertEqual(self.app.babel.timeout, 7)
        self.assertEqual(self.app.babel.python, ['custom python', '-I'])
        self.assertEqual(len(errors), 1)
        path.write_text('', encoding='utf-8'); self.assertTrue(self.app.reload_config(False))
        self.assertEqual(self.app.babel.snapshot(), {'python': None, 'timeout': 30})

    def test_frozen_default_uses_external_python_and_rejects_bad_settings(self):
        with patch('ninemacs.babel.sys.frozen', True, create=True), patch('ninemacs.babel.shutil.which', return_value='/external/python'):
            self.app.babel.configure()
            self.assertEqual(self.app.babel._command(), ['/external/python'])
        for settings in ({'python': []}, {'python': ['']}, {'timeout': -1}, {'timeout': float('nan')}):
            with self.subTest(settings=settings), self.assertRaises((ValueError, TypeError)):
                self.app.babel.configure(**settings)

    def test_open_render_save_and_results_never_execute_code_automatically(self):
        marker = self.root / 'executed'
        code = f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\nprint("* Fake heading\\n#+begin_src python\\nprint(999)\\n#+end_src")'
        path = self.root / 'saved.org'
        original = '* Real heading\n' + block(code, headers='') + '\n'
        path.write_bytes(b'\xef\xbb\xbf' + original.replace('\n', '\r\n').encode('utf-8'))
        self.app.open_document(path, check_unsaved=False)
        self.editor = self.app.editor
        self.app.set_mode('split'); self.app.refresh_document()
        self.assertFalse(marker.exists())
        self.editor.setFocus()
        source = Text(self.editor); source.select(original.index('Path('), original.index('Path('))
        self.run_current(); self.wait(); self.app.refresh_document()
        self.assertTrue(marker.exists())
        self.assertEqual(len(self.app.parser.headings), 1)
        self.assertEqual(self.app.parser.headings[0].line, 0)
        self.assertIn(': * Fake heading\n: #+begin_src python\n: print(999)', source.value)
        self.app.save_document()
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        self.editor.undo()
        self.assertEqual(source.value, original)

    def test_unsupported_existing_result_form_prevents_execution(self):
        for result in ('| a | b |\n', '#+begin_example\nold\n#+end_example\n', 'raw result\n'):
            with self.subTest(result=result):
                original = block('print("new")') + '\n\n#+RESULTS:\n' + result
                source = self.load(original)
                self.run_current(); self.wait()
                self.assertEqual(source.value, original)
                self.assertTrue(any('colon-prefixed' in m for m in self.messages))

    def test_parallel_buffers_and_active_selection_below_results_remain_independent(self):
        first_text = block('import time\ntime.sleep(0.4)\nprint("first")') + '\n\nAfter 🐈 selection'
        first_source = self.load(first_text)
        first = self.app.buffers.current
        self.run_current()
        a = first_source.value.index('selection'); first_source.select(a, a + len('selection'))
        self.app.editing.marks[self.editor] = True
        self.app.new_document()
        second_source = self.load(block('import time\ntime.sleep(0.1)\nprint("second")'))
        self.run_current(); self.wait()
        self.assertIn(': first', first_source.value)
        self.assertNotIn(': second', first_source.value)
        self.assertIn(': second', second_source.value)
        self.assertNotIn(': first', second_source.value)
        a, b = first_source.selection
        self.assertEqual(first_source.value[a:b], 'selection')
        self.assertTrue(self.app.editing.marks[first.editor])

    def test_read_only_or_language_changes_while_running_do_not_insert_results(self):
        for change in ('readonly', 'python'):
            with self.subTest(change=change):
                self.app.document.path = None
                self.app.update_editor_language()
                source = self.load(block('import time\ntime.sleep(0.2)\nprint("finished")'))
                self.run_current()
                if change == 'readonly':
                    self.editor.setReadOnly(True)
                else:
                    self.app.document.path = self.root / 'saved.py'
                    self.app.update_editor_language()
                self.wait()
                self.assertNotIn('#+RESULTS:', source.value)
                self.editor.setReadOnly(False)
