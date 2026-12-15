#!/usr/bin/env python3
"""One short update for QWELL's Executive Director: a decision per feature, progress, what needs
their judgment, and the next actions.

    python tracks/4-privacy-first/prototype/director_update.py            # from the latest reports
    python tracks/4-privacy-first/prototype/director_update.py --rerun    # rerun CASE-1 to 3 first (needs the mock)

It reads only what the other tools wrote, all of which hold names, decisions and counts, never
values: out/demo_report.json (demo.py), the review history (review.py: decisions.jsonl and
review_times.csv under REVIEW_OUT or out/) and out/findings.json (findings.py). It writes
out/director_update.md and prints it. A person decides; this page recommends.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import datetime as dt
import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT = HERE / "out"


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _review_dir() -> Path:
    if os.environ.get("REVIEW_OUT"):
        return Path(os.environ["REVIEW_OUT"])
    runs = sorted((OUT / "demo-run").glob("*/decisions.jsonl"))
    return runs[-1].parent if runs else OUT


def _latest_review(base: Path, slug: str):
    p = base / "decisions.jsonl"
    if not p.exists():
        return None, []
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if r.get("feature_slug") == slug]
    return (rows[-1] if rows else None), rows


def _human_time(base: Path, slug: str):
    p = base / "review_times.csv"
    if not p.exists():
        return None
    rows = [r for r in csv.DictReader(p.open(encoding="utf-8")) if r.get("feature") == slug and r.get("human_seconds")]
    return rows[-1] if rows else None


REVIEW_STATUSES = ("KNOWN OPEN", "MITIGATED")  # assumptions to review: shown, never a failure


def case4_checks() -> list:
    """CASE-4's four pass_if criteria, checked now. Returns [(criterion, status, evidence)]."""
    import unittest
    import minimum_demo
    import review

    out = []
    with contextlib.redirect_stdout(io.StringIO()):
        ok = minimum_demo.main() == 0
    out.append(("the approved event passes and is the only analytics row", "PASS" if ok else "HOLD",
                "minimum_demo.py: one analytics row, the note held"))
    proposal = review.load_proposal(HERE / "proposals" / "nearby_help.json")
    rows = review.check_records(proposal)
    held = [sorted(h["field"] for h in r["held"]) for r in rows]
    ok = [r["decision"] for r in rows] == ["pass", "hold", "hold"] and held[1:] == [["lat", "lng"], ["note"]]
    out.append(("each proposed event is held whole, naming lat, lng or note", "PASS" if ok else "HOLD",
                "nearby_help.json: approved PASS; lat, lng HOLD; note HOLD"))
    values = review.sensitive_values(proposal, [h["field"] for r in rows for h in r["held"]])
    with contextlib.redirect_stdout(io.StringIO()):
        cross = review.mock_cross_check(rows, values)
    if cross is None:
        out.append(("no rejected value in any log, analytics output or agent context", "NOT RUN",
                    "the mock isn't running, so its logs couldn't be searched"))
    else:
        out.append(("no rejected value in any log, analytics output or agent context",
                    "PASS" if cross[3] == 0 else "HOLD", f"searched {', '.join(cross[2])}: {cross[3]} found"))
    suite = unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromName("test_privacy_gate.ProposedFields.test_matches_policy_examples_in_case_4"),
        unittest.defaultTestLoader.loadTestsFromName("test_review")])
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        res = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    out.append(("a second volunteer can rerun the passing and failing checks as a test",
                "PASS" if res.wasSuccessful() else "HOLD", f"{res.testsRun} tests rerun, {len(res.failures) + len(res.errors)} failed"))
    return out


def build() -> str:
    report = _load(OUT / "demo_report.json") or {}
    findings = (_load(OUT / "findings.json") or {}).get("findings", [])
    base = _review_dir()
    nearby, history = _latest_review(base, "nearby-help")
    backup, _ = _latest_review(base, "profile-backup")
    timing = _human_time(base, "nearby-help")

    by_case = {}
    for r in report.get("results", []):
        by_case.setdefault(r["case"], []).append(r["status"])

    def case_line(cid):
        st = by_case.get(cid)
        if not st:
            return "not run yet", "-"
        holds = st.count("HOLD")
        opens = sum(st.count(x) for x in REVIEW_STATUSES)
        rec = "HOLD" if holds else "PASS"
        note = f"{st.count('PASS')} checks pass, {holds} fail" + (f", {opens} assumption to review" if opens else "")
        return rec, note

    L = ["# GREATER privacy: update for the Executive Director", "",
         f"{dt.date.today().isoformat()}. Prepared for QWELL's Executive Director by the CTO's review tools. "
         "Everything here was tested on synthetic data in a mock of GREATER. It recommends; you and the CTO decide.",
         "", "## Decisions by feature", "",
         "| Feature | Recommendation | Why |", "| --- | --- | --- |"]
    for cid, name, why in [
        ("CASE-1", "Move to a new phone with a recovery code",
         "Account and settings come back; survey answers never move and can't be found from the account."),
        ("CASE-2", "Lost recovery code",
         "Nobody can override it, by design. The member is told plainly to start a new account."),
        ("CASE-3", "Wrong codes, and looking up someone's answers",
         "Guessing stops after 5 tries. Staff starting from a CRM record find no survey answers."),
    ]:
        rec, note = case_line(cid)
        L.append(f"| {name} ({cid}) | **{rec}** ({note}) | {why} |")
    c4 = case4_checks()
    c4_fail = sum(st == "HOLD" for _, st, _ in c4)
    signed = [h for h in history if h.get("human_decision")]
    signed_txt = (f" CTO signed {signed[-1]['human_decision'].upper()}." if signed else " Waiting for the CTO's sign-off.")
    revised = (" Revised version **PASS** (location sorted on the phone, note dropped), and the tool remembered the hold."
               if nearby and nearby["decision"] == "PASS" else "")
    L.append(f"| \"Nearby help\" (CASE-4) | First version **HOLD**, as the case expects ({4 - c4_fail} of 4 checks pass) "
             f"| It would send lat, lng and a free-text note.{revised}{signed_txt} |")
    L += ["| Recovery phrase instead of email (proposal) | **Your decision** | Can't collide, collects nothing "
          "personal, no 15-minute lockout. Trade-off: forgetting the phrase loses the account. |",
          "| Profile answers move to a new phone (proposal) | **Your decision**"
          + (f" (review: {backup['decision']}" + (f", held: {', '.join(backup['held'])}" if backup.get('held') else "") + ")"
             if backup else "") +
          " | An encrypted box the server stores but can't open; survey answers still never move. The review holds it "
          "on purpose: the account record would gain a field the policy doesn't list. Should be opt-in, because "
          "whoever has the secret phrase also gets the profile answers. |",
          "| Points for the survey without naming it (proposal) | **Your decision** | Blind-signed tokens: one answer "
          "per member, and the account never learns which survey. Demo-grade; production needs a vetted library. |",
          "", "## Progress", ""]
    statuses = [x for v in by_case.values() for x in v] + [st for _, st, _ in c4]
    passed, failed = statuses.count("PASS"), statuses.count("HOLD")
    review_items = sum(statuses.count(x) for x in REVIEW_STATUSES)
    not_run = statuses.count("NOT RUN")
    mitigated = bool(report.get("mitigated"))
    L.append(f"- CASE-1 to CASE-4: {passed} checks pass, {failed} fail"
             + (f", 1 assumption to review (log timing, {'mitigated by the phone outbox' if mitigated else 'see below'})"
                if review_items else "")
             + (f", {not_run} not run (start the mock)" if not_run else "") + ".")
    if timing:
        L.append(f"- One collection change reviewed and signed in {float(timing['human_seconds']):.0f} seconds of the "
                 "CTO's reading time (planning estimate by hand: 20 to 30 minutes).")
    L.append(f"- Weaknesses found in the mock itself: {sum(1 for f in findings if f.get('reproduced'))} of "
             f"{len(findings)} reproduced, each with a recommended fix.")
    L += ["", "## Needs your judgment", ""]
    for f in findings:
        fix = f.get("recommended_fix")
        first = fix[0] if isinstance(fix, list) and fix else (fix or "")
        L.append(f"- **{f['title']}** ({f.get('severity', '?')}). Suggested: {first}")
    L += ["- **Log timing.** In a shared log, the order of lines can still link a survey to a phone. "
          "Before public launch: a separate research log or the planned relay.",
          "- **Whether to adopt the recovery phrase, the profile backup and the survey credit** for the January beta, "
          "or keep them for later. Adopting the profile backup means adding its field to field_policy.json on purpose.",
          "", "## Next actions", "",
          "- CTO: decide on the four findings above; give every log field a fixed list of values.",
          "- Volunteer developer: call privacy_gate.py on every write path; rerun the tests when the field policy changes.",
          "- Executive Director: approve or hold each \"Your decision\" row before the January beta.",
          "", "## What this does and doesn't show", "",
          "It shows the checks passing on synthetic data in a mock. It assumes every write path calls the check, "
          "and it can't see a hosting provider's network logs. **It does not certify anonymity.** "
          "A person reviews before anything ships."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="One-page update for QWELL's Executive Director.")
    ap.add_argument("--rerun", action="store_true", help="rerun CASE-1 to 3 (with --outbox) first; needs the mock")
    a = ap.parse_args(argv)
    if a.rerun:
        import demo
        with contextlib.redirect_stdout(io.StringIO()):
            demo.main(["--case", "all", "--outbox"])
    text = build()
    OUT.mkdir(exist_ok=True)
    (OUT / "director_update.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
