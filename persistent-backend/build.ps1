param([string]$Target = '')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$targetDirectory = Join-Path $PSScriptRoot 'target'
$buildArgs = @('build', '--locked', '--release', '--manifest-path', (Join-Path $PSScriptRoot 'Cargo.toml'), '--target-dir', $targetDirectory, '-p', 'tonepush-cli')
if ($Target) { $buildArgs += @('--target', $Target) }
& cargo @buildArgs
if ($LASTEXITCODE -ne 0) { throw 'Backend build failed. Install Rust and the compiler/linker for the requested Windows target.' }
$binaryDirectory = if ($Target) { Join-Path $targetDirectory "$Target/release" } else { Join-Path $targetDirectory 'release' }
$binary = Join-Path $binaryDirectory 'tonepush.exe'
$destination = Join-Path $projectRoot 'tools/persistent'
New-Item -ItemType Directory -Path $destination -Force | Out-Null
Copy-Item -LiteralPath $binary -Destination (Join-Path $destination 'hx-session.exe')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'LICENSE') -Destination $destination
Get-FileHash -LiteralPath (Join-Path $destination 'hx-session.exe')
