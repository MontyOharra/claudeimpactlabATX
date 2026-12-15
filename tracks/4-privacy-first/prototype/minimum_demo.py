#!/usr/bin/env python3
"""The track's minimum demo, end to end, from a clean start. No server needed.

    python tracks/4-privacy-first/prototype/minimum_demo.py

1. The approved event is accepted and becomes one analytics row.
2. The same event with "note": "DEMO_PRIVATE_17" is rejected whole: "Unexpected field: note".
3. The analytics output and the app log are searched for every survey marker: no hits.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import privacy_gate as pg  # noqa: E402

APPROVED = {"event": "resource_view", "topic": "housing"}
WITH_NOTE = {**APPROVED, "note": "DEMO_PRIVATE_17"}


def main() -> int:
    pg.OUT.mkdir(exist_ok=True)
    for p in (pg.ANALYTICS, pg.APP_LOG):
        p.write_text("", encoding="utf-8")  # clean start

    print("1) approved event:", json.dumps(APPROVED))
    d1 = pg.record_event(dict(APPROVED))
    print(f"   -> {d1.decision.upper()}  {d1.message}")

    print("2) same event plus a note field (value not shown)")
    d2 = pg.record_event(dict(WITH_NOTE))
    print(f"   -> {d2.decision.upper()}  {d2.message}   (rejected whole, before storage or logging)")

    rows = pg.ANALYTICS.read_text(encoding="utf-8").splitlines()
    print(f"\n   {pg.ANALYTICS.relative_to(pg.REPO)} has {len(rows)} row(s):")
    for r in rows:
        print("     ", r)

    print("\n3) search outputs for every survey marker")
    leaks = 0
    for p in (pg.ANALYTICS, pg.APP_LOG):
        text = p.read_text(encoding="utf-8")
        hits = [m for m in pg.MARKERS if m in text]
        leaks += len(hits)
        print(f"   {p.relative_to(pg.REPO)}: {'LEAK ' + ', '.join(hits) if hits else 'clean'}")

    ok = d1.ok and not d2.ok and d2.message == "Unexpected field: note" and len(rows) == 1 and not leaks
    print("\nRESULT:", "PASS" if ok else "FAIL")
    print("Rerun as a test:  python -m unittest tracks/4-privacy-first/prototype/test_privacy_gate.py -v")
    print("Track scorer:     python tools/score_privacy_check.py tracks/4-privacy-first/prototype/privacy_gate.py")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
