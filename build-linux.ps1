#requires -Version 7.4
<#
.SYNOPSIS
Build the Linux PyInstaller bundle and a distributable Flatpak.
.EXAMPLE
./build-linux.ps1
.EXAMPLE
./build-linux.ps1 -Python /usr/bin/python3 -SkipTests
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SkipTests,
    [switch]$Help
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Show-Usage {
    Write-Host 'Usage: ./build-linux.ps1 [-Python PATH] [-SkipTests]'
    Write-Host 'Builds dist/ninemacs-<version>.flatpak using flatpak-builder and Flathub.'
    Write-Host 'Checks the system-installed runtime and SDK from packaging/ninemacs-flatpak.yml before building.'
}

function Assert-LinuxLauncher {
    param([Parameter(Mandatory)][string]$Path)

    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $text = [System.Text.UTF8Encoding]::new($false, $true).GetString($bytes)
    if (-not $text.StartsWith("#!/bin/sh`n", [System.StringComparison]::Ordinal) -or
        $text.Contains("`r")) {
        throw "The Flatpak launcher must use Unix LF line endings with no BOM: $Path. Convert the file to LF before rebuilding; CRLF makes Linux look for /bin/sh followed by a carriage return."
    }
}

function Assert-FlatpakDependencies {
    param(
        [Parameter(Mandatory)][string]$Executable,
        [Parameter(Mandatory)][string]$Manifest
    )

    # These are simple top-level scalars in our manifest; no YAML module is
    # needed just to report the prerequisites before creating a build venv.
    $requirements = @{}
    foreach ($line in Get-Content -LiteralPath $Manifest) {
        if ($line -match '^(runtime|runtime-version|sdk):\s*[''"]?([A-Za-z0-9_.-]+)[''"]?\s*(?:#.*)?$') {
            $requirements[$Matches[1]] = $Matches[2]
        }
    }
    foreach ($key in @('sdk', 'runtime', 'runtime-version')) {
        if (-not $requirements.ContainsKey($key)) {
            throw "Unable to read '$key' from Flatpak manifest: $Manifest"
        }
    }

    $sdkRef = "$($requirements['sdk'])/x86_64/$($requirements['runtime-version'])"
    $runtimeRef = "$($requirements['runtime'])/x86_64/$($requirements['runtime-version'])"
    Write-Host "Flatpak requirements (system installation): SDK $sdkRef; runtime $runtimeRef"
    $missing = @()
    foreach ($reference in @($sdkRef, $runtimeRef)) {
        & $Executable --system info $reference *> $null
        if ($LASTEXITCODE -ne 0) {
            $missing += $reference
        }
    }
    if ($missing.Count) {
        Write-Host @"
Missing Flatpak build prerequisites in the system installation:
  $($missing -join "`n  ")

Install them, then rerun build-linux.ps1:
  flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
  flatpak install --system flathub $($missing -join ' ')
"@
        throw "Missing Flatpak build prerequisites: $($missing -join ', ')."
    }
}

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

if ($Help) {
    Show-Usage
    return
}
if (-not $IsLinux) {
    throw 'Run build-linux.ps1 on Linux to produce a Linux Flatpak.'
}
if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne
    [System.Runtime.InteropServices.Architecture]::X64) {
    throw 'The Linux Flatpak build currently requires x86_64.'
}

$flatpak = Get-Command -Name flatpak -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$flatpakBuilder = Get-Command -Name flatpak-builder -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($null -eq $flatpak -or $null -eq $flatpakBuilder) {
    throw 'Install Flatpak and flatpak-builder first (Ubuntu: sudo apt install flatpak flatpak-builder), and add the Flathub remote.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    Assert-LinuxLauncher -Path (Join-Path $PSScriptRoot 'packaging/flatpak/launcher.sh')
    $manifest = Join-Path $PSScriptRoot 'packaging/ninemacs-flatpak.yml'
    Assert-FlatpakDependencies -Executable $flatpak.Source -Manifest $manifest

    if ($Python) {
        $pythonCommand = Get-Command -Name $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1
    }
    else {
        $pythonCommand = Get-Command -Name python3 -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $pythonCommand) {
            $pythonCommand = Get-Command -Name python -CommandType Application -ErrorAction Stop | Select-Object -First 1
        }
    }

    $checkPython = 'import struct, sys; assert sys.version_info >= (3, 11), "Python 3.11 or newer is required"; assert struct.calcsize("P") == 8, "64-bit Python is required"'
    Invoke-BuildPython -Executable $pythonCommand.Source -Arguments @('-c', $checkPython)

    $buildPython = Join-Path $PSScriptRoot '.build-venv/bin/python'
    if (-not (Test-Path -LiteralPath $buildPython -PathType Leaf)) {
        Invoke-BuildPython -Executable $pythonCommand.Source -Arguments @('-m', 'venv', '.build-venv')
    }

    Invoke-BuildPython -Executable $buildPython -Arguments @('-c', 'import struct, sys; assert sys.platform.startswith("linux") and sys.version_info >= (3, 11) and struct.calcsize("P") == 8, "The build environment requires 64-bit Linux Python 3.11+"')
    Invoke-BuildPython -Executable $buildPython -Arguments @('-m', 'pip', 'install', '-r', 'requirements-build.txt')

    if (-not $SkipTests) {
        Invoke-BuildPython -Executable $buildPython -Arguments @('-m', 'unittest', 'discover', '-s', 'tests', '-v')
    }

    Invoke-BuildPython -Executable $buildPython -Arguments @(
        '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--distpath', (Join-Path $PSScriptRoot 'dist'),
        '--workpath', (Join-Path $PSScriptRoot 'build/pyinstaller-linux'),
        (Join-Path $PSScriptRoot 'packaging/ninemacs.spec')
    )

    $bundlePath = Join-Path $PSScriptRoot 'dist/ninemacs'
    $appExecutable = Join-Path $bundlePath 'ninemacs'
    if (-not (Test-Path -LiteralPath $appExecutable -PathType Leaf)) {
        throw "The build did not produce $appExecutable"
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.org') -Destination $bundlePath -Force

    $iconPath = Join-Path $PSScriptRoot 'dist/ninemacs-flatpak-icon.png'
    $iconCode = @'
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

image = QImage(sys.argv[1])
if image.isNull():
    raise SystemExit(f"Cannot read app icon: {sys.argv[1]}")
image = image.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
if not image.save(sys.argv[2], "PNG"):
    raise SystemExit(f"Cannot write Flatpak icon: {sys.argv[2]}")
'@
    Invoke-BuildPython -Executable $buildPython -Arguments @(
        '-c', $iconCode,
        (Join-Path $PSScriptRoot 'assets/app-icon.png'),
        $iconPath
    )

    $version = & $buildPython -c 'from ninemacs import __version__; print(__version__)'
    if ($LASTEXITCODE -ne 0) { throw 'Unable to read the application version.' }
    $version = ($version | Out-String).Trim()
    if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid application version: $version" }

    $flatpakRepo = Join-Path $PSScriptRoot 'dist/flatpak-repo'
    $flatpakBuild = Join-Path $PSScriptRoot 'build/flatpak'
    & $flatpakBuilder.Source --force-clean "--repo=$flatpakRepo" $flatpakBuild $manifest
    if ($LASTEXITCODE -ne 0) { throw "flatpak-builder failed (exit $LASTEXITCODE)." }

    $flatpakPath = Join-Path $PSScriptRoot "dist/ninemacs-$version.flatpak"
    & $flatpak.Source build-bundle $flatpakRepo $flatpakPath 'io.github.MTDonovan.Ninemacs' stable `
        '--runtime-repo=https://flathub.org/repo/flathub.flatpakrepo'
    if ($LASTEXITCODE -ne 0) { throw "Flatpak bundle creation failed (exit $LASTEXITCODE)." }
    if (-not (Test-Path -LiteralPath $flatpakPath -PathType Leaf)) {
        throw "Flatpak bundle was not produced: $flatpakPath"
    }

    Write-Host "PyInstaller app: $appExecutable"
    Write-Host "Flatpak bundle: $flatpakPath"
    Write-Host "Install or replace (system): flatpak install --system --reinstall --bundle `"$flatpakPath`""
    Write-Host 'For an existing user installation, use --user instead of --system. Close Ninemacs before replacing it.'
}
finally {
    Pop-Location
}
