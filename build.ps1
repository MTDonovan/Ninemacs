#requires -Version 7.4
<#
.SYNOPSIS
Build OrgMachine.exe and a portable Windows ZIP from the source project.
.EXAMPLE
.\build.ps1
.EXAMPLE
.\build.ps1 -Python 'C:\Python312\python.exe'
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-BuildPython {
    param(
        [Parameter(Mandatory)][string]$Executable,
        [Parameter(Mandatory)][string[]]$Arguments
    )
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed (exit $LASTEXITCODE): $($Arguments -join ' ')"
    }
}

if (-not $IsWindows) {
    throw 'Run build.ps1 on Windows to produce a Windows executable.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $buildPython = Join-Path $PSScriptRoot '.build-venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $buildPython -PathType Leaf)) {
        $pythonArguments = @()
        if ($Python) {
            $pythonCommand = Get-Command -Name $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1
        }
        else {
            $pythonCommand = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($null -ne $pythonCommand) {
                $pythonArguments = @('-3')
            }
            else {
                $pythonCommand = Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1
            }
        }
        $checkPython = 'import struct, sys; assert sys.version_info >= (3, 11), "Python 3.11 or newer is required"; assert struct.calcsize("P") == 8, "64-bit Python is required"'
        Invoke-BuildPython -Executable $pythonCommand.Source -Arguments ($pythonArguments + @('-c', $checkPython))
        Invoke-BuildPython -Executable $pythonCommand.Source -Arguments ($pythonArguments + @('-m', 'venv', '.build-venv'))
    }

    Invoke-BuildPython -Executable $buildPython -Arguments @('-c', 'import struct, sys; assert sys.version_info >= (3, 11) and struct.calcsize("P") == 8, "The build environment requires 64-bit Python 3.11+"')
    Invoke-BuildPython -Executable $buildPython -Arguments @('-m', 'pip', 'install', '-r', 'requirements-build.txt')

    if (-not $SkipTests) {
        Invoke-BuildPython -Executable $buildPython -Arguments @('-m', 'unittest', 'discover', '-s', 'tests', '-v')
    }

    Invoke-BuildPython -Executable $buildPython -Arguments @(
        '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--distpath', (Join-Path $PSScriptRoot 'dist'),
        '--workpath', (Join-Path $PSScriptRoot 'build\pyinstaller'),
        (Join-Path $PSScriptRoot 'packaging\OrgMachine.spec')
    )
    $bundlePath = Join-Path $PSScriptRoot 'dist\OrgMachine'
    $appExecutable = Join-Path $bundlePath 'OrgMachine.exe'
    if (-not (Test-Path -LiteralPath $appExecutable -PathType Leaf)) {
        throw "The build did not produce $appExecutable"
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.org') -Destination $bundlePath -Force

    # Compress-Archive receives the directory itself, preserving its top level.
    $zipPath = Join-Path $PSScriptRoot 'dist\OrgMachine-windows.zip'
    Compress-Archive -LiteralPath $bundlePath -DestinationPath $zipPath -Force
    Write-Host "Built: $appExecutable"
    Write-Host "Portable ZIP: $zipPath"
    Write-Host 'Extract the ZIP and keep OrgMachine.exe together with its _internal folder.'
}
finally {
    Pop-Location
}
