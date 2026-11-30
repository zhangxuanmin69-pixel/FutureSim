"""FutureLab A: lag-aware live forecasting and tamper-evident prediction ledger.

This is a separate experiment from V0.2 and the original A task target.
It models a fixed two-day observation lag:
  latest observed date = prediction UTC date - 2 days
  target window = prediction UTC date + 1 .. +7 days
  label = target 7-day sum > last 7 observed-day sum

The source does not expose verified per-record publication/availability timestamps.
Collector first-seen timestamps are retained as provenance, never represented as
provider publication timestamps.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

import forecast_v02 as base

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STORE = DATA / "prospective"
LIVE = STORE / "live_v3"
PREDICTIONS = LIVE / "predictions"
CONTEXTS = LIVE / "context_bundles"
PROTOCOL = LIVE / "protocol.json"
TRAINING_RAW = DATA / "raw_pageviews.csv"
TRAINING_MANIFEST = DATA / "dataset_manifest.json"

TARGET_ID = "lag2_next7_sum_gt_last7_observed_sum_v1"
TARGET_DEFINITION = (
    "sum(views[target_start_date..target_end_date]) > "
    "sum(views[latest_observed_date-6..latest_observed_date]); "
    "two intervening calendar days are excluded"
)
HORIZON_DAYS = 7
OBSERVATION_LAG_DAYS = 2
TARGET_START_OFFSET = 3
TARGET_END_OFFSET = 9
MODELS = ["constant_0_5", "historical_rate", "v01_logistic", "relative_logistic", "hist_gradient_boosting"]
SEED = 42
ZERO_HASH = "0" * 64
SOURCE = "Wikimedia Pageviews API"
SOURCE_DOC = "https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/examples/page-metrics.html"


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json_new(path: Path, value: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone: " + value)
    return parsed.astimezone(timezone.utc)


def build_topic_samples(series: pd.Series, topic: str) -> pd.DataFrame:
    """Create lag-aware supervised samples from one complete daily series."""
    series = series.sort_index()
    series = series.reindex(pd.date_range(series.index.min(), series.index.max(), freq="D"))
    rows = []
    # 28 history days, then two excluded days, then seven target days.
    for i in range(27, len(series) - TARGET_END_OFFSET):
        history = series.iloc[i - 27:i + 1]
        future = series.iloc[i + TARGET_START_OFFSET:i + TARGET_END_OFFSET + 1]
        if history.isna().any() or future.isna().any():
            continue
        cutoff = pd.Timestamp(series.index[i])
        last7_sum = float(history.iloc[-7:].sum())
        future7_sum = float(future.sum())
        rows.append({
            "topic": topic,
            "cutoff_date": cutoff,
            "target_start": pd.Timestamp(series.index[i + TARGET_START_OFFSET]),
            "target_end": pd.Timestamp(series.index[i + TARGET_END_OFFSET]),
            "last7_sum": last7_sum,
            "future7_sum": future7_sum,
            "label_up": int(future7_sum > last7_sum),
            **base.features(history.to_numpy(dtype=float), topic, cutoff),
        })
    return pd.DataFrame(rows)


def build_training_frame(raw: pd.DataFrame) -> pd.DataFrame:
    required = {"date", "topic", "views"}
    if not required.issubset(raw.columns):
        raise ValueError("Training snapshot is missing date/topic/views")
    if raw.duplicated(["topic", "date"]).any():
        raise ValueError("Duplicate topic/date rows in training snapshot")
    if raw["views"].isna().any() or (raw["views"] < 0).any():
        raise ValueError("Null or negative training values")
    if set(raw["topic"].unique()) != set(base.TOPICS):
        raise ValueError("Training snapshot topics do not match the frozen five-topic set")
    frames = []
    for topic in base.TOPICS:
        group = raw.loc[raw["topic"] == topic]
        series = group.set_index("date")["views"].sort_index()
        frames.append(build_topic_samples(series, topic))
    frame = pd.concat(frames, ignore_index=True)
    if frame.empty:
        raise ValueError("No lag-aware training samples could be constructed")
    return frame.sort_values(["cutoff_date", "topic"]).reset_index(drop=True)


def load_training_snapshot() -> tuple[dict, pd.DataFrame]:
    manifest = read_json(TRAINING_MANIFEST)
    if sha256_file(TRAINING_RAW) != manifest["raw_sha256"]:
        raise ValueError("Frozen historical training snapshot SHA256 mismatch")
    raw = pd.read_csv(TRAINING_RAW, parse_dates=["date"])
    frame = build_training_frame(raw)
    return manifest, frame


def eligible_training(frame: pd.DataFrame, latest_observed_date: date | str) -> pd.DataFrame:
    cutoff = pd.Timestamp(latest_observed_date)
    train = frame.loc[frame["target_end"] <= cutoff].copy()
    if not train.empty and not bool((train["target_end"] <= cutoff).all()):
        raise AssertionError("Unresolved labels entered the live training set")
    return train


def fit_asof(frame: pd.DataFrame, latest_observed_date: date | str, model_id: str):
    train = eligible_training(frame, latest_observed_date)
    if len(train) < 100 or train["label_up"].nunique() < 2:
        raise ValueError("Insufficient matured training labels as of " + str(latest_observed_date))
    y = train["label_up"].astype(int)
    if model_id == "constant_0_5":
        estimator, columns = 0.5, []
    elif model_id == "historical_rate":
        estimator, columns = float(y.mean()), []
    elif model_id == "v01_logistic":
        columns = base.V01 + base.TOPIC_COLS
        estimator = make_pipeline(
            StandardScaler(),
            LogisticRegression(max_iter=1000, random_state=SEED),
        )
        estimator.fit(train[columns], y)
    elif model_id == "relative_logistic":
        columns = base.REL + base.TOPIC_COLS
        estimator = make_pipeline(
            StandardScaler(),
            LogisticRegression(C=0.1, max_iter=1000, random_state=SEED),
        )
        estimator.fit(train[columns], y)
    elif model_id == "hist_gradient_boosting":
        columns = base.REL + base.TOPIC_COLS
        estimator = HistGradientBoostingClassifier(
            max_iter=60, learning_rate=0.05, max_leaf_nodes=7,
            min_samples_leaf=40, l2_regularization=2.0,
            early_stopping=False, random_state=SEED,
        )
        estimator.fit(train[columns], y)
    else:
        raise ValueError("Unknown model: " + model_id)
    return {
        "estimator": estimator,
        "columns": columns,
        "training_samples": int(len(train)),
        "training_last_target_end": pd.Timestamp(train["target_end"].max()),
    }


def predict_probabilities(fitted, frame: pd.DataFrame) -> np.ndarray:
    if not fitted["columns"]:
        return np.full(len(frame), float(fitted["estimator"]), dtype=float)
    return fitted["estimator"].predict_proba(frame[fitted["columns"]])[:, 1]


def rolling_predictions(frame: pd.DataFrame, cutoffs: pd.DatetimeIndex) -> pd.DataFrame:
    rows = []
    for cutoff in cutoffs:
        test = frame.loc[frame["cutoff_date"] == cutoff]
        if set(test["topic"]) != set(base.TOPICS) or len(test) != len(base.TOPICS):
            raise ValueError("Missing topic rows at validation cutoff " + cutoff.date().isoformat())
        for model_id in MODELS:
            fitted = fit_asof(frame, cutoff.date(), model_id)
            probabilities = predict_probabilities(fitted, test)
            for (_, row), probability in zip(test.iterrows(), probabilities):
                rows.append({
                    "model_id": model_id,
                    "topic": row["topic"],
                    "cutoff_date": cutoff.date().isoformat(),
                    "target_start": pd.Timestamp(row["target_start"]).date().isoformat(),
                    "target_end": pd.Timestamp(row["target_end"]).date().isoformat(),
                    "training_last_target_end": fitted["training_last_target_end"].date().isoformat(),
                    "training_samples": fitted["training_samples"],
                    "probability_up": float(probability),
                    "actual_label": int(row["label_up"]),
                })
    return pd.DataFrame(rows)


def score_predictions(frame: pd.DataFrame) -> dict:
    result = {}
    for model_id, group in frame.groupby("model_id"):
        p = group["probability_up"].to_numpy(dtype=float)
        y = group["actual_label"].to_numpy(dtype=int)
        clipped = np.clip(p, 1e-15, 1 - 1e-15)
        predicted = np.where(p > 0.5, 1, np.where(p < 0.5, 0, -1))
        covered = predicted != -1
        accuracy = float(np.mean(predicted[covered] == y[covered])) if covered.any() else None
        result[model_id] = {
            "n": int(len(group)),
            "accuracy": accuracy,
            "directional_coverage": float(covered.mean()),
            "brier": float(np.mean((p - y) ** 2)),
            "log_loss": float(-np.mean(y * np.log(clipped) + (1 - y) * np.log(1 - clipped))),
            "actual_up_rate": float(y.mean()),
            "mean_probability_up": float(p.mean()),
        }
    return result


def evaluate() -> dict:
    LIVE.mkdir(parents=True, exist_ok=True)
    outputs = [
        PROTOCOL,
        LIVE / "validation_predictions.csv",
        LIVE / "exploratory_2025_predictions.csv",
        LIVE / "evaluation_metrics.json",
    ]
    if any(path.exists() for path in outputs):
        raise FileExistsError("Live model evaluation artifacts already exist; inspect them, do not overwrite")
    manifest, frame = load_training_snapshot()
    validation_dates = pd.date_range("2024-07-03", "2024-12-18", freq="7D")
    exploratory_dates = pd.date_range("2025-01-01", "2025-12-17", freq="7D")

    validation = rolling_predictions(frame, validation_dates)
    validation_scores = score_predictions(validation)
    selected = min(MODELS, key=lambda name: (validation_scores[name]["brier"], MODELS.index(name)))

    exploratory = rolling_predictions(frame, exploratory_dates)
    exploratory_scores = score_predictions(exploratory)

    validation_path = LIVE / "validation_predictions.csv"
    exploratory_path = LIVE / "exploratory_2025_predictions.csv"
    validation.to_csv(validation_path, index=False, encoding="utf-8-sig", mode="x")
    exploratory.to_csv(exploratory_path, index=False, encoding="utf-8-sig", mode="x")

    protocol = {
        "schema_version": "futurelab-live-model-protocol-v3",
        "experiment_id": "futurelab-live-lag2-v3",
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target_id": TARGET_ID,
        "target_definition": TARGET_DEFINITION,
        "horizon_days": HORIZON_DAYS,
        "observation_lag_days": OBSERVATION_LAG_DAYS,
        "target_start_offset_from_latest_observed_date": TARGET_START_OFFSET,
        "target_end_offset_from_latest_observed_date": TARGET_END_OFFSET,
        "training_rule": "training sample target_end <= latest_observed_date",
        "model_candidates": MODELS,
        "selected_model": selected,
        "selection_metric": "2024 rolling validation Brier score (lower is better)",
        "validation_cutoffs": [d.date().isoformat() for d in validation_dates],
        "validation_scores": validation_scores,
        "exploratory_2025_scores": exploratory_scores,
        "training_dataset": manifest["dataset"],
        "training_dataset_sha256": manifest["raw_sha256"],
        "training_dataset_fetched_at_utc": manifest["fetched_at_utc"],
        "training_dataset_date_range": [manifest["start_date"], manifest["end_date"]],
        "training_samples_total": int(len(frame)),
        "validation_predictions_sha256": sha256_file(validation_path),
        "exploratory_2025_predictions_sha256": sha256_file(exploratory_path),
        "live_forecast_code_sha256": sha256_file(Path(__file__)),
        "feature_helper_code_sha256": sha256_file(Path(base.__file__)),
        "random_seed": SEED,
        "probability_calibrated": False,
        "limitations": [
            "This is a new lag-aware target and must not be mixed with the V0.2 target or original A t+7 single-day target.",
            "A constant 0.5 Brier baseline is included; no fitted model is selected unless it beats this baseline on 2024 validation.",
            "2024 rolling validation is retrospective; historical publication/availability timestamps are unavailable.",
            "2025 metrics are exploratory, not a new independent confirmatory holdout.",
            "Model predict_proba outputs are not calibrated probabilities.",
            "Wikimedia pageviews are a topic-attention proxy, not real-world event probabilities.",
        ],
    }
    metrics = {
        "status": "completed",
        "selected_model": selected,
        "target_id": TARGET_ID,
        "validation_scores": validation_scores,
        "exploratory_2025_scores": exploratory_scores,
        "validation_prediction_rows": int(len(validation)),
        "exploratory_2025_prediction_rows": int(len(exploratory)),
        "training_sample_rows": int(len(frame)),
        "limitations": protocol["limitations"],
    }
    write_json_new(LIVE / "evaluation_metrics.json", metrics)
    write_json_new(PROTOCOL, protocol)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print("Frozen live model protocol:", PROTOCOL)
    return protocol


def validate_protocol() -> tuple[dict, str]:
    if not PROTOCOL.exists():
        raise FileNotFoundError("Run live_forecast.py evaluate before live prediction")
    protocol = read_json(PROTOCOL)
    if protocol.get("target_id") != TARGET_ID:
        raise ValueError("Live target protocol mismatch")
    if protocol.get("live_forecast_code_sha256") != sha256_file(Path(__file__)):
        raise ValueError("Live forecasting code changed after protocol freeze")
    if protocol.get("feature_helper_code_sha256") != sha256_file(Path(base.__file__)):
        raise ValueError("Feature helper code changed after protocol freeze")
    manifest = read_json(TRAINING_MANIFEST)
    if protocol.get("training_dataset_sha256") != manifest.get("raw_sha256"):
        raise ValueError("Training dataset no longer matches frozen live protocol")
    if sha256_file(TRAINING_RAW) != manifest.get("raw_sha256"):
        raise ValueError("Training raw snapshot hash mismatch")
    if sha256_file(LIVE / "validation_predictions.csv") != protocol["validation_predictions_sha256"]:
        raise ValueError("Frozen validation predictions changed")
    if sha256_file(LIVE / "exploratory_2025_predictions.csv") != protocol["exploratory_2025_predictions_sha256"]:
        raise ValueError("Frozen exploratory predictions changed")
    return protocol, sha256_file(PROTOCOL)


def load_latest_observations(store: Path, prediction_time: datetime) -> tuple[dict, dict, list[str]]:
    """Load only hash-verified complete captures and retain the latest observed value per day."""
    runs_dir = Path(store) / "runs"
    if not runs_dir.exists():
        raise FileNotFoundError("Prospective capture runs directory does not exist")
    state: dict[tuple[str, str], dict] = {}
    manifest_hashes = {}
    used_run_ids = []

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        manifest_path = run_dir / "manifest.json"
        event_path = run_dir / "observations.jsonl"
        if not manifest_path.exists() or not event_path.exists():
            continue
        manifest = read_json(manifest_path)
        if manifest.get("status") != "complete":
            continue
        if manifest.get("topics_requested") != base.TOPICS:
            raise ValueError("Complete capture run has an unexpected topic set: " + run_dir.name)
        request_map = {r["topic"]: r for r in manifest.get("requests", [])}
        if set(request_map) != set(base.TOPICS):
            raise ValueError("Capture manifest does not contain all five topic requests")
        for topic, request in request_map.items():
            raw_path = run_dir / request["raw_response_file"]
            if request.get("status_code") != 200 or request.get("state") != "ok":
                raise ValueError("Capture contains a non-200 topic response: " + topic)
            if not raw_path.exists() or sha256_file(raw_path) != request.get("response_sha256"):
                raise ValueError("Raw API response hash mismatch for " + topic + " in " + run_dir.name)
        events = [json.loads(line) for line in event_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(events) != manifest.get("observation_event_count"):
            raise ValueError("Capture observation count does not match manifest: " + run_dir.name)
        manifest_hashes[run_dir.name] = sha256_file(manifest_path)
        used_run_ids.append(run_dir.name)

        for event in events:
            topic, day = event.get("topic"), event.get("date")
            if topic not in base.TOPICS:
                raise ValueError("Unexpected topic in observation log")
            observed_at = parse_utc(event["observed_at_utc"])
            if observed_at > prediction_time:
                raise ValueError("Observation timestamp is later than prediction time")
            request = request_map[topic]
            if event.get("response_sha256") != request.get("response_sha256"):
                raise ValueError("Observation event is not linked to its manifest response hash")
            key = (topic, day)
            previous = state.get(key)
            first_seen = event["first_observed_at_utc"]
            if previous is None:
                state[key] = dict(
                    topic=topic, date=day, views=int(event["views"]),
                    first_observed_at_utc=first_seen,
                    observed_at_utc=event["observed_at_utc"],
                    response_sha256=event["response_sha256"],
                    run_id=event["run_id"],
                )
            else:
                previous["first_observed_at_utc"] = min(previous["first_observed_at_utc"], first_seen)
                previous_time = parse_utc(previous["observed_at_utc"])
                if observed_at == previous_time and int(event["views"]) != previous["views"]:
                    raise ValueError("Conflicting values have identical observation timestamps")
                if observed_at > previous_time:
                    state[key] = dict(
                        topic=topic, date=day, views=int(event["views"]),
                        first_observed_at_utc=previous["first_observed_at_utc"],
                        observed_at_utc=event["observed_at_utc"],
                        response_sha256=event["response_sha256"],
                        run_id=event["run_id"],
                    )
                else:
                    previous["first_observed_at_utc"] = min(previous["first_observed_at_utc"], first_seen)

    histories = {}
    latest_dates = set()
    for topic in base.TOPICS:
        rows = [value for (name, _), value in state.items() if name == topic]
        if not rows:
            raise ValueError("No complete prospective observations for " + topic)
        rows.sort(key=lambda row: row["date"])
        latest = date.fromisoformat(rows[-1]["date"])
        expected_dates = [(latest - timedelta(days=i)).isoformat() for i in range(34, -1, -1)]
        actual_dates = [row["date"] for row in rows if row["date"] in set(expected_dates)]
        if actual_dates != expected_dates:
            raise ValueError("Expected 35 consecutive observations for " + topic)
        latest_dates.add(latest)
        selected = rows[-28:]
        if len(selected) != 28:
            raise ValueError("Need exactly 28 observations for " + topic)
        histories[topic] = selected

    if len(latest_dates) != 1:
        raise ValueError("The five topics do not share the same latest observation date")
    latest_date = next(iter(latest_dates))
    expected_latest = prediction_time.date() - timedelta(days=OBSERVATION_LAG_DAYS)
    if latest_date != expected_latest:
        raise ValueError(
            "Capture is not at the frozen two-day lag: expected latest date "
            + expected_latest.isoformat() + ", got " + latest_date.isoformat()
        )
    for topic, rows in histories.items():
        for row in rows:
            age = prediction_time - parse_utc(row["observed_at_utc"])
            if age < timedelta(0) or age > timedelta(hours=24):
                raise ValueError("Input observation is stale or from the future: " + topic + " " + row["date"])
    return histories, manifest_hashes, sorted(used_run_ids)


def derive_target_window(prediction_time: datetime, latest_observed_date: date | str) -> tuple[date, date]:
    if prediction_time.tzinfo is None:
        raise ValueError("prediction_time must be timezone-aware")
    prediction_date = prediction_time.astimezone(timezone.utc).date()
    latest_date = date.fromisoformat(str(latest_observed_date))
    if latest_date != prediction_date - timedelta(days=OBSERVATION_LAG_DAYS):
        raise ValueError("Live target requires exactly two full calendar days of observation lag")
    target_start = prediction_date + timedelta(days=1)
    target_end = target_start + timedelta(days=HORIZON_DAYS - 1)
    if target_start <= prediction_date or target_start != latest_date + timedelta(days=3):
        raise ValueError("Target window is not strictly after prediction time under the frozen lag protocol")
    return target_start, target_end


def validate_history(history: list[dict], prediction_time: datetime) -> None:
    if len(history) != 28:
        raise ValueError("Context history must contain exactly 28 daily observations")
    dates = [date.fromisoformat(row["date"]) for row in history]
    if dates != [dates[0] + timedelta(days=i) for i in range(28)]:
        raise ValueError("Context history dates must be consecutive and ordered")
    for row in history:
        if int(row["views"]) < 0:
            raise ValueError("Negative pageviews are not allowed")
        if parse_utc(row["observed_at_utc"]) > prediction_time:
            raise ValueError("Context contains a value observed after prediction time")


def build_context_bundle(
    topic: str,
    history_rows: list[dict],
    prediction_time: datetime,
    experiment_id: str,
    latest_observed_date: date,
    target_start: date,
    target_end: date,
    manifest_hashes: dict,
) -> dict:
    validate_history(history_rows, prediction_time)
    history = []
    for row in history_rows:
        history.append({
            "date": row["date"],
            "timestamp": row["date"] + "T00:00:00Z",
            "value": int(row["views"]),
            "source": SOURCE,
            "available_at": None,
            "published_at": None,
            "collector_first_observed_at_utc": row["first_observed_at_utc"],
            "collector_observed_at_utc": row["observed_at_utc"],
            "response_sha256": row["response_sha256"],
            "capture_run_id": row["run_id"],
        })
    history_hash = sha256_bytes(canonical_bytes(history))
    return {
        "schema_version": "futurelab-live-context-v1",
        "experiment_id": experiment_id,
        "dataset_version": "futuresim-wikimedia-prospective-v1",
        "topic": topic,
        "metric": "daily_pageviews",
        "unit": "views",
        "prediction_time_utc": prediction_time.isoformat(timespec="seconds"),
        "latest_observed_date": latest_observed_date.isoformat(),
        "cutoff_semantics": "latest_observed_daily_value_inclusive",
        "target_start_date": target_start.isoformat(),
        "target_end_date": target_end.isoformat(),
        "horizon_days": HORIZON_DAYS,
        "observation_lag_days": OBSERVATION_LAG_DAYS,
        "target_definition": TARGET_DEFINITION,
        "history_sha256": history_hash,
        "history": history,
        "provenance": {
            "project": "en.wikipedia.org",
            "source": SOURCE,
            "source_documentation": SOURCE_DOC,
            "capture_run_ids": sorted({row["run_id"] for row in history_rows}),
            "capture_manifest_sha256": manifest_hashes,
            "record_available_at_verified": False,
            "published_at_provided": False,
            "note": (
                "available_at and published_at remain null. Collector timestamps show when this "
                "project first observed the API values, not when Wikimedia first published them."
            ),
        },
    }


def read_verified_ledger(ledger_path: Path) -> tuple[list[dict], str]:
    ledger_path = Path(ledger_path)
    if not ledger_path.exists():
        return [], ZERO_HASH
    entries = []
    previous_hash = ZERO_HASH
    seen_ids = set()
    for line_number, line in enumerate(ledger_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("sequence") != len(entries) + 1:
            raise ValueError("Prediction ledger sequence mismatch at line " + str(line_number))
        if entry.get("previous_record_sha256") != previous_hash:
            raise ValueError("Prediction ledger hash-chain predecessor mismatch at line " + str(line_number))
        body = {
            "sequence": entry["sequence"],
            "previous_record_sha256": entry["previous_record_sha256"],
            "payload": entry["payload"],
        }
        expected_hash = sha256_bytes(canonical_bytes(body))
        if entry.get("record_sha256") != expected_hash:
            raise ValueError("Prediction ledger hash mismatch at line " + str(line_number))
        experiment_id = entry["payload"]["experiment_id"]
        if experiment_id in seen_ids:
            raise ValueError("Duplicate experiment_id in prediction ledger")
        seen_ids.add(experiment_id)
        entries.append(entry)
        previous_hash = expected_hash
    return entries, previous_hash


def append_ledger(ledger_path: Path, payload: dict) -> dict:
    ledger_path = Path(ledger_path)
    entries, previous_hash = read_verified_ledger(ledger_path)
    fingerprint = payload["batch_fingerprint"]
    if any(item["payload"].get("batch_fingerprint") == fingerprint for item in entries):
        raise ValueError("An identical input snapshot and target window already has a prediction record")
    if any(item["payload"].get("experiment_id") == payload["experiment_id"] for item in entries):
        raise ValueError("experiment_id already exists in prediction ledger")
    body = {
        "sequence": len(entries) + 1,
        "previous_record_sha256": previous_hash,
        "payload": payload,
    }
    entry = {**body, "record_sha256": sha256_bytes(canonical_bytes(body))}
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return entry


def verify_ledger(ledger_path: Path, predictions_dir: Path | None = None) -> dict:
    entries, final_hash = read_verified_ledger(ledger_path)
    snapshot_checks = 0
    if predictions_dir is not None:
        for entry in entries:
            payload = entry["payload"]
            snapshot = Path(predictions_dir) / (payload["experiment_id"] + ".json")
            if not snapshot.exists():
                raise ValueError("Missing prediction snapshot: " + str(snapshot))
            saved = read_json(snapshot)
            if saved.get("payload") != payload or saved.get("ledger_record_sha256") != entry["record_sha256"]:
                raise ValueError("Prediction snapshot does not match ledger: " + str(snapshot))
            snapshot_checks += 1
    return {
        "entries": len(entries),
        "last_record_sha256": final_hash,
        "hash_chain": "valid",
        "snapshot_checks": snapshot_checks,
    }


def predict_live(now: datetime | None = None) -> dict:
    prediction_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    protocol, protocol_hash = validate_protocol()
    training_manifest, training_frame = load_training_snapshot()
    histories, manifest_hashes, run_ids = load_latest_observations(STORE, prediction_time)
    latest_date = date.fromisoformat(histories[base.TOPICS[0]][-1]["date"])
    target_start, target_end = derive_target_window(prediction_time, latest_date)

    model_id = protocol["selected_model"]
    fitted = fit_asof(training_frame, latest_date, model_id)
    baseline = fit_asof(training_frame, latest_date, "historical_rate")
    candidate_fits = {name: fit_asof(training_frame, latest_date, name) for name in MODELS}
    experiment_id = "futurelab-live-" + prediction_time.strftime("%Y%m%dT%H%M%S") + "Z-" + uuid.uuid4().hex[:8]

    bundle_dir = CONTEXTS / experiment_id
    prediction_path = PREDICTIONS / (experiment_id + ".json")
    if bundle_dir.exists() or prediction_path.exists():
        raise FileExistsError("Live experiment output already exists; refusing to overwrite")
    bundle_dir.mkdir(parents=True, exist_ok=False)
    PREDICTIONS.mkdir(parents=True, exist_ok=True)

    context_manifest_items = []
    prediction_rows = []
    feature_fingerprints = {}
    for topic in base.TOPICS:
        rows = histories[topic]
        values = np.asarray([row["views"] for row in rows], dtype=float)
        feature_values = base.features(values, topic, latest_date)
        feature_frame = pd.DataFrame([feature_values])
        probability = float(predict_probabilities(fitted, feature_frame)[0])
        baseline_probability = float(predict_probabilities(baseline, feature_frame)[0])
        candidate_probabilities = {
            name: float(predict_probabilities(candidate_fit, feature_frame)[0])
            for name, candidate_fit in candidate_fits.items()
        }
        bundle = build_context_bundle(
            topic, rows, prediction_time, experiment_id, latest_date,
            target_start, target_end, manifest_hashes,
        )
        bundle_hash = sha256_bytes(canonical_bytes(bundle))
        topic_slug = topic.lower().replace(",", "").replace(" ", "_")
        bundle_path = bundle_dir / (topic_slug + ".json")
        write_json_new(bundle_path, bundle)
        feature_hash = bundle["history_sha256"]
        feature_fingerprints[topic] = feature_hash
        context_manifest_items.append({
            "topic": topic,
            "path": str(bundle_path.relative_to(ROOT)).replace("\\", "/"),
            "sha256": bundle_hash,
            "history_sha256": feature_hash,
        })
        prediction_rows.append({
            "topic": topic,
            "latest_observed_date": latest_date.isoformat(),
            "target_start_date": target_start.isoformat(),
            "target_end_date": target_end.isoformat(),
            "last7_observed_views": int(sum(values[-7:])),
            "model_id": model_id,
            "probability_up": probability,
            "probability_calibrated": False,
            "predicted_direction": "up" if probability > 0.5 else ("down_or_equal" if probability < 0.5 else "undetermined"),
            "prediction_status": "directional_signal" if probability != 0.5 else "abstain_no_validated_directional_edge",
            "historical_rate_probability_up": baseline_probability,
            "candidate_probabilities_uncalibrated": candidate_probabilities,
            "feature_snapshot_sha256": feature_hash,
            "context_bundle_sha256": bundle_hash,
            "training_samples": fitted["training_samples"],
            "training_last_target_end": fitted["training_last_target_end"].date().isoformat(),
        })

    context_manifest = {
        "schema_version": "futurelab-live-context-manifest-v1",
        "experiment_id": experiment_id,
        "prediction_time_utc": prediction_time.isoformat(timespec="seconds"),
        "latest_observed_date": latest_date.isoformat(),
        "target_start_date": target_start.isoformat(),
        "target_end_date": target_end.isoformat(),
        "bundle_count": len(context_manifest_items),
        "bundles": context_manifest_items,
    }
    context_manifest_path = bundle_dir / "manifest.json"
    write_json_new(context_manifest_path, context_manifest)
    context_manifest_hash = sha256_file(context_manifest_path)

    fingerprint_payload = {
        "model_protocol_sha256": protocol_hash,
        "target_start_date": target_start.isoformat(),
        "target_end_date": target_end.isoformat(),
        "feature_snapshot_sha256_by_topic": feature_fingerprints,
    }
    batch_fingerprint = sha256_bytes(canonical_bytes(fingerprint_payload))
    payload = {
        "schema_version": "futurelab-live-prediction-batch-v1",
        "experiment_id": experiment_id,
        "prediction_time_utc": prediction_time.isoformat(timespec="seconds"),
        "prediction_date_utc": prediction_time.date().isoformat(),
        "latest_observed_date": latest_date.isoformat(),
        "target_start_date": target_start.isoformat(),
        "target_end_date": target_end.isoformat(),
        "horizon_days": HORIZON_DAYS,
        "observation_lag_days": OBSERVATION_LAG_DAYS,
        "target_id": TARGET_ID,
        "target_definition": TARGET_DEFINITION,
        "model_id": model_id,
        "model_protocol_sha256": protocol_hash,
        "training_dataset": training_manifest["dataset"],
        "training_dataset_sha256": training_manifest["raw_sha256"],
        "training_dataset_fetched_at_utc": training_manifest["fetched_at_utc"],
        "training_samples": fitted["training_samples"],
        "training_last_target_end": fitted["training_last_target_end"].date().isoformat(),
        "capture_run_ids": run_ids,
        "capture_manifest_sha256": manifest_hashes,
        "context_manifest_path": str(context_manifest_path.relative_to(ROOT)).replace("\\", "/"),
        "context_manifest_sha256": context_manifest_hash,
        "probability_calibrated": False,
        "batch_fingerprint": batch_fingerprint,
        "predictions": prediction_rows,
        "availability_note": (
            "Prediction inputs were observed by this collector before prediction_time_utc. "
            "Provider publication/availability timestamps remain unverified."
        ),
    }
    ledger_path = PREDICTIONS / "ledger.jsonl"
    entry = append_ledger(ledger_path, payload)
    write_json_new(prediction_path, {
        "payload": payload,
        "ledger_sequence": entry["sequence"],
        "ledger_record_sha256": entry["record_sha256"],
    })
    ledger_status = verify_ledger(ledger_path, PREDICTIONS)
    result = {
        "status": "prediction_recorded",
        "experiment_id": experiment_id,
        "prediction_time_utc": payload["prediction_time_utc"],
        "latest_observed_date": latest_date.isoformat(),
        "target_window": [target_start.isoformat(), target_end.isoformat()],
        "model_id": model_id,
        "training_samples": fitted["training_samples"],
        "training_last_target_end": fitted["training_last_target_end"].date().isoformat(),
        "predictions": prediction_rows,
        "context_bundle_directory": str(bundle_dir),
        "prediction_snapshot": str(prediction_path),
        "ledger": ledger_status,
        "warning": "Model scores are uncalibrated and have not yet received prospective outcome verification.",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def status() -> dict:
    ledger_path = PREDICTIONS / "ledger.jsonl"
    ledger = verify_ledger(ledger_path, PREDICTIONS) if ledger_path.exists() else {
        "entries": 0, "last_record_sha256": ZERO_HASH, "hash_chain": "empty", "snapshot_checks": 0
    }
    result = {
        "protocol_exists": PROTOCOL.exists(),
        "protocol_path": str(PROTOCOL),
        "ledger": ledger,
        "next_step": "Run live_forecast.py evaluate if no protocol exists, then live_forecast.py predict.",
    }
    if PROTOCOL.exists():
        protocol, protocol_hash = validate_protocol()
        result["selected_model"] = protocol["selected_model"]
        result["target_id"] = protocol["target_id"]
        result["protocol_sha256"] = protocol_hash
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["evaluate", "predict", "status", "verify-ledger"])
    args = parser.parse_args()
    if args.command == "evaluate":
        evaluate()
    elif args.command == "predict":
        predict_live()
    elif args.command == "status":
        status()
    else:
        print(json.dumps(verify_ledger(PREDICTIONS / "ledger.jsonl", PREDICTIONS), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    with threadpool_limits(limits=2):
        raise SystemExit(main())
