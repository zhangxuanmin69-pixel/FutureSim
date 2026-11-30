$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

$tests = @(
    ".\tests\test_forecast_v02.py",
    ".\tests\test_no_leakage.py",
    ".\tests\test_forecast_spec_v01.py",
    ".\tests\test_prospective_capture.py",
    ".\tests\test_live_forecast.py",
    ".\tests\test_score_live_predictions.py",
    ".\tests\test_live_contracts.py"
)
foreach ($test in $tests) {
    Write-Host ("RUN " + $test) -ForegroundColor Cyan
    & $python $test
    if ($LASTEXITCODE -ne 0) { throw "Test failed: $test" }
}

Write-Host "Python compile checks" -ForegroundColor Cyan
& $python -m py_compile ".\prospective_capture.py" ".\live_forecast.py" ".\score_live_predictions.py" ".\tests\test_live_forecast.py" ".\tests\test_score_live_predictions.py" ".\tests\test_live_contracts.py"
if ($LASTEXITCODE -ne 0) { throw "Python compile check failed." }

Write-Host "Frozen 2026 protocol integrity" -ForegroundColor Cyan
& $python -c "import holdout_v02 as h; p=h.protocol_checked(); print('protocol_integrity=PASS'); print('model='+p['model_id']); print('cutoffs='+str(len(p['cutoff_dates'])))"
if ($LASTEXITCODE -ne 0) { throw "Frozen 2026 protocol integrity failed." }

Write-Host "Live V3 model protocol and prediction ledger" -ForegroundColor Cyan
& $python ".\live_forecast.py" status
if ($LASTEXITCODE -ne 0) { throw "Live V3 protocol validation failed." }
& $python ".\live_forecast.py" verify-ledger
if ($LASTEXITCODE -ne 0) { throw "Live prediction ledger verification failed." }

Write-Host "Delayed scoring ledger" -ForegroundColor Cyan
& $python ".\score_live_predictions.py" status
if ($LASTEXITCODE -ne 0) { throw "Score ledger status failed." }
& $python ".\score_live_predictions.py" verify
if ($LASTEXITCODE -ne 0) { throw "Score ledger verification failed." }

Write-Host "Contract JSON syntax" -ForegroundColor Cyan
& $python -c "import json,pathlib; files=[pathlib.Path('contracts/live_context_bundle.schema.json'),pathlib.Path('contracts/live_prediction_batch.schema.json'),pathlib.Path('contracts/live_agent_signal.schema.json')]; [json.loads(p.read_text(encoding='utf-8')) for p in files]; print('contract_json=PASS; count='+str(len(files)))"
if ($LASTEXITCODE -ne 0) { throw "Contract JSON syntax failed." }

Write-Host "PowerShell syntax checks" -ForegroundColor Cyan
$scriptPaths = @(
    ".\run_prospective_capture.ps1",
    ".\scheduled_prospective_capture.ps1",
    ".\register_prospective_capture_task.ps1",
    ".\run_live_forecast.ps1",
    ".\run_live_scoring.ps1",
    ".\verify_a_group.ps1"
)
foreach ($path in $scriptPaths) {
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $path), [ref]$tokens, [ref]$errors) | Out-Null
    if ($errors.Count -gt 0) {
        $errors | ForEach-Object { $_.Message }
        throw "PowerShell syntax failed: $path"
    }
}
Write-Host "POWERSHELL_PARSE=PASS" -ForegroundColor Green
Write-Host "ALL A GROUP CHECKS PASSED (50 Python unit tests across seven suites)" -ForegroundColor Green
