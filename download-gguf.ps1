<#
.SYNOPSIS
  Safely download ONE quantization of a GGUF model from Hugging Face.

.DESCRIPTION
  1. Checks your OS, free disk space, RAM / GPU memory, Python, and the `hf` CLI.
  2. Asks before installing anything (huggingface_hub) or downloading anything large.
  3. Downloads only the folder you pick (e.g. UD-Q4_K_M) - never the whole repo.
  4. Verifies the downloaded files against the repo's SHA256SUMS.txt.
  It never runs any file it downloads.

.EXAMPLE
  .\download-gguf.ps1                      # interactive: pick a quant from a list
  .\download-gguf.ps1 -Quant UD-IQ2_XS     # pick it up front
  .\download-gguf.ps1 -Quant UD-Q4_K_M -Dest D:\models
#>
param(
    [string]$Repo  = 'SC117/Qwen4-35B-A3B-abliterated-UD-GGUF',
    [string]$Quant = '',
    [string]$Dest  = (Join-Path $HOME 'models')
)

$ErrorActionPreference = 'Stop'

function Confirm-Step([string]$Question) {
    $answer = Read-Host "$Question [y/N]"
    return ($answer -match '^(y|yes)$')
}

function Write-Section([string]$Title) {
    Write-Host ''
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

# ---------------------------------------------------------------------------
# Step 1: System checks (read-only, nothing is changed)
# ---------------------------------------------------------------------------
Write-Section 'Step 1: Checking your system'

if ($env:OS -ne 'Windows_NT') {
    Write-Host 'This script is for Windows. Ask for the bash version on macOS/Linux.' -ForegroundColor Red
    exit 1
}
$osName = (Get-CimInstance Win32_OperatingSystem).Caption
Write-Host "OS:          $osName"

$ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
Write-Host "RAM:         $ramGB GB"

# Real VRAM (Win32_VideoController caps at 4 GB, so read the driver's registry value)
$vramGB = 0
$gpuKeys = Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue
foreach ($k in $gpuKeys) {
    $bytes = $k.'HardwareInformation.qwMemorySize'
    if ($bytes) {
        $gb = [math]::Round($bytes / 1GB, 1)
        Write-Host "GPU:         $($k.DriverDesc) ($gb GB VRAM)"
        if ($gb -gt $vramGB) { $vramGB = $gb }
    }
}

# Make sure the destination drive exists before checking its free space
$destFull  = [System.IO.Path]::GetFullPath($Dest)
$driveName = $destFull.Substring(0, 1)
$drive = Get-PSDrive -Name $driveName -ErrorAction SilentlyContinue
if (-not $drive) {
    Write-Host "Drive ${driveName}: not found." -ForegroundColor Red
    exit 1
}
$freeGB = [math]::Round($drive.Free / 1GB, 1)
Write-Host "Destination: $destFull"
Write-Host "Free space:  $freeGB GB on ${driveName}:"

# Python
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) {
    Write-Host 'Python:      NOT FOUND. Install it from https://www.python.org/downloads/ and re-run.' -ForegroundColor Red
    exit 1
}
Write-Host "Python:      $(& $python.Source --version 2>&1)"

# hf CLI
$hf = Get-Command hf -ErrorAction SilentlyContinue
if ($hf) {
    Write-Host "hf CLI:      found ($($hf.Source))" -ForegroundColor Green
} else {
    Write-Host 'hf CLI:      NOT installed' -ForegroundColor Yellow
}

# ---------------------------------------------------------------------------
# Step 2: Install huggingface_hub only if missing, and only with permission
# ---------------------------------------------------------------------------
if (-not $hf) {
    Write-Section 'Step 2: Install the Hugging Face CLI'
    Write-Host 'This will run:  python -m pip install -U huggingface_hub'
    Write-Host '(A small Python package, about 1 MB plus a few dependencies.)'
    if (-not (Confirm-Step 'Install it now?')) {
        Write-Host 'OK - nothing installed. Exiting.'
        exit 0
    }
    & $python.Source -m pip install -U huggingface_hub
    # pip puts hf.exe in Python's Scripts folder, which may not be on PATH yet
    $scripts = & $python.Source -c "import sysconfig; print(sysconfig.get_path('scripts'))"
    $userScripts = & $python.Source -c "import sysconfig,os; print(sysconfig.get_path('scripts', os.name + '_user'))"
    $env:Path = "$scripts;$userScripts;$env:Path"
    $hf = Get-Command hf -ErrorAction SilentlyContinue
    if (-not $hf) {
        Write-Host 'Installed, but hf was not found on PATH. Open a new PowerShell window and re-run.' -ForegroundColor Red
        exit 1
    }
    Write-Host 'hf CLI installed.' -ForegroundColor Green
}

# ---------------------------------------------------------------------------
# Step 3: Choose ONE quantization (sizes fetched live from Hugging Face)
# ---------------------------------------------------------------------------
Write-Section 'Step 3: Choose a quantization'
$tree = Invoke-RestMethod "https://huggingface.co/api/models/$Repo/tree/main?recursive=true"
$ggufs = $tree | Where-Object { $_.type -eq 'file' -and $_.path -match '^(UD-[^/]+)/.+\.gguf$' }
$quants = $ggufs | Group-Object { ($_.path -split '/')[0] } | ForEach-Object {
    [pscustomobject]@{
        Quant = $_.Name
        Files = $_.Count
        GB    = [math]::Round((($_.Group | Measure-Object size -Sum).Sum) / 1GB, 1)
    }
} | Sort-Object GB

$budgetGB = $ramGB + $vramGB
$i = 1
foreach ($q in $quants) {
    $note = ''
    if ($q.GB -gt $budgetGB) { $note = '  <- bigger than your RAM+VRAM, will be extremely slow' }
    elseif ($q.GB -gt $vramGB) { $note = '  <- will not fit in VRAM alone (partial CPU offload)' }
    Write-Host ("  {0,2}. {1,-12} {2,6} GB  ({3} files){4}" -f $i, $q.Quant, $q.GB, $q.Files, $note)
    $i++
}

if (-not $Quant) {
    $pick = Read-Host 'Type the number or name of the quantization you want'
    if ($pick -match '^\d+$' -and [int]$pick -ge 1 -and [int]$pick -le $quants.Count) {
        $Quant = $quants[[int]$pick - 1].Quant
    } else {
        $Quant = $pick.Trim()
    }
}
$chosen = $quants | Where-Object { $_.Quant -eq $Quant }
if (-not $chosen) {
    Write-Host "'$Quant' is not one of the folders listed above." -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# Step 4: Safety checks, then confirm the big download
# ---------------------------------------------------------------------------
Write-Section 'Step 4: Confirm download'
$target = Join-Path $destFull ($Repo -replace '/', '__')
Write-Host "Repo:        $Repo"
Write-Host "Quant:       $($chosen.Quant)  ($($chosen.Files) files, $($chosen.GB) GB)"
Write-Host "Saving to:   $target"

if ($chosen.GB + 5 -gt $freeGB) {
    Write-Host "Not enough disk space: need about $($chosen.GB + 5) GB (incl. 5 GB headroom), have $freeGB GB." -ForegroundColor Red
    exit 1
}
if ($chosen.GB -gt $budgetGB) {
    Write-Host ''
    Write-Host "WARNING: this model ($($chosen.GB) GB) is larger than your RAM + VRAM ($budgetGB GB)." -ForegroundColor Yellow
    Write-Host 'It will download fine, but running it will be extremely slow or fail to load.' -ForegroundColor Yellow
}

Write-Host ''
Write-Host 'This will run:'
Write-Host "  hf download $Repo --include `"$($chosen.Quant)/*`" --include SHA256SUMS.txt --local-dir `"$target`""
if (-not (Confirm-Step "Download $($chosen.GB) GB now?")) {
    Write-Host 'OK - nothing downloaded. Exiting.'
    exit 0
}

New-Item -ItemType Directory -Force -Path $target | Out-Null
& $hf.Source download $Repo --include "$($chosen.Quant)/*" --include 'SHA256SUMS.txt' --local-dir $target
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Download failed or was interrupted. Re-run the same command to resume.' -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# Step 5: Verify checksums (read-only)
# ---------------------------------------------------------------------------
Write-Section 'Step 5: Verifying files'
$sumsFile = Join-Path $target 'SHA256SUMS.txt'
$expected = @{}
if (Test-Path $sumsFile) {
    foreach ($line in Get-Content $sumsFile) {
        if ($line -match '^([0-9a-fA-F]{64})\s+\*?(.+)$') {
            $expected[($Matches[2].Trim() -replace '\\', '/' -replace '^\./', '')] = $Matches[1].ToLower()
        }
    }
}
$allOk = $true
foreach ($f in $ggufs | Where-Object { $_.path -like "$($chosen.Quant)/*" }) {
    $local = Join-Path $target $f.path
    if (-not (Test-Path $local)) { Write-Host "MISSING  $($f.path)" -ForegroundColor Red; $allOk = $false; continue }
    Write-Host "Hashing  $($f.path) (this takes a minute)..."
    $hash = (Get-FileHash $local -Algorithm SHA256).Hash.ToLower()
    $want = $expected[$f.path]
    if (-not $want) { $want = $expected[(Split-Path $f.path -Leaf)] }
    if (-not $want) { Write-Host "NO CHECKSUM LISTED for $($f.path)" -ForegroundColor Yellow }
    elseif ($hash -eq $want) { Write-Host "OK       $($f.path)" -ForegroundColor Green }
    else { Write-Host "MISMATCH $($f.path) - delete it and re-download" -ForegroundColor Red; $allOk = $false }
}

Write-Section 'Done'
if ($allOk) {
    Write-Host "Model saved in: $target\$($chosen.Quant)" -ForegroundColor Green
    Write-Host 'To use it in LM Studio, run:  lms import "<path to the -00001-of- file>"'
} else {
    Write-Host 'Some files are missing or failed verification - see above.' -ForegroundColor Red
}
