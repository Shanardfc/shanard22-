# Nexus AI installer for Windows 11.  Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1
# It asks before installing anything.
$ErrorActionPreference = "Stop"
$Root = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $Root

function Ask($q) { (Read-Host "$q [y/N]") -match '^(y|yes)$' }

Write-Host "`n=== Nexus AI setup ===`n" -ForegroundColor Cyan

# 1. Python
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "Python 3.11+ is required." -ForegroundColor Yellow
    if (Ask "Install Python 3.12 with winget?") { winget install -e --id Python.Python.3.12 } else { exit 1 }
    Write-Host "Re-open PowerShell and run this script again."; exit 0
}

# 2. Virtual environment + Python packages
if (-not (Test-Path ".venv")) { py -3 -m venv .venv }
$pip = ".\.venv\Scripts\python.exe -m pip"
if (Ask "Install Python packages (FastAPI, faster-whisper, ...) into .venv?") {
    & .\.venv\Scripts\python.exe -m pip install --upgrade pip
    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    $hasNvidia = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -like "*NVIDIA*" }) -ne $null
    if ($hasNvidia -and (Ask "NVIDIA GPU found. Install CUDA 12 libraries for GPU transcription (~1 GB)?")) {
        & .\.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
    }
}

# 3. Ollama
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "Ollama (local AI runtime, free) is not installed." -ForegroundColor Yellow
    if (Ask "Install Ollama with winget?") { winget install -e --id Ollama.Ollama }
}
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    $model = "llama3.1:8b"
    if (Test-Path ".env") { $m = Select-String -Path .env -Pattern '^OLLAMA_MODEL=(.+)$'; if ($m) { $model = $m.Matches[0].Groups[1].Value.Trim() } }
    if (Ask "Download the AI model '$model' (~5 GB)?") { ollama pull $model }
}

# 4. Config
if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "Created .env - open it and paste your TELEGRAM_BOT_TOKEN." -ForegroundColor Green
}

# 5. Health check
& .\.venv\Scripts\python.exe -m nexus doctor

Write-Host "`nNext:"
Write-Host "  Start:              .\scripts\windows\start.ps1"
Write-Host "  Start at login:     .\scripts\windows\register-startup.ps1"
Write-Host "  Dashboard:          http://127.0.0.1:8765`n"
