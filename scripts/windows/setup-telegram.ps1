# Securely connect your Telegram bot to Nexus.
#   powershell -ExecutionPolicy Bypass -File scripts\windows\setup-telegram.ps1
#
# - Asks for the bot token with hidden input (never printed, never sent anywhere except Telegram)
# - Verifies it with Telegram (getMe)
# - Finds YOUR chat ID after you message the bot, and asks you to confirm it's you
# - Saves both to .env (which git ignores) and sends a test notification
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Resolve-Path "$PSScriptRoot\..\.."
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) { Copy-Item (Join-Path $Root ".env.example") $EnvFile }

function Set-EnvValue($key, $value) {
    $lines = @(Get-Content $EnvFile)
    if ($lines -match "^$key=") { $lines = $lines -replace "^$key=.*$", "$key=$value" }
    else { $lines += "$key=$value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding ASCII
}
function Tg($method, $body = @{}) {
    $json = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Compress))
    Invoke-RestMethod -Uri "https://api.telegram.org/bot$script:Token/$method" -Method Post `
        -ContentType "application/json; charset=utf-8" -Body $json
}

Write-Host "`n=== Connect Telegram to Nexus ===`n" -ForegroundColor Cyan
Write-Host "Tip: if your token was ever shared (chat, screenshot), first send /revoke to @BotFather"
Write-Host "     and choose your bot - you'll get a fresh token and the old one stops working.`n"

# 1. Token (hidden input)
$sec = Read-Host "Paste your bot token (input is hidden)" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $script:Token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
if ($script:Token -notmatch '^\d{5,}:[A-Za-z0-9_-]{30,}$') { Write-Host "That doesn't look like a bot token." -ForegroundColor Red; exit 1 }
try { $me = (Tg "getMe").result } catch { Write-Host "Telegram rejected that token." -ForegroundColor Red; exit 1 }
Write-Host "Token OK - bot is @$($me.username)" -ForegroundColor Green
Set-EnvValue "TELEGRAM_BOT_TOKEN" $script:Token

# 2. Chat ID
Write-Host "`nNow, on your iPhone, open Telegram, find @$($me.username) and send it:  /start"
Read-Host "Press Enter after you've sent it"
$chat = $null
for ($i = 0; $i -lt 10 -and -not $chat; $i++) {
    $updates = (Tg "getUpdates" @{ timeout = 5; allowed_updates = @("message") }).result
    $chats = @($updates | Where-Object { $_.message.chat.type -eq "private" } | ForEach-Object { $_.message.chat } |
        Sort-Object id -Unique)
    if ($chats.Count -eq 1) { $chat = $chats[0] }
    elseif ($chats.Count -gt 1) {
        for ($j = 0; $j -lt $chats.Count; $j++) { Write-Host "  [$j] $($chats[$j].first_name) $($chats[$j].last_name) @$($chats[$j].username)" }
        $chat = $chats[[int](Read-Host "Several people messaged the bot. Which one is you? Number")]
    }
    if ($updates.Count -gt 0) { [void](Tg "getUpdates" @{ offset = ($updates[-1].update_id + 1); timeout = 0 }) }
    if (-not $chat) { Write-Host "  waiting for your message..."; Start-Sleep 3 }
}
if (-not $chat) { Write-Host "No message found. Send /start to @$($me.username) and run this again." -ForegroundColor Red; exit 1 }
$who = "$($chat.first_name) $($chat.last_name)".Trim() + $(if ($chat.username) { " (@$($chat.username))" } else { "" })
if ((Read-Host "Is this you: $who ? [y/N]") -notmatch '^(y|yes)$') { Write-Host "Not saved. Run again."; exit 1 }
Set-EnvValue "TELEGRAM_CHAT_ID" $chat.id
Write-Host "Chat ID saved. Nexus will only ever talk to this chat." -ForegroundColor Green

# 3. Test notification
[void](Tg "sendMessage" @{ chat_id = $chat.id; text = "Hey, it's Nexus. If you can read this on your iPhone, notifications are working. Try sending me /help." })
Write-Host "`nTest message sent - check your iPhone!" -ForegroundColor Green
Write-Host "Saved to: $EnvFile (ignored by git)."
if (Get-ScheduledTask -TaskName "Nexus AI" -ErrorAction SilentlyContinue) {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*nexus run*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Stop-ScheduledTask -TaskName "Nexus AI" -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName "Nexus AI"
    Write-Host "Nexus restarted with Telegram enabled. Your advice will now arrive on your iPhone.`n" -ForegroundColor Green
} else {
    Write-Host "Restart Nexus to pick up the change: scripts\windows\start.ps1`n"
}
$script:Token = $null
