"""Live Python exports from startup config and transactional config reloads."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton
from ninemacs.app import Ninemacs, PythonConsole


class ConsoleCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = None

    def tearDown(self):
        if self.app:
            for buffer in self.app.buffers.items:
                buffer.document.saved_text = buffer.editor.toPlainText()
            self.app.close()
            self.app.deleteLater()
        self.qt.processEvents()
        self.temp.cleanup()

    def config(self, source):
        (self.root / "init.py").write_text(source, encoding="utf-8")

    def console(self, safe_mode=False):
        self.app = Ninemacs(self.root, safe_mode=safe_mode)
        self.app.console = PythonConsole(self.app)
        return self.app.console

    def run_source(self, source):
        self.app.console.input.setPlainText(source)
        self.app.console.run()
        return self.app.console.output.toPlainText()

    def test_builtin_clear_erases_echo_and_keeps_input_variables_and_functions(self):
        console = self.console()
        self.run_source('value = "café 🐈"\ndef twice(x): return x * 2\nprint(value)')
        self.assertEqual(self.run_source("clear()"), "")
        self.assertEqual(console.input.toPlainText(), "clear()")
        self.assertEqual(console.interpreter.locals["value"], "café 🐈")
        self.assertIn("12", self.run_source("print(twice(6))"))
        self.assertEqual(self.run_source('print("old output"); clear(); print("new output")'), "new output\n")
        self.assertEqual(self.run_source("clear(); clear()"), "")
        self.assertIn("ZeroDivisionError", self.run_source("clear(); 1 / 0"))

    def test_clear_button_and_app_api_clear_without_creating_a_console(self):
        self.app = Ninemacs(self.root)
        self.app.clear_console()
        self.assertFalse(hasattr(self.app, "console"))
        self.app.console = PythonConsole(self.app)
        self.run_source("retained = 42")
        button = next(b for b in self.app.console.findChildren(QPushButton) if b.text() == "Clear output")
        button.click()
        self.assertEqual(self.app.console.output.toPlainText(), "")
        self.assertEqual(self.app.console.interpreter.locals["retained"], 42)
        self.run_source('print("again")')
        self.app.clear_console()
        self.assertEqual(self.app.console.output.toPlainText(), "")

    def test_startup_decorator_and_loaded_script_preserve_arguments_return_values_and_app(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts/helpers.py").write_text('''
@app.console_command("greet")
def greet(name="world", *, punctuation="!"):
    return "Hello " + name + punctuation
''', encoding="utf-8")
        self.config('''
app.load_script("scripts/helpers.py")
@app.console_command("current_file")
def current_file():
    return str(app.document.path)
app.console_commands.register("add", lambda a, b: a + b)
''')
        console = self.console()
        output = self.run_source('result = greet("🐈", punctuation=".")\nprint(result, add(2, 3))\nprint(current_file())')
        self.assertIn("Hello 🐈. 5", output)
        self.assertIn(str(self.app.document.path), output)
        self.assertEqual(console.interpreter.locals["result"], "Hello 🐈.")
        self.assertIn("TypeError", self.run_source("greet(1, 2, 3)"))

    def test_live_registration_validation_and_explicit_replacement(self):
        console = self.console()
        def count(n=1):
            return n + 10
        self.assertIs(self.app.console_command("count")(count), count)
        self.assertIn("14", self.run_source("print(count(4))"))
        with self.assertRaisesRegex(ValueError, "replace=True"):
            self.app.console_commands.register("count", lambda: 0)
        self.app.console_commands.register("count", lambda: 99, replace=True)
        self.assertIn("99", self.run_source("print(count())"))
        for name in ("bad-name", "class", "app", "__name__", "__builtins__", "", 12):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.app.console_commands.register(name, count)
        with self.assertRaises(TypeError):
            self.app.console_commands.register("bad_callback", 42)
        self.assertIs(console.interpreter.locals["app"], self.app)

    def test_reload_updates_removes_and_rolls_back_commands_in_open_console(self):
        self.config('@app.console_command("custom")\ndef custom(): return "first"\n')
        console = self.console()
        self.run_source("retained = 42")
        self.config('@app.console_command("custom")\ndef custom(): return "second"\n')
        self.assertTrue(self.app.reload_config(False))
        self.assertIn("second", self.run_source("print(custom())"))
        callback = console.interpreter.locals["custom"]
        self.config('@app.console_command("custom")\ndef custom(): return "broken"\n@app.console_command("partial")\ndef partial(): pass\nraise ValueError("broken config")\n')
        with patch.object(self.app, "error") as error:
            self.assertFalse(self.app.reload_config(False))
        self.assertIn("broken config", error.call_args.args[1])
        self.assertIs(console.interpreter.locals["custom"], callback)
        self.assertNotIn("partial", console.interpreter.locals)
        self.config("")
        self.assertTrue(self.app.reload_config(False))
        self.assertNotIn("custom", console.interpreter.locals)
        self.assertEqual(console.interpreter.locals["retained"], 42)
        self.assertEqual(self.run_source("clear()"), "")

    def test_safe_mode_retains_builtin_clear_without_running_custom_commands(self):
        self.config('raise ValueError("must not run")\n')
        self.console(safe_mode=True)
        self.assertEqual(self.run_source("clear()"), "")
        self.assertEqual(set(self.app.console_commands.items), {"clear"})


if __name__ == "__main__":
    unittest.main()
