param(
    [ValidateSet("capture","status")]
    [string]$Action = "status"
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Project virtual environment not found: $python"
}
if (-not $env:WIKIMEDIA_USER_AGENT) {
    $env:WIKIMEDIA_USER_AGENT = [Environment]::GetEnvironmentVariable("WIKIMEDIA_USER_AGENT", "User")
}
if ($Action -eq "capture" -and -not $env:WIKIMEDIA_USER_AGENT) {
    throw "WIKIMEDIA_USER_AGENT is not configured. See docs\PROSPECTIVE_CAPTURE_GUIDE.md."
}
& $python ".\prospective_capture.py" $Action
if ($LASTEXITCODE -ne 0) {
    throw "Prospective capture command failed with exit code $LASTEXITCODE. Inspect the run manifest; do not overwrite raw data."
}
