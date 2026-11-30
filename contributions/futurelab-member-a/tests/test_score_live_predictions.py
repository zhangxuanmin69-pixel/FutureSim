import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import score_live_predictions as scorer
import forecast_v02 as base


def make_prediction_payload():
    rows = []
    for topic in base.TOPICS:
        rows.append({
            "topic": topic,
            "target_start_date": "2026-11-30",
            "target_end_date": "2026-12-06",
            "last7_observed_views": 1000,
            "model_id": "constant_0_5",
            "probability_up": 0.5,
            "predicted_direction": "undetermined",
            "prediction_status": "abstain_no_validated_directional_edge",
            "candidate_probabilities_uncalibrated": {
                "constant_0_5": 0.5,
                "relative_logistic": 0.7,
            },
        })
    return {
        "experiment_id": "exp-1",
        "prediction_time_utc": "2026-11-29T09:43:29+00:00",
        "target_start_date": "2026-11-30",
        "target_end_date": "2026-12-06",
        "target_id": "lag2_next7_sum_gt_last7_observed_sum_v1",
        "target_definition": "test target",
        "model_id": "constant_0_5",
        "model_protocol_sha256": "a" * 64,
        "batch_fingerprint": "b" * 64,
        "predictions": rows,
    }


def make_observation_state(value_latest=200, value_previous=200, gap_hours=24):
    state = {}
    for topic in base.TOPICS:
        for offset in range(7):
            day = date(2026, 11, 30) + timedelta(days=offset)
            t2 = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
            t1 = t2 - timedelta(hours=gap_hours)
            state[(topic, day.isoformat())] = [
                {
                    "topic": topic, "date": day.isoformat(), "views": value_previous,
                    "observed_at_utc": t1.isoformat(), "run_id": "run-prev",
                },
                {
                    "topic": topic, "date": day.isoformat(), "views": value_latest,
                    "observed_at_utc": t2.isoformat(), "run_id": "run-latest",
                },
            ]
    return state


class ScoreLivePredictionsTests(unittest.TestCase):
    def test_stable_value_requires_two_runs_at_least_24_hours_apart(self):
        observations = make_observation_state()["ChatGPT", "2026-11-30"]
        result = scorer.stable_value_for_day(observations)
        self.assertIsNotNone(result)
        self.assertEqual(result["views"], 200)
        self.assertTrue(result["latest_two_values_equal"])
        self.assertEqual(result["capture_gap_hours"], 24.0)

    def test_stable_value_rejects_less_than_24_hours(self):
        observations = make_observation_state(gap_hours=23)["ChatGPT", "2026-11-30"]
        self.assertIsNone(scorer.stable_value_for_day(observations))

    def test_stable_value_rejects_latest_revision(self):
        observations = make_observation_state(value_latest=201, value_previous=200)["ChatGPT", "2026-11-30"]
        self.assertIsNone(scorer.stable_value_for_day(observations))

    def test_score_waits_until_seven_days_after_target_end(self):
        payload = make_prediction_payload()
        state = make_observation_state()
        now = datetime(2026, 12, 13, 2, 0, tzinfo=timezone.utc)
        result = scorer.make_score_payload(payload, state, date(2026, 12, 12), now)
        self.assertIsNone(result)

    def test_score_requires_all_seven_days_stable_for_every_topic(self):
        payload = make_prediction_payload()
        state = make_observation_state()
        state.pop(("Nvidia", "2026-12-04"))
        now = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
        result = scorer.make_score_payload(payload, state, date(2026, 12, 13), now)
        self.assertIsNone(result)

    def test_score_computes_actual_label_and_candidate_brier(self):
        payload = make_prediction_payload()
        state = make_observation_state()
        now = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
        result = scorer.make_score_payload(payload, state, date(2026, 12, 13), now)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["topics"]), 5)
        first = result["topics"][0]
        self.assertEqual(first["future7_views_sum"], 1400)
        self.assertEqual(first["baseline_last7_views_sum"], 1000)
        self.assertEqual(first["actual_label_up"], 1)
        self.assertEqual(first["selected_brier_score"], 0.25)
        self.assertAlmostEqual(first["candidate_brier_scores_uncalibrated"]["relative_logistic"], 0.09)
        self.assertIsNone(first["directional_accuracy"])
        self.assertFalse(result["stability_policy"]["provider_finality_verified"])

    def test_score_ledger_chain_and_duplicate_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scores.jsonl"
            payload = {"experiment_id": "exp-1", "topics": [], "score_fingerprint": "f1"}
            first = scorer.append_score_ledger(path, payload)
            self.assertEqual(first["sequence"], 1)
            entries, digest = scorer.read_score_ledger(path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(digest, first["record_sha256"])
            with self.assertRaises(ValueError):
                scorer.append_score_ledger(path, payload)

    def test_score_ledger_detects_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scores.jsonl"
            scorer.append_score_ledger(path, {
                "experiment_id": "exp-1", "topics": [], "score_fingerprint": "f1"
            })
            entry = json.loads(path.read_text(encoding="utf-8"))
            entry["payload"]["experiment_id"] = "tampered"
            path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                scorer.read_score_ledger(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
