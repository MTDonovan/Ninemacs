#requires -Version 7.4
<#
.SYNOPSIS
Create or update the Linux virtual environment and launch Ninemacs.
.EXAMPLE
./run-linux.ps1
.EXAMPLE
./run-linux.ps1 ~/Documents/notes.org
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AppArguments
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not $IsLinux) {
    throw 'Run run-linux.ps1 on Linux.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $venvPython = Join-Path $PSScriptRoot '.venv/bin/python'
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        $pythonCommand = Get-Command -Name python3 -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $pythonCommand) {
            $pythonCommand = Get-Command -Name python -CommandType Application -ErrorAction Stop | Select-Object -First 1
        }
        & $pythonCommand.Source -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw "Python venv creation failed (exit $LASTEXITCODE)." }
    }

    & $venvPython -c 'import PySide6, tree_sitter, tree_sitter_org, pygments' *> $null
    if ($LASTEXITCODE -ne 0) {
        & $venvPython -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed (exit $LASTEXITCODE)." }
    }

    & $venvPython -m ninemacs @AppArguments
    $exitCode = $LASTEXITCODE
}
catch {
    Write-Error $_.Exception.Message -ErrorAction Continue
    Write-Host 'Startup failed. Install Python 3.11 or newer and python3-venv, then try again.'
    Write-Host 'For dependency download failures, run .venv/bin/python -m pip install -r requirements.txt'
    $exitCode = 1
}
finally {
    Pop-Location
}

exit $exitCode