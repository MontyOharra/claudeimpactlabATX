#!/usr/bin/env python3
"""The whole track 4 demo in one command, in the order we present it.

    python tracks/4-privacy-first/prototype/run_demo.py                # live: pauses between sections
    python tracks/4-privacy-first/prototype/run_demo.py --no-pause --no-sign-off   # unattended rehearsal
    python tracks/4-privacy-first/prototype/run_demo.py --only 5       # one section

It uses the mock GREATER API at MOCK_API if one is running there; otherwise it starts its own
on a free local port and stops it at the end. Every section gets the same MOCK_API, so the
review tool's second check against the mock always runs. Reviews go to a fresh folder for this
run, so "previously reviewed" only ever refers to a review made in this run.

All data is synthetic. Nothing is sent anywhere. This demo does not certify anonymity.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = sys.executable
P = "tracks/4-privacy-first/prototype"

# (number, title, what to say, [commands]); a command is (args, interactive?)
SECTIONS = [
    ("1", "The check: minimum demo and the track's scorer",
     "One local check for every write path. The approved event becomes one row; the same event with a "
     "note is held whole, before storage or logging, and no output contains the note.",
     [([f"{P}/minimum_demo.py"], False), (["tools/score_privacy_check.py", f"{P}/privacy_gate.py"], False)]),
    ("2", "CASE-1: moving to a new phone, and the trap we caught",
     "A member who isn't out moves to phone-b with a recovery code they hold. Account and preferences "
     "come back; survey answers never move. The leak sweep shows what every component received, and it "
     "catches the planted timing link in the shared log.",
     [([f"{P}/demo.py", "--case", "1"], False)]),
    ("3", "CASE-1 again with the fix: the phone outbox",
     "The phone holds the survey and sends it in the next nightly batch, so it lands on a later day. "
     "Order still links it in a one-member mock; production needs a separate research log. We say so.",
     [([f"{P}/demo.py", "--case", "1", "--outbox"], False)]),
    ("4", "CASE-2 and CASE-3: lost code, wrong codes, and staff starting from Alex's CRM record",
     "Without the code nobody can override recovery, by design: the member gets a plain next step. Five "
     "wrong codes lock recovery. The phone holder and staff starting from P-ALEX find no survey answers, "
     "and the small W50 cell and the all-weeks total stay withheld.",
     [([f"{P}/demo.py", "--case", "2"], False), ([f"{P}/demo.py", "--case", "3"], False)]),
    ("5", "CASE-4: the CTO reviews a proposed field, and the director gets a decision",
     "'Nearby help' wants lat, lng and a free-text note. The CTO reads the memo and signs pass or hold, "
     "and the tool times that read. Then the revised version passes, and the tool remembers the hold.",
     [([f"{P}/review.py", f"{P}/proposals/nearby_help.json", "--sign-off"], True),
      ([f"{P}/review.py", f"{P}/proposals/nearby_help_v2.json"], False)]),
    ("6", "What the cases missed: four weaknesses we found in the mock itself",
     "Each one reproduced live, with a recommended fix for the CTO to decide on.",
     [([f"{P}/findings.py"], False)]),
    ("7", "An answer to an open question: a recovery phrase that can't collide",
     "GREATER's specs ask for a way back in that needs no email, can't collide and collects nothing "
     "personal. Random words made on the phone, a unique hashed handle, and backoff instead of a lockout.",
     [([f"{P}/recovery_phrase.py", "--demo"], False)]),
    ("8", "The planted open item: points for the survey, and counting people, not records",
     "Blind-signed tokens: the account server pays a research credit without learning which survey, and "
     "the research store accepts one answer per member per period without learning who. Neither side "
     "can join its records to the other's.",
     [([f"{P}/anon_credit.py", "--demo"], False)]),
    ("9", "Another open question: profile answers move to the new phone, and the server can't read them",
     "Today profile answers are lost with the old phone. Here the phone locks them in a box with a key "
     "made from the member's secret, and the server stores a box it can't open. Our own gate holds the "
     "new field until the CTO adds it on purpose, so this feature goes through the same review.",
     [([f"{P}/profile_backup.py", "--demo"], False), ([f"{P}/review.py", f"{P}/proposals/profile_backup.json"], False)]),
    ("10", "The Executive Director's one-page update",
     "A decision per feature, progress, what needs their judgment, and the next actions. It recommends; "
     "the Executive Director and the CTO decide.",
     [([f"{P}/director_update.py", "--rerun"], False)]),
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def reachable(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/clock", timeout=1) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def start_mock() -> tuple:
    base = os.environ.get("MOCK_API", "http://127.0.0.1:8787").rstrip("/")
    if reachable(base):
        print(f"Using the mock already running at {base}.")
        return base, None
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([PY, "mock-api/server.py", "--port", str(port)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if reachable(base):
            print(f"Started the mock GREATER API at {base} for this run.")
            return base, proc
        time.sleep(0.1)
    proc.terminate()
    raise SystemExit("Couldn't start the mock API. Try: python mock-api/server.py")


def banner(num: str, title: str, say: str) -> None:
    print("\n" + "=" * 78)
    print(f" {num}. {title}")
    print("=" * 78)
    words, line = say.split(), " "
    for w in words:  # wrap the talking point at 76 columns
        if len(line) + len(w) > 76:
            print(line)
            line = " "
        line += " " + w
    print(line + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the whole track 4 demo in presentation order.")
    ap.add_argument("--only", action="append", help="run just these section numbers (repeatable)")
    ap.add_argument("--no-pause", action="store_true", help="don't wait for Enter between sections")
    ap.add_argument("--no-sign-off", action="store_true", help="skip the CTO's live sign-off (unattended runs)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # keep our headers in order with the sections' output

    base, proc = start_mock()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    env = {**os.environ, "MOCK_API": base, "REVIEW_OUT": str(HERE / "out" / "demo-run" / stamp)}
    results = []
    try:
        for num, title, say, commands in SECTIONS:
            if args.only and num not in args.only:
                continue
            banner(num, title, say)
            for cmd, interactive in commands:
                if interactive and args.no_sign_off:
                    cmd = [c for c in cmd if c != "--sign-off"]
                if not (REPO / cmd[0]).exists():
                    print(f"   (skipped: {cmd[0]} isn't in this checkout)")
                    results.append((num, Path(cmd[0]).name, "skipped"))
                    continue
                print(f"$ python {' '.join(cmd)}\n")
                code = subprocess.call([PY, *cmd], cwd=REPO, env=env)
                results.append((num, f"{Path(cmd[0]).name} {' '.join(cmd[1:])}".strip(), code))
            if not args.no_pause and num != SECTIONS[-1][0]:
                try:
                    input("\n   [Enter] for the next section ")
                except EOFError:
                    pass
    finally:
        if proc:
            proc.terminate()
            print("\nStopped the mock this run started (its state is cleared).")

    print("\n" + "=" * 78)
    print(" Summary")
    print("=" * 78)
    for num, what, code in results:
        status = "skipped" if code == "skipped" else ("ok" if code == 0 else f"exit {code}")
        print(f"  {num}  {status:<8} {what[:66]}")
    print("\n  Reviews and timings from this run:", Path(env["REVIEW_OUT"]).relative_to(REPO))
    print("  All data is synthetic. Nothing was sent. This demo does not certify anonymity;")
    print("  QWELL's CTO reviews before anything ships.")
    return 0 if all(c in (0, "skipped") for _, _, c in results) else 1


if __name__ == "__main__":
    sys.exit(main())
