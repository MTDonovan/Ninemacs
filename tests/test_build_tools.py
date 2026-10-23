"""Exercise compiler version detection in real PowerShell, without Windows PE metadata."""
import json
import re
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required for build-tool checks")
class BuildScriptTests(unittest.TestCase):
    def test_build_scripts_parse_and_linux_help_is_available(self):
        root = Path(__file__).resolve().parent.parent
        pwsh = shutil.which("pwsh")
        for filename in ("build-windows.ps1", "build-linux.ps1", "run-windows.ps1", "run-linux.ps1"):
            build = root / filename
            quoted_path = "'" + str(build).replace("'", "''") + "'"
            script = "$tokens=$null; $errors=$null; [System.Management.Automation.Language.Parser]::ParseFile(PATH,[ref]$tokens,[ref]$errors) > $null; if ($errors.Count) { throw ($errors | Out-String) }".replace("PATH", quoted_path)
            subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-Command", script],
                           check=True, timeout=20)
        result = subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File",
                                 str(root / "build-linux.ps1"), "-Help"],
                                capture_output=True, text=True, encoding="utf-8",
                                timeout=20, check=True)
        self.assertIn("flatpak-builder", result.stdout)
        manifest = (root / "packaging/ninemacs-flatpak.yml").read_text(encoding="utf-8")
        self.assertIn("app-id: io.github.MTDonovan.Ninemacs", manifest)
        self.assertIn("runtime-version: '26.08'", manifest)
        self.assertIn("path: ../dist/ninemacs", manifest)
        desktop = (root / "packaging/flatpak/ninemacs.desktop").read_text(encoding="utf-8")
        self.assertIn("Exec=ninemacs %f", desktop)
        self.assertIn("Icon=io.github.MTDonovan.Ninemacs", desktop)

class WindowsWorkflowTests(unittest.TestCase):
    def test_windows_workflow_installs_required_inno_setup_version(self):
        # Inspecting the workflow does not require PowerShell or Windows.
        root = Path(__file__).resolve().parent.parent
        workflow = (root / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
        install = re.search(r"(?ms)^      - name: Install Inno Setup[^\n]*\n(.*?)(?=^      - name:|\Z)", workflow)
        self.assertIsNotNone(install, "Missing Inno Setup installation step")
        step = install[1]
        release = re.search(r"https://github\.com/jrsoftware/issrc/releases/download/is-(\d+)_(\d+)_(\d+)/innosetup-(\d+)\.(\d+)\.(\d+)-x64\.exe", step)
        self.assertIsNotNone(release, "Expected a pinned installer from the official Inno Setup releases")
        version = tuple(map(int, release.groups()[:3]))
        self.assertEqual(version, tuple(map(int, release.groups()[3:])), "Release tag and installer version must match")
        self.assertGreaterEqual(version[0], 7, "The Windows build requires Inno Setup 7 or newer")
        for expected in ("shell: pwsh", "Invoke-WebRequest", "-OutFile $installer",
                         "Start-Process", "-FilePath $installer", "/VERYSILENT", "/NORESTART", "-Wait", "-PassThru",
                         "$process.ExitCode -ne 0", "throw"):
            self.assertIn(expected, step)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required for build-tool checks")
class CompilerVersionTests(unittest.TestCase):
    def query(self, output, exit_code=0):
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        build = Path(__file__).resolve().parent.parent / "build-windows.ps1"
        script = """
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(BUILD,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'build-windows.ps1 has syntax errors' }
$function=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-InnoCompilerInfo'},$true)
. ([scriptblock]::Create($function.Extent.Text))
function Test-Compiler {
    if ($args.Count -ne 1 -or $args[0] -ne '--version') { throw 'Expected --version' }
    $global:LASTEXITCODE=STATUS
    Write-Output RESPONSE
}
try {
    $info=Get-InnoCompilerInfo -Executable 'Test-Compiler'
    @{Path=$info.Path; Version=$info.Version.ToString()} | ConvertTo-Json -Compress
} catch {
    @{Error=$_.Exception.Message} | ConvertTo-Json -Compress
}
""".replace("BUILD", quote(build)).replace("STATUS", str(exit_code)).replace("RESPONSE", quote(output))
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        return json.loads(result.stdout)

    def test_version_7_without_executable_metadata_is_accepted(self):
        for output in ("7.1.0", "Inno Setup Command-Line Compiler version 7.1.0"):
            self.assertEqual(self.query(output), {"Path": "Test-Compiler", "Version": "7.1.0"})

    def test_older_compiler_reports_detected_version_and_path(self):
        error = self.query("6.5.3")["Error"]
        self.assertIn("6.5.3", error); self.assertIn("Test-Compiler", error)
        self.assertIn("7 or newer", error)

    def test_failed_or_unrecognized_version_query_is_not_accepted(self):
        error = self.query("query failed", exit_code=1)["Error"]
        self.assertIn("exit 1", error); self.assertIn("query failed", error)
        self.assertIn("Unrecognized compiler version", self.query("unknown")["Error"])
