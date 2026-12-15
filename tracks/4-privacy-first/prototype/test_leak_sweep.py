"""Tests for leak_sweep. No server: every test injects fake /inspect payloads through fetch.

    python -m unittest tracks/4-privacy-first/prototype/test_leak_sweep.py -v
"""
from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leak_sweep as ls  # noqa: E402

AID = "anon-ABCD2345"
CODE = "RC-ABCD-EFGH-JKLM-NPQR"
SECRETS = {"recovery code #1": CODE, "anonymous id": AID}

CLEAN = {
    "/inspect/account-store": {"component": "account_store", "records": [
        {"anonymous_id": AID, "recovery_verifier": "pbkdf2_sha256$20000$00$11", "created_week": "2026-W45",
         "preferences": {"language": "es", "topics": ["housing"]}}]},
    "/inspect/research-store?all=1": {"component": "research_store", "received_this_session": [
        {"submission_id": "sub_0123456789ab", "survey_id": "wellbeing-short", "survey_version": "2026-11",
         "submitted_week": "2026-W45", "answers": {"lack_companionship": 2, "feel_left_out": 2, "feel_isolated": 3,
                                                   "anything_else": "DEMO_PRIVATE_64"}}],
        "all_rows": [{"answers": {"anything_else": "DEMO_PRIVATE_17"}}]},
    # survey_stored is separated from the phone-a lines by a line that names no device
    "/inspect/logs": {"component": "logs", "lines": [
        {"seq": 1, "scenario_day": "2026-11-02", "component": "account", "event": "account_created",
         "device": "phone-a", "status": 201},
        {"seq": 2, "scenario_day": "2026-11-02", "component": "privacy_check", "event": "privacy_check",
         "checked_component": "analytics", "decision": "pass", "fields": []},
        {"seq": 3, "scenario_day": "2026-11-02", "component": "research", "event": "survey_stored", "status": 200},
        {"seq": 4, "scenario_day": "2026-11-02", "component": "privacy_check", "event": "privacy_check",
         "checked_component": "analytics", "decision": "hold", "fields": ["note"]},
        {"seq": 5, "scenario_day": "2026-11-02", "component": "recovery", "event": "recovery_started",
         "device": "phone-b", "status": 200, "attempts_left": 5}]},
    "/inspect/agent-context": {"component": "agent_context", "items": [
        {"task": "preference_help", "outcome": "saved", "preference_keys": ["language", "topics"], "next_step": "none"}]},
    "/inspect/crm": {"component": "crm", "records": []},
}


class LeakSweepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "analytics.jsonl").write_text('{"event": "resource_view", "topic": "housing"}\n', encoding="utf-8")
        (self.out / "app.log").write_text("INFO privacy_check component=analytics decision=hold fields=note\n",
                                          encoding="utf-8")
        self.state = copy.deepcopy(CLEAN)

    def tearDown(self):
        self.tmp.cleanup()

    def run_sweep(self, secrets=SECRETS):
        return ls.sweep(secrets, fetch=lambda path: self.state.get(path, {}), out_dir=self.out)

    def report(self, result) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            ls.print_report(result)
        return buf.getvalue()

    def test_clean_state_passes(self):
        r = self.run_sweep()
        self.assertTrue(r["ok"], (r["leaks"], r["policy_holds"], r["timing_links"]))
        self.assertIn("RESULT: PASS", self.report(r))

    def test_marker_in_logs_is_a_leak(self):
        self.state["/inspect/logs"]["lines"][1]["checked_component"] = "DEMO_PRIVATE_23"
        r = self.run_sweep()
        self.assertFalse(r["ok"])
        self.assertIn({"where": "logs", "term": "M23", "label": "DEMO_PRIVATE_23", "kind": "marker"}, r["leaks"])
        self.assertEqual(r["grid"]["logs"]["M23"], "LEAK")
        self.assertTrue(any(h["where"] == "logs" for h in r["policy_holds"]))

    def test_marker_in_local_file_is_a_leak(self):
        (self.out / "app.log").write_text("note=DEMO_PRIVATE_17\n", encoding="utf-8")
        r = self.run_sweep()
        self.assertEqual(r["grid"]["out/app.log"]["M17"], "LEAK")
        self.assertFalse(r["ok"])

    def test_marker_in_research_store_is_allowed(self):
        r = self.run_sweep()
        self.assertEqual(r["grid"]["research_store"]["M64"], "ok")
        self.assertEqual(r["grid"]["research_store"]["M17"], "ok")
        self.assertEqual(r["grid"]["account_store"]["S2"], "ok")  # the anonymous id belongs there
        self.assertEqual(r["leaks"], [])

    def test_recovery_code_in_agent_context_is_a_leak_and_never_printed(self):
        self.state["/inspect/agent-context"]["items"].append(
            {"task": "account_recovery_help", "outcome": "started", "recovery_code": CODE})
        r = self.run_sweep()
        self.assertFalse(r["ok"])
        self.assertEqual(r["grid"]["agent_context"]["S1"], "LEAK")
        self.assertTrue(any(h["where"] == "agent_context" and "recovery_code" in h["fields"] for h in r["policy_holds"]))
        text = self.report(r)
        for shown in (text, json.dumps(r)):
            self.assertNotIn(CODE, shown)
            self.assertNotIn(CODE.replace("-", ""), shown)
        self.assertIn("recovery code #1", text)

    def test_code_without_dashes_is_still_found(self):
        self.state["/inspect/crm"]["records"].append({"note": CODE.replace("-", "")})
        r = self.run_sweep()
        self.assertEqual(r["grid"]["crm"]["S1"], "LEAK")

    def test_timing_link_is_detected(self):
        lines = self.state["/inspect/logs"]["lines"]
        del lines[1]  # now survey_stored (seq 3) sits right after the phone-a line (seq 1)
        r = self.run_sweep()
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["timing_links"]), 1)
        self.assertEqual(r["timing_links"][0]["message"],
                         "TIMING LINK: survey_stored (seq 3) sits next to a phone-a line (seq 1)")
        self.assertIn("arrival order links the survey to the device", self.report(r))

    def test_survey_line_naming_a_device_is_flagged(self):
        self.state["/inspect/logs"]["lines"][2]["device"] = "phone-a"
        r = self.run_sweep()
        self.assertFalse(r["ok"])
        self.assertIn("names a device itself", r["timing_links"][0]["message"])

    def test_non_adjacent_survey_line_passes(self):
        r = self.run_sweep()
        self.assertEqual(r["timing_links"], [])
        self.assertTrue(r["ok"])


if __name__ == "__main__":
    unittest.main()
