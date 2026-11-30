param(
    [ValidateSet("evaluate","predict","status","verify-ledger")]
    [string]$Action = "status"
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "Project virtual environment not found." }
& $python (Join-Path $PSScriptRoot "live_forecast.py") $Action
if ($LASTEXITCODE -ne 0) { throw "Live forecasting command failed: $Action" }
