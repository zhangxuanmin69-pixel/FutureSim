$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$taskName = "FutureLabProspectiveCaptureDaily"
$scriptPath = Join-Path $PSScriptRoot "scheduled_prospective_capture.ps1"
$powerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

if (-not (Test-Path -LiteralPath $scriptPath)) { throw "Missing scheduled capture script: $scriptPath" }
if (-not [Environment]::GetEnvironmentVariable("WIKIMEDIA_USER_AGENT", "User")) { throw "Configure WIKIMEDIA_USER_AGENT at User scope before registering the task." }
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) { throw "Task $taskName already exists. Inspect it before changing anything." }

$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$argument = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $scriptPath + '"'
$action = New-ScheduledTaskAction -Execute $powerShell -Argument $argument -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At "9:00AM"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "Daily append-only FutureLab Wikimedia pageview capture. Runs as the current user when logged in; writes immutable run snapshots and logs." | Out-Null

$task = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
[pscustomobject]@{
    TaskName = $task.TaskName
    State = $task.State
    User = $userId
    Schedule = "Daily 09:00 local machine time"
    LogonRequirement = "Current user must be logged in"
    StartWhenAvailable = $task.Settings.StartWhenAvailable
    NextRunTime = $info.NextRunTime
} | Format-List
