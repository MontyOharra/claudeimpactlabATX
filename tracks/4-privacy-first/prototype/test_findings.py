"""findings.py reproduces findings 1 to 3 live, and never shows a recovery code or anonymous id.

    python mock-api/server.py      # leave it running (or set MOCK_API to another local port)
    python -m unittest tracks/4-privacy-first/prototype/test_findings.py -v

The run's real codes and ids are collected by findings.SECRETS while it talks to the mock. The
captured stdout and out/findings.json are then searched for each of them. Failure messages are
generic on purpose, so a failing test never echoes a secret. Finding 4's outcome depends on
privacy_gate's free-text rule, so it is reported, not asserted.

Skipped cleanly when the mock isn't reachable.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mock_client  # noqa: E402

ANON_ID = re.compile(r"anon-[A-Z0-9]{8}")
FULL_CODE = re.compile(r"RC-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}")


def _mock_up() -> bool:
    try:
        with urllib.request.urlopen(mock_client.BASE + "/recovery/limits", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return False


MOCK_UP = _mock_up()


@unittest.skipUnless(MOCK_UP, f"mock API not reachable at {mock_client.BASE}; start python mock-api/server.py")
class FindingsReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import findings  # imported here so a missing mock never breaks test discovery
        cls.findings = findings
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cls.exit_code = findings.main([])
        cls.out = buf.getvalue()
        cls.secrets = set(findings.SECRETS)
        cls.report_text = findings.REPORT.read_text(encoding="utf-8")
        cls.report = json.loads(cls.report_text)

    def by_number(self) -> dict:
        return {f["finding"]: f for f in self.report["findings"]}

    def test_exit_code_is_zero(self):
        self.assertEqual(self.exit_code, 0)

    def test_findings_1_to_3_reproduce(self):
        got = self.by_number()
        for n in (1, 2, 3):
            self.assertTrue(got[n]["reproduced"], f"finding {n} did not reproduce")
            self.assertEqual(got[n]["who_decides"], "the CTO")
            self.assertTrue(1 <= len(got[n]["recommended_fix"]) <= 3)
        self.assertEqual(got[1]["owner_right_code_status"], 429)
        self.assertEqual(got[1]["owner_restart_status"], {"phone-a": 429, "phone-b": 429})
        self.assertTrue(got[2]["weeks_match"])
        self.assertEqual(got[2]["accounts_created_that_week"], 1)
        self.assertFalse(got[3]["old_phone_signed_in"])
        self.assertIn("topics", got[3]["cache_fields_left"])

    def test_finding_4_reports_what_happened(self):
        f4 = self.by_number()[4]
        self.assertTrue(f4["route_rejects_unknown_component"])  # the mock 404s before logging
        self.assertEqual(f4["mock_policy_decision"], "pass")
        self.assertIn(f4["our_gate_decision"], ("pass", "hold"))
        self.assertIn(f"our gate says {f4['our_gate_decision']}", self.out)

    def test_run_learned_real_secrets(self):
        # The run must have learned real values, or the leak test below proves nothing.
        self.assertTrue(any(ANON_ID.fullmatch(s) for s in self.secrets), "no anonymous id was collected")
        self.assertTrue(any(FULL_CODE.fullmatch(s) for s in self.secrets), "no recovery code was collected")

    def test_no_secret_in_stdout_or_report(self):
        for where, text in (("stdout", self.out), ("findings.json", self.report_text)):
            leaked = sum(1 for s in self.secrets if s in text)
            self.assertEqual(leaked, 0, f"{leaked} secret value(s) found in {where}")
            self.assertFalse(bool(ANON_ID.search(text)), f"an anonymous id appears in {where}")
            self.assertFalse(bool(FULL_CODE.search(text)), f"a full recovery code appears in {where}")

    def test_every_finding_has_the_parts(self):
        out = self.out
        for n in (1, 2, 3, 4):
            self.assertIn(f"FINDING {n}:", out)
        for part in ("Severity:", "Reproduced:", "Evidence:", "Recommended fix:", "Who decides: the CTO", "SUMMARY"):
            self.assertIn(part, out)


if __name__ == "__main__":
    unittest.main()
