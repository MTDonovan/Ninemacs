"""Read folds headings with chevrons in the margin instead of arrows in the text."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ninemacs.read_patch import heading_line
from tests.test_read_rendering_speed import AppCase

TEXT = "* First\nBody one\nBody two\n* Second\n** Child\nText\n** Other\n* \n* Last\n"


class ReadChevronTests(AppCase):
    def setUp(self):
        super().setUp()
        self.app.resize(1200, 800)
        self.load(TEXT)
        self.chevrons = self.app.preview.chevrons

    def rows(self):
        return {line: centre for line, centre, _ in self.chevrons.rows()}

    def line(self, text):
        return self.app.editor.toPlainText().split("\n").index(text)

    def test_headings_have_no_arrow_characters(self):
        text = self.app.preview.toPlainText()
        self.assertNotIn("\u25be", text)
        self.assertNotIn("\u25b8", text)
        self.assertTrue(text.startswith("First"))

    def test_heading_rows_follow_the_document(self):
        self.assertTrue(self.chevrons.isVisible())
        lines = [heading_line(block) for block in self.app.preview.heading_blocks()]
        # The empty heading on line 7 keeps its own row.
        self.assertEqual(lines, [0, 3, 4, 6, 7, 8])
        # Rows are only kept for headings in view, in order.
        self.assertEqual(sorted(self.rows()), list(self.rows()))
        self.assertIn(0, self.rows())

    def test_folded_headings_say_what_is_hidden(self):
        self.app.toggle_fold(self.line("* Second"))
        self.app.toggle_fold(self.line("* First"))
        self.app.render_preview()
        text = self.app.preview.toPlainText()
        self.assertIn("Second  · 2 sections", text)
        self.assertIn("First  · 2 lines", text)
        self.assertNotIn("Child", text)

    def test_hovering_a_heading_shows_its_chevron_and_leaving_hides_it(self):
        preview = self.app.preview
        position = preview.cursorRect(preview.document().find("Second")).center()
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(preview.viewport().mapToGlobal(position)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(preview.viewport(), move)
        self.assertEqual(self.chevrons.hovered, 3)
        QApplication.sendEvent(preview.viewport(), QEvent(QEvent.Type.Leave))
        self.assertIsNone(self.chevrons.hovered)

    def test_clicking_a_chevron_folds_and_unfolds(self):
        centre = self.rows()[3]
        point = QPoint(self.chevrons.width() - 14, round(centre))
        QTest.mouseClick(self.chevrons, Qt.MouseButton.LeftButton, pos=point)
        self.app.render_preview()
        self.assertIn(3, self.app.folded)
        self.assertNotIn("Child", self.app.preview.toPlainText())
        QTest.mouseClick(self.chevrons, Qt.MouseButton.LeftButton, pos=QPoint(point.x(), round(self.rows()[3])))
        self.app.render_preview()
        self.assertNotIn(3, self.app.folded)
        self.assertIn("Child", self.app.preview.toPlainText())

    def test_python_files_have_no_chevrons(self):
        path = self.root / "script.py"
        path.write_text("print('hi')\n", encoding="utf-8")
        self.app.open_document(path)
        self.app.render_preview()
        self.events()
        self.assertFalse(self.chevrons.isVisible())


if __name__ == "__main__":
    unittest.main()
