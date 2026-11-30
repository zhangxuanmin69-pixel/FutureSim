import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unittest.mock import patch

import prospective_capture as pc


class FakeResponse:
    def __init__(self, status_code=200, items=None, body=None):
        self.status_code = status_code
        self.headers = {"Content-Type": "application/json", "Date": "Tue, 10 Nov 2026 12:00:00 GMT"}
        if body is not None:
            self.content = body
        else:
            self.content = json.dumps({"items": items or []}).encode("utf-8")


class FakeSession:
    def __init__(self, responses):
        self.headers = {}
        self.responses = list(responses)
        self.calls = []

    def get(self, url, timeout):
        self.calls.append((url, timeout, dict(self.headers)))
        if not self.responses:
            raise AssertionError("Unexpected HTTP request")
        return self.responses.pop(0)


def response_for(topic, days, base=100):
    return FakeResponse(items=[
        {"timestamp": day.replace("-", "") + "00", "views": base + index}
        for index, day in enumerate(days)
    ])


class ProspectiveCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Path(self.temp.name) / "prospective"
        self.start = "2026-11-01"
        self.end = "2026-11-03"
        self.days = [self.start, "2026-11-02", self.end]
        self.ua = "FutureLab-Forecast/0.1 (https://futurelab.invalid/project; contact@futurelab.invalid) python-requests"

    def tearDown(self):
        self.temp.cleanup()

    def session_for_all_topics(self, responses=None):
        if responses is None:
            responses = [response_for(topic, self.days) for topic in pc.TOPICS]
        return FakeSession(responses)

    def test_user_agent_accepts_email_or_project_url_and_rejects_placeholders(self):
        self.assertTrue(pc.valid_user_agent("FutureLab/0.1 (team@futurelab.org)"))
        self.assertTrue(pc.valid_user_agent("FutureLab/0.1 (https://futurelab.org/contact)"))
        self.assertFalse(pc.valid_user_agent("FutureLab/0.1 (you@example.com)"))
        self.assertFalse(pc.valid_user_agent(""))

    def test_default_window_is_35_days_and_excludes_latest_two_utc_days(self):
        now = datetime(2026, 11, 29, 13, 0, tzinfo=timezone.utc)
        start, end = pc.default_window(now)
        self.assertEqual(end, now.date() - timedelta(days=2))
        self.assertEqual((end - start).days + 1, 35)

    def test_missing_dates_are_not_synthesized_as_zero(self):
        body = json.dumps({"items": [
            {"timestamp": "2026110100", "views": 10},
            {"timestamp": "2026110300", "views": 30},
        ]}).encode("utf-8")
        rows = pc.parse_items(body, "ChatGPT", datetime(2026, 11, 1).date(), datetime(2026, 11, 3).date())
        self.assertEqual([row["date"] for row in rows], ["2026-11-01", "2026-11-03"])
        self.assertNotIn("2026-11-02", [row["date"] for row in rows])

    def test_rejects_duplicate_out_of_range_and_negative_values(self):
        start, end = datetime(2026, 11, 1).date(), datetime(2026, 11, 3).date()
        duplicate = json.dumps({"items": [
            {"timestamp": "2026110100", "views": 10},
            {"timestamp": "2026110100", "views": 11},
        ]}).encode()
        outside = json.dumps({"items": [{"timestamp": "2026103100", "views": 10}]}).encode()
        negative = json.dumps({"items": [{"timestamp": "2026110100", "views": -1}]}).encode()
        with self.assertRaises(ValueError):
            pc.parse_items(duplicate, "ChatGPT", start, end)
        with self.assertRaises(ValueError):
            pc.parse_items(outside, "ChatGPT", start, end)
        with self.assertRaises(ValueError):
            pc.parse_items(negative, "ChatGPT", start, end)

    def test_capture_refuses_missing_or_placeholder_contact_before_http(self):
        session = self.session_for_all_topics()
        with patch.dict(os.environ, {"WIKIMEDIA_USER_AGENT": "FutureLab/0.1 (you@example.com)"}):
            with self.assertRaises(SystemExit):
                pc.capture(store=self.store, session=session, start_date=self.start, end_date=self.end)
        self.assertEqual(len(session.calls), 0)

    def test_404_is_ambiguous_and_does_not_create_zero_observations(self):
        session = self.session_for_all_topics([FakeResponse(status_code=404, body=b"not found") for _ in pc.TOPICS])
        now = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        with patch.dict(os.environ, {"WIKIMEDIA_USER_AGENT": self.ua}):
            manifest = pc.capture(
                store=self.store, session=session, start_date=self.start, end_date=self.end,
                now_fn=lambda: now, sleep_fn=lambda _: None,
            )
        self.assertEqual(manifest["status"], "partial")
        self.assertEqual(manifest["observation_event_count"], 0)
        self.assertTrue(all(r["state"] == "http_404_ambiguous_zero_or_not_loaded" for r in manifest["requests"]))
        state = pc.load_state(self.store)
        self.assertEqual(state, {})

    def test_first_seen_is_preserved_and_revisions_are_logged(self):
        first_time = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        second_time = datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc)
        first_session = self.session_for_all_topics()
        with patch.dict(os.environ, {"WIKIMEDIA_USER_AGENT": self.ua}):
            first = pc.capture(
                store=self.store, session=first_session, start_date=self.start, end_date=self.end,
                now_fn=lambda: first_time, sleep_fn=lambda _: None,
            )
        self.assertEqual(first["status"], "complete")
        self.assertEqual(first["observation_event_count"], 15)

        second_responses = [response_for(topic, self.days) for topic in pc.TOPICS]
        second_responses[pc.TOPICS.index("ChatGPT")] = response_for("ChatGPT", self.days, base=900)
        second_session = self.session_for_all_topics(second_responses)
        with patch.dict(os.environ, {"WIKIMEDIA_USER_AGENT": self.ua}):
            second = pc.capture(
                store=self.store, session=second_session, start_date=self.start, end_date=self.end,
                now_fn=lambda: second_time, sleep_fn=lambda _: None,
            )
        self.assertEqual(second["status"], "complete")

        state = pc.load_state(self.store)
        row = state[("ChatGPT", "2026-11-02")]
        self.assertEqual(row["first_observed_at_utc"], pc.iso_utc(first_time))
        self.assertEqual(row["last_observed_at_utc"], pc.iso_utc(second_time))
        self.assertEqual(row["latest_views"], 901)
        self.assertEqual(row["observation_count"], 2)
        self.assertEqual(row["revision_count"], 1)

        run_dirs = sorted((self.store / "runs").iterdir())
        latest_events = (run_dirs[-1] / "observations.jsonl").read_text(encoding="utf-8")
        self.assertIn('"value_changed_since_previous_observation": true', latest_events)
        self.assertIn('"availability_semantics": "first_observed_by_this_collector; not provider_published_at"', latest_events)

    def test_200_missing_dates_are_marked_unknown_not_zero(self):
        sparse = FakeResponse(items=[{"timestamp": "2026110100", "views": 10}])
        responses = [sparse] + [response_for(topic, self.days) for topic in pc.TOPICS[1:]]
        session = self.session_for_all_topics(responses)
        now = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        with patch.dict(os.environ, {"WIKIMEDIA_USER_AGENT": self.ua}):
            manifest = pc.capture(
                store=self.store, session=session, start_date=self.start, end_date=self.end,
                now_fn=lambda: now, sleep_fn=lambda _: None,
            )
        first = manifest["requests"][0]
        self.assertEqual(first["state"], "ok")
        self.assertEqual(first["missing_dates"], ["2026-11-02", "2026-11-03"])
        self.assertIn("unknown", first["missing_interpretation"])
        state = pc.load_state(self.store)
        self.assertNotIn(("Artificial_intelligence", "2026-11-02"), state)


if __name__ == "__main__":
    unittest.main(verbosity=2)


