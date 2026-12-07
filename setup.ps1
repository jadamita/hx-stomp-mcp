param([switch]$RegisterCodex)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot '.venv312/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    py -3.12 -m venv (Join-Path $projectRoot '.venv312')
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 and its py launcher, then rerun setup.' }
}
& $python -m pip install -r (Join-Path $projectRoot 'requirements.lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }

$toolRoot = Join-Path $projectRoot 'tools'
New-Item -ItemType Directory -Path $toolRoot -Force | Out-Null
$helperDir = Join-Path $toolRoot 'persistent'
$helper = Join-Path $helperDir 'hx-session.exe'
$helperHash = '5a53cecc8ef3546ed6bb430ba8afdf11d9f238618fbb83ee04d9fed2a89e1dcb'
if (-not (Test-Path -LiteralPath $helper)) {
    $archive = Join-Path $toolRoot 'hx-session-windows-x64.zip'
    Invoke-WebRequest 'https://github.com/jadamita/hx-stomp-mcp/releases/download/v0.1.0/hx-session-windows-x64.zip' -OutFile $archive
    Expand-Archive -LiteralPath $archive -DestinationPath $helperDir -Force
}
if ((Get-FileHash -LiteralPath $helper -Algorithm SHA256).Hash.ToLowerInvariant() -ne $helperHash) {
    throw 'Native helper checksum mismatch. Nothing was executed; inspect or rebuild it from source.'
}

$cliDir = Join-Path $toolRoot 'tonepush-v0.13.0'
$cli = Join-Path $cliDir 'tonepush-v0.13.0-x86_64-pc-windows-msvc/tonepush.exe'
if (-not (Test-Path -LiteralPath $cli)) {
    $archive = Join-Path $toolRoot 'tonepush-v0.13.0.zip'
    Invoke-WebRequest 'https://github.com/crmne/tonepush/releases/download/v0.13.0/tonepush-v0.13.0-x86_64-pc-windows-msvc.zip' -OutFile $archive
    if ((Get-FileHash -LiteralPath $archive).Hash.ToLowerInvariant() -ne '27eb315e13354a5894c1a159aaf445db4f4b849630b192809f97d8437b5fee93') {
        throw 'Upstream CLI archive checksum mismatch.'
    }
    Expand-Archive -LiteralPath $archive -DestinationPath $cliDir -Force
}
if ((Get-FileHash -LiteralPath $cli).Hash.ToLowerInvariant() -ne 'a6fce4c7014389d295b9f679c7e16c364fb02b7836d9faa47363094130787eba') {
    throw 'Upstream CLI executable checksum mismatch.'
}

if ($RegisterCodex) {
    codex mcp add hx_stomp_xl --env 'HX_USB_BACKEND=persistent' -- $python (Join-Path $projectRoot 'server.py')
    if ($LASTEXITCODE -ne 0) { throw 'Codex registration failed. Check that codex is on PATH.' }
    Write-Host 'Registered hx_stomp_xl. Restart Codex to load the tools.'
}
Write-Host 'Setup complete. Close HX Edit before using live tools. No pedal commands were sent.'
