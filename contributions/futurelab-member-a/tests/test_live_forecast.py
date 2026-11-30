import hashlib
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_forecast as live
import forecast_v02 as base


class LiveForecastTests(unittest.TestCase):
    def test_lagged_training_target_starts_three_days_after_observed_cutoff(self):
        dates = pd.date_range("2026-01-01", periods=50, freq="D")
        series = pd.Series(np.arange(1, 51, dtype=float), index=dates)
        frame = live.build_topic_samples(series, "ChatGPT")
        first = frame.iloc[0]
        self.assertEqual(first["cutoff_date"].date(), dates[27].date())
        self.assertEqual(first["target_start"].date(), dates[30].date())
        self.assertEqual(first["target_end"].date(), dates[36].date())
        self.assertEqual(first["last7_sum"], float(sum(range(22, 29))))
        self.assertEqual(first["future7_sum"], float(sum(range(31, 38))))

    def test_eligible_training_excludes_unmatured_target_labels(self):
        frame = pd.DataFrame({
            "target_end": pd.to_datetime(["2026-11-26", "2026-11-27", "2026-11-28"]),
            "label_up": [0, 1, 1],
        })
        eligible = live.eligible_training(frame, date(2026, 11, 27))
        self.assertEqual(eligible["target_end"].dt.date.tolist(), [
            date(2026, 11, 26), date(2026, 11, 27)
        ])

    def test_constant_half_probability_baseline_is_available(self):
        frame = pd.DataFrame({
            "target_end": pd.date_range("2024-01-01", periods=120, freq="D"),
            "label_up": [i % 2 for i in range(120)],
        })
        fitted = live.fit_asof(frame, date(2025, 1, 1), "constant_0_5")
        probability = live.predict_probabilities(fitted, pd.DataFrame([{}]))
        self.assertEqual(float(probability[0]), 0.5)
        self.assertIn("constant_0_5", live.MODELS)

    def test_target_window_is_strictly_future_with_two_day_lag(self):
        now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
        start, end = live.derive_target_window(now, date(2026, 11, 27))
        self.assertEqual(start, date(2026, 11, 30))
        self.assertEqual(end, date(2026, 12, 6))
        self.assertGreater(start, now.date())

    def test_target_window_rejects_wrong_observation_lag(self):
        now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            live.derive_target_window(now, date(2026, 11, 28))

    def test_accuracy_abstains_when_probability_is_exactly_half(self):
        frame = pd.DataFrame({
            "model_id": ["constant_0_5", "constant_0_5"],
            "probability_up": [0.5, 0.5],
            "actual_label": [0, 1],
        })
        score = live.score_predictions(frame)["constant_0_5"]
        self.assertIsNone(score["accuracy"])
        self.assertEqual(score["directional_coverage"], 0.0)
        self.assertEqual(score["brier"], 0.25)

    def test_context_bundle_does_not_fabricate_publication_or_availability(self):
        now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
        start = date(2026, 10, 31)
        history = []
        for i in range(28):
            day = start + timedelta(days=i)
            history.append({
                "date": day.isoformat(),
                "views": 100 + i,
                "first_observed_at_utc": "2026-11-29T06:00:00+00:00",
                "observed_at_utc": "2026-11-29T06:10:00+00:00",
                "response_sha256": "a" * 64,
                "run_id": "run-1",
            })
        bundle = live.build_context_bundle(
            "ChatGPT", history, now, "experiment-1",
            date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 6),
            {"run-1": "b" * 64},
        )
        self.assertEqual(len(bundle["history"]), 28)
        self.assertTrue(all(row["available_at"] is None for row in bundle["history"]))
        self.assertTrue(all(row["published_at"] is None for row in bundle["history"]))
        self.assertFalse(bundle["provenance"]["record_available_at_verified"])
        self.assertFalse(bundle["provenance"]["published_at_provided"])

    def test_context_rejects_nonconsecutive_history(self):
        now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
        history = []
        start = date(2026, 10, 31)
        for i in range(28):
            day = start + timedelta(days=i + (1 if i >= 12 else 0))
            history.append({
                "date": day.isoformat(), "views": 100,
                "first_observed_at_utc": "2026-11-29T06:00:00+00:00",
                "observed_at_utc": "2026-11-29T06:10:00+00:00",
                "response_sha256": "a" * 64, "run_id": "run-1",
            })
        with self.assertRaises(ValueError):
            live.validate_history(history, now)

    def test_loader_accepts_hash_verified_complete_capture(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Path(temp) / "prospective"
            run_dir = store / "runs" / "run-1"
            raw_dir = run_dir / "raw"
            raw_dir.mkdir(parents=True)
            now = datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
            start = date(2026, 10, 24)
            end = date(2026, 11, 27)
            days = [(start + timedelta(days=i)).isoformat() for i in range(35)]
            requests = []
            events = []
            for topic in base.TOPICS:
                items = [
                    {"timestamp": day.replace("-", "") + "00", "views": 1000 + i}
                    for i, day in enumerate(days)
                ]
                body = json.dumps({"items": items}).encode("utf-8")
                slug = topic.lower().replace(",", "").replace(" ", "_") + ".response.bin"
                (raw_dir / slug).write_bytes(body)
                digest = hashlib.sha256(body).hexdigest()
                requests.append({
                    "topic": topic, "status_code": 200, "state": "ok",
                    "raw_response_file": "raw/" + slug, "response_sha256": digest,
                })
                for i, day in enumerate(days):
                    events.append({
                        "topic": topic, "date": day, "views": 1000 + i,
                        "first_observed_at_utc": "2026-11-29T06:00:00+00:00",
                        "observed_at_utc": "2026-11-29T06:10:00+00:00",
                        "response_sha256": digest, "run_id": "run-1",
                    })
            (run_dir / "observations.jsonl").write_text(
                "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
            )
            manifest = {
                "status": "complete", "topics_requested": base.TOPICS,
                "requests": requests, "observation_event_count": len(events),
                "run_id": "run-1",
            }
            (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            histories, hashes, run_ids = live.load_latest_observations(store, now)
            self.assertEqual(run_ids, ["run-1"])
            self.assertEqual(len(histories), 5)
            self.assertEqual(len(histories["ChatGPT"]), 28)
            self.assertEqual(histories["ChatGPT"][0]["date"], "2026-10-31")
            self.assertEqual(histories["ChatGPT"][-1]["date"], "2026-11-27")
            self.assertIn("run-1", hashes)

    def test_loader_rejects_corrupted_raw_response(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Path(temp) / "prospective"
            run_dir = store / "runs" / "run-1"
            raw_dir = run_dir / "raw"
            raw_dir.mkdir(parents=True)
            raw_file = raw_dir / "x.bin"
            raw_file.write_bytes(b"tampered")
            manifest = {
                "status": "complete", "topics_requested": base.TOPICS,
                "requests": [{
                    "topic": topic, "status_code": 200, "state": "ok",
                    "raw_response_file": "raw/x.bin", "response_sha256": "0" * 64,
                } for topic in base.TOPICS],
                "observation_event_count": 0,
            }
            (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (run_dir / "observations.jsonl").write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                live.load_latest_observations(
                    store, datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc)
                )

    def test_ledger_hash_chain_and_duplicate_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "ledger.jsonl"
            payload = {"experiment_id": "e1", "batch_fingerprint": "f1"}
            first = live.append_ledger(ledger, payload)
            self.assertEqual(first["sequence"], 1)
            result = live.verify_ledger(ledger)
            self.assertEqual(result["entries"], 1)
            with self.assertRaises(ValueError):
                live.append_ledger(ledger, payload)
            with ledger.open("a", encoding="utf-8") as handle:
                handle.write("{}\n")
            with self.assertRaises(ValueError):
                live.read_verified_ledger(ledger)

    def test_prediction_ledger_chain_detects_payload_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp) / "ledger.jsonl"
            live.append_ledger(ledger, {"experiment_id": "e1", "batch_fingerprint": "f1"})
            entry = json.loads(ledger.read_text(encoding="utf-8"))
            entry["payload"]["experiment_id"] = "tampered"
            ledger.write_text(json.dumps(entry) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                live.read_verified_ledger(ledger)


if __name__ == "__main__":
    unittest.main(verbosity=2)
