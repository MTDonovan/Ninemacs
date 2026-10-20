"""Exercise the actual Linux launcher through the OS shebang handler."""
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


class FlatpakLauncherTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux shebang handling")
    def test_launcher_executes_and_forwards_file_arguments(self):
        launcher = (ROOT / "packaging/flatpak/launcher.sh").read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            target = base / "fake ninemacs"
            target.write_bytes(b"#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
            target.chmod(0o755)
            script = base / "launcher"
            binary = b"/app/lib/ninemacs/ninemacs"
            self.assertIn(binary, launcher)
            script.write_bytes(launcher.replace(binary, shlex.quote(str(target)).encode()))
            script.chmod(0o755)
            arguments = ["a file.org", "Café 🐈.py", "$(echo untouched)", "--safe-mode"]
            result = subprocess.run([str(script), *arguments], capture_output=True,
                                    text=True, encoding="utf-8", timeout=5, check=True)
            self.assertEqual(result.stdout.splitlines(), arguments)

    def test_launcher_is_bom_free_lf_shell_script(self):
        launcher = (ROOT / "packaging/flatpak/launcher.sh").read_bytes()
        self.assertTrue(launcher.startswith(b"#!/bin/sh\n"))
        self.assertNotIn(b"\r", launcher)
        self.assertTrue(launcher.endswith(b"\n"))
