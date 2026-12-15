"""Rerun the passing and failing cases as a test. No server needed.

    python -m unittest tracks/4-privacy-first/prototype/test_privacy_gate.py -v
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import privacy_gate as pg  # noqa: E402

APPROVED = {"event": "resource_view", "topic": "housing"}


class MinimumDemo(unittest.TestCase):
    def setUp(self):
        pg.OUT.mkdir(exist_ok=True)
        for p in (pg.ANALYTICS, pg.APP_LOG):
            p.write_text("", encoding="utf-8")

    def test_approved_event_is_stored(self):
        d = pg.record_event(dict(APPROVED))
        self.assertTrue(d.ok)
        rows = [json.loads(x) for x in pg.ANALYTICS.read_text().splitlines()]
        self.assertEqual(rows, [APPROVED])

    def test_note_is_rejected_whole_and_never_written(self):
        pg.record_event(dict(APPROVED))
        d = pg.record_event({**APPROVED, "note": "DEMO_PRIVATE_17"})
        self.assertFalse(d.ok)
        self.assertEqual(d.message, "Unexpected field: note")
        rows = pg.ANALYTICS.read_text().splitlines()
        self.assertEqual(len(rows), 1, "the first accepted record stays the only row")
        for p in (pg.ANALYTICS, pg.APP_LOG):
            self.assertNotIn("DEMO_PRIVATE_17", p.read_text(), f"leak in {p.name}")
        self.assertNotIn("DEMO_PRIVATE_17", d.message)


class ProposedFields(unittest.TestCase):
    def test_precise_location_held(self):
        d = pg.check_record("analytics", {**APPROVED, "lat": 30.2671, "lng": -97.743})
        self.assertFalse(d.ok)
        self.assertEqual(d.reasons, ["Unexpected field: lat", "Unexpected field: lng"])
        self.assertIn("no-precise-location", d.rules[0]["rules"])
        self.assertNotIn("30.2671", d.message)

    def test_unknown_field_held_even_without_rule(self):
        d = pg.check_record("analytics", {**APPROVED, "shoe_size": "9"})
        self.assertEqual(d.reasons, ["Unexpected field: shoe_size"])
        self.assertEqual(d.rules[0]["rules"], ["allowlist-only"])

    def test_free_text_in_allowed_field_held(self):
        ok, msg = pg.check({"event": "resource_view", "topic": "DEMO_PRIVATE_23 moved out"})
        self.assertFalse(ok)
        self.assertTrue(msg.startswith("Value not allowed for field: topic"))
        self.assertNotIn("DEMO_PRIVATE_23", msg)

    def test_marker_in_crm_notes_held(self):
        d = pg.check_record("crm", {"contact_id": "P-ALEX", "notes": "Filled out the survey: DEMO_PRIVATE_17"})
        self.assertEqual(d.reasons, ["Survey marker in field: notes"])

    def test_agent_context_review_passes(self):
        d = pg.check_record("agent_context", {"task": "privacy_review", "outcome": "held",
                                              "next_step": "remove_held_fields"})
        self.assertTrue(d.ok)

    def test_nested_location_in_preferences_held(self):
        d = pg.check_record("account_store", {"anonymous_id": "anon-ABCDEFGH",
                                              "recovery_verifier": "pbkdf2_sha256$x",
                                              "preferences": {"language": "es", "home_lat": 30.1}})
        self.assertEqual(d.reasons, ["Unexpected field: preferences.home_lat"])

    def test_field_name_carrying_a_marker_is_not_echoed(self):
        d = pg.check_record("analytics", {**APPROVED, "DEMO_PRIVATE_17": 1})
        self.assertFalse(d.ok)
        self.assertNotIn("DEMO_PRIVATE_17", d.message)

    def test_free_text_in_max_length_only_log_field_held(self):
        text = "not out to my family"
        d = pg.check_record("logs", {"seq": 1, "component": "privacy_check", "event": "privacy_check",
                                     "checked_component": text})
        self.assertFalse(d.ok)
        self.assertEqual(d.reasons, ["Value not allowed for field: checked_component"])
        self.assertEqual(d.rules, [{"field": "checked_component", "rules": ["no-free-text-in-analytics-or-logs"]}])
        self.assertNotIn(text, d.message)
        self.assertNotIn("family", json.dumps(d.as_dict()))

    def test_plain_identifier_in_max_length_only_log_field_passes(self):
        d = pg.check_record("logs", {"seq": 1, "component": "privacy_check", "event": "privacy_check",
                                     "checked_component": "analytics", "decision": "pass", "fields": []})
        self.assertTrue(d.ok, d.reasons)

    def test_crm_notes_free_text_without_marker_passes(self):
        d = pg.check_record("crm", {"contact_id": "P-ALEX", "notes": "Prefers a text before a call. Not out at work."})
        self.assertTrue(d.ok, d.reasons)

    def test_research_anything_else_free_text_passes(self):
        d = pg.check_record("research_store", {
            "submission_id": "sub_0123456789ab", "survey_id": "wellbeing-short", "survey_version": "2026-11",
            "submitted_week": "2026-W45", "answers": {"lack_companionship": 2, "feel_left_out": 2,
                                                      "feel_isolated": 3, "anything_else": "Not out to my family."}})
        self.assertTrue(d.ok, d.reasons)

    def test_matches_policy_examples_in_case_4(self):
        cases = json.loads((pg.REPO / "data/privacy/recovery/privacy_cases.json").read_text())["cases"]
        for ex in next(c for c in cases if c["case_id"] == "CASE-4")["check_examples"]:
            d = pg.check_record(ex["component"], ex["record"])
            self.assertEqual(d.decision, ex["expected"], ex)
            self.assertEqual(d.reasons, ex["reasons"], ex)


if __name__ == "__main__":
    unittest.main()
