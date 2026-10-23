"""Script configuration API, reload behavior, and failure recovery."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs


class ScriptLoadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.windows = []

    def tearDown(self):
        for app in self.windows:
            app.document.saved_text = app.document.text
            app.close(); app.deleteLater()
        self.qt.processEvents(); self.temp.cleanup()

    def script(self, name, source, bom=False):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8-sig" if bom else "utf-8")
        return path

    def app(self, safe_mode=False):
        app = Ninemacs(self.root, safe_mode=safe_mode)
        self.windows.append(app)
        return app

    def test_startup_registers_script_commands_and_reload_rereads_changed_and_removed_bindings(self):
        self.script("init.py", 'app.load_script("scripts/hotkeys.py")\n')
        path = self.script("scripts/hotkeys.py", '''
VALUE = "first 🐈"
@app.command("script-command", title="Script command")
def run(app):
    app.script_value = VALUE
app.bind("Ctrl+Alt+W", "script-command")
''')
        app = self.app(); app.execute("script-command")
        self.assertEqual(app.script_value, "first 🐈")
        self.assertEqual(app.bindings["Ctrl+Alt+W"], "script-command")
        path.write_text('app.bind("Ctrl+Alt+B", "view-toggle-sidebar")\n', encoding="utf-8")
        self.assertTrue(app.reload_config(show_message=False))
        self.assertNotIn("script-command", app.commands.items)
        self.assertNotIn("Ctrl+Alt+W", app.bindings)
        self.assertEqual(app.bindings["Ctrl+Alt+B"], "view-toggle-sidebar")

    def test_relative_and_absolute_paths_support_bom_unicode_and_file_relative_data(self):
        path = self.script("scripts/café settings.py", '''from pathlib import Path
value = Path(__file__).with_name("data.txt").read_text(encoding="utf-8")
app.script_value = value
''', bom=True)
        path.with_name("data.txt").write_text("café 🐈", encoding="utf-8")
        app = self.app()
        result = app.load_script("scripts/café settings.py")
        self.assertEqual(app.script_value, "café 🐈")
        self.assertEqual(result["__file__"], str(path.resolve()))
        self.assertIs(result["app"], app)
        self.assertEqual(app.load_script(path)["value"], "café 🐈")

    def test_script_namespaces_are_separate_and_helpers_can_load_more_scripts(self):
        self.script("scripts/first.py", 'value = "first"\napp.load_script("scripts/second.py")\n')
        self.script("scripts/second.py", 'value = "second"\napp.script_value = value\n')
        app = self.app(); result = app.load_script("scripts/first.py")
        self.assertEqual(result["value"], "first")
        self.assertEqual(app.script_value, "second")
        self.assertEqual(app._script_stack, [])

    def test_failure_rolls_back_registrations_and_bindings_and_can_be_repaired(self):
        app = self.app()
        self.script("init.py", 'app.load_script("scripts/hotkeys.py")\n')
        path = self.script("scripts/hotkeys.py", 'app.bind("Ctrl+Alt+W", "view-source")\n')
        self.assertTrue(app.reload_config(show_message=False))
        path.write_text('app.bind("Ctrl+Alt+W", "view-read")\n@app.command("broken-command")\ndef run(app): pass\nraise ValueError("broken script")\n', encoding="utf-8")
        with patch.object(app, "error") as error:
            self.assertFalse(app.reload_config(show_message=False))
        self.assertIn(str(path), error.call_args.args[1])
        self.assertEqual(app.bindings["Ctrl+Alt+W"], "view-source")
        self.assertNotIn("broken-command", app.commands.items)
        self.assertEqual(app._script_stack, [])
        path.write_text('app.bind("Ctrl+Alt+W", "view-read")\n', encoding="utf-8")
        self.assertTrue(app.reload_config(show_message=False))
        self.assertEqual(app.bindings["Ctrl+Alt+W"], "view-read")

    def test_missing_script_and_syntax_errors_report_script_path_and_clear_loading_stack(self):
        app = self.app()
        with self.assertRaises(FileNotFoundError) as missing:
            app.load_script("scripts/missing.py")
        self.assertEqual(Path(missing.exception.filename), self.root / "scripts/missing.py")
        path = self.script("scripts/broken.py", "value =\n")
        with self.assertRaises(SyntaxError) as syntax:
            app.load_script(path)
        self.assertEqual(syntax.exception.filename, str(path))
        self.assertEqual(syntax.exception.lineno, 1)
        self.assertEqual(app._script_stack, [])

    def test_recursive_script_load_fails_promptly_and_repairs_without_stale_stack(self):
        app = self.app()
        path = self.script("scripts/self.py", 'app.load_script("scripts/self.py")\n')
        with self.assertRaisesRegex(ValueError, "Recursive script loading"):
            app.load_script(path)
        self.assertEqual(app._script_stack, [])
        path.write_text('value = "repaired"\n', encoding="utf-8")
        self.assertEqual(app.load_script(path)["value"], "repaired")

    def test_safe_mode_skips_init_and_its_script(self):
        self.script("init.py", 'app.load_script("scripts/hotkeys.py")\n')
        self.script("scripts/hotkeys.py", 'raise ValueError("must not run")\n')
        app = self.app(safe_mode=True)
        self.assertTrue(app.reload_config(show_message=False))
        self.assertEqual(app._script_stack, [])


if __name__ == "__main__":
    unittest.main()
