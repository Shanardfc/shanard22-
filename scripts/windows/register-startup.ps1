# Start Nexus automatically (hidden) when you log in to Windows.
#   powershell -ExecutionPolicy Bypass -File scripts\windows\register-startup.ps1
#   ... -Remove   to undo
param([switch]$Remove)
$TaskName = "Nexus AI"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed startup task."; exit 0
}
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path
$cmd = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Root\scripts\windows\start.ps1`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $cmd -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = "PT1M"   # give Ollama a minute to start first
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 2) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Nexus AI personal assistant" -Force | Out-Null
Write-Host "Nexus will start at login (task '$TaskName'). Logs: data\nexus.log"
Write-Host "Ollama installs its own startup entry; Bee needs 'bee proxy' running too (see docs\BEE.md)."
