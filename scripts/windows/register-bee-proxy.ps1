# Run `bee proxy` (official Bee CLI) hidden at login so Nexus can reach the Bee API on 127.0.0.1:8787.
# Requires: npm i -g @beeai/cli  and  bee login
param([switch]$Remove)
$TaskName = "Nexus Bee proxy"
if ($Remove) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue; Write-Host "Removed."; exit 0 }
$bee = (Get-Command bee -ErrorAction SilentlyContinue)
if (-not $bee) { Write-Host "Bee CLI not found. Run: npm i -g @beeai/cli ; bee login" -ForegroundColor Yellow; exit 1 }
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -Command `"bee proxy --idle-timeout 3600`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "bee proxy will start at login (task '$TaskName')."
