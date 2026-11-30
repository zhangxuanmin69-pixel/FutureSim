# FutureSim - Member A: Forecasting and Backtesting

A self-contained contribution for the forecasting/data workstream. The existing
MiroFish backend and frontend are not modified.

Start with PACKAGE_README.md and docs/A_GROUP_SPEC_ALIGNMENT.md.
The original t+7 single-day target, team V0.2 seven-day sum target and Live V3
lag-aware target are separate experiments; do not combine their metrics.

## Reproduce (Windows, PowerShell, Python 3.13)

    cd contributions/futurelab-member-a
    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\verify_a_group.ps1

For B/C handoff see docs/A_TO_BC_HANDOFF_20261126.md and
docs/A_TO_BC_HANDOFF_LIVE_20261129.md. Only feed cutoff-truncated ContextBundles
to the Agent. The historical raw data and labeled backtest results in this
directory are for A-side reproduction and C-side evaluation, not Agent input.
Do not give an Agent access to this entire directory during blinded evaluation.

## Status

The local acceptance run reported 50 tests passing. Independent 2026 testing
for the original target and the real B AgentSignal incremental experiment
remain outstanding. Live V3 selected the constant 0.5 abstention baseline;
prospective scoring is pending. This contribution is not a claim of proven
predictive skill or a completed Agent integration.

The original local delivery archive remains intact. This public version omits
the three Word design copies (privacy precaution), superseded live/live_v2
artifacts, and the original manifest; a new manifest covers the published
files. Markdown design/alignment/handoff reports are retained. No environment,
credentials, logs, or virtual environment are included. Historical availability
timestamps are not verified by the data provider.
