# Switch Nexus's AI to Claude (Anthropic). Your local AI stays installed as the backup.
#   powershell -ExecutionPolicy Bypass -File scripts\windows\setup-claude.ps1
#
# - Get a key at https://console.anthropic.com -> API Keys (a Console account, separate from claude.ai; add credit there)
# - The key is typed with hidden input, checked with Anthropic, and saved only to .env on this PC (git ignores it)
# - With -Both: everything stays local, and Claude ALSO coaches you live (its pings start with "Claude Live")
# - To go back to fully local: set NEXUS_AI=local in .env (or run this script with -Off)
param([switch]$Off, [switch]$Both)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Resolve-Path "$PSScriptRoot\..\.."
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) { Copy-Item (Join-Path $Root ".env.example") $EnvFile }
function Set-EnvValue($key, $value) {
    $lines = @(Get-Content $EnvFile)
    if ($lines -match "^$key=") { $lines = $lines -replace "^$key=.*$", "$key=$value" } else { $lines += "$key=$value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding ASCII
}
function Restart-Nexus {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*nexus run*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Stop-ScheduledTask -TaskName 'Nexus AI' -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName 'Nexus AI' -ErrorAction SilentlyContinue
}
if ($Off) { Set-EnvValue "NEXUS_AI" "local"; Restart-Nexus; Write-Host "Nexus is fully local again." -ForegroundColor Green; exit 0 }

Write-Host "`n=== Use Claude for Nexus ===`n" -ForegroundColor Cyan
if ($Both) { Write-Host "While live mode is on, what Bee hears in a conversation will also be sent to Anthropic (Claude) for live coaching." }
else { Write-Host "Your conversation transcripts, chats and memory snippets will be sent to Anthropic to be analysed." }
$sec = Read-Host "Paste your Anthropic API key (input is hidden)" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $Key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
if ($Key -notmatch '^sk-ant-') { Write-Host "That doesn't look like an Anthropic API key (sk-ant-...)." -ForegroundColor Red; exit 1 }
try {
    Invoke-RestMethod -Uri "https://api.anthropic.com/v1/models?limit=1" -Headers @{ "x-api-key" = $Key; "anthropic-version" = "2023-06-01" } | Out-Null
} catch { Write-Host "Anthropic rejected that key: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }
Write-Host "Key OK." -ForegroundColor Green
& (Join-Path $Root ".venv\Scripts\python.exe") -m pip install -q "anthropic>=2.19"
Set-EnvValue "ANTHROPIC_API_KEY" $Key
if ($Both) { Set-EnvValue "NEXUS_AI" "both" } else { Set-EnvValue "NEXUS_AI" "claude" }
Restart-Nexus
if ($Both) { Write-Host "Done. Claude now coaches you live next to the local AI (pings start with 'Claude Live')." -ForegroundColor Green }
else { Write-Host "Done. Nexus now uses Claude (local AI as backup). Text your bot to try it." -ForegroundColor Green }
