"""FutureLab: delayed, stability-gated scoring for immutable live predictions.

A prediction is scored only when:
1. its complete target window has ended;
2. the latest observed daily date is at least seven days beyond target_end;
3. each target day has at least two complete captures at least 24 hours apart;
4. the latest two observed values for each target day agree.

This is a project-level stability rule, not a claim that Wikimedia values are provider-final.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import live_forecast as live
import forecast_v02 as base

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "data" / "prospective"
LIVE = STORE / "live_v3"
PREDICTIONS = LIVE / "predictions"
SCORES = LIVE / "scores"
SCORE_LEDGER = SCORES / "ledger.jsonl"
STABILITY_DAYS = 7
MIN_CAPTURE_GAP_HOURS = 24
ZERO_HASH = "0" * 64


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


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
        raise ValueError("Timestamp must include timezone: " + value)
    return parsed.astimezone(timezone.utc)


def load_verified_capture_history(store: Path = STORE) -> tuple[dict, date, list[str]]:
    """Return every verified observation event, preserving all revisions."""
    runs_dir = Path(store) / "runs"
    if not runs_dir.exists():
        raise FileNotFoundError("Prospective runs directory not found")
    state: dict[tuple[str, str], list[dict]] = {}
    latest_dates = set()
    used_runs = []

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        manifest_path = run_dir / "manifest.json"
        event_path = run_dir / "observations.jsonl"
        if not manifest_path.exists() or not event_path.exists():
            continue
        manifest = live.read_json(manifest_path)
        if manifest.get("status") != "complete":
            continue
        if manifest.get("topics_requested") != base.TOPICS:
            raise ValueError("Unexpected topic set in " + run_dir.name)
        requests = {item["topic"]: item for item in manifest.get("requests", [])}
        if set(requests) != set(base.TOPICS):
            raise ValueError("Incomplete topic request manifest in " + run_dir.name)
        for topic, request in requests.items():
            raw_path = run_dir / request["raw_response_file"]
            if request.get("status_code") != 200 or request.get("state") != "ok":
                raise ValueError("Non-success response in completed run: " + topic)
            if not raw_path.exists() or sha256_file(raw_path) != request.get("response_sha256"):
                raise ValueError("Raw response hash mismatch: " + run_dir.name + "/" + topic)

        events = [
            json.loads(line)
            for line in event_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(events) != manifest.get("observation_event_count"):
            raise ValueError("Observation count mismatch in " + run_dir.name)
        seen_in_run = set()
        for event in events:
            topic, day = event.get("topic"), event.get("date")
            if topic not in base.TOPICS:
                raise ValueError("Unexpected topic in event log")
            key = (topic, day)
            if key in seen_in_run:
                raise ValueError("Duplicate topic/date event within one run")
            seen_in_run.add(key)
            request = requests[topic]
            if event.get("response_sha256") != request.get("response_sha256"):
                raise ValueError("Event response hash does not match manifest")
            if event.get("http_status") != 200:
                raise ValueError("Non-200 event in complete capture")
            state.setdefault(key, []).append({
                "topic": topic,
                "date": day,
                "views": int(event["views"]),
                "observed_at_utc": event["observed_at_utc"],
                "first_observed_at_utc": event["first_observed_at_utc"],
                "response_sha256": event["response_sha256"],
                "run_id": event["run_id"],
            })
        used_runs.append(run_dir.name)

    for topic in base.TOPICS:
        dates = [date.fromisoformat(day) for name, day in state if name == topic]
        if not dates:
            raise ValueError("No verified observations for " + topic)
        latest_dates.add(max(dates))
    if len(latest_dates) != 1:
        raise ValueError("Topics do not share a common latest observed date")
    latest_date = next(iter(latest_dates))
    for observations in state.values():
        observations.sort(key=lambda item: (parse_utc(item["observed_at_utc"]), item["run_id"]))
    return state, latest_date, sorted(used_runs)


def stable_value_for_day(
    observations: list[dict],
    *,
    min_gap_hours: float = MIN_CAPTURE_GAP_HOURS,
) -> dict | None:
    """Require two latest distinct capture runs to agree at least 24h apart."""
    ordered = sorted(
        observations,
        key=lambda item: (parse_utc(item["observed_at_utc"]), item["run_id"]),
    )
    if len(ordered) < 2:
        return None
    latest, previous = ordered[-1], ordered[-2]
    if latest["run_id"] == previous["run_id"]:
        return None
    gap_hours = (
        parse_utc(latest["observed_at_utc"]) - parse_utc(previous["observed_at_utc"])
    ).total_seconds() / 3600.0
    if gap_hours < min_gap_hours:
        return None
    if int(latest["views"]) != int(previous["views"]):
        return None
    revision_count = sum(
        int(left["views"]) != int(right["views"])
        for left, right in zip(ordered, ordered[1:])
    )
    return {
        "date": latest["date"],
        "views": int(latest["views"]),
        "latest_observed_at_utc": latest["observed_at_utc"],
        "latest_run_id": latest["run_id"],
        "previous_run_id": previous["run_id"],
        "previous_observed_at_utc": previous["observed_at_utc"],
        "capture_gap_hours": round(gap_hours, 3),
        "observations_count": len(ordered),
        "revision_count": revision_count,
        "latest_two_values_equal": True,
    }


def make_score_payload(
    prediction_payload: dict,
    observation_state: dict,
    latest_observed_date: date,
    score_time: datetime,
) -> dict | None:
    target_start = date.fromisoformat(prediction_payload["target_start_date"])
    target_end = date.fromisoformat(prediction_payload["target_end_date"])
    expected_days = [target_start + timedelta(days=i) for i in range(7)]
    if len(expected_days) != 7 or expected_days[-1] != target_end:
        raise ValueError("Prediction target window is not exactly seven days")
    if latest_observed_date < target_end + timedelta(days=STABILITY_DAYS):
        return None

    scored_topics = []
    for prediction in prediction_payload["predictions"]:
        topic = prediction["topic"]
        target_values = []
        for day in expected_days:
            observations = observation_state.get((topic, day.isoformat()), [])
            evidence = stable_value_for_day(observations)
            if evidence is None:
                return None
            target_values.append(evidence)

        future_sum = sum(item["views"] for item in target_values)
        baseline_sum = int(prediction["last7_observed_views"])
        actual_label = int(future_sum > baseline_sum)
        probability = float(prediction["probability_up"])
        clipped = min(max(probability, 1e-15), 1 - 1e-15)
        brier = (probability - actual_label) ** 2
        log_loss = -(
            actual_label * math.log(clipped)
            + (1 - actual_label) * math.log(1 - clipped)
        )
        direction = prediction["predicted_direction"]
        directional_accuracy = None
        if direction != "undetermined":
            directional_accuracy = int(
                (direction == "up") == bool(actual_label)
            )
        candidate_brier = {
            name: (float(candidate_probability) - actual_label) ** 2
            for name, candidate_probability in prediction[
                "candidate_probabilities_uncalibrated"
            ].items()
        }
        scored_topics.append({
            "topic": topic,
            "target_start_date": target_start.isoformat(),
            "target_end_date": target_end.isoformat(),
            "target_views": target_values,
            "future7_views_sum": int(future_sum),
            "baseline_last7_views_sum": baseline_sum,
            "actual_label_up": actual_label,
            "selected_model_id": prediction["model_id"],
            "selected_probability_up": probability,
            "selected_brier_score": float(brier),
            "selected_log_loss": float(log_loss),
            "directional_accuracy": directional_accuracy,
            "prediction_status": prediction["prediction_status"],
            "candidate_brier_scores_uncalibrated": candidate_brier,
        })

    return {
        "schema_version": "futurelab-live-score-batch-v1",
        "experiment_id": prediction_payload["experiment_id"],
        "prediction_time_utc": prediction_payload["prediction_time_utc"],
        "score_time_utc": score_time.isoformat(timespec="seconds"),
        "latest_observed_date_at_scoring": latest_observed_date.isoformat(),
        "target_start_date": target_start.isoformat(),
        "target_end_date": target_end.isoformat(),
        "target_id": prediction_payload["target_id"],
        "target_definition": prediction_payload["target_definition"],
        "model_id": prediction_payload["model_id"],
        "model_protocol_sha256": prediction_payload["model_protocol_sha256"],
        "prediction_ledger_batch_fingerprint": prediction_payload["batch_fingerprint"],
        "stability_policy": {
            "status": "project_stability_rule_satisfied",
            "minimum_days_after_target_end": STABILITY_DAYS,
            "minimum_capture_gap_hours": MIN_CAPTURE_GAP_HOURS,
            "latest_two_values_must_match": True,
            "provider_finality_verified": False,
        },
        "capture_run_ids_available": [],
        "probability_calibrated": False,
        "topics": scored_topics,
        "interpretation": (
            "Scores use the latest values after the project's stability rule. "
            "This does not prove Wikimedia has declared the values final."
        ),
    }


def read_score_ledger(path: Path) -> tuple[list[dict], str]:
    if not Path(path).exists():
        return [], ZERO_HASH
    entries, previous = [], ZERO_HASH
    seen = set()
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("sequence") != len(entries) + 1:
            raise ValueError("Score ledger sequence mismatch at line " + str(line_number))
        if entry.get("previous_record_sha256") != previous:
            raise ValueError("Score ledger predecessor hash mismatch")
        body = {
            "sequence": entry["sequence"],
            "previous_record_sha256": entry["previous_record_sha256"],
            "payload": entry["payload"],
        }
        digest = sha256_bytes(canonical_bytes(body))
        if entry.get("record_sha256") != digest:
            raise ValueError("Score ledger hash mismatch at line " + str(line_number))
        experiment_id = entry["payload"]["experiment_id"]
        if experiment_id in seen:
            raise ValueError("Duplicate scored experiment_id")
        seen.add(experiment_id)
        entries.append(entry)
        previous = digest
    return entries, previous


def append_score_ledger(path: Path, payload: dict) -> dict:
    entries, previous = read_score_ledger(path)
    if any(item["payload"]["experiment_id"] == payload["experiment_id"] for item in entries):
        raise ValueError("Prediction batch already scored")
    body = {
        "sequence": len(entries) + 1,
        "previous_record_sha256": previous,
        "payload": payload,
    }
    entry = {**body, "record_sha256": sha256_bytes(canonical_bytes(body))}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return entry


def verify_score_ledger(path: Path = SCORE_LEDGER, snapshots_dir: Path = SCORES) -> dict:
    entries, final_hash = read_score_ledger(path)
    checks = 0
    for entry in entries:
        snapshot = Path(snapshots_dir) / (entry["payload"]["experiment_id"] + ".json")
        if not snapshot.exists():
            raise ValueError("Missing score snapshot: " + str(snapshot))
        saved = live.read_json(snapshot)
        if saved.get("payload") != entry["payload"] or saved.get("ledger_record_sha256") != entry["record_sha256"]:
            raise ValueError("Score snapshot differs from ledger")
        checks += 1
    return {
        "entries": len(entries),
        "last_record_sha256": final_hash,
        "hash_chain": "valid",
        "snapshot_checks": checks,
    }


def score_pending(now: datetime | None = None) -> dict:
    score_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    prediction_ledger = PREDICTIONS / "ledger.jsonl"
    prediction_entries, _ = live.read_verified_ledger(prediction_ledger)
    live.verify_ledger(prediction_ledger, PREDICTIONS)
    state, latest_date, capture_run_ids = load_verified_capture_history()
    scored_entries, _ = read_score_ledger(SCORE_LEDGER)
    already_scored = {item["payload"]["experiment_id"] for item in scored_entries}

    scored_now, pending = [], []
    for entry in prediction_entries:
        prediction_payload = entry["payload"]
        experiment_id = prediction_payload["experiment_id"]
        if experiment_id in already_scored:
            continue
        payload = make_score_payload(prediction_payload, state, latest_date, score_time)
        if payload is None:
            pending.append({
                "experiment_id": experiment_id,
                "target_end_date": prediction_payload["target_end_date"],
                "latest_observed_date": latest_date.isoformat(),
                "reason": "target not mature or one or more target days lack stable observations",
            })
            continue
        payload["capture_run_ids_available"] = capture_run_ids
        score_path = SCORES / (experiment_id + ".json")
        if score_path.exists():
            raise FileExistsError("Score snapshot already exists without ledger entry: " + str(score_path))
        ledger_entry = append_score_ledger(SCORE_LEDGER, payload)
        write_json_new(score_path, {
            "payload": payload,
            "ledger_sequence": ledger_entry["sequence"],
            "ledger_record_sha256": ledger_entry["record_sha256"],
        })
        scored_now.append(experiment_id)

    ledger_status = verify_score_ledger()
    result = {
        "status": "scored" if scored_now else "waiting_or_already_scored",
        "latest_observed_date": latest_date.isoformat(),
        "scored_now": scored_now,
        "pending": pending,
        "score_ledger": ledger_status,
        "stability_policy": {
            "minimum_days_after_target_end": STABILITY_DAYS,
            "minimum_capture_gap_hours": MIN_CAPTURE_GAP_HOURS,
            "latest_two_values_must_match": True,
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["score", "status", "verify"])
    args = parser.parse_args()
    if args.command == "score":
        score_pending()
    elif args.command == "verify":
        print(json.dumps(verify_score_ledger(), ensure_ascii=False, indent=2))
    else:
        entries, _ = read_score_ledger(SCORE_LEDGER)
        print(json.dumps({
            "scored_batches": len(entries),
            "score_ledger": verify_score_ledger(),
            "next_action": "Run score after each successful daily capture; immature forecasts remain pending.",
        }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
