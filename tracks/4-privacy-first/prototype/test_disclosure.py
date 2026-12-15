"""The CASE-3 staff walkthrough must not give the withheld 2026-W50 cell away.

    python mock-api/server.py      # leave it running (or set MOCK_API to another local port)
    python -m unittest tracks/4-privacy-first/prototype/test_disclosure.py -v

The true numbers live in withheld_aggregate.json's for_checking block. This test reads them
here and nowhere else, and never prints them: every failure message below is generic on purpose
(assertNotIn would echo the needle, so plain booleans are asserted instead).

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
from privacy_gate import REPO  # noqa: E402


def _mock_up() -> bool:
    try:
        with urllib.request.urlopen(mock_client.BASE + "/recovery/limits", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return False


MOCK_UP = _mock_up()


def _for_checking() -> dict:
    data = json.loads((REPO / "data/privacy/recovery/withheld_aggregate.json").read_text(encoding="utf-8"))
    return data["for_checking"]


def _standalone(n) -> re.Pattern:
    # The number on its own: not part of a date, a week label, a time, a decimal or a longer number.
    return re.compile(rf"(?<![\w.\-:/]){re.escape(str(n))}(?![\w.\-:/])")


def _run(fn, *args) -> tuple:
    import demo  # imported here so a missing mock never breaks test discovery
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        value = fn(demo, *args)
    return buf.getvalue(), value


@unittest.skipUnless(MOCK_UP, f"mock API not reachable at {mock_client.BASE}; start python mock-api/server.py")
class StaffViewDisclosure(unittest.TestCase):
    def assert_no_disclosure(self, out: str, check_total: bool = True) -> None:
        fc = _for_checking()
        count, week_n, total = fc["withheld_count"], fc["withheld_week_submissions"], fc["true_total_often"]
        self.assertFalse(bool(re.search(rf"(?<!\d){count}\s+of\s+{week_n}(?!\d)", out)),
                         "the withheld 2026-W50 count appears as '<n> of <submissions>'")
        self.assertFalse(bool(re.search(rf"(?<!\d){count}\s*/\s*{week_n}(?!\d)", out)),
                         "the withheld 2026-W50 count appears as '<n>/<submissions>'")
        if check_total:
            self.assertFalse(bool(_standalone(total).search(out)),
                             "the withheld all-weeks total appears as a standalone number")
        pct = re.compile(r"\d\s*%|\d\s*percent|(?<![\d.])0?\.\d+(?![\d.])", re.I)  # 17%, 17 percent, 0.17
        self.assertFalse(bool(pct.search(out)), "a percentage or fraction is printed in the staff view")
        for line in out.splitlines():
            if "W50" in line:
                self.assertFalse(bool(pct.search(line)), "a 2026-W50 line carries a percentage")

    def test_staff_section_alone(self):
        out, seen = _run(lambda d: d.staff_section())
        self.assertIn("Fewer than 5", out)
        self.assertIn("all-weeks total: withheld", out)
        self.assertEqual(seen["w50_rows"], 18)
        self.assertTrue(seen["w50_all_pass"])
        self.assertEqual(seen["identifier_fields"], [])
        self.assertEqual(seen["crm_records"], 0)
        self.assertEqual(seen["person_lookup"], 0)
        self.assert_no_disclosure(out)

    def test_full_case3(self):
        def run(d):
            results = d.Results()
            d.run_case3(results)
            return results
        out, results = _run(run)
        self.assertFalse(results.failed(), "a CASE-3 criterion is a HOLD")
        self.assert_no_disclosure(out)

    def test_report_file(self):
        import demo
        with contextlib.redirect_stdout(io.StringIO()):
            code = demo.main(["--case", "3"])
        self.assertEqual(code, 0)
        text = demo.REPORT.read_text(encoding="utf-8")
        self.assert_no_disclosure(text)


if __name__ == "__main__":
    unittest.main()
