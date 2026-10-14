"""Use real PowerShell to check Flatpak prerequisites without installing SDKs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent


def quote(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required for SDK checks")
class FlatpakRequirementTests(unittest.TestCase):
    def query(self, installed, manifest=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.yml"
            if manifest is None:
                manifest = (ROOT / "packaging/ninemacs-flatpak.yml").read_text(encoding="utf-8")
            path.write_text(manifest, encoding="utf-8")
            script = """
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(BUILD,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
$definition=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-FlatpakDependencies'},$true)
. ([scriptblock]::Create($definition.Extent.Text))
$script:calls=@()
$script:installed=@(INSTALLED)
function Test-Flatpak {
    $script:calls += ,@($args)
    $global:LASTEXITCODE=1
    if ($args[-1] -in $script:installed) { $global:LASTEXITCODE=0 }
    Write-Output 'Fake package details'
}
$errorText=$null
try { Assert-FlatpakDependencies -Executable 'Test-Flatpak' -Manifest MANIFEST }
catch { $errorText=$_.Exception.Message }
@{Error=$errorText; Calls=$script:calls} | ConvertTo-Json -Depth 5 -Compress
""".replace("BUILD", quote(ROOT / "build-linux.ps1")).replace(
                "INSTALLED", ", ".join(quote(value) for value in installed)).replace(
                "MANIFEST", quote(path))
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive",
                                     "-Command", script], capture_output=True, text=True,
                                    encoding="utf-8", timeout=20, check=True)
            lines = result.stdout.strip().splitlines()
            payload = json.loads(lines[-1])
            payload["Output"] = "\n".join(lines[:-1])
            return payload

    def test_missing_sdk_names_exact_version_and_install_command(self):
        sdk = "org.freedesktop.Sdk/x86_64/26.08"
        runtime = "org.freedesktop.Platform/x86_64/26.08"
        result = self.query([runtime])
        self.assertIn("flatpak install --system flathub " + sdk, result["Output"])
        self.assertIn("flatpak remote-add --system --if-not-exists flathub", result["Output"])
        self.assertIn(sdk, result["Error"])
        self.assertNotIn(runtime, result["Error"])
        self.assertEqual(result["Calls"], [["--system", "info", sdk], ["--system", "info", runtime]])

    def test_missing_runtime_and_both_missing_are_reported(self):
        sdk = "org.freedesktop.Sdk/x86_64/26.08"
        runtime = "org.freedesktop.Platform/x86_64/26.08"
        result = self.query([sdk])
        self.assertIn("flatpak install --system flathub " + runtime, result["Output"])
        self.assertNotIn(sdk, result["Error"])
        result = self.query([])
        self.assertIn("flatpak install --system flathub " + sdk + " " + runtime, result["Output"])

    def test_installed_requirements_allow_the_build_to_continue(self):
        result = self.query(["org.freedesktop.Sdk/x86_64/26.08",
                             "org.freedesktop.Platform/x86_64/26.08"])
        self.assertIsNone(result["Error"])
        self.assertEqual(len(result["Calls"]), 2)

    def test_requirements_follow_manifest_changes_and_quote_styles(self):
        for version in ("27.08", "'27.08'", '"27.08"'):
            with self.subTest(version=version):
                manifest = ('runtime: org.example.Platform\n'
                            f'runtime-version: {version} # fixture\n'
                            'sdk: "org.example.Sdk"\n')
                error = self.query([], manifest)["Error"]
                self.assertIn("org.example.Sdk/x86_64/27.08", error)
                self.assertIn("org.example.Platform/x86_64/27.08", error)
                self.assertNotIn("26.08", error)

    def test_incomplete_manifest_fails_with_its_missing_field(self):
        result = self.query([], "runtime: org.freedesktop.Platform\nsdk: org.freedesktop.Sdk\n")
        self.assertIn("Unable to read 'runtime-version'", result["Error"])
        self.assertEqual(result["Calls"], [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux build invocation")
    def test_script_stops_before_python_work_when_sdk_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            marker = base / "build-was-started"
            for name in ("python3", "flatpak-builder"):
                stub = base / name
                stub.write_text("#!/bin/sh\ntouch " + quote(marker) + "\nexit 89\n", encoding="utf-8")
                stub.chmod(0o755)
            stub = base / "flatpak"
            stub.write_text('#!/bin/sh\ncase "$3" in\n'
                            '  org.freedesktop.Sdk/*) echo "SDK not installed" >&2; exit 1;;\n'
                            '  org.freedesktop.Platform/*) exit 0;;\n'
                            '  *) exit 90;;\nesac\n', encoding="utf-8")
            stub.chmod(0o755)
            environment = dict(os.environ, PATH=str(base) + os.pathsep + os.environ.get("PATH", ""))
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File",
                                     str(ROOT / "build-linux.ps1"), "-Python", str(base / "python3")],
                                    env=environment, capture_output=True, text=True,
                                    encoding="utf-8", timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("org.freedesktop.Sdk/x86_64/26.08", result.stdout + result.stderr)
            self.assertIn("flatpak install --system flathub", result.stdout + result.stderr)
            self.assertFalse(marker.exists(), "Python or flatpak-builder ran before the dependency check")
