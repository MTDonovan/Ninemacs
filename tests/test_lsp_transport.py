"""Real stdio framing, server-to-client requests, timeouts and cancellation."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import sys
import tempfile
import time
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QProcess, QSignalBlocker, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.lsp_client import LspClient


SERVER = r'''
import json, sys, time, subprocess
from pathlib import Path
source = ''
configuration = None
child = None
def send(value, fragment=False):
    data=json.dumps(value,ensure_ascii=False).encode('utf-8')
    frame=('Content-Length: %d\r\n\r\n'%len(data)).encode()+data
    if fragment:
        for start in range(0,len(frame),7):
            sys.stdout.buffer.write(frame[start:start+7]);sys.stdout.buffer.flush()
    else:
        sys.stdout.buffer.write(frame);sys.stdout.buffer.flush()
while True:
    header={}
    while True:
        line=sys.stdin.buffer.readline()
        if not line:sys.exit(0)
        if line==b'\r\n':break
        key,value=line.split(b':',1);header[key.lower()]=value.strip()
    message=json.loads(sys.stdin.buffer.read(int(header[b'content-length'])))
    method=message.get('method')
    if method=='initialize':
        send({'jsonrpc':'2.0','id':message['id'],'result':{'capabilities':{'positionEncoding':'utf-16','completionProvider':{}}}},True)
        send({'jsonrpc':'2.0','id':900,'method':'workspace/configuration','params':{'items':[{'section':'demo'}]}})
    elif message.get('id')==900:
        configuration=message['result']
    elif method=='textDocument/didOpen':source=message['params']['textDocument']['text']
    elif method=='textDocument/didChange':source=message['params']['contentChanges'][0]['text']
    elif method=='echo':
        send({'jsonrpc':'2.0','id':message['id'],'result':{'text':source,'configuration':configuration}},True)
    elif method=='slow':
        time.sleep(.8)
        send({'jsonrpc':'2.0','id':message['id'],'result':'late'})
    elif method=='spawn-child':
        child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],cwd=message['params']['directory'])
        send({'jsonrpc':'2.0','id':message['id'],'result':child.pid})
    elif method=='hang':
        time.sleep(30)
    elif method=='shutdown':
        if child is not None:
            child.kill();child.wait()
        Path('shutdown-complete').write_text('children stopped',encoding='utf-8')
        send({'jsonrpc':'2.0','id':message['id'],'result':None})
    elif method=='exit':
        Path('exit-received').write_text('exit',encoding='utf-8')
        break
    elif method=='bad':
        sys.stdout.buffer.write(b'Broken header\r\n\r\n{}');sys.stdout.buffer.flush()
'''


class LspTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        script = self.root / 'fake_server.py'
        # Raw fixture string keeps escapes readable in this source file.
        script.write_text(SERVER.replace('\\\\r', '\\r').replace('\\\\n', '\\n'), encoding='utf-8')
        self.command = [sys.executable, '-I', '-S', '-u', str(script)]
        self.client = LspClient(None, self.command, self.root, {'demo': {'enabled': True}})

    def tearDown(self):
        self.client.stop(); self.client.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def wait(self, condition, timeout=5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.qt.processEvents()
            if condition():return
            QTest.qWait(5)
        self.fail(f'Timeout after {timeout}s: {self.diagnostic()}')

    def diagnostic(self):
        return (f'process={self.client.process.state().name}, pid={self.client.process.processId()}, '
                f'ready={self.client.ready}, pending={tuple(self.client.pending)}, '
                f'buffered={len(self.client.buffer)}, error={self.client.last_error!r}, '
                f'stderr={getattr(self.client, "log", "")!r}')

    def wait_ready(self):
        # Initialization has a 20-second client deadline after process startup;
        # a cold Windows interpreter/antivirus scan can exceed a 5-second RPC wait.
        self.wait(lambda: self.client.ready or bool(self.client.last_error)
                  or self.client.process.state() == QProcess.ProcessState.NotRunning, timeout=25)
        self.assertTrue(self.client.ready, self.diagnostic())

    def test_fragmented_unicode_frames_configuration_and_unsaved_document_sync(self):
        self.wait_ready()
        self.client.sync('file:///example.demo', 'demo', 'café 🐈')
        self.client.sync('file:///example.demo', 'demo', 'changed 🦊')
        results=[]
        self.client.request('echo', {}, lambda result,error:results.append((result,error)))
        self.wait(lambda: bool(results))
        self.assertIsNone(results[0][1])
        self.assertEqual(results[0][0], {'text':'changed 🦊','configuration':[{'enabled':True}]})
        self.assertEqual(self.client.documents['file:///example.demo'][0], 2)

    def test_timeout_and_cancel_discard_late_results_without_blocking_qt(self):
        self.wait_ready()
        replies=[]; ticks=[]
        QTimer.singleShot(20, lambda:ticks.append(True))
        self.client.request('slow', {}, lambda value,error:replies.append(error), timeout=.05)
        self.wait(lambda:bool(replies))
        self.assertTrue(ticks)
        self.assertIn('timed out', replies[0]['message'])
        canceled=[]
        identity=self.client.request('slow', {}, lambda *args:canceled.append(args))
        self.client.cancel(identity)
        QTest.qWait(1800)
        self.assertFalse(canceled)
        self.assertEqual(len(replies),1)

    def test_bad_frame_fails_pending_request_cleanly_and_stop_terminates_child(self):
        self.wait_ready()
        replies=[]
        self.client.request('bad', {}, lambda result,error:replies.append(error))
        self.wait(lambda:bool(replies))
        self.assertIn('Invalid',replies[0]['message'])
        self.client.stop()
        self.assertEqual(self.client.process.state(),QProcess.ProcessState.NotRunning)

    def test_stop_waits_for_shutdown_exit_and_interpreter_child_cleanup(self):
        self.wait_ready()
        directory = self.root / 'interpreter cwd'; directory.mkdir()
        replies = []
        self.client.request('spawn-child', {'directory': str(directory)}, lambda result, error: replies.append(result))
        self.wait(lambda: bool(replies))
        try:
            self.client.stop()
            self.assertEqual(self.client.process.state(), QProcess.ProcessState.NotRunning)
            self.assertTrue((self.root / 'shutdown-complete').exists())
            self.assertTrue((self.root / 'exit-received').exists())
            directory.rmdir()  # A live child's cwd prevents this on Windows.
            self.client.stop()
        finally:
            if not (self.root / 'shutdown-complete').exists():
                try: os.kill(replies[0], 15)
                except OSError: pass

    def test_stop_reaps_an_unresponsive_or_still_starting_server(self):
        self.client.stop()
        self.assertEqual(self.client.process.state(), QProcess.ProcessState.NotRunning)
        self.client = LspClient(None, self.command, self.root)
        self.wait_ready()
        self.client.request('hang', {}, lambda *_: None)
        started = time.monotonic()
        self.client.stop()
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(self.client.process.state(), QProcess.ProcessState.NotRunning)

    def test_stop_drives_shutdown_and_exit_without_ready_read_signal_delivery(self):
        self.wait_ready()
        # Blocking waits must drain replies explicitly; platform signal delivery
        # must not decide whether the server receives its final exit notification.
        with QSignalBlocker(self.client.process):
            self.client.stop()
        self.assertEqual(self.client.process.state(), QProcess.ProcessState.NotRunning)
        self.assertTrue((self.root / 'shutdown-complete').exists(), self.diagnostic())
        self.assertTrue((self.root / 'exit-received').exists(), self.diagnostic())

    def test_slow_cold_start_uses_initialization_budget_and_keeps_qt_responsive(self):
        self.client.stop()
        script = self.root / 'fake_server.py'
        script.write_text('import time; time.sleep(5.2)\n' + SERVER, encoding='utf-8')
        ticks = []
        QTimer.singleShot(20, lambda: ticks.append(True))
        self.client = LspClient(None, self.command, self.root)
        self.wait_ready()
        self.assertTrue(ticks)
        self.assertFalse(self.client.last_error)
