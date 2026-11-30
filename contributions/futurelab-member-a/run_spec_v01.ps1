$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

& $python ".\tests\test_forecast_spec_v01.py"
if ($LASTEXITCODE -ne 0) { throw "Original-target tests failed." }

& $python ".\forecast_spec_v01.py"
if ($LASTEXITCODE -ne 0) { throw "Original-target backtest failed. Preserve existing files and inspect the error." }

Write-Host "Completed. Results: data\spec_v01\" -ForegroundColor Green
