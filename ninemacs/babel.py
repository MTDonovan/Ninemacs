"""Explicit, asynchronous Python source-block execution and Org output results."""
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import textwrap

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer
from PySide6.QtGui import QTextCursor
from shiboken6 import isValid
from .comments import comment_ranges
from .editing import Text
from .folding import DELIMITER, LITERAL
from .tabs import replace_edits
from .text_index import text_index


HEADER = re.compile(r"^[ \t]*#\+BEGIN_SRC[ \t]+(\S+)(.*)$", re.I)
RESULT = re.compile(r"[ \t]*#\+RESULTS(?:\[[^\]\n]*\])?:[^\n]*(?:\n|$)", re.I)
OUTPUT = re.compile(r"[ \t]*:(?:[ \t][^\n]*)?(?:\n|$)")
LIMIT = 64 * 1024
RUNNER = '''import json, sys
# Isolated Python (-I/-E) ignores PYTHONIOENCODING and PYTHONUTF8.
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
data = json.loads(sys.stdin.read())
sys.argv = [data["filename"]]
namespace = {"__name__": "__main__", "__file__": data["filename"]}
exec(compile("\\n" * data["line"] + data["code"], data["filename"], "exec"), namespace)
'''


@dataclass
class SourceBlock:
    start: int
    end: int
    line: int
    header: str
    body: str
    indent: str


def source_block(text, point, todo_states=()):
    """Locate matched source delimiters, excluding literals and Org comments."""
    stack, offset = [], 0
    comments, _ = comment_ranges(text, todo_states)
    for row, raw in enumerate(text.splitlines(keepends=True)):
        line = raw.rstrip('\n')
        match = DELIMITER.fullmatch(line)
        if match:
            action, kind = match[1].lower(), (match[2] or ':').lower()
            if stack and stack[-1][0] in LITERAL and (action != 'end' or kind != stack[-1][0]):
                offset += len(raw)
                continue
            if action == 'begin':
                stack.append((kind, offset, row, line, offset + len(raw)))
            elif stack and kind == stack[-1][0]:
                name, start, first, opening, body_start = stack.pop()
                end = offset + len(line)
                if name == 'src' and start <= point <= end:
                    if any(a <= start < b for a, b in comments):
                        return None
                    return SourceBlock(start, end, first, opening, text[body_start:offset],
                                       re.match(r'[ \t]*', opening)[0])
        offset += len(raw)
    if any(kind == 'src' and start <= point for kind, start, *_ in stack):
        raise ValueError('The source block has no matching #+end_src.')
    return None


def check_headers(block):
    match = HEADER.fullmatch(block.header)
    if match is None or match[1].lower() != 'python':
        raise ValueError('This Babel runner supports Python source blocks.')
    # Header paths are literal: preserve Windows backslashes, including in quotes.
    lexer = shlex.shlex(match[2], posix=True)
    lexer.whitespace_split, lexer.commenters, lexer.escape = True, '', ''
    tokens = list(lexer)
    headers, key = {}, None
    for token in tokens:
        if token.startswith(':'):
            key = token.lower()
            if key in headers:
                raise ValueError('Duplicate Babel header: ' + key)
            headers[key] = []
        elif key is None:
            raise ValueError('Unsupported Babel argument: ' + token)
        else:
            headers[key].append(token)
    for key in headers:
        if key not in {':results', ':eval', ':exports', ':venv'}:
            raise ValueError('Unsupported Babel header: ' + key)
    results = headers.get(':results', ['output'])
    if not results or set(results) - {'output', 'replace'}:
        raise ValueError('This Babel runner supports :results output (replace).')
    evaluation = headers.get(':eval', ['yes'])
    if evaluation in (['no'], ['never']):
        raise ValueError('Execution disabled by :eval ' + evaluation[0] + '.')
    if evaluation != ['yes']:
        raise ValueError('Supported :eval values are yes, no and never.')
    if ':venv' in headers and (len(headers[':venv']) != 1 or not headers[':venv'][0] or '\0' in headers[':venv'][0]):
        raise ValueError(':venv requires one environment directory; quote paths containing spaces.')
    return headers


def venv_interpreter(value, directory):
    """Resolve an environment directory without following its Python symlink."""
    root = Path(value).expanduser()
    if not root.is_absolute():
        root = directory / root
    root = root.resolve()
    executable = root / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
    if not executable.is_file():
        raise ValueError('Virtual environment Python not found: ' + str(executable))
    return root, executable


def result_region(text, block):
    """Own only the adjacent results header and its fixed-width output lines."""
    start = block.end
    point = start
    while point < len(text) and text[point] == '\n':
        point += 1
        whitespace = re.match(r'[ \t]*(?=\n)', text[point:])
        if whitespace:
            point += whitespace.end()
    match = RESULT.match(text, point)
    if match is None:
        return start, start
    point = match.end()
    body_start = point
    while point < len(text):
        match = OUTPUT.match(text, point)
        if match is None:
            break
        point = match.end()
    if point == len(text) or not text[point:].split('\n', 1)[0].strip():
        return start, point
    if point == body_start:
        raise ValueError('Existing results must use colon-prefixed output lines.')
    return start, point


class Babel(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.jobs = {}
        self.last_output = ''
        self.configure()

    def configure(self, *, python=None, timeout=30):
        """Set a Python executable/argument list and execution timeout in seconds."""
        if isinstance(python, (str, os.PathLike)):
            python = [os.fspath(python)]
        elif python is not None:
            python = list(python)
        if python is not None and (not python or any(not isinstance(p, str) or not p or '\0' in p for p in python)):
            raise ValueError('python must be a nonempty executable path or argument list')
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 86400:
            raise ValueError('timeout must be between 0 and 86400 seconds')
        self.python = [os.path.expanduser(p) for p in python] if python is not None else None
        self.timeout = timeout

    def snapshot(self):
        return {'python': self.python[:] if self.python is not None else None, 'timeout': self.timeout}

    def _command(self):
        if self.python is not None:
            return self.python[:]
        if not getattr(sys, 'frozen', False):
            return [sys.executable]
        for executable in (('python', 'python3', 'py') if os.name == 'nt' else ('python3', 'python')):
            path = shutil.which(executable)
            if path:
                return [path, '-3'] if executable == 'py' else [path]
        raise ValueError('Python was not found. Configure app.babel.configure(python=...).')

    def execute_current(self, *, quiet=False):
        """Run the current Python block; True means the source context was handled."""
        app, editor = self.app, self.app.editor
        if app.current_editor is not editor or editor.editor_language != 'org' or editor.isReadOnly():
            if not quiet:
                app.message('Focus an editable Org source block first.')
            return False
        source = Text(editor)
        try:
            block = source_block(source.value, source.position, app.parser.todo_states)
            if block is None:
                if not quiet:
                    app.message('No Python source block at point.')
                return False
            headers = check_headers(block)
            start, end = result_region(source.value, block)
            document = app.buffers.current.document
            directory = document.path.parent if document.path else app.file_start_directory()
            environment = None
            if ':venv' in headers:
                environment, executable = venv_interpreter(headers[':venv'][0], directory)
                command = [str(executable)]
            else:
                command = self._command()
        except (ValueError, TypeError, OSError) as error:
            app.message(str(error))
            return True
        buffer = app.buffers.current
        if buffer in self.jobs:
            app.message('Python is already running in this buffer. Cancel it before running again.')
            return True
        job = _Run(self, buffer, block, source.value[start:end], command, environment)
        self.jobs[buffer] = job
        job.start()
        app.message('Running Python block…')
        return True

    def cancel(self, buffer=None):
        """Cancel execution in the current buffer without inserting partial results."""
        job = self.jobs.get(buffer or self.app.buffers.current)
        if job:
            job.cancel()
            self.app.message('Python execution canceled.')

    def stop(self):
        for job in list(self.jobs.values()):
            job.cancel()
            job.process.waitForFinished(1000)


class _Run(QObject):
    def __init__(self, manager, buffer, block, old_results, command, environment=None):
        super().__init__(manager)
        self.manager, self.buffer, self.block = manager, buffer, block
        self.editor, self.document = buffer.editor, buffer.document
        self.todo_states = manager.app.parser.todo_states[:]
        self.original = Text(self.editor).value[block.start:block.end]
        self.old_results = old_results
        index = text_index(self.editor)
        self.anchor = QTextCursor(self.editor.document())
        self.anchor.setPosition(index.utf16(block.start))
        self.anchor.setPosition(index.utf16(block.end), QTextCursor.MoveMode.KeepAnchor)
        self.data, self.reason, self.canceled, self.done = bytearray(), '', False, False
        self.command = command
        directory = self.document.path.parent if self.document.path else manager.app.file_start_directory()
        self.filename = str(self.document.path or directory / 'Untitled.org')
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(directory))
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONIOENCODING', 'utf-8')
        env.insert('PYTHONUTF8', '1')
        if environment is not None:
            env.insert('VIRTUAL_ENV', str(environment))
            env.insert('PATH', str(Path(command[0]).parent) + os.pathsep + env.value('PATH'))
            env.remove('PYTHONHOME')
        self.process.setProcessEnvironment(env)
        self.process.started.connect(self._started)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(max(1, round(manager.timeout * 1000)))
        self.timer.timeout.connect(lambda: self._abort('Python execution timed out.'))

    def start(self):
        self.timer.start()
        self.process.start(self.command[0], self.command[1:] + ['-u', '-c', RUNNER])

    def _started(self):
        if self.canceled:
            self.process.kill()
            return
        code = textwrap.dedent(self.block.body)
        # Org escapes structural-looking source lines with a leading comma.
        code = re.sub(r'^(\s*),(?=\*|#\+|,\*|,#\+)', r'\1', code, flags=re.M)
        payload = json.dumps({'filename': self.filename, 'line': self.block.line + 1, 'code': code})
        self.process.write(payload.encode('utf-8'))
        self.process.closeWriteChannel()

    def _read(self):
        data = bytes(self.process.readAllStandardOutput())
        remaining = LIMIT - len(self.data)
        self.data.extend(data[:remaining])
        if len(data) > remaining and not self.reason:
            self._abort('Output exceeded 64 KiB; Python execution stopped.')

    def _abort(self, reason):
        self.reason = reason
        self.process.kill()

    def cancel(self):
        self.canceled = True
        self.timer.stop()
        self.process.kill()

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.reason = 'Unable to start Python: ' + self.process.errorString()
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code, status):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self._read()
        output = self.data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')
        if self.reason:
            output += ('\n' if output and not output.endswith('\n') else '') + self.reason + '\n'
        elif code != 0 and not output:
            output = f'Python exited with code {code}.\n'
        elif status != QProcess.ExitStatus.NormalExit and not output:
            output = 'Python terminated unexpectedly.\n'
        manager, app = self.manager, self.manager.app
        manager.last_output = output
        manager.jobs.pop(self.buffer, None)
        if not self.canceled and self.buffer in app.buffers.items and isValid(self.editor) and self.buffer.document is self.document:
            source = Text(self.editor)
            index = text_index(self.editor)
            start, end = index.characters(self.anchor.selectionStart()), index.characters(self.anchor.selectionEnd())
            if (source.value[start:end] != self.original or self.editor.isReadOnly()
                    or self.editor.editor_language != 'org'):
                app.message('Python block changed; results were not inserted. Output: app.babel.last_output')
            else:
                try:
                    block = source_block(source.value, start, self.todo_states)
                    if block is None:
                        raise ValueError('Python block is no longer executable.')
                    a, b = result_region(source.value, block)
                    if source.value[a:b] != self.old_results:
                        raise ValueError('Results changed while Python was running.')
                    lines = output.splitlines() or ['']
                    result = '\n\n' + block.indent + '#+RESULTS:\n'
                    result += '\n'.join(block.indent + ':' + (' ' + line if line else '') for line in lines) + '\n'
                    replace_edits(self.editor, [(a, b, result)])
                    app.message('Python block finished.' if code == 0 and status == QProcess.ExitStatus.NormalExit and not self.reason else 'Python block failed; see its results.')
                except ValueError as error:
                    app.message(str(error) + ' Output: app.babel.last_output')
        self.deleteLater()
