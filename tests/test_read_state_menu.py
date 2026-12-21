"""Read lets you pick a heading's TODO state from a menu."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QUrl
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication

from tests.test_read_rendering_speed import AppCase

TEXT = "#+TODO: TODO NEXT | DONE CANCELLED\n* TODO First\nBody\n* Plain\nText\n"


class ReadStateMenuTests(AppCase):
    def actions(self, line):
        return {action.text(): action for action in self.app.state_menu(line).actions() if action.text()}

    def test_menu_lists_every_state_and_marks_the_current_one(self):
        self.load(TEXT)
        actions = self.actions(1)
        self.assertEqual(list(actions), ["TODO", "NEXT", "DONE", "CANCELLED", "No state"])
        self.assertEqual([name for name, action in actions.items() if action.isChecked()], ["TODO"])
        self.assertIsNone(self.app.state_menu(2))  # not a heading line

    def test_choosing_states_never_loses_the_way_back(self):
        self.load(TEXT)
        self.actions(1)["No state"].trigger()
        self.assertIn("* First\n", self.app.editor.toPlainText())
        self.assertTrue(self.actions(1)["No state"].isChecked())
        self.actions(1)["NEXT"].trigger()
        self.assertIn("* NEXT First\n", self.app.editor.toPlainText())
        self.actions(3)["DONE"].trigger()
        self.assertIn("* DONE Plain\n", self.app.editor.toPlainText())

    def test_clicking_a_state_opens_the_menu_instead_of_cycling(self):
        self.load(TEXT)
        with patch.object(self.app.preview, "show_menu") as shown:
            self.app.handle_link(QUrl("ninemacs:todo:1"))
        shown.assert_called_once()
        self.assertEqual([a.text() for a in shown.call_args.args[0].actions() if a.text()][:2], ["TODO", "NEXT"])
        self.assertIn("* TODO First\n", self.app.editor.toPlainText())

    def test_right_clicking_a_heading_offers_its_states(self):
        self.load(TEXT)
        preview = self.app.preview
        position = preview.cursorRect(preview.document().find("Plain")).center()
        self.assertEqual(preview.heading_line_at(position), 3)
        self.assertIsNone(preview.heading_line_at(preview.cursorRect(preview.document().find("Body")).center()))
        shown = []
        def show(menu, _position):
            shown.append(menu)
            state = menu.actions()[0]
            self.assertEqual(state.text(), "State")
            next(a for a in state.menu().actions() if a.text() == "TODO").trigger()
        # A real right-click goes through the app's text-widget event filter.
        with patch.object(preview, "show_menu", show):
            QApplication.sendEvent(preview.viewport(), QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, position, preview.viewport().mapToGlobal(position)))
        self.assertEqual(len(shown), 1)
        self.assertIn("* TODO Plain\n", self.app.editor.toPlainText())


if __name__ == "__main__":
    unittest.main()
