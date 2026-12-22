# Installs everything into this folder. Safe to run again. Nothing here needs administrator rights.
param([switch]$DesktopIcon, [switch]$NoGpu, [switch]$SkipModels)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$nocaCommit = '72b437056c411ef82189919955a30ce6ed541798'   # NOCA version this project was tested with

function Invoke-Step($what, [scriptblock]$do) {
    Write-Host "`n== $what" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    & $do
    if ($LASTEXITCODE -ne 0) { throw "Failed: $what" }
}

if ($root.Length -gt 80) { throw "This folder's path is too long for Windows ($($root.Length) characters). Move it somewhere short, such as C:\noca-voice, and run setup again." }
foreach ($need in @(@('git', 'https://git-scm.com'), @('uv', 'https://docs.astral.sh/uv'), @('claude', 'https://code.claude.com'))) {
    if (-not (Get-Command $need[0] -ErrorAction SilentlyContinue)) { throw "'$($need[0])' is missing. Install it from $($need[1]) and run setup again." }
}
Set-Location $root
$py = "$root\.venv\Scripts\python.exe"

if (-not (Test-Path noca\controllers)) {
    Invoke-Step 'Downloading NVIDIA NOCA' {
        git init -q noca
        git -C noca config core.longpaths true
        git -C noca config core.autocrlf false
        git -C noca fetch -q --depth 1 https://github.com/NVIDIA/NOCA.git $nocaCommit
        if ($LASTEXITCODE -eq 0) { git -C noca -c advice.detachedHead=false checkout -q FETCH_HEAD }
        if ($LASTEXITCODE -eq 0) { git -C noca apply "$root\patches\noca-fast-screenshots.patch" }
    }
}
Invoke-Step "Installing NOCA's computer controller" {
    if (-not (Test-Path noca\controllers\.venv)) { uv venv -q --python 3.12 noca\controllers\.venv }
    uv pip install -q --python noca\controllers\.venv\Scripts\python.exe -r noca\controllers\computer_controller\requirements.txt
}
Invoke-Step 'Installing the voice app' {
    if (-not (Test-Path .venv)) { uv venv -q --python 3.12 .venv }
    uv pip install -q --python $py -r requirements.txt
}
$gpu = -not $NoGpu -and (Get-Command nvidia-smi -ErrorAction SilentlyContinue)
if ($gpu) { Invoke-Step 'Installing graphics card libraries (about 1 GB)' { uv pip install -q --python $py -r requirements-gpu.txt } }
Invoke-Step 'Creating the private certificate and token' { & $py credentials.py }
if (-not $SkipModels) {
    $models = if ($gpu) { 'base.en', 'large-v3-turbo' } else { 'base.en', 'small' }
    Invoke-Step "Downloading speech models: $($models -join ', ')" {
        $env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
        foreach ($m in $models) { if ($LASTEXITCODE -eq 0) { & $py -c "import sys; from faster_whisper import download_model; download_model(sys.argv[1])" $m } }
    }
}
Invoke-Step 'Checking the voice rules' { & $py tests\test_decide.py }
if ($DesktopIcon) { Invoke-Step 'Adding the Desktop icon' { & $py app.py --shortcut "$([Environment]::GetFolderPath('Desktop'))\Voice Agent.lnk" } }
Write-Host "`nDone. Start it with app.vbs. If you have not used Claude Code yet, run 'claude' once and sign in first." -ForegroundColor Green
