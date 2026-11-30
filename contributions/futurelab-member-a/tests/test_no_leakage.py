"""Artifact-level leakage checks for FutureSim A.

Run: python tests/test_no_leakage.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def read_csv(name):
    with (DATA / name).open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


class LeakageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(
            (DATA / "dataset_manifest.json").read_text(encoding="utf-8-sig")
        )
        cls.raw = {}
        for row in read_csv("raw_pageviews.csv"):
            key = (row["topic"], row["date"])
            if key in cls.raw:
                raise AssertionError(f"duplicate raw row: {key}")
            cls.raw[key] = int(row["views"])
        cls.samples = read_csv("samples.csv")
        cls.predictions = read_csv("backtest_predictions.csv")
        bundle_path = DATA / "context_bundle_20_real.json"
        cls.bundles = (
            json.loads(bundle_path.read_text(encoding="utf-8"))
            if bundle_path.exists()
            else []
        )

    def test_raw_snapshot_hash(self):
        digest = hashlib.sha256((DATA / "raw_pageviews.csv").read_bytes()).hexdigest()
        self.assertEqual(digest, self.manifest["raw_sha256"])

    def test_sample_windows_and_labels(self):
        for row in self.samples:
            cutoff = date.fromisoformat(row["cutoff_date"])
            future_days = [cutoff + timedelta(days=i) for i in range(1, 8)]
            last7_days = [cutoff - timedelta(days=i) for i in range(0, 7)]
            future_sum = sum(self.raw[(row["topic"], day.isoformat())] for day in future_days)
            last7_sum = sum(self.raw[(row["topic"], day.isoformat())] for day in last7_days)
            self.assertEqual(round(future_sum, 2), float(row["future7_sum"]))
            self.assertEqual(round(last7_sum, 2), float(row["last7_sum"]))
            self.assertEqual(int(row["label_up"]), int(future_sum > last7_sum))
            self.assertEqual(row["target_start"], future_days[0].isoformat())
            self.assertEqual(row["target_end"], future_days[-1].isoformat())

    def test_features_use_history_only(self):
        rng = random.Random(42)
        for row in rng.sample(self.samples, 25):
            cutoff = date.fromisoformat(row["cutoff_date"])
            history = [
                self.raw[(row["topic"], (cutoff - timedelta(days=i)).isoformat())]
                for i in range(27, -1, -1)
            ]
            last7_sum = sum(history[-7:])
            prev7_sum = sum(history[-14:-7])
            self.assertEqual(round(last7_sum, 2), float(row["last7_sum"]))
            self.assertEqual(round(prev7_sum, 2), float(row["prev7_sum"]))
            self.assertEqual(round(sum(history) / 28, 4), float(row["last28_mean"]))
            expected_momentum = round((last7_sum - prev7_sum) / max(prev7_sum, 1.0), 6)
            self.assertAlmostEqual(float(row["momentum_7d"]), expected_momentum, places=6)

    def test_predictions_are_after_cutoff_and_resolve_labels(self):
        labels = {(r["topic"], r["cutoff_date"]): int(r["label_up"]) for r in self.samples}
        target_ends = {(r["topic"], r["cutoff_date"]): r["target_end"] for r in self.samples}
        self.assertGreaterEqual(len(self.predictions), 200)
        for row in self.predictions:
            cutoff = date.fromisoformat(row["cutoff_date"])
            expected_prediction_time = (cutoff + timedelta(days=1)).isoformat() + "T00:00:00Z"
            self.assertEqual(row["prediction_time"], expected_prediction_time)
            self.assertEqual(row["target_end"], target_ends[(row["topic"], row["cutoff_date"])])
            self.assertEqual(int(row["actual_label"]), labels[(row["topic"], row["cutoff_date"])])
            self.assertLess(row["cutoff_date"], row["target_end"])
            for column in ("historical_rate_probability", "logistic_probability"):
                value = float(row[column])
                self.assertGreaterEqual(value, 0.0)
                self.assertLessEqual(value, 1.0)
            self.assertGreaterEqual(int(row["training_samples"]), 100)

    def test_context_bundles_have_no_future(self):
        if not self.bundles:
            self.skipTest("context_bundle_20_real.json not found")
        forbidden = {"future7_sum", "label_up", "future", "actual_label", "actual_outcome"}
        for bundle in self.bundles:
            cutoff = date.fromisoformat(bundle["cutoff_date"])
            self.assertEqual(bundle["target_start"], (cutoff + timedelta(days=1)).isoformat())
            self.assertEqual(bundle["target_end"], (cutoff + timedelta(days=7)).isoformat())
            self.assertNotIn(forbidden, set(bundle))
            self.assertEqual(len(bundle["history"]), 28)
            for point in bundle["history"]:
                point_day = date.fromisoformat(point["timestamp"][:10])
                self.assertLessEqual(point_day, cutoff)
                self.assertIsNone(point["available_at"])
                self.assertIsNone(point["published_at"])
                self.assertEqual(
                    self.raw[(bundle["topic"], point_day.isoformat())], point["value"]
                )

    def test_agent_contexts_have_no_future_fields(self):
        path = DATA / "agent_contexts.jsonl"
        if not path.exists():
            self.skipTest("agent_contexts.jsonl not found")
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            self.assertNotIn("future7_sum", record)
            self.assertNotIn("label_up", record)
            self.assertLessEqual(
                max(point["date"] for point in record["history"]), record["cutoff_date"]
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)