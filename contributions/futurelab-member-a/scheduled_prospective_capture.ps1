$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not $env:WIKIMEDIA_USER_AGENT) {
    $env:WIKIMEDIA_USER_AGENT = [Environment]::GetEnvironmentVariable("WIKIMEDIA_USER_AGENT", "User")
}
if (-not $env:WIKIMEDIA_USER_AGENT) {
    throw "WIKIMEDIA_USER_AGENT is not configured in the current user's environment."
}

$logDir = Join-Path $PSScriptRoot "data\prospective\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$logPath = Join-Path $logDir ("capture_and_score_" + $stamp + ".log")
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$exitCode = 0

Start-Transcript -Path $logPath -Force | Out-Null
try {
    & (Join-Path $PSScriptRoot "run_prospective_capture.ps1") capture
    if ($LASTEXITCODE -ne 0) {
        throw "Capture returned exit code $LASTEXITCODE. Scoring was skipped."
    }

    & $python (Join-Path $PSScriptRoot "score_live_predictions.py") score
    if ($LASTEXITCODE -ne 0) {
        throw "Matured prediction scoring failed with exit code $LASTEXITCODE."
    }
}
catch {
    $exitCode = 1
    Write-Error $_
}
finally {
    Stop-Transcript | Out-Null
}
exit $exitCode
