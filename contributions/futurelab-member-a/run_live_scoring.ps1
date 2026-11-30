param(
    [ValidateSet("score","status","verify")]
    [string]$Action = "status"
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "Project virtual environment not found." }
& $python (Join-Path $PSScriptRoot "score_live_predictions.py") $Action
if ($LASTEXITCODE -ne 0) { throw "Live scoring command failed: $Action" }
