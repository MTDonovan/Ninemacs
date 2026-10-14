#requires -Version 5.1
<#
.SYNOPSIS
Creates a source ZIP containing every tracked or non-ignored file.

.EXAMPLE
.\package-source.ps1

.EXAMPLE
.\package-source.ps1 -DestinationDirectory C:\Backups
#>
[CmdletBinding()]
param(
    [string]$DestinationDirectory = (Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::UserProfile)) 'Downloads')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-Git {
    param(
        [Parameter(Mandatory)]
        [string[]]$Arguments
    )

    $output = & git @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Git command failed (exit $LASTEXITCODE): git $($Arguments -join ' ')"
    }

    return $output
}

if ($null -eq (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
    throw 'Git is required to determine which files are not ignored.'
}

$repositoryRoot = (Invoke-Git -Arguments @('-C', $PSScriptRoot, 'rev-parse', '--show-toplevel')).Trim()
$relativePaths = Invoke-Git -Arguments @('-C', $repositoryRoot, 'ls-files', '--cached', '--others', '--exclude-standard')

if ($relativePaths.Count -eq 0) {
    throw 'Git did not find any tracked or non-ignored files to package.'
}

New-Item -ItemType Directory -Path $DestinationDirectory -Force | Out-Null

$repositoryName = 'ninemacs'
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$archiveStem = "$repositoryName-source-$timestamp"
$archivePath = Join-Path $DestinationDirectory "$archiveStem.zip"
$suffix = 1
while (Test-Path -LiteralPath $archivePath) {
    $archivePath = Join-Path $DestinationDirectory "$archiveStem-$suffix.zip"
    $suffix++
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = $null
$failure = $null

try {
    $archive = [System.IO.Compression.ZipFile]::Open(
        $archivePath,
        [System.IO.Compression.ZipArchiveMode]::Create
    )

    foreach ($relativePath in $relativePaths) {
        if ([string]::IsNullOrWhiteSpace($relativePath) -or
            [System.IO.Path]::IsPathRooted($relativePath) -or
            $relativePath -split '[\\/]' -contains '..') {
            throw "Git returned an unsafe repository path: $relativePath"
        }

        $sourcePath = Join-Path $repositoryRoot $relativePath
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "Cannot package '$relativePath' because it is not a file in the working tree."
        }

        $entryName = "$repositoryName/$($relativePath -replace '\\', '/')"
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive,
            $sourcePath,
            $entryName,
            [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
    }
}
catch {
    $failure = $_
}
finally {
    if ($null -ne $archive) {
        $archive.Dispose()
    }
}

if ($null -ne $failure) {
    if (Test-Path -LiteralPath $archivePath) {
        Remove-Item -LiteralPath $archivePath -Force
    }

    throw $failure
}

Write-Host "Source ZIP: $archivePath"
