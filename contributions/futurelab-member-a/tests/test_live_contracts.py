import json
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_forecast as live


ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "data" / "prospective" / "live_v3"
CONTRACTS = ROOT / "contracts"


class LiveContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context_schema = json.loads((CONTRACTS / "live_context_bundle.schema.json").read_text(encoding="utf-8"))
        cls.prediction_schema = json.loads((CONTRACTS / "live_prediction_batch.schema.json").read_text(encoding="utf-8"))
        cls.agent_schema = json.loads((CONTRACTS / "live_agent_signal.schema.json").read_text(encoding="utf-8"))
        ledger, _ = live.read_verified_ledger(LIVE / "predictions" / "ledger.jsonl")
        if not ledger:
            raise AssertionError("No live prediction ledger entry")
        cls.entry = ledger[-1]
        cls.payload = cls.entry["payload"]
        cls.snapshot = live.read_json(LIVE / "predictions" / (cls.payload["experiment_id"] + ".json"))
        cls.context_manifest_path = ROOT / cls.payload["context_manifest_path"]
        cls.context_manifest = live.read_json(cls.context_manifest_path)

    def test_schemas_are_valid_json_and_have_required_contracts(self):
        self.assertEqual(self.context_schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(self.prediction_schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(self.agent_schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(self.agent_schema["properties"]["probability_calibrated"]["const"])

    def test_prediction_batch_matches_declared_required_and_closed_fields(self):
        required = set(self.prediction_schema["required"])
        properties = set(self.prediction_schema["properties"])
        self.assertTrue(required.issubset(self.payload))
        self.assertFalse(set(self.payload) - properties)
        self.assertEqual(len(self.payload["predictions"]), 5)
        row_schema = self.prediction_schema["properties"]["predictions"]["items"]
        row_required = set(row_schema["required"])
        row_properties = set(row_schema["properties"])
        for row in self.payload["predictions"]:
            self.assertTrue(row_required.issubset(row))
            self.assertFalse(set(row) - row_properties)

    def test_context_bundles_match_schema_and_manifest_hashes(self):
        self.assertEqual(self.context_manifest["bundle_count"], 5)
        required = set(self.context_schema["required"])
        properties = set(self.context_schema["properties"])
        for item in self.context_manifest["bundles"]:
            path = ROOT / item["path"]
            bundle = live.read_json(path)
            self.assertTrue(required.issubset(bundle))
            self.assertFalse(set(bundle) - properties)
            self.assertEqual(live.sha256_bytes(live.canonical_bytes(bundle)), item["sha256"])
            self.assertEqual(bundle["history_sha256"], live.sha256_bytes(live.canonical_bytes(bundle["history"])))
            self.assertEqual(len(bundle["history"]), 28)

    def test_history_never_fabricates_available_or_published_at(self):
        for item in self.context_manifest["bundles"]:
            bundle = live.read_json(ROOT / item["path"])
            self.assertFalse(bundle["provenance"]["record_available_at_verified"])
            self.assertFalse(bundle["provenance"]["published_at_provided"])
            for row in bundle["history"]:
                self.assertIsNone(row["available_at"])
                self.assertIsNone(row["published_at"])

    def test_prediction_target_is_future_and_matches_all_context_bundles(self):
        prediction_date = date.fromisoformat(self.payload["prediction_date_utc"])
        target_start = date.fromisoformat(self.payload["target_start_date"])
        target_end = date.fromisoformat(self.payload["target_end_date"])
        self.assertGreater(target_start, prediction_date)
        self.assertEqual((target_end - target_start).days + 1, 7)
        self.assertEqual(self.context_manifest["target_start_date"], target_start.isoformat())
        self.assertEqual(self.context_manifest["target_end_date"], target_end.isoformat())
        for row in self.payload["predictions"]:
            self.assertEqual(row["target_start_date"], target_start.isoformat())
            self.assertEqual(row["target_end_date"], target_end.isoformat())
            self.assertFalse(row["probability_calibrated"])

    def test_context_history_contains_no_values_after_latest_observation(self):
        cutoff = date.fromisoformat(self.payload["latest_observed_date"])
        prediction_time = datetime.fromisoformat(self.payload["prediction_time_utc"].replace("Z", "+00:00"))
        for item in self.context_manifest["bundles"]:
            bundle = live.read_json(ROOT / item["path"])
            dates = [date.fromisoformat(row["date"]) for row in bundle["history"]]
            self.assertEqual(dates[-1], cutoff)
            self.assertEqual(len(dates), 28)
            for row in bundle["history"]:
                observed_at = datetime.fromisoformat(row["collector_observed_at_utc"].replace("Z", "+00:00"))
                self.assertLessEqual(observed_at, prediction_time)


if __name__ == "__main__":
    unittest.main(verbosity=2)
