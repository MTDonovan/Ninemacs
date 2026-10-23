"""Real keyboard macros through normal text fields, prefixes and modal dialogs."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QInputMethodEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit, QVBoxLayout

from ninemacs.app import Ninemacs, Palette
from ninemacs.editing import Text


class MacroTests(unittest.TestCase):
    def _formatMessage(self, msg, standardMsg):
        # Keep diagnostics on content/focus failures too, not only timeouts.
        # A stopped macro and a successfully completed one both have playing=False.
        if hasattr(self, "app"):
            standardMsg += "\n" + self.app.macros.diagnostic()
        return super()._formatMessage(msg, standardMsg)

    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Ninemacs(Path(self.temp.name).resolve() / "config")
        self.errors = []
        self.app.error = lambda title, detail: self.errors.append((title, detail))
        self.app.show(); self.app.activateWindow()
        self.app.set_buffer(""); self.app.set_mode("source")
        self.editor = self.app.editor
        self.editor.setFocus(); self.qt.processEvents()

    def tearDown(self):
        self.app.macros.cancel(message=None)
        if self.app.editing.search:
            self.app.editing.search.finish(cancel=True)
        for dialog in self.app.findChildren(QDialog):
            dialog.hide()
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    def key(self, key, modifiers=Qt.NoModifier, widget=None, text=None):
        if widget is None:
            # Native window activation after a modal closes is asynchronous.
            # Wait for real focus; never inject into a guessed fallback widget.
            for _ in range(400):
                widget = self.qt.focusWidget()
                if widget is not None:
                    break
                QTest.qWait(5)
        self.assertIsNotNone(widget, "No focused field for keyboard input")
        if text is None:
            QTest.keyClick(widget, key, modifiers)
        else:
            self.qt.sendEvent(widget, QKeyEvent(QEvent.KeyPress, key, modifiers, text))
            self.qt.sendEvent(widget, QKeyEvent(QEvent.KeyRelease, key, modifiers, text))
        self.qt.processEvents()

    def prefix(self, key, modifiers=Qt.NoModifier, text=None):
        self.key(Qt.Key_X, Qt.ControlModifier)
        self.key(key, modifiers, text=text)

    def wait(self, outcome="completed"):
        for _ in range(300):
            if not self.app.macros.playing:
                break
            QTest.qWait(5)
        self.assertFalse(self.app.macros.playing, "Macro did not finish")
        self.assertEqual(self.app.macros.outcome, outcome)
        self.assertFalse(self.errors, self.errors)

    def test_interrupted_playback_reports_reason_instead_of_success(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "ab"); self.key(Qt.Key_F4)
        self.app.macros.play()
        self.qt.sendEvent(self.editor, QKeyEvent(QEvent.KeyPress, Qt.Key_G, Qt.ControlModifier))
        self.assertFalse(self.app.macros.playing)
        self.assertEqual(self.app.macros.outcome, "canceled")
        self.assertIn("live key Ctrl+G", self.app.macros.diagnostic())
        with self.assertRaisesRegex(AssertionError, "live key Ctrl\\+G"):
            self.wait()
        self.app.macros.play(); self.wait()
        self.assertEqual(self.app.macros.outcome, "completed")
        self.assertIsNone(self.app.macros.stop_reason)

    def test_application_deactivation_is_identified_in_failure_diagnostics(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "ab"); self.key(Qt.Key_F4)
        self.app.macros.play()
        self.qt.sendEvent(self.qt, QEvent(QEvent.ApplicationDeactivate))
        self.wait("canceled")
        detail = self.app.macros.diagnostic()
        self.assertIn("application deactivated", detail)
        self.assertIn("platform " + self.qt.platformName(), detail)

    def test_empty_input_method_resets_preserve_replay_motion_and_grouped_undo(self):
        self.app.set_buffer("one\ntwo\n")
        self.key(Qt.Key_F3)
        self.key(Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.editor, "# ")
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.key(Qt.Key_F4)
        before = self.editor.toPlainText()
        recorded = self.app.macros.last
        original = QApplication.sendEvent
        resets = []

        def reset(widget):
            # Both plain reset notifications and preedit-cursor resets can be
            # generated by an input context without any user text or edit.
            attributes = ([QInputMethodEvent.Attribute(QInputMethodEvent.Cursor, 0, 0, None)]
                          if resets else [])
            source = Text(widget)
            state = (source.value, source.anchor, source.position)
            original(widget, QInputMethodEvent("", attributes))
            resets.append(state)
            self.assertEqual((source.value, source.anchor, source.position), state)
            self.assertTrue(self.app.macros.playing)

        def dispatch(widget, event):
            if event.type() in (QEvent.KeyPress, QEvent.KeyRelease):
                reset(widget)
                result = original(widget, event)
                reset(widget)
                return result
            return original(widget, event)

        with patch.object(QApplication, "sendEvent", staticmethod(dispatch)):
            self.app.macros.play()
            # Also exercise a reset queued before the first recorded key.
            reset(self.editor)
            self.wait()
        self.assertGreater(len(resets), 8)
        self.assertEqual(self.editor.toPlainText(), "# one\n# two\n")
        self.assertEqual(self.app.macros.last, recorded)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), before)

    def test_empty_input_method_resets_are_not_recorded_or_region_edits(self):
        self.app.set_buffer("some text")
        Text(self.editor).select(7, 2)
        self.key(Qt.Key_F3)
        for event in (QInputMethodEvent(), QInputMethodEvent("", [
                QInputMethodEvent.Attribute(QInputMethodEvent.Cursor, 0, 0, None)])):
            self.qt.sendEvent(self.editor, event)
            self.assertEqual(self.app.macros.pending, [])
            self.assertEqual(self.editor.toPlainText(), "some text")
            self.assertEqual((Text(self.editor).anchor, Text(self.editor).position), (7, 2))
        self.key(Qt.Key_F4)

    def test_live_input_method_text_composition_deletion_and_selection_still_interrupt(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "ab"); self.key(Qt.Key_F4)
        recorded = self.app.macros.last
        commit = QInputMethodEvent(); commit.setCommitString("漢字")
        deletion = QInputMethodEvent(); deletion.setCommitString("", -1, 1)
        preedit = QInputMethodEvent("ni", [])
        selection = QInputMethodEvent("", [
            QInputMethodEvent.Attribute(QInputMethodEvent.Selection, 0, 2, None)])
        for label, event, expected in (("commit", commit, "seed漢字"),
                                       ("deletion", deletion, "see"),
                                       ("preedit", preedit, "seed"),
                                       ("selection", selection, "seed")):
            with self.subTest(label=label):
                self.app.set_buffer("seed")
                Text(self.editor).select(4, 4)
                self.app.macros.play()
                self.qt.sendEvent(self.editor, event)
                self.wait("canceled")
                self.assertIn("input method", self.app.macros.stop_reason)
                self.assertEqual(self.app.macros.last, recorded)
                self.assertEqual(self.editor.toPlainText(), expected)
                if label == "preedit":
                    self.assertEqual(self.editor.textCursor().block().layout().preeditAreaText(), "ni")
                elif label == "selection":
                    self.assertEqual(Text(self.editor).selection, (0, 2))
                self.qt.sendEvent(self.editor, QInputMethodEvent())

    def palette(self, name):
        errors = []
        def choose():
            dialog = self.qt.activeModalWidget()
            try:
                assert isinstance(dialog, Palette)
                QTest.keyClicks(dialog.query, name)
                QTest.keyClick(dialog.query, Qt.Key_Return)
            except Exception as error:
                errors.append(str(error))
                if dialog:
                    dialog.reject()
        QTimer.singleShot(0, choose)
        self.key(Qt.Key_X, Qt.AltModifier)
        self.qt.processEvents()
        self.assertFalse(errors, errors)

    def test_f3_f4_records_motion_text_and_replays_in_one_undo_step(self):
        self.app.set_buffer("one\ntwo\n")
        self.key(Qt.Key_F3)
        self.assertTrue(self.app.macros.recording)
        self.assertEqual(self.app.macro_status.text(), "REC")
        self.key(Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.editor, "# ")
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "# one\ntwo\n")
        recorded = self.app.macros.last
        self.assertEqual(len(recorded), 4)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "# one\n# two\n")
        self.assertEqual(self.app.macros.last, recorded)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "# one\ntwo\n")
        self.assertFalse(self.app.macro_status.isVisible())

    def test_reused_native_event_is_recorded_on_every_delivery(self):
        press = QKeyEvent(QEvent.KeyPress, Qt.Key_X, Qt.NoModifier, "x")
        release = QKeyEvent(QEvent.KeyRelease, Qt.Key_X, Qt.NoModifier, "x")
        self.key(Qt.Key_F3)
        for _ in range(3):
            self.qt.sendEvent(self.editor, press)
            self.qt.sendEvent(self.editor, release)
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "xxx")
        self.assertEqual(len(self.app.macros.last), 3)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "xxxxxx")

    def test_yielding_command_finishes_before_next_key_and_macro_completion(self):
        observations = []
        def yielding(widget):
            QTest.qWait(25)
            observations.append(self.app.macros.playing)
            Text(widget).replace(*Text(widget).selection, "A")
        self.app.editing.keymap["X"] = yielding
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "xy"); self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "Ay")
        self.app.set_buffer("")
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "Ay")
        self.assertEqual(observations, [False, True])
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "")

    def test_delivered_text_keys_are_recorded_during_a_global_focus_gap(self):
        self.key(Qt.Key_F3)
        self.editor.clearFocus()
        self.assertIsNone(self.qt.focusWidget())
        for char in "x y":
            code = Qt.Key_Space if char == " " else ord(char.upper())
            self.qt.sendEvent(self.editor, QKeyEvent(QEvent.KeyPress, code, Qt.NoModifier, char))
            self.qt.sendEvent(self.editor, QKeyEvent(QEvent.KeyRelease, code, Qt.NoModifier, char))
        self.editor.setFocus()
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "x y")
        self.assertEqual(len(self.app.macros.last), 3)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "x yx y")

    def test_yielding_callback_failure_stops_before_later_keys(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "xy"); self.key(Qt.Key_F4)
        self.app.set_buffer("")
        def fail(widget):
            QTest.qWait(25)
            raise ValueError("yielding callback failure")
        self.app.editing.keymap["X"] = fail
        self.key(Qt.Key_F4)
        for _ in range(300):
            if not self.app.macros.playing:
                break
            QTest.qWait(5)
        self.assertFalse(self.app.macros.playing)
        self.assertEqual(self.editor.toPlainText(), "")
        self.assertEqual(len(self.errors), 1)
        self.assertIn("yielding callback failure", self.errors[0][1])

    def test_cancel_during_an_inflight_callback_keeps_its_edit_in_one_undo(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "xy"); self.key(Qt.Key_F4)
        def yielding(widget):
            QTimer.singleShot(0, lambda: self.key(Qt.Key_G, Qt.ControlModifier))
            QTest.qWait(25)
            Text(widget).replace(*Text(widget).selection, "A")
        self.app.editing.keymap["X"] = yielding
        self.app.macros.play()
        self.wait("canceled")
        self.assertEqual(self.editor.toPlainText(), "xyA")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "xy")

    def test_cancel_before_native_delivery_does_not_insert_a_stale_macro_key(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "xy"); self.key(Qt.Key_F4)
        original = QApplication.sendEvent
        def cancel_before_delivery(widget, event):
            if self.app.macros.playing and event.type() == QEvent.KeyPress:
                self.app.macros.cancel()
            return original(widget, event)
        with patch.object(QApplication, "sendEvent", staticmethod(cancel_before_delivery)):
            self.app.macros.play()
            self.wait("canceled")
        self.assertEqual(self.editor.toPlainText(), "xy")

    def test_nested_modal_replay_preserves_slow_field_command_order(self):
        dialogs = []
        def yielding(widget):
            QTest.qWait(25)
            Text(widget).replace(*Text(widget).selection, "A")
        self.app.editing.keymap["X"] = yielding
        @self.app.command("macro-test-dialog", title="Macro test dialog")
        def open_dialog(app):
            dialog = QDialog(app)
            field = QLineEdit()
            QVBoxLayout(dialog).addWidget(field)
            field.returnPressed.connect(dialog.accept)
            dialogs.append((dialog, field))
            field.setFocus()
            if dialog.exec() == QDialog.Accepted:
                Text(app.editor).replace(*Text(app.editor).selection, field.text())
            app.activateWindow()
            app.editor.setFocus()
        self.app.bind("F6", "macro-test-dialog")
        def fill():
            field = dialogs[-1][1]
            QTest.keyClicks(field, "xy")
            QTest.keyClick(field, Qt.Key_Return)
        self.key(Qt.Key_F3)
        QTimer.singleShot(0, fill)
        self.key(Qt.Key_F6)
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "Ay")
        self.app.set_buffer("")
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "Ay")
        self.assertEqual(len(dialogs), 2)

    def test_shifted_parenthesis_controls_end_and_call_and_repeat_e(self):
        self.prefix(Qt.Key_9, Qt.ShiftModifier, "(")
        QTest.keyClicks(self.editor, "xy")
        self.prefix(Qt.Key_0, Qt.ShiftModifier, ")")
        self.assertEqual(len(self.app.macros.last), 2)
        self.prefix(Qt.Key_E); self.wait()
        self.key(Qt.Key_E); self.wait()
        self.assertEqual(self.editor.toPlainText(), "xyxyxy")
        QTest.keyClicks(self.editor, "!")
        self.key(Qt.Key_E)
        self.assertEqual(self.editor.toPlainText(), "xyxyxy!e")
        self.prefix(Qt.Key_ParenLeft, text="(")
        QTest.keyClicks(self.editor, "z")
        self.prefix(Qt.Key_E); self.wait()
        self.assertTrue(self.editor.toPlainText().endswith("zz"))
        self.assertEqual(len(self.app.macros.last), 1)

    def test_cancel_recording_preserves_previous_macro_and_cancel_playback_keeps_partial_undoable(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "good"); self.key(Qt.Key_F4)
        original = self.app.macros.last
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "bad"); self.key(Qt.Key_G, Qt.ControlModifier)
        self.assertFalse(self.app.macros.recording)
        self.assertEqual(self.app.macros.last, original)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "goodbadgood")
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "x" * 100); self.key(Qt.Key_F4)
        before = self.editor.toPlainText()
        self.app.macros.play()
        def cancel_after_first_edit():
            if len(self.editor.toPlainText()) > len(before):
                self.key(Qt.Key_G, Qt.ControlModifier)
            elif self.app.macros.playing:
                QTimer.singleShot(1, cancel_after_first_edit)
        QTimer.singleShot(0, cancel_after_first_edit)
        self.wait("canceled")
        self.assertGreater(len(self.editor.toPlainText()) - len(before), 0)
        self.assertLess(len(self.editor.toPlainText()) - len(before), 100)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), before)

    def test_macro_works_in_dialog_multiline_and_single_line_fields(self):
        dialog = QDialog(self.app)
        layout = QVBoxLayout(dialog)
        code, single = QPlainTextEdit(), QLineEdit()
        layout.addWidget(code); layout.addWidget(single)
        dialog.show(); dialog.activateWindow(); code.setFocus(); self.qt.processEvents()
        self.key(Qt.Key_F3); QTest.keyClicks(code, "abc"); self.key(Qt.Key_F4)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(code.toPlainText(), "abcabc")
        single.setFocus(); self.qt.processEvents()
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(single.text(), "abc")
        self.assertEqual(self.editor.toPlainText(), "")

    def test_clipboard_region_replacement_and_unicode_input_method(self):
        self.qt.clipboard().setText("café 🐈")
        self.key(Qt.Key_F3); self.key(Qt.Key_Y, Qt.ControlModifier); self.key(Qt.Key_F4)
        Text(self.editor).select(0, len(self.editor.toPlainText()))
        self.app.editing.marks[self.editor] = True
        self.qt.clipboard().setText("mañana")
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "mañana")
        self.assertNotIn(self.editor, self.app.editing.marks)
        self.key(Qt.Key_F3)
        event = QInputMethodEvent(); event.setCommitString(" 漢字 🐈")
        self.qt.sendEvent(self.editor, event)
        self.key(Qt.Key_F4)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "mañana 漢字 🐈 漢字 🐈")

    def test_org_prefix_commands_are_recorded_without_macro_control_prefixes(self):
        self.app.set_buffer("- [ ] One\n- [ ] Two\n")
        self.key(Qt.Key_F3)
        self.key(Qt.Key_C, Qt.ControlModifier); self.key(Qt.Key_C, Qt.ControlModifier)
        self.key(Qt.Key_N, Qt.ControlModifier)
        self.key(Qt.Key_F4)
        self.assertEqual(len(self.app.macros.last), 3)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "- [X] One\n- [X] Two\n")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "- [X] One\n- [ ] Two\n")

    def test_palette_recorded_command_replays_through_its_modal_query(self):
        self.app.command("insert-marker", title="Insert marker")(lambda app: Text(app.editor).replace(*Text(app.editor).selection, "@"))
        self.key(Qt.Key_F3)
        self.palette("insert-marker")
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "@")
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "@@")
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "z")
        self.palette("kmacro-end-macro")
        self.assertFalse(self.app.macros.recording)
        self.assertEqual(len(self.app.macros.last), 1)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "@@zz")

    def test_recording_waits_for_delayed_native_focus_without_a_fallback(self):
        self.editor.clearFocus()
        self.assertIsNone(self.qt.focusWidget())
        QTimer.singleShot(25, self.editor.setFocus)
        self.key(Qt.Key_F3)
        self.assertIs(self.qt.focusWidget(), self.editor)
        self.assertTrue(self.app.macros.recording)
        QTest.keyClicks(self.editor, "z")
        self.key(Qt.Key_F4)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "zz")

    def test_palette_preserves_nonmacro_command_origin_and_returns_focus(self):
        focused = []
        self.app.command("capture-focus", title="Capture focus")(lambda app: focused.append(
            (app.editing.command_widget, self.editor.window().focusWidget())))
        accept = Palette.accept
        def close_with_native_focus_gap(palette):
            accept(palette)
            self.editor.clearFocus()
        with patch.object(Palette, "accept", close_with_native_focus_gap):
            self.palette("capture-focus")
        self.assertEqual(focused, [(self.editor, self.editor)])
        self.assertFalse(self.app.macros.recording or self.app.macros.playing)
        self.key(Qt.Key_F3)
        QTest.keyClicks(self.editor, "z")
        self.key(Qt.Key_F4)
        self.assertEqual(self.editor.toPlainText(), "z")

    def test_find_file_and_new_buffer_focus_follow_replayed_keys(self):
        path = Path(self.temp.name).resolve() / "notes.org"
        path.write_text("body", encoding="utf-8")
        self.app.set_buffer("source")
        origin = self.app.buffers.current
        self.key(Qt.Key_F3)
        self.prefix(Qt.Key_F, Qt.ControlModifier)
        field = self.app.file_finder.input
        self.key(Qt.Key_A, Qt.ControlModifier, field)
        self.key(Qt.Key_K, Qt.ControlModifier, field)
        QTest.keyClicks(field, str(path)); self.key(Qt.Key_Return, widget=field)
        QTest.keyClicks(self.app.editor, "@")
        self.key(Qt.Key_F4)
        opened = self.app.buffers.current
        self.assertEqual(opened.editor.toPlainText(), "@body")
        opened.document.saved_text = opened.editor.toPlainText()
        self.app.buffers.close(opened)
        self.assertIs(self.app.buffers.current, origin)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.app.editor.toPlainText(), "@body")
        self.assertEqual(origin.editor.toPlainText(), "source")

    def test_failed_search_stops_before_following_edit(self):
        self.app.set_buffer("target here")
        self.key(Qt.Key_F3); self.key(Qt.Key_S, Qt.ControlModifier)
        QTest.keyClicks(self.app.editing.search.query, "target")
        self.key(Qt.Key_Return)
        QTest.keyClicks(self.editor, "!"); self.key(Qt.Key_F4)
        self.app.set_buffer("no match")
        self.key(Qt.Key_F4); self.wait("canceled")
        self.assertEqual(self.editor.toPlainText(), "no match")

    def test_counter_and_custom_binding_precedence(self):
        self.key(Qt.Key_F3); self.key(Qt.Key_F3); self.key(Qt.Key_F4)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "01")
        self.key(Qt.Key_F3); self.key(Qt.Key_G, Qt.ControlModifier)
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "012")
        self.app.command("custom-f3", title="Custom F3")(lambda app: Text(app.editor).replace(*Text(app.editor).selection, "X"))
        self.app.bind("F3", "custom-f3")
        self.app.macros.start()
        self.key(Qt.Key_F3); self.key(Qt.Key_F4)
        self.assertEqual(len(self.app.macros.last), 1)
        self.key(Qt.Key_F4); self.wait()
        self.assertTrue(self.editor.toPlainText().endswith("XX"))

    def test_replay_uses_current_keymap_and_stops_on_callback_failure(self):
        self.key(Qt.Key_F3); QTest.keyClicks(self.editor, "xz"); self.key(Qt.Key_F4)
        self.app.editing.keymap["X"] = lambda widget: Text(widget).replace(*Text(widget).selection, "mapped")
        self.key(Qt.Key_F4); self.wait()
        self.assertEqual(self.editor.toPlainText(), "xzmappedz")
        before = self.editor.toPlainText()
        def fail(widget):
            raise ValueError("test callback failure")
        self.app.editing.keymap["X"] = fail
        self.key(Qt.Key_F4)
        for _ in range(100):
            if not self.app.macros.playing:
                break
            QTest.qWait(5)
        self.assertFalse(self.app.macros.playing)
        self.assertEqual(self.editor.toPlainText(), before)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("test callback failure", self.errors[0][1])

    def test_recorded_ctrl_tab_release_switches_buffers_before_following_text(self):
        self.app.set_buffer("first")
        first = self.app.buffers.current
        self.app.new_document(); self.app.set_buffer("second")
        second = self.app.buffers.current
        self.key(Qt.Key_F3)
        self.key(Qt.Key_Tab, Qt.ControlModifier)
        self.assertIs(self.app.buffers.current, first)
        QTest.keyClicks(self.app.editor, "@")
        self.key(Qt.Key_F4)
        self.key(Qt.Key_F4); self.wait()
        self.assertIs(self.app.buffers.current, second)
        self.assertTrue(first.editor.toPlainText().startswith("@"))
        self.assertTrue(second.editor.toPlainText().startswith("@"))


if __name__ == "__main__":
    unittest.main()
