"""Rerun the feature reviews as a test. No server, no AI, and a temp output folder.

    python -m unittest tracks/4-privacy-first/prototype/test_review.py -v
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review  # noqa: E402

PROPOSALS = HERE / "proposals"
NEVER = ("DEMO_PRIVATE_17", "30.2671", "-97.743")
NOW = dt.datetime(2026, 12, 14, 18, 0, tzinfo=dt.timezone(dt.timedelta(hours=-6)))


def run(name, out, **kw):
    return review.review(PROPOSALS / name, out=out, cross_check=False, now=NOW, quiet=True, **kw)


class FeatureReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_nearby_help_is_held_on_lat_lng_and_note(self):
        r = run("nearby_help.json", self.out)
        self.assertEqual(r["decision"], "hold")
        self.assertEqual(r["held"], ["lat", "lng", "note"])
        self.assertEqual([x["decision"] for x in r["rows"]], ["pass", "hold", "hold"])
        memo = r["memo_path"].read_text(encoding="utf-8")
        self.assertIn("Decision: HOLD", memo)
        self.assertIn("no-precise-location", memo)
        self.assertIn("no-free-text-in-analytics-or-logs", memo)
        self.assertIn("This check does not certify anonymity.", memo)
        self.assertIn("Executive Director approves", memo)

    def test_no_value_reaches_the_memo_or_the_memory(self):
        run("nearby_help.json", self.out)
        run("nearby_help_v2.json", self.out)
        files = [self.out / "reviews" / "nearby-help.md", self.out / "decisions.jsonl",
                 self.out / "review_times.csv"]
        for p in files:
            text = p.read_text(encoding="utf-8")
            for v in NEVER + review.pg.MARKERS:
                self.assertNotIn(v, text, f"{v} leaked into {p.name}")

    def test_v2_passes_and_memory_reports_the_earlier_hold(self):
        run("nearby_help.json", self.out)
        r = run("nearby_help_v2.json", self.out)
        self.assertEqual(r["decision"], "pass")
        self.assertEqual(r["held"], [])
        self.assertIsNotNone(r["previous"])
        self.assertEqual(r["previous"]["decision"], "HOLD")
        self.assertEqual(r["previous"]["held"], ["lat", "lng", "note"])
        self.assertIn("Previously reviewed 2026-12-14: HOLD (held: lat, lng, note)", r["memo"])
        self.assertIn("analytics: lat, lng, note removed", r["changes"])
        self.assertIn("decision now PASS (was HOLD)", r["changes"])
        rows = [json.loads(x) for x in (self.out / "decisions.jsonl").read_text().splitlines()]
        self.assertEqual([e["feature_slug"] for e in rows], ["nearby-help", "nearby-help"])
        self.assertEqual(rows[1]["components"], {"analytics": ["event", "topic"]})

    def test_support_agent_prefs_reuses_the_gate_and_passes(self):
        r = run("support_agent_prefs.json", self.out)
        self.assertEqual(r["decision"], "pass")
        self.assertEqual({x["component"] for x in r["rows"]}, {"agent_context"})
        self.assertIsNone(r["previous"], "a different feature has its own memory")

    def test_sign_off_records_the_human_decision_and_time(self):
        answers = iter(["hold", "cto"])
        r = run("nearby_help.json", self.out, sign_off=True, read=lambda _prompt: next(answers))
        self.assertEqual(r["human_decision"], "hold")
        entry = json.loads((self.out / "decisions.jsonl").read_text().splitlines()[-1])
        self.assertEqual((entry["human_decision"], entry["reviewer"]), ("HOLD", "CTO"))
        rows = (self.out / "review_times.csv").read_text().splitlines()
        self.assertTrue(rows[0].startswith("date,feature,recommended_decision,human_decision,seconds"))
        self.assertTrue(rows[1].startswith("2026-12-14,nearby-help,HOLD,HOLD,"))

    def test_marker_in_a_field_name_is_never_echoed(self):
        p = self.out / "odd.json"
        p.write_text(json.dumps({"feature": "odd", "records": [
            {"component": "analytics", "label": "x",
             "record": {"event": "resource_view", "topic": "food", "DEMO_PRIVATE_17": 1}}]}))
        r = review.review(p, out=self.out, cross_check=False, now=NOW, quiet=True)
        self.assertEqual(r["decision"], "hold")
        self.assertNotIn("DEMO_PRIVATE_17", r["memo"])
        self.assertNotIn("DEMO_PRIVATE_17", (self.out / "decisions.jsonl").read_text())

    def test_ai_reply_check(self):
        values = review.sensitive_values(review.load_proposal(PROPOSALS / "nearby_help.json"), ["lat", "lng", "note"])
        self.assertEqual(review.validate_ai_reply("Hold it: lat and lng are precise location.", values), [])
        self.assertTrue(review.validate_ai_reply("The note said DEMO_PRIVATE_17.", values))
        self.assertTrue(review.validate_ai_reply("Location was 30.2671.", values))
        self.assertTrue(review.validate_ai_reply("This guarantees anonymity.", values))
        self.assertEqual(review.validate_ai_reply("This check does not certify anonymity.", values), [])

    def test_ai_payload_carries_names_only(self):
        prop = review.load_proposal(PROPOSALS / "nearby_help.json")
        rows = review.check_records(prop)
        values = review.sensitive_values(prop, ["lat", "lng", "note"])
        sent = json.dumps(review.ai_payload(prop, rows, "hold", values))
        for v in NEVER:
            self.assertNotIn(v, sent)
        self.assertIn("no-precise-location", sent)


if __name__ == "__main__":
    unittest.main()
