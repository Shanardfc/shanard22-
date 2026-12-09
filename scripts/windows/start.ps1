# Start Nexus in this window (Ctrl+C to stop).
$Root = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $Root
# Make pip-installed CUDA libraries visible to faster-whisper (no-op if not installed)
$site = ".\.venv\Lib\site-packages\nvidia"
foreach ($d in @("cublas\bin", "cudnn\bin")) { if (Test-Path "$site\$d") { $env:PATH = (Resolve-Path "$site\$d").Path + ";" + $env:PATH } }
& .\.venv\Scripts\python.exe -m nexus run
