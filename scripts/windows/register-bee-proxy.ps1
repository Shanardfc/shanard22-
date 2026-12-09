# Run `bee proxy` (official Bee CLI) hidden at login so Nexus can reach the Bee API on 127.0.0.1:8787.
# Requires: npm i -g @beeai/cli  and  bee login
param([switch]$Remove)
$TaskName = "Nexus Bee proxy"
if ($Remove) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue; Write-Host "Removed."; exit 0 }
# Use bee.cmd via cmd.exe: the bee.ps1 shim is blocked when PowerShell's execution policy is Restricted.
$bee = (Get-Command bee.cmd -ErrorAction SilentlyContinue)
if (-not $bee) { Write-Host "Bee CLI not found. Run: npm.cmd i -g @beeai/cli ; bee.cmd login" -ForegroundColor Yellow; exit 1 }
$log = Join-Path $env:USERPROFILE "bee-proxy.log"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"`"$($bee.Source)`" proxy --idle-timeout 0 > `"$log`" 2>&1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "bee proxy will start at login (task '$TaskName')."
