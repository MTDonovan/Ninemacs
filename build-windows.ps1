#requires -Version 7.4
<#
.SYNOPSIS
Build ninemacs.exe, a portable ZIP, and an Inno Setup 7 installer.
.EXAMPLE
.\build-windows.ps1
.EXAMPLE
.\build-windows.ps1 -Python 'C:\Python312\python.exe'
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    [string]$InnoCompiler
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
    throw 'Run build-windows.ps1 on Windows to produce a Windows executable.'
}

function Get-InnoCompilerInfo {
    param([Parameter(Mandatory)][string]$Executable)
    $output = (& $Executable --version 2>&1 | Out-String).Trim()
    $match = [regex]::Match($output, '(?<![\d.])(\d+\.\d+\.\d+)(?![\d.])')
    if ($match.Success) {
        $version = [version]$match.Groups[1].Value
    } else {
        # Inno Setup 6 rejects --version but prints "Inno Setup 6 Command-Line Compiler".
        $match = [regex]::Match($output, 'Inno Setup (\d+) Command-Line Compiler')
        if (-not $match.Success) {
            throw "Unrecognized compiler version from '$Executable' (exit $LASTEXITCODE): $output"
        }
        $version = [version]"$($match.Groups[1].Value).0.0"
    }
    if ($version.Major -lt 6) {
        throw "Inno Setup $version found at '$Executable'; version 6 or newer is required."
    }
    return [pscustomobject]@{ Path = $Executable; Version = $version }
}

function Find-InnoCompiler {
    if ($InnoCompiler) {
        $command = Get-Command -Name $InnoCompiler -CommandType Application -ErrorAction Stop | Select-Object -First 1
        return Get-InnoCompilerInfo -Executable $command.Source
    }
    $candidates = @()
    foreach ($command in @(Get-Command ISCC.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
        $candidates += $command.Source
    }
    $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, (Join-Path $env:LOCALAPPDATA 'Programs'))
    foreach ($registryRoot in @('HKCU:\Software', 'HKLM:\Software', 'HKLM:\Software\WOW6432Node')) {
        $key = "$registryRoot\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 7_is1"
        $entry = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
        if ($null -ne $entry -and $entry.PSObject.Properties['InstallLocation']) {
            $candidate = Join-Path $entry.InstallLocation 'ISCC.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidates += $candidate }
        }
    }
    foreach ($root in $roots) {
        if ($root) {
            $candidate = Join-Path $root 'Inno Setup 7\ISCC.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidates += $candidate }
        }
    }
    $failures = @()
    foreach ($candidate in @($candidates | Select-Object -Unique)) {
        try { return Get-InnoCompilerInfo -Executable $candidate }
        catch { $failures += $_.Exception.Message }
    }
    $detail = if ($failures.Count) { "`n" + ($failures -join "`n") } else { '' }
    throw "Inno Setup 6 or newer was not found. Pass -InnoCompiler to select ISCC.exe, or use -SkipInstaller for a portable-only build.$detail"
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $compiler = $null
    if (-not $SkipInstaller) {
        $compilerInfo = Find-InnoCompiler
        $compiler = $compilerInfo.Path
        Write-Host "Inno Setup $($compilerInfo.Version): $compiler"
    }
    $bundlePath = Join-Path $PSScriptRoot 'dist\ninemacs'
    $appExecutable = Join-Path $bundlePath 'ninemacs.exe'
    foreach ($process in @(Get-Process -Name ninemacs -ErrorAction SilentlyContinue)) {
        if ($process.Path -and $process.Path -eq $appExecutable) {
            throw 'Close the ninemacs app running from dist\ninemacs before rebuilding; Windows locks its Qt DLLs.'
        }
    }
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

    # Replacing assets/app-icon.png updates the executable and installer icons.
    Invoke-BuildPython -Executable $buildPython -Arguments @('packaging/make_icon.py')

    if (-not $SkipTests) {
        Invoke-BuildPython -Executable $buildPython -Arguments @('-m', 'unittest', 'discover', '-s', 'tests', '-v')
    }

    Invoke-BuildPython -Executable $buildPython -Arguments @(
        '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--distpath', (Join-Path $PSScriptRoot 'dist'),
        '--workpath', (Join-Path $PSScriptRoot 'build\pyinstaller'),
        (Join-Path $PSScriptRoot 'packaging\ninemacs.spec')
    )
    if (-not (Test-Path -LiteralPath $appExecutable -PathType Leaf)) {
        throw "The build did not produce $appExecutable"
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.org') -Destination $bundlePath -Force

    # Compress-Archive receives the directory itself, preserving its top level.
    $zipPath = Join-Path $PSScriptRoot 'dist\ninemacs-windows.zip'
    Compress-Archive -LiteralPath $bundlePath -DestinationPath $zipPath -Force
    Write-Host "Built: $appExecutable"
    Write-Host "Portable ZIP: $zipPath"
    Write-Host 'Extract the ZIP and keep ninemacs.exe together with its _internal folder.'
    if (-not $SkipInstaller) {
        $version = & $buildPython -c 'from ninemacs import __version__; print(__version__)'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to read the application version.' }
        $version = ($version | Out-String).Trim()
        if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid application version: $version" }
        $appUserModelId = & $buildPython -c 'from ninemacs.branding import APP_USER_MODEL_ID; print(APP_USER_MODEL_ID)'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to read the Windows taskbar identity.' }
        $appUserModelId = ($appUserModelId | Out-String).Trim()
        if ($appUserModelId.Length -gt 128 -or $appUserModelId -notmatch '^[A-Za-z0-9.]+$') {
            throw "Invalid Windows taskbar identity: $appUserModelId"
        }
        $installerArguments = @(
            "/DAppVersion=$version", "/DBundleDir=$bundlePath", "/DAppUserModelID=$appUserModelId",
            "/O$(Join-Path $PSScriptRoot 'dist')",
            (Join-Path $PSScriptRoot 'packaging\ninemacs.iss')
        )
        & $compiler @installerArguments
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed (exit $LASTEXITCODE). The portable ZIP is still available." }
        $installerPath = Join-Path $PSScriptRoot "dist\ninemacs-$version-Setup.exe"
        if (-not (Test-Path -LiteralPath $installerPath -PathType Leaf)) { throw "The compiler did not produce $installerPath" }
        Write-Host "Installer: $installerPath"
    }
}
finally {
    Pop-Location
}
