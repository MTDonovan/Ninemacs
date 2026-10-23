"""Native dialog teardown must not leave dead receivers in shared editing."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from shiboken6 import isValid

from ninemacs.app import Ninemacs


class DialogLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve())
        self.app.show()
        self.app.activateWindow()
        self.app.editor.setFocus()
        self.qt.processEvents()
        self.errors = []
        self.hook = patch.object(sys, "excepthook", self.capture_error)
        self.hook.start()

    def capture_error(self, kind, value, tb):
        self.errors.append("".join(traceback.format_exception(kind, value, tb)))

    def tearDown(self):
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.hook.stop()
        self.temp.cleanup()
        self.assertEqual(self.errors, [])

    def dismiss_about(self, close_prefix=False):
        buttons = []

        def dismiss():
            box = self.qt.activeModalWidget()
            if not isinstance(box, QMessageBox):
                self.errors.append("About message box was not active")
                self.qt.closeAllWindows()
                return
            button = box.buttons()[0]
            buttons.append(button)
            if close_prefix:
                QTest.keyClick(button, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(button, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            else:
                QTest.keyClick(button, Qt.Key.Key_Escape)

        # Exercise the real static QMessageBox helper: it owns and destroys
        # the native button as its nested event loop returns.
        QTimer.singleShot(20, dismiss)
        self.app.about()
        self.qt.processEvents()
        self.assertEqual(len(buttons), 1)
        self.assertFalse(isValid(buttons[0]))
        return buttons[0]

    def test_repeated_about_escape_and_close_prefix_leave_editing_usable(self):
        for close_prefix in (False, True, False):
            self.dismiss_about(close_prefix)
            self.assertIsNone(self.qt.activeModalWidget())
            self.assertTrue(self.app.isVisible())
            self.app.activateWindow()
            self.app.editor.setFocus()
            QTest.keyClicks(self.app.editor, "ok")
        self.assertEqual(self.app.editor.toPlainText(), "okokok")

    def test_late_events_and_ownership_checks_ignore_destroyed_about_button(self):
        button = self.dismiss_about()
        self.assertFalse(self.app.editing.owns(button))
        self.assertFalse(self.app.editing.eligible(button))
        # A retained Python wrapper can outlive its C++ button. Never pass a
        # late event onward to that deleted receiver, including non-key events.
        for kind in (QEvent.Type.Destroy, QEvent.Type.FocusOut, QEvent.Type.KeyRelease):
            event = QEvent(kind)
            self.assertTrue(self.app.editing.eventFilter(button, event))
            self.assertFalse(self.app.macros.filter_event(button, event))
            self.assertFalse(self.app.buffers.switcher.filter_event(button, event))
        live = QPushButton("Live", self.app)
        foreign = QPushButton("Foreign")
        try:
            self.assertTrue(self.app.editing.owns(live))
            self.assertTrue(self.app.editing.owns(self.app))
            self.assertFalse(self.app.editing.owns(foreign))
            self.assertFalse(self.app.editing.owns(None))
        finally:
            foreign.deleteLater()
