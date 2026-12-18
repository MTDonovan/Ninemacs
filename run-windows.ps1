$ErrorActionPreference = 'Stop'

Set-Location -LiteralPath $PSScriptRoot

function Invoke-Python {
    param(
        [Parameter(Mandatory)]
        [string]$Executable,

        [Parameter(Mandatory)]
        [string[]]$Arguments
    )

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed with exit code $LASTEXITCODE."
    }
}

try {
    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        $pythonLauncher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1

        if ($null -ne $pythonLauncher) {
            Invoke-Python -Executable $pythonLauncher.Source -Arguments @('-3', '-m', 'venv', '.venv')
        }
        else {
            $python = Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1
            Invoke-Python -Executable $python.Source -Arguments @('-m', 'venv', '.venv')
        }

        Invoke-Python -Executable $venvPython -Arguments @('-m', 'pip', 'install', '-r', 'requirements.txt')
    }

    & $venvPython -c 'import PySide6, tree_sitter, tree_sitter_org, pygments' *> $null
    if ($LASTEXITCODE -ne 0) {
        Invoke-Python -Executable $venvPython -Arguments @('-m', 'pip', 'install', '-r', 'requirements.txt')
    }

    Invoke-Python -Executable $venvPython -Arguments (@('-m', 'ninemacs') + $args)
    exit 0
}
catch {
    Write-Host ''
    Write-Error $_.Exception.Message
    Write-Host 'Startup failed. Install Python 3.11 or newer, then try again.'
    Write-Host 'If a dependency download failed, run .venv\Scripts\python.exe -m pip install -r requirements.txt'
    Read-Host 'Press Enter to exit'
    exit 1
}
