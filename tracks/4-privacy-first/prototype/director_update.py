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


def build() -> str:
    report = _load(OUT / "demo_report.json") or {}
    findings = (_load(OUT / "findings.json") or {}).get("findings", [])
    base = _review_dir()
    nearby, history = _latest_review(base, "nearby-help")
    timing = _human_time(base, "nearby-help")

    by_case = {}
    for r in report.get("results", []):
        by_case.setdefault(r["case"], []).append(r["status"])

    def case_line(cid):
        st = by_case.get(cid)
        if not st:
            return "not run yet", "-"
        holds, opens = st.count("HOLD"), st.count("KNOWN OPEN")
        rec = "HOLD" if holds else "PASS"
        note = f"{st.count('PASS')} of {len(st)} checks pass" + (f", {opens} known open" if opens else "")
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
    if nearby:
        signed = (f"; CTO signed **{nearby['human_decision'].upper()}**" if nearby.get("human_decision") else
                  "; waiting for the CTO's sign-off")
        was = f" (was {history[-2]['decision']})" if len(history) > 1 and history[-2]["decision"] != nearby["decision"] else ""
        held = f"held: {', '.join(nearby['held'])}" if nearby.get("held") else "no held fields"
        L.append(f"| \"Nearby help\" (CASE-4) | **{nearby['decision']}**{was}{signed} | Latest version: {held}. "
                 "Places are sorted on the phone and location is never sent. |")
    else:
        L.append("| \"Nearby help\" (CASE-4) | not reviewed yet | Run review.py on proposals/nearby_help.json |")
    L += ["| Recovery phrase instead of email (proposal) | **Your decision** | Can't collide, collects nothing "
          "personal, no 15-minute lockout. Trade-off: forgetting the phrase loses the account. |",
          "| Points for the survey without naming it (proposal) | **Your decision** | Blind-signed tokens: one answer "
          "per member, and the account never learns which survey. Demo-grade; production needs a vetted library. |",
          "", "## Progress", ""]
    total = sum(len(v) for v in by_case.values())
    passed = sum(v.count("PASS") for v in by_case.values())
    L.append(f"- Recovery and research separation: {passed} of {total} checks pass across CASE-1 to CASE-3"
             + (f"; known open: {', '.join(report.get('known_open', []))}." if report.get("known_open") else "."))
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
          "- **Whether to adopt the recovery phrase and the survey credit** for the January beta, or keep them for later.",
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
