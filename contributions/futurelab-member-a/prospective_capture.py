"""Append-only prospective capture for FutureLab A.

This module never edits the frozen retrospective snapshots in data/.
It records when this project first observed each API value; that timestamp
is not represented as the provider's publication timestamp.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_STORE = ROOT / "data" / "prospective"
SOURCE = "Wikimedia Pageviews API"
PROJECT = "en.wikipedia.org"
TOPICS = ["Artificial_intelligence", "Bitcoin", "ChatGPT", "Nvidia", "Tesla,_Inc."]
BASE_URL = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
SCHEMA_VERSION = "futuresim-prospective-observations-v1"
LOOKBACK_DAYS = 35
END_LAG_DAYS = 2
REQUEST_TIMEOUT_SECONDS = 40
MAX_RETRIES = 3
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
REQUEST_GAP_SECONDS = 1.5


def iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def default_window(now: datetime | None = None) -> tuple[date, date]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    today_utc = now.astimezone(timezone.utc).date()
    end = today_utc - timedelta(days=END_LAG_DAYS)
    start = end - timedelta(days=LOOKBACK_DAYS - 1)
    return start, end


def valid_user_agent(value: str) -> bool:
    ua = value.strip()
    has_contact = bool(re.search(r"https?://\S+", ua) or re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", ua))
    placeholder = any(token in ua.lower() for token in (
        "example.com", "example.org", "your-email", "you@example", "contact@example",
        "your-contact", "replace-me", "placeholder",
    ))
    return bool(ua) and has_contact and not placeholder


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def topic_slug(topic: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", topic).strip("_").lower()


def expected_days(start: date, end: date) -> list[str]:
    if end < start:
        raise ValueError("end date must not precede start date")
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def parse_items(body: bytes, topic: str, start: date, end: date) -> list[dict]:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Response is not valid UTF-8 JSON") from exc
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("Response JSON does not contain an items list")

    expected = set(expected_days(start, end))
    seen: set[str] = set()
    parsed: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Response item is not an object")
        timestamp = str(item.get("timestamp", ""))
        if len(timestamp) != 10 or not timestamp.endswith("00"):
            raise ValueError("Unexpected daily timestamp: " + timestamp)
        try:
            day = datetime.strptime(timestamp[:8], "%Y%m%d").date().isoformat()
            views = int(item["views"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("Invalid date/views in API item") from exc
        if day not in expected:
            raise ValueError("API returned a date outside the requested window: " + day)
        if day in seen:
            raise ValueError("Duplicate API date for " + topic + ": " + day)
        if views < 0:
            raise ValueError("Negative pageviews for " + topic + " on " + day)
        seen.add(day)
        parsed.append({"topic": topic, "date": day, "views": views})
    return sorted(parsed, key=lambda row: row["date"])


def load_state(store: Path) -> dict[tuple[str, str], dict]:
    """Read committed run logs and derive first-seen/latest-value state."""
    runs = store / "runs"
    state: dict[tuple[str, str], dict] = {}
    if not runs.exists():
        return state
    for run_dir in sorted(p for p in runs.iterdir() if p.is_dir()):
        manifest_path = run_dir / "manifest.json"
        event_path = run_dir / "observations.jsonl"
        if not manifest_path.exists() or not event_path.exists():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status") not in {"complete", "partial"}:
            continue
        for line in event_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            key = (event["topic"], event["date"])
            prior = state.get(key)
            first_seen = event["first_observed_at_utc"]
            observed_at = event["observed_at_utc"]
            if prior is None:
                state[key] = {
                    "first_observed_at_utc": first_seen,
                    "last_observed_at_utc": observed_at,
                    "latest_views": int(event["views"]),
                    "observation_count": 1,
                    "revision_count": int(bool(event.get("value_changed_since_previous"))),
                }
            else:
                prior["first_observed_at_utc"] = min(prior["first_observed_at_utc"], first_seen)
                prior["observation_count"] += 1
                if int(event["views"]) != prior["latest_views"]:
                    prior["revision_count"] += 1
                if observed_at >= prior["last_observed_at_utc"]:
                    prior["last_observed_at_utc"] = observed_at
                    prior["latest_views"] = int(event["views"])
    return state


def write_json_atomic(path: Path, value: dict) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def capture(
    *,
    store: Path = DEFAULT_STORE,
    session=None,
    start_date: str | None = None,
    end_date: str | None = None,
    now_fn=None,
    sleep_fn=time.sleep,
) -> dict:
    ua = os.getenv("WIKIMEDIA_USER_AGENT", "").strip()
    if not valid_user_agent(ua):
        raise SystemExit(
            "WIKIMEDIA_USER_AGENT is missing or has no valid contact. "
            "Use a descriptive client/version and a real contact email or relevant project URL. "
            "Do not use placeholder contact details."
        )

    clock = now_fn or (lambda: datetime.now(timezone.utc))
    started = clock()
    if started.tzinfo is None:
        raise ValueError("clock must return timezone-aware timestamps")
    default_start, default_end = default_window(started)
    start = parse_date(start_date) if start_date else default_start
    end = parse_date(end_date) if end_date else default_end
    if end < start:
        raise ValueError("end date must not precede start date")
    if (end - start).days + 1 > 90:
        raise ValueError("A single capture window may not exceed 90 days")

    store = Path(store)
    runs_dir = store / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = started.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
    run_dir = runs_dir / run_id
    raw_dir = run_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=False)

    http = session or requests.Session()
    http.headers.update({"User-Agent": ua, "Accept": "application/json"})
    ua_hash = sha256_bytes(ua.encode("utf-8"))
    prior_state = load_state(store)
    records: list[dict] = []
    request_results: list[dict] = []
    all_errors: list[str] = []
    days = expected_days(start, end)

    for index, topic in enumerate(TOPICS):
        encoded_topic = quote(topic, safe="")
        url = (
            f"{BASE_URL}/{PROJECT}/all-access/user/{encoded_topic}/daily/"
            f"{start.strftime('%Y%m%d')}/{end.strftime('%Y%m%d')}"
        )
        response = None
        error = None
        for attempt in range(MAX_RETRIES):
            try:
                response = http.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
            except requests.RequestException as exc:
                error = f"{type(exc).__name__}: {exc}"
                if attempt + 1 < MAX_RETRIES:
                    sleep_fn(min(2 ** attempt, 8))
                    continue
                break
            if response.status_code in RETRYABLE_STATUS and attempt + 1 < MAX_RETRIES:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = min(max(float(retry_after), 1.0), 30.0) if retry_after else min(2 ** (attempt + 1), 8)
                except (TypeError, ValueError):
                    delay = min(2 ** (attempt + 1), 8)
                sleep_fn(delay)
                continue
            break

        observed_at = iso_utc(clock())
        body = response.content if response is not None else b""
        body_hash = sha256_bytes(body)
        raw_name = topic_slug(topic) + ".response.bin"
        (raw_dir / raw_name).write_bytes(body)
        headers = {}
        if response is not None:
            for key in ("Content-Type", "Date", "ETag", "Last-Modified", "Cache-Control", "Age"):
                value = response.headers.get(key)
                if value is not None:
                    headers[key.lower().replace("-", "_")] = value

        request_record = {
            "topic": topic,
            "request_url": url,
            "status_code": response.status_code if response is not None else None,
            "observed_at_utc": observed_at,
            "response_sha256": body_hash,
            "raw_response_file": "raw/" + raw_name,
            "response_headers": headers,
            "item_count": 0,
            "missing_dates": days,
            "missing_interpretation": "unknown_zero_or_not_yet_loaded",
            "state": "request_error",
            "error": error,
        }

        if response is not None and response.status_code == 404:
            request_record["state"] = "http_404_ambiguous_zero_or_not_loaded"
            request_record["missing_interpretation"] = "Wikimedia documents that 404 can mean zero views or data not yet loaded; no zero values inferred."
        elif response is not None and response.status_code == 200:
            try:
                items = parse_items(body, topic, start, end)
                returned = {item["date"] for item in items}
                missing = sorted(set(days) - returned)
                request_record.update({
                    "state": "ok",
                    "item_count": len(items),
                    "missing_dates": missing,
                    "missing_interpretation": "Not returned is unknown; zero is never synthesized.",
                    "error": None,
                })
                for item in items:
                    records.append({
                        **item,
                        "observed_at_utc": observed_at,
                        "request_url": url,
                        "response_sha256": body_hash,
                        "http_status": 200,
                    })
            except ValueError as exc:
                request_record["state"] = "invalid_response"
                request_record["error"] = str(exc)
        elif response is not None:
            request_record["state"] = "http_error"
            request_record["error"] = f"HTTP {response.status_code}"
        if request_record["state"] != "ok":
            all_errors.append(f"{topic}: {request_record['state']} ({request_record.get('error') or 'see manifest'})")
        request_results.append(request_record)
        if index + 1 < len(TOPICS):
            sleep_fn(REQUEST_GAP_SECONDS)

    events = []
    for item in records:
        key = (item["topic"], item["date"])
        prior = prior_state.get(key)
        first_seen = prior["first_observed_at_utc"] if prior else item["observed_at_utc"]
        previous_views = prior["latest_views"] if prior else None
        changed = previous_views is not None and int(previous_views) != int(item["views"])
        events.append({
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "topic": item["topic"],
            "date": item["date"],
            "views": int(item["views"]),
            "first_observed_at_utc": first_seen,
            "observed_at_utc": item["observed_at_utc"],
            "previous_views": previous_views,
            "value_changed_since_previous_observation": bool(changed),
            "observation_number": (prior["observation_count"] + 1) if prior else 1,
            "request_url": item["request_url"],
            "response_sha256": item["response_sha256"],
            "http_status": item["http_status"],
            "availability_semantics": "first_observed_by_this_collector; not provider_published_at",
        })

    event_path = run_dir / "observations.jsonl"
    event_path.write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events),
        encoding="utf-8",
    )
    finished = iso_utc(clock())
    status = "complete" if not all_errors and len(request_results) == len(TOPICS) else "partial"
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "status": status,
        "started_at_utc": iso_utc(started),
        "completed_at_utc": finished,
        "source": SOURCE,
        "project": PROJECT,
        "access": "all-access",
        "agent": "user",
        "granularity": "daily",
        "topics_requested": TOPICS,
        "query_start_date": start.isoformat(),
        "query_end_date": end.isoformat(),
        "query_day_count": len(days),
        "user_agent_sha256": ua_hash,
        "request_gap_seconds": REQUEST_GAP_SECONDS,
        "requests": request_results,
        "observation_event_count": len(events),
        "api_errors": all_errors,
        "critical_note": (
            "observed_at_utc and first_observed_at_utc record this collector's observations. "
            "They are not the provider's exact publication/availability timestamps."
        ),
        "missing_data_policy": (
            "Never fill missing dates with zero. Wikimedia documents that 404 may mean zero views "
            "or data not yet loaded, and zero-valued days may be omitted."
        ),
    }
    write_json_atomic(run_dir / "manifest.json", manifest)
    print(json.dumps({
        "run_id": run_id,
        "status": status,
        "query_window": [start.isoformat(), end.isoformat()],
        "observation_events": len(events),
        "successful_topics": sum(1 for r in request_results if r["state"] == "ok"),
        "total_topics": len(TOPICS),
        "run_directory": str(run_dir),
        "errors": all_errors,
    }, ensure_ascii=False, indent=2))
    return manifest


def status(store: Path = DEFAULT_STORE) -> dict:
    store = Path(store)
    state = load_state(store)
    manifests = []
    runs_dir = store / "runs"
    if runs_dir.exists():
        for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
            path = run_dir / "manifest.json"
            if path.exists():
                manifests.append(json.loads(path.read_text(encoding="utf-8")))
    by_topic = {}
    for topic in TOPICS:
        rows = [(day, value) for (name, day), value in state.items() if name == topic]
        by_topic[topic] = {
            "unique_dates_observed": len(rows),
            "latest_observed_date": max((day for day, _ in rows), default=None),
            "first_observation_utc": min((v["first_observed_at_utc"] for _, v in rows), default=None),
            "revision_events": sum(v["revision_count"] for _, v in rows),
        }
    result = {
        "store": str(store),
        "run_count": len(manifests),
        "complete_runs": sum(m.get("status") == "complete" for m in manifests),
        "partial_runs": sum(m.get("status") == "partial" for m in manifests),
        "unique_topic_date_observations": len(state),
        "latest_run_at_utc": max((m["completed_at_utc"] for m in manifests), default=None),
        "by_topic": by_topic,
        "note": "Observed timestamps are collector first-seen times, not provider publication times.",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("capture", help="Capture the trailing 35-day pageview window.")
    sub.add_parser("status", help="Summarize append-only prospective observations.")
    args = parser.parse_args()
    if args.command == "capture":
        manifest = capture()
        return 0 if manifest["status"] == "complete" else 2
    status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
