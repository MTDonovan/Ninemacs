"""Focused regression checks for source preservation and extensibility."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tree_sitter import Parser, Language
import tree_sitter_org

from ninemacs.core import Document
from ninemacs.parser import OrgParser
from ninemacs.app import Ninemacs, Palette
from ninemacs.render import Renderer


class FileTests(unittest.TestCase):
    def test_noop_save_preserves_bom_mixed_newlines_and_unknown_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.org"
            raw = b'\xef\xbb\xbf* Caf\xc3\xa9\r\n#+UNKNOWN: keep me\n:PROPERTIES:\r\n:ODD: \xf0\x9f\x90\x88\r\n:END:\r\n'
            path.write_bytes(raw)
            doc = Document()
            doc.load(path)
            doc.save()
            self.assertEqual(path.read_bytes(), raw)

    def test_edited_crlf_save_preserves_unknown_markup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.org"
            path.write_bytes(b'* Hello\r\n#+UNRECOGNIZED: retain\r\n')
            doc = Document()
            doc.load(path)
            doc.text = doc.text.replace("Hello", "Hello 🐈")
            doc.save()
            self.assertEqual(path.read_bytes(), '* Hello 🐈\r\n#+UNRECOGNIZED: retain\r\n'.encode())

    def test_external_disk_edit_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.org"
            path.write_text("* Original\n", encoding="utf-8")
            doc = Document()
            doc.load(path)
            path.write_text("* External change\n", encoding="utf-8")
            doc.text = "* Local change\n"
            with self.assertRaises(RuntimeError):
                doc.save()
            self.assertEqual(path.read_text(encoding="utf-8"), "* External change\n")


class ParserTests(unittest.TestCase):
    def test_incremental_unicode_edits_match_fresh_tree(self):
        parser = OrgParser()
        fresh = Parser(Language(tree_sitter_org.language()))
        for text in ["* Café 🐈\nBody *bold*\n", "* Café 🐈\nBody *bolder*\n", "* Cats 🐈‍⬛\n** TODO Tea\n- [ ] Buy\n", "* 🐈\n", "", "* Broken [[link\n"]:
            root = parser.parse(text)
            self.assertEqual(str(parser.tree.root_node), str(fresh.parse(text.encode()).root_node))
            self.assertEqual(root.text, text)
            for e in parser.elements:
                self.assertEqual(e.text, text[e.start:e.end])

    def test_escaped_headings_in_source_blocks_are_not_outline_headings(self):
        parser = OrgParser()
        parser.parse("* Real\n#+BEGIN_SRC org\n,* Fake\n- [ ] Fake task\n#+END_SRC\n** Child\n")
        self.assertEqual([h.attrs["title"] for h in parser.headings], ["Real", "Child"])
        self.assertFalse(any(e.kind == "checkbox" for e in parser.elements))

    def test_custom_todo_states(self):
        parser = OrgParser()
        parser.parse("#+TODO: NEXT(n) WAIT(w) | FINISHED(f)\n* NEXT Résumé\n")
        self.assertEqual(parser.todo_states, ["NEXT", "WAIT", "FINISHED"])
        self.assertEqual(parser.done_states, ["FINISHED"])
        self.assertEqual(parser.headings[0].attrs["title"], "Résumé")


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.window = Ninemacs(Path(self.temp.name).resolve())
        self.window.show()
        self.qt.processEvents()

    def tearDown(self):
        self.window.document.saved_text = self.window.document.text
        self.window.close()
        self.window.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def test_live_preview_edit_and_undo(self):
        w = self.window
        w.set_buffer("* Hello 🐈\nBody\n")
        w.document.saved_text = w.document.text
        w.editor.moveCursor(QTextCursor.MoveOperation.End)
        QTest.keyClicks(w.editor, "New paragraph")
        # Wait for the debounced render, rather than assuming a fixed Qt
        # scheduling delay while the full GUI suite is under load.
        for _ in range(20):
            if "New paragraph" in w.preview.toPlainText():
                break
            QTest.qWait(50)
        self.assertIn("New paragraph", w.preview.toPlainText())
        self.assertTrue(w.document.dirty)
        w.editor.undo()
        w.refresh_document()
        self.assertFalse(w.document.dirty)

    def test_checkbox_click_maps_to_source_and_is_undoable(self):
        w = self.window
        original = "* Tasks\n- [ ] Buy 🐈 food\n"
        w.set_buffer(original)
        w.handle_link(QUrl("orgmachine:check:1"))
        self.assertIn("- [X] Buy 🐈 food", w.editor.toPlainText())
        w.editor.undo()
        self.assertEqual(w.editor.toPlainText(), original)

    def test_todo_cycles_and_preserves_tags(self):
        w = self.window
        w.set_buffer("* TODO Café 🐈 :tag:\nText\n")
        w.cycle_todo(0)
        self.assertEqual(w.document.text, "* BLOCKED Café 🐈 :tag:\nText\n")
        with patch("ninemacs.planning.now", return_value=datetime(2026, 10, 25, 11, 12)):
            w.cycle_todo(0)
        self.assertEqual(w.document.text, "* DONE Café 🐈 :tag:\nCLOSED: [2026-10-25 Sun 11:12]\nText\n")
        w.cycle_todo(0)
        self.assertEqual(w.document.text, "* Café 🐈 :tag:\nText\n")

    def test_fold_hides_descendants_but_not_siblings(self):
        w = self.window
        w.set_buffer("* Parent\nBody\n** Child\nContent\n* Sibling\nLast")
        w.editor.goto_line(0)
        QTest.keyClick(w.editor, Qt.Key.Key_Tab)
        self.assertFalse(w.editor.document().findBlockByNumber(3).isVisible())
        self.assertTrue(w.editor.document().findBlockByNumber(4).isVisible())
        self.assertNotIn("Content", w.preview.toPlainText())
        w.unfold_all()
        self.assertTrue(w.editor.document().findBlockByNumber(3).isVisible())
        self.assertIn("Content", w.preview.toPlainText())

    def test_python_replaces_builtin_and_reload_does_not_duplicate_hooks(self):
        w = self.window
        config = Path(self.temp.name).resolve() / "init.py"
        config.write_text('@app.command("org-next-heading", replace=True)\ndef mine(app):\n    app.editor.insertPlainText("CUSTOM")\napp.bind("Ctrl+Alt+M", "org-next-heading")\napp.hooks.add("before-save", lambda app: app.message("Hook"))\napp.theme.set("org.heading", "#ff6600")\n', encoding="utf-8")
        w.reload_config()
        w.reload_config()
        self.assertEqual(len(w.hooks.items["before-save"]), 1)
        self.assertEqual(w.theme.get("org.heading"), "#ff6600")
        w.execute("org-next-heading")
        self.assertIn("CUSTOM", w.document.text)
        self.assertEqual(w.bindings["Ctrl+Alt+M"], "org-next-heading")
        palette = Palette(w)
        palette.query.setText("org-next-heading")
        self.assertEqual(palette.results.count(), 1)
        palette.deleteLater()

    def test_failed_config_restores_previous_registrations(self):
        w = self.window
        errors = []
        w.error = lambda title, details: errors.append(title)
        prior = w.commands.get("org-next-heading")
        (Path(self.temp.name).resolve() / "init.py").write_text('app.commands.register("bad", lambda app: None)\nraise ValueError("bad config")\n', encoding="utf-8")
        w.reload_config()
        self.assertTrue(errors)
        self.assertNotIn("bad", w.commands.items)
        self.assertIs(w.commands.get("org-next-heading"), prior)

    def test_renderer_replacement_and_unknown_markup(self):
        w = self.window
        w.set_buffer("* Example\n#+UNKNOWN: <tag> & data\n")
        w.renderers.register("heading", lambda e,r: "<h2>MY HEADING</h2>" + "".join(r.render(c) for c in e.children if c.line > e.line))
        w.render_preview()
        self.assertIn("MY HEADING", w.preview.toPlainText())
        self.assertIn("#+UNKNOWN: <tag> & data", w.preview.toPlainText())

    def test_theme_and_console_code_are_live(self):
        w = self.window
        # The legacy toggle alternates Paper and Monokai.
        w.theme.load("paper"); w.apply_theme()
        w.toggle_theme()
        self.assertEqual(w.theme.name, "monokai")
        self.assertIn("#141414", w.styleSheet())
        w.show_console()
        w.console.input.setPlainText('app.theme.set("org.heading", "#123456")\nprint(app.theme.get("org.heading"))')
        w.console.run()
        self.assertIn("#123456", w.console.output.toPlainText())
        self.assertEqual(w.theme.get("org.heading"), "#123456")
        w.console.close()

    def test_safe_mode_skips_user_python(self):
        (Path(self.temp.name).resolve() / "init.py").write_text('raise RuntimeError("MUST NOT EXECUTE")', encoding="utf-8")
        safe = Ninemacs(Path(self.temp.name).resolve(), safe_mode=True)
        self.assertNotIn("insert-today", safe.commands.items)
        safe.close()
        safe.deleteLater()


if __name__ == "__main__":
    unittest.main()
