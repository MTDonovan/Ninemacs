"""Exercise compiler version detection in real PowerShell, without Windows PE metadata."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required for build-tool checks")
class CompilerVersionTests(unittest.TestCase):
    def query(self, output, exit_code=0):
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        build = Path(__file__).resolve().parent.parent / "build.ps1"
        script = """
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(BUILD,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'build.ps1 has syntax errors' }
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
