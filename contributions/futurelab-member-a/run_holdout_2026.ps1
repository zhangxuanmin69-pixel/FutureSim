$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

$contact = Read-Host "Wikimedia User-Agent contact email (used only for this run)"
if ($contact -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') {
    throw "Invalid email format. Run this script again and enter a valid contact email."
}

$env:WIKIMEDIA_USER_AGENT = "FutureSimForecastLab/0.2 (contact: $contact)"
try {
    Write-Host "Step 1/2: Download frozen 2026 historical data..." -ForegroundColor Cyan
    & $python ".\holdout_v02.py" download
    if ($LASTEXITCODE -ne 0) { throw "2026 data download failed. Inspect the error; do not delete partial artifacts." }

    Write-Host "Step 2/2: Run the frozen 2026 backtest..." -ForegroundColor Cyan
    & $python ".\holdout_v02.py" evaluate
    if ($LASTEXITCODE -ne 0) { throw "2026 backtest failed. Preserve the current files and inspect the error." }

    Write-Host "Completed. Results: data\v02\holdout_2026\metrics.json and predictions.csv" -ForegroundColor Green
} finally {
    Remove-Item Env:WIKIMEDIA_USER_AGENT -ErrorAction SilentlyContinue
}
