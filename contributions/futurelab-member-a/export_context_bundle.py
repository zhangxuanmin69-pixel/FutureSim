"""Export real Wikimedia historical ContextBundle objects for FutureSim B/C integration.
Only reads recorded historical rows <= cutoff date. Never exports future labels.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw_pageviews.csv"
MANIFEST = ROOT / "data" / "dataset_manifest.json"
OUT = ROOT / "data"
TARGET = "next7_views_sum > last7_views_sum"
HISTORY_DAYS = 28

def _load():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
    actual_sha = hashlib.sha256(RAW.read_bytes()).hexdigest()
    if actual_sha != manifest["raw_sha256"]:
        raise ValueError("Source data sha256 has changed; do not export without revalidating manifest")
    raw = {}
    with RAW.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = (row["topic"], row["date"])
            if key in raw:
                raise ValueError(f"Duplicate daily record: {key}")
            raw[key] = {"value": int(row["views"]), "source": row["source"]}
    return manifest, raw

def export_context(cutoff: str, horizon: int = 7, topic: str = "ChatGPT",
                   manifest=None, raw=None) -> dict:
    """Return a ContextBundle. cutoff is an inclusive UTC observation DATE, not a proven publication timestamp."""
    if horizon != 7:
        raise ValueError("Frozen V0.1 target definition only supports horizon=7")
    if manifest is None or raw is None:
        manifest, raw = _load()
    day = date.fromisoformat(cutoff)
    hist = []
    for delta in range(HISTORY_DAYS - 1, -1, -1):
        observation_day = day - timedelta(days=delta)
        key = (topic, observation_day.isoformat())
        if key not in raw:
            raise ValueError(f"Missing actual historical record: {key}")
        rec = raw[key]
        if rec["value"] < 0:
            raise ValueError(f"Negative views: {key}")
        hist.append({
            "timestamp": observation_day.isoformat() + "T00:00:00Z",
            "value": rec["value"],
            "source": rec["source"],
            "available_at": None,
            "published_at": None
        })
    return {
        "schema_version": "1.0.0-draft",
        "experiment_id": "wiki-" + topic.lower().replace("_", "-").replace(",", "") + "-" + cutoff,
        "dataset_version": manifest["dataset"],
        "dataset_sha256": manifest["raw_sha256"],
        "topic": topic,
        "metric": "daily_pageviews",
        "unit": "views",
        "cutoff_date": cutoff,
        "cutoff_time": cutoff,
        "cutoff_granularity": "day",
        "cutoff_semantics": "historical_observation_date_inclusive",
        "horizon_days": horizon,
        "target_start": (day + timedelta(days=1)).isoformat(),
        "target_end": (day + timedelta(days=horizon)).isoformat(),
        "target_definition": TARGET,
        "history": hist,
        "provenance": {
            "project": manifest["project"],
            "source": "Wikimedia Pageviews API",
            "source_documentation": manifest["source"],
            "fetched_at_utc": manifest["fetched_at_utc"],
            "record_available_at_verified": False,
            "published_at_provided": False,
            "note": "Historical observation dates are known; original publication/availability timestamps are unknown."
        }
    }

def main():
    manifest, raw = _load()
    topics = ["Artificial_intelligence", "Bitcoin", "ChatGPT", "Nvidia", "Tesla,_Inc."]
    cutoffs = ["2025-09-01", "2025-10-01", "2025-11-01", "2025-12-01"]
    bundles = [export_context(cutoff, 7, topic, manifest, raw)
               for cutoff in cutoffs for topic in topics]
    assert len(bundles) == 20
    assert all(len(b["history"]) == 28 for b in bundles)
    assert all(
        date.fromisoformat(p["timestamp"][:10]) <= date.fromisoformat(b["cutoff_date"])
        and p["available_at"] is None and p["published_at"] is None
        for b in bundles for p in b["history"]
    )
    output = OUT / "context_bundle_20_real.json"
    output.write_text(json.dumps(bundles, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    jsonl = OUT / "context_bundle_20_real.jsonl"
    jsonl.write_text("".join(json.dumps(b, ensure_ascii=False) + "\n" for b in bundles), encoding="utf-8")
    one = OUT / "context_bundle_single_real.json"
    one.write_text(json.dumps(bundles[0], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: {len(bundles)} real ContextBundle examples, {sum(len(b['history']) for b in bundles)} historical daily observations")
    print(f"Dataset sha256: {manifest['raw_sha256']}")
    print(f"Saved: {output}, {jsonl}, {one}")
    print(f"First: {bundles[0]['experiment_id']} {bundles[0]['history'][0]['timestamp']} {bundles[0]['history'][0]['value']}")
    print("published_at/available_at = null (not present in source); these are retrospective snapshots only.")

if __name__ == "__main__":
    main()
