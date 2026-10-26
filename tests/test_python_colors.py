"""Python token colors across real Qt editors, theme reloads and live edits."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCharFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text, utf16


SOURCE = '''import pathlib as paths
from functools import cached_property

@cached_property
class Example:
    """Café 🐈 documentation.
    Continued documentation."""
    def __init__(self, size: int = None):
        self.size = size
    @classmethod
    def greet(cls, enabled=True):
        # Comment with a fake def and False
        print(len([1, 2.5]))
        text = f"🐈 Hi {cls.__name__!r}\\n"
        return "ordinary", False
        raise ValueError("bad")
'''

# Specific categories supported by Pygments, with legacy broad fallbacks.
ROLES = (("pathlib", "namespace", "name", "org.link"),
         ("@cached_property", "decorator", "name", "org.link"),
         ("Example", "class", "name", "org.link"),
         ("__init__", "function", "name", "org.link"),
         ("greet", "function", "name", "org.link"),
         ("self", "self", "foreground", "colors.foreground"),
         ("cls,", "self", "foreground", "colors.foreground"),
         ("int =", "builtin", "foreground", "colors.foreground"),
         ("print", "builtin", "foreground", "colors.foreground"),
         ("ValueError", "builtin", "foreground", "colors.foreground"),
         ("None", "constant", "keyword", "org.code"),
         ("True", "constant", "keyword", "org.code"),
         ("False\n        raise", "constant", "keyword", "org.code"),
         ("= size", "operator", "foreground", "colors.foreground"),
         ("(len", "punctuation", "foreground", "colors.foreground"),
         ("Café", "docstring", "string", "org.done"),
         ("Continued", "docstring", "string", "org.done"),
         ("\\n", "escape", "string", "org.done"),
         ("{cls", "interpolation", "string", "org.done"),
         ("2.5", "number", "number", "org.todo"),
         ("ordinary", "string", "string", "org.done"),
         ("# Comment", "comment", "comment", "colors.muted"),
         ("return", "keyword", "keyword", "org.code"),
         ("text =", "foreground", "foreground", "colors.foreground"))


class PythonColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / "config")
        self.app.error = lambda title, detail: self.fail(title + ": " + detail)
        self.dialogs = []
        self.app.show()
        self.path = self.directory / "script.py"
        self.path.write_text(SOURCE, encoding="utf-8")
        self.app.open_document(self.path, check_unsaved=False)
        self.app.set_mode("split")
        self.events()

    def events(self):
        for _ in range(8):
            self.qt.processEvents()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        for dialog in self.dialogs:
            dialog.document.saved_text = dialog.editor.toPlainText()
            dialog.reject()
            dialog.deleteLater()
        if hasattr(self.app, "console"):
            self.app.console.close()
        self.app.document.saved_text = self.app.document.text
        self.app.close()
        self.app.deleteLater()
        self.events()
        self.temp.cleanup()

    def dialog(self, name):
        dialog = ConfigDialog(self.app, name)
        self.dialogs.append(dialog)
        dialog.show()
        self.events()
        return dialog

    def format_at(self, editor, needle):
        position = utf16(editor.toPlainText(), editor.toPlainText().index(needle))
        block = editor.document().findBlock(position)
        column = position - block.position()
        for item in block.layout().formats():
            if item.start <= column < item.start + item.length:
                return QTextCharFormat(item.format)
        self.fail("No syntax format for " + repr(needle))

    def assert_roles(self, editor, fallback=False):
        for needle, category, broad, old in ROLES:
            expected = self.app.theme.get("syntax." + broad, self.app.theme.get(old))
            if not fallback:
                expected = self.app.theme.get("syntax." + category, expected)
            self.assertEqual(self.format_at(editor, needle).foreground().color().name(), expected, needle)
        self.assertTrue(self.format_at(editor, "# Comment").fontItalic())
        self.assertTrue(self.format_at(editor, "Café").fontItalic())
        self.assertFalse(self.format_at(editor, "ordinary").fontItalic())
        self.assertEqual(self.format_at(editor, "return").fontWeight(), QFont.Weight.Bold)

    def test_all_python_views_have_specific_colors_in_both_themes(self):
        config = self.dialog("init.py")
        config.editor.setPlainText(SOURCE)
        self.app.show_console()
        self.app.console.input.setPlainText(SOURCE)
        editors = (self.app.editor, self.app.preview, config.editor, self.app.console.input)
        for name in ("paper", "monokai"):
            with self.subTest(theme=name):
                self.app.theme.load(name)
                self.app.apply_theme()
                self.events()
                for editor in editors:
                    self.assertEqual(editor.toPlainText(), SOURCE)
                    self.assert_roles(editor)
                self.assertNotEqual(self.format_at(self.app.editor, "Example").foreground(),
                                    self.format_at(self.app.editor, "greet").foreground())
        self.assertTrue(self.app.preview.isReadOnly())
        self.assertFalse(self.app.document.dirty)

    def test_old_custom_themes_keep_broad_color_fallbacks(self):
        # A pre-upgrade custom theme has no specific Python category keys.
        self.app.theme.values["syntax"] = {
            "foreground": "#102030", "keyword": "#204060", "string": "#306090",
            "comment": "#407080", "number": "#508070", "name": "#609050"}
        self.app.apply_theme()
        self.assert_roles(self.app.editor, fallback=True)
        self.app.theme.set("syntax.builtin", "#123456")
        self.app.main_python_highlighter.rebuild()
        for needle in ("print", "self", "cls,", "ValueError"):
            self.assertEqual(self.format_at(self.app.editor, needle).foreground().color().name(), "#123456")
        self.app.theme.set("syntax.self", "#654321")
        self.app.main_python_highlighter.rebuild()
        self.assertEqual(self.format_at(self.app.editor, "self").foreground().color().name(), "#654321")
        self.assertEqual(self.format_at(self.app.editor, "print").foreground().color().name(), "#123456")

    def test_toml_python_overrides_reload_open_future_editors_and_rollback(self):
        theme_path = self.app.config_dir / "theme.toml"
        theme_path.write_text('[syntax]\nfunction = "#123456"\nclass = "#654321"\nescape = "#765432"\n', encoding="utf-8")
        config = self.dialog("init.py")
        config.editor.setPlainText(SOURCE)
        self.assertTrue(self.app.reload_config(show_message=False))
        self.app.show_console()
        self.app.console.input.setPlainText(SOURCE)
        for editor in (self.app.editor, self.app.preview, config.editor, self.app.console.input):
            editor.code_highlighter.rebuild()
            for needle, color in (("greet", "#123456"), ("Example", "#654321"), ("\\n", "#765432")):
                self.assertEqual(self.format_at(editor, needle).foreground().color().name(), color)
        init = self.app.config_dir / "init.py"
        init.write_text('app.theme.set("syntax.decorator", "#abcdef")\n', encoding="utf-8")
        self.assertTrue(self.app.reload_config(show_message=False))
        self.assertEqual(self.format_at(config.editor, "@cached_property").foreground().color().name(), "#abcdef")
        init.write_text('app.theme.set("syntax.function", "#eeeeee")\nraise ValueError("stop")\n', encoding="utf-8")
        with patch.object(self.app, "error"):
            self.assertFalse(self.app.reload_config(show_message=False))
        self.assertEqual(self.format_at(self.app.editor, "greet").foreground().color().name(), "#123456")

    def test_live_multiline_unicode_unfinished_code_updates_and_undo(self):
        editor = self.dialog("init.py").editor
        source = 'message = "🐈"; print(f"Café {len(message)}\\n")\n    """Unfinished\n🐈 continuation'
        editor.setPlainText(source)
        editor.window().activateWindow()
        editor.setFocus()
        Text(editor).select(len(source), len(source))
        editor.code_highlighter.rebuild()
        # Until the closing delimiter is present, Pygments reports a string.
        self.assertEqual(self.format_at(editor, "🐈 continuation").foreground().color().name(),
                         self.app.theme.get("syntax.string", self.app.theme.get("org.done")))
        Text(editor).replace(len(source), len(source), '"""')
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QTest.keyClicks(editor, 'print(False)')
        for _ in range(20):
            QTest.qWait(50)
            if editor.code_highlighter.text == editor.toPlainText() and not editor.code_highlighter.timer.isActive():
                break
        self.assertFalse(editor.code_highlighter.timer.isActive())
        for needle, key in (("print", "builtin"), ("\\n", "escape"), ("{len", "interpolation"), ("False", "constant")):
            self.assertEqual(self.format_at(editor, needle).foreground().color().name(), self.app.theme.get("syntax." + key))
        self.assertEqual(self.format_at(editor, "🐈 continuation").foreground().color().name(), self.app.theme.get("syntax.docstring"))
        self.assertEqual(editor.toPlainText(), source + '"""\nprint(False)')
        before = editor.toPlainText()
        Text(editor).replace(before.index("False"), before.index("False") + 5, "True")
        editor.code_highlighter.rebuild()
        editor.undo()
        self.assertEqual(editor.toPlainText(), before)
        editor.code_highlighter.rebuild()
        self.assertEqual(self.format_at(editor, "False").foreground().color().name(), self.app.theme.get("syntax.constant"))

    def test_org_python_source_aliases_share_colors_other_languages_keep_styles(self):
        # Paper has no syntax.* colors, so config tokens use the org.* fallbacks.
        self.app.theme.load("paper"); self.app.apply_theme()
        org = self.directory / "notes.org"
        source = '#+BEGIN_SRC py3\n' + SOURCE + '#+END_SRC\n'
        org.write_text(source, encoding="utf-8")
        self.app.open_document(org, check_unsaved=False)
        self.assert_roles(self.app.editor)
        for name, text, needle, key in (("theme.toml", '[editor]\nsize = 13\n', 'editor', 'org.code'),
                                        ("custom.qss", 'QLabel { color: red; }', 'QLabel', 'org.link')):
            dialog = self.dialog(name)
            dialog.editor.setPlainText(text)
            dialog.highlighter.rebuild()
            self.assertEqual(self.format_at(dialog.editor, needle).foreground().color().name(), self.app.theme.get(key))
        self.assertEqual(self.app.editor.toPlainText(), source)
        self.assertFalse(self.app.document.dirty)

    def test_theme_rehighlight_preserves_selection_undo_disk_bytes_and_no_execution(self):
        self.app.buffers.close()
        raw = b"\xef\xbb\xbf" + SOURCE.replace("\n", "\r\n").encode("utf-8")
        self.path.write_bytes(raw)
        self.app.open_document(self.path, check_unsaved=False)
        editor = self.app.editor
        Text(editor).select(SOURCE.index("size = size") + 4, SOURCE.index("Café"))
        selected = (Text(editor).anchor, Text(editor).position)
        self.assertFalse(editor.document().isUndoAvailable())
        self.app.show_console()
        sentinel = self.directory / "executed.txt"
        self.app.console.input.setPlainText(f'from pathlib import Path\nPath({str(sentinel)!r}).touch()')
        with patch.object(self.app.console.interpreter, "runsource") as run:
            for name in ("monokai", "paper", "midnight"):
                self.app.theme.load(name)
                self.app.apply_theme()
                self.events()
            run.assert_not_called()
        self.assertEqual((Text(editor).anchor, Text(editor).position), selected)
        self.assertFalse(editor.document().isUndoAvailable())
        self.assertFalse(self.app.document.dirty)
        self.assertFalse(sentinel.exists())
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertTrue(self.app.save_document())
        self.assertEqual(self.path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
