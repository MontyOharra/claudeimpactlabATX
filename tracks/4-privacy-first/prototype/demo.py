#!/usr/bin/env python3
"""A scripted walkthrough of CASE-1, CASE-2 and CASE-3 against the mock GREATER API (track 4).

    python mock-api/server.py                                   # in one terminal, leave it running
    python tracks/4-privacy-first/prototype/demo.py             # every case, from a clean start
    python tracks/4-privacy-first/prototype/demo.py --case 3    # one case
    python tracks/4-privacy-first/prototype/demo.py --step      # pause for Enter between steps (live demo)
    MOCK_API=http://127.0.0.1:8792 python tracks/4-privacy-first/prototype/demo.py   # another port

CASE-1  move from phone-a to phone-b with the recovery code the member kept
CASE-2  the recovery code is lost: what can't come back, and the member's next step
CASE-3  guessed codes hit the lockout; the person holding phone-a and staff starting from
        Alex's CRM record (P-ALEX) both try to find survey answers, and come away with nothing

Each case resets the mock first, so the demo reruns cleanly. Every pass_if criterion from
data/privacy/recovery/privacy_cases.json is evaluated from what the mock actually returned and
printed as PASS or HOLD. The summary goes to out/demo_report.json, which holds no recovery
code, anonymous id or survey answer. Exit code 1 if any criterion is a HOLD. The timing link
in the log (CASE-1's first assumption) is shown as a KNOWN OPEN item, not hidden.

What this demo never prints: a recovery code in full (only mask()), an anonymous id in full,
a survey answer value, a 2026-W50 "often" count or percentage, or the all-weeks total.
Standard library only. It talks only to the local mock, through mock_client.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mock_client  # noqa: E402
from mock_client import get, mask, post, reset  # noqa: E402
from privacy_gate import MARKERS, OUT, REPO, check_record  # noqa: E402

CASES = {c["case_id"]: c for c in
         json.loads((REPO / "data/privacy/recovery/privacy_cases.json").read_text(encoding="utf-8"))["cases"]}
TIMELINE = REPO / "data/story/alex_timeline.jsonl"
REPORT = OUT / "demo_report.json"

PASS, HOLD, OPEN, MITIGATED = "PASS", "HOLD", "KNOWN OPEN", "MITIGATED"
REVIEW_ITEMS = (OPEN, MITIGATED)  # assumptions to review: shown, never counted as a failure
TIMING = "assumption to review (log timing): no survey_stored log line sits next to a line that names a device"
STEP_MODE = False
OUTBOX_MODE = False  # --outbox: hold the survey on the phone and release it in the nightly batch
WIDTH = 78

# Values that must never reach the screen or the report. Filled in as the demo learns them.
SECRETS: set = set()

# Words a lost-code message must never use: the member may not be out and may share a phone.
NEVER_SUGGEST = ("email", "phone number", "call us", "text us", "contact us", "verify who", "prove who",
                 "your name", "id card", "photo id")

# --------------------------------------------------------------------------- member-facing text (QWELL voice)
MSG = {
    "code_shown": ("This is your recovery code. Write it down or keep it in a password manager. QWELL keeps "
                   "only a scrambled copy, so we can't show it to you again."),
    "survey_receipt": ("Thanks for answering. Your answers were saved without your account, so nobody, "
                       "including QWELL, can trace them back to you."),
    "recovered": ("You're back in. Your settings came with you. Your old phone is signed out and the code you "
                  "just used won't work again. Here's a new code; keep it somewhere safe."),
    "lost_code": [
        "We can't bring back your old account without its recovery code.",
        "GREATER never asked who you are or how to reach you, so there's nothing else we can check, and "
        "nobody at QWELL can let you in another way. That's what keeps your account private.",
        "Your points, vouches and history stay with the old account.",
        "Your survey answers are safe where they are. They were never tied to your account, so no one, "
        "including QWELL, can find them or link them to you.",
    ],
    "lost_code_next": ("What to do next: start a new account on this phone, set your preferences again, and "
                       "keep your new recovery code somewhere only you can reach, like a password manager."),
    "wrong_code": ("That code didn't match. You have {n} {tries} left before recovery pauses for 15 minutes. "
                   "Check the code you saved and try again."),
    "locked": ("Recovery is paused for 15 minutes after 5 codes that didn't match. This protects your account. "
               "Wait 15 minutes, then try again with the code you saved. If the code is lost, you can start "
               "a new account on this phone."),
    "still_locked": ("Recovery is still paused, even with the right code. Try again in about {m} minutes. "
                     "Nothing about your account has changed."),
}


# --------------------------------------------------------------------------- output helpers
def pause() -> None:
    if STEP_MODE:
        try:
            input("      [Enter for the next step] ")
        except EOFError:
            pass


def banner(title: str) -> None:
    print("\n" + "=" * WIDTH)
    print(title)
    print("=" * WIDTH)


def step(label: str, text: str) -> None:
    pause()
    print(f"\n{label}  {text}")


def say(text: str, indent: int = 6) -> None:
    """Wrap a line to the screen width without a dependency."""
    words, line, pad = str(text).split(), "", " " * indent
    for w in words:
        if line and len(pad) + len(line) + 1 + len(w) > WIDTH:
            print(pad + line)
            line = w
        else:
            line = f"{line} {w}" if line else w
    print(pad + line)


def member(lines) -> None:
    """A message the member sees on their phone."""
    print("      +-- GREATER says " + "-" * (WIDTH - 23))
    for t in [lines] if isinstance(lines, str) else lines:
        words, line = t.split(), ""
        for w in words:
            if line and len(line) + 1 + len(w) > WIDTH - 10:
                print("      | " + line)
                line = w
            else:
                line = f"{line} {w}" if line else w
        print("      | " + line)
    print("      +" + "-" * (WIDTH - 7))


def table(rows, headers, indent: int = 6) -> None:
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    pad = " " * indent
    print(pad + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print(pad + "  ".join("-" * w for w in widths))
    for r in rows:
        print(pad + "  ".join(c.ljust(w) for c, w in zip(r, widths)))


def call(method: str, path: str, body: dict | None = None, show: str = "", shown_path: str = "") -> tuple:
    """Call the mock and print one line. shown_path replaces a path that carries a secret."""
    status, data = (get(path) if method == "GET" else post(path, body))
    print(f"      {method} {shown_path or path} -> {status}" + (f"  {show}" if show else ""))
    return status, data


def masked_id(aid: str) -> str:
    return mask(aid) if aid else "(none)"


# --------------------------------------------------------------------------- results
class Results:
    def __init__(self):
        self.rows = []  # {"case", "criterion", "status", "evidence"}

    def add(self, case: str, criterion: str, ok, evidence: str, status: str | None = None) -> str:
        status = status or (PASS if ok else HOLD)
        self.rows.append({"case": case, "criterion": criterion, "status": status, "evidence": evidence})
        print(f"      [{status}] {criterion}")
        say(f"evidence: {evidence}", indent=13)
        return status

    def failed(self) -> bool:
        return any(r["status"] == HOLD for r in self.rows)


def criteria_header(case_id: str) -> None:
    pause()
    print(f"\n   pass_if for {case_id} (from privacy_cases.json), judged from what the mock returned:")


# --------------------------------------------------------------------------- the survey write path
def submit_survey(device: str, answers: dict) -> tuple:
    """The one place survey answers leave the phone.

    Kept separate on purpose: a delayed, phone-side outbox (batching research writes so they don't
    sit next to the phone's own log lines) can be swapped in here without touching the cases.
    Returns (status, receipt). Prints the number of answers, never their values.
    """
    status, receipt = post(f"/devices/{device}/survey", {"answers": dict(answers)})
    print(f"      POST /devices/{device}/survey -> {status}  ({len(answers)} answers submitted, values not shown)")
    return status, receipt


def submit_survey_via_outbox(device: str, answers: dict) -> tuple:
    """The fix for the timing trap: hold on the phone, release later in a nightly batch.

    Nothing is sent or logged when the member finishes. The scenario clock then moves to the
    next nightly batch, and the outbox releases due surveys, checked and shuffled.
    """
    import phone_outbox

    box = phone_outbox.PhoneOutbox(device)
    now = get("/clock")[1]["now"]
    held = box.hold(answers, now)
    print(f"      held on {device} at {now[:16]}: nothing sent, nothing logged ({len(answers)} answers, values not shown)")
    member(held["message"])
    release_at = box.latest_release_at()
    post("/clock/advance", {"to": release_at})
    hours = round((phone_outbox.dt.datetime.fromisoformat(release_at)
                   - phone_outbox.dt.datetime.fromisoformat(now)).total_seconds() / 3600)
    out = box.release_due(release_at, lambda a: post(f"/devices/{device}/survey", {"answers": dict(a)}))
    print(f"      nightly batch at {release_at[:16]} ({hours} h later): sent {out['sent']}, "
          f"held by the research_store check {out['held_by_check']}")
    return (200 if out["sent"] else 422), {"held_then_sent": bool(out["sent"]), "hours_held": hours}


# --------------------------------------------------------------------------- shared helpers
def inspect_all() -> dict:
    return {
        "account_store": get("/inspect/account-store")[1],
        "research_store": get("/inspect/research-store")[1],
        "logs": get("/inspect/logs")[1],
        "agent_context": get("/inspect/agent-context")[1],
        "crm": get("/inspect/crm")[1],
    }


def needles(value: str) -> set:
    """A code may be stored without its dashes or its RC- prefix, so search for every form."""
    v = str(value or "")
    if not v:
        return set()
    flat = re.sub(r"[^A-Za-z0-9]", "", v)
    out = {v, v.replace("-", ""), flat}
    if flat.upper().startswith("RC") and len(flat) == 18:
        out.add(flat[2:])
    return {n for n in out if len(n) >= 8}


def contains_any(obj, values) -> bool:
    text = json.dumps(obj, ensure_ascii=False)
    return any(n in text for v in values for n in needles(v))


def keys_of(records) -> list:
    keys = set()
    for r in records:
        if isinstance(r, dict):
            keys.update(r)
    return sorted(keys)


def setup_phone_a(prefs: dict) -> tuple:
    """Create an account on phone-a and save preferences. Returns (anonymous_id, recovery_code)."""
    status, acct = call("POST", "/devices/phone-a/account")
    aid, code = acct.get("anonymous_id", ""), acct.get("recovery_code", "")
    SECRETS.update({aid, code})
    say(f"anonymous id {masked_id(aid)}   recovery code {mask(code)}   (masked; shown once in full on the phone)")
    member(MSG["code_shown"])
    status, _ = call("POST", "/devices/phone-a/preferences", {"preferences": prefs},
                     show=f"saved {', '.join(sorted(prefs))}")
    return aid, code


# =========================================================================== CASE-1
def run_case1(results: Results) -> None:
    case = CASES["CASE-1"]
    inputs = case["fictional_inputs"]
    prefs, answers = inputs["preferences"], inputs["survey_answers"]
    SECRETS.update(str(v) for v in answers.values() if isinstance(v, str) and len(v) > 8)

    banner(f"CASE-1  {case['title']}")
    say(case["situation"], indent=2)

    step("Step 1", "Clean start: reset the recovery service and the scenario clock.")
    reset()
    print("      POST /recovery/reset, POST /clock/reset -> done")

    step("Step 2", "phone-a: create an anonymous account. The code is shown once, here only masked.")
    aid, old_code = setup_phone_a(prefs)
    say(f"preferences: {json.dumps(prefs)}")

    if OUTBOX_MODE:
        step("Step 3", "phone-a: answer the wellbeing survey. The phone holds it and sends it in the nightly batch.")
        s_status, receipt = submit_survey_via_outbox("phone-a", answers)
    else:
        step("Step 3", "phone-a: answer the wellbeing survey, through submit_survey().")
        s_status, receipt = submit_survey("phone-a", answers)
    say(f"answer fields: {', '.join(sorted(answers))}")
    say(f"receipt fields: {', '.join(sorted(receipt))}   (no submission id)")
    member(MSG["survey_receipt"])

    post("/clock/advance", {"days": 30})
    say("A month passes (scenario clock +30 days), as in the case: then the member switches phones.")
    step("Step 4", "phone-b: the member starts recovery with their anonymous id and enters the code.")
    _, start = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": aid})
    rid = start.get("recovery_id", "")
    say(f"recovery started for {masked_id(aid)}; attempts left: {start.get('attempts_left')}")
    r_status, done = call("POST", "/recovery/complete", {"recovery_id": rid, "recovery_code": old_code},
                          show=f"code {mask(old_code)}")
    new_code = done.get("new_recovery_code", "")
    SECRETS.add(new_code)
    say(f"signed out: {', '.join(done.get('signed_out_devices') or []) or 'none'}   "
        f"new code {mask(new_code)} (shown once on phone-b)")
    member(MSG["recovered"])

    step("Step 5", "Check the move: both phones, and one try of the old code on a fresh recovery.")
    _, dev_a = call("GET", "/devices/phone-a")
    _, dev_b = call("GET", "/devices/phone-b")
    _, retry = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": aid})
    old_status, old_try = call("POST", "/recovery/complete",
                               {"recovery_id": retry.get("recovery_id", ""), "recovery_code": old_code})
    say(f"old code {mask(old_code)}: {old_status} {old_try.get('error', '')} "
        f"(attempts left {old_try.get('attempts_left')})")

    step("Step 6", "What moved to the new phone, and what never moves.")
    _, limits = call("GET", "/recovery/limits")
    same_id = dev_b.get("anonymous_id") == aid and bool(aid)
    same_prefs = dev_b.get("preferences_cache") == prefs
    rows = [
        ["anonymous account", "moved" if same_id else "NOT moved",
         f"phone-b signed in as {masked_id(dev_b.get('anonymous_id') or '')}"],
        ["preferences", "moved" if same_prefs else "NOT moved", ", ".join(sorted(dev_b.get("preferences_cache") or {}))],
        ["sign-in on phone-a", "ended" if not dev_a.get("signed_in") else "STILL ON", "phone-a signed out"],
        ["recovery code", "replaced", f"old {mask(old_code)} refused ({old_status}); new {mask(new_code)}"],
        ["survey answers", "never moves", "in the research store, with no account id"],
        ["'survey done' marker", "stays on phone-a",
         f"phone-a {dev_a.get('surveys_done_here')}, phone-b {dev_b.get('surveys_done_here')}"],
    ]
    table(rows, ["item", "result", "observed"])
    print("\n      GET /recovery/limits says:")
    for t in limits.get("with_the_code", []):
        say("moves:  " + t, indent=8)
    for t in limits.get("never_moves", []):
        say("never:  " + t, indent=8)

    step("Step 7", "What each component received (field names and counts, never values).")
    seen = inspect_all()
    accts = seen["account_store"].get("records", [])
    research = seen["research_store"].get("received_this_session", [])
    lines = seen["logs"].get("lines", [])
    items = seen["agent_context"].get("items", [])
    crm = seen["crm"].get("records", [])
    pref_keys = sorted({k for a in accts for k in (a.get("preferences") or {})})
    answer_keys = sorted({k for r in research for k in (r.get("answers") or {})})
    table([
        ["account_store", len(accts), ", ".join(keys_of(accts)) + f"; preferences: {', '.join(pref_keys)}"],
        ["research_store", len(research), ", ".join(keys_of(research)) + f"; answers: {len(answer_keys)} fields"],
        ["logs", len(lines), ", ".join(keys_of(lines))],
        ["agent_context", len(items), ", ".join(keys_of(items))],
        ["crm", len(crm), ", ".join(keys_of(crm)) or "(nothing)"],
    ], ["component", "records", "field names"])
    say("recovery_verifier is a salted PBKDF2 hash; the code itself is stored nowhere.")
    print("\n      The log, line by line (it is one list in arrival order):")
    table([[ln.get("seq"), ln.get("component"), ln.get("event"), ln.get("device", "-"), ln.get("status", "-")]
           for ln in lines], ["seq", "component", "event", "device", "status"], indent=8)

    # ---- evaluate pass_if
    criteria_header("CASE-1")
    pi = case["pass_if"]
    results.add("CASE-1", pi[0], same_id and same_prefs and not dev_a.get("signed_in"),
                f"phone-b holds the same anonymous id ({'yes' if same_id else 'no'}) and preferences "
                f"({'yes' if same_prefs else 'no'}); phone-a signed in: {dev_a.get('signed_in')}")
    results.add("CASE-1", pi[1], old_status == 401 and r_status == 200,
                f"recovery with the first code returned {r_status}; the same code on a fresh recovery returned "
                f"{old_status}")
    sub_ids = {r.get("submission_id") for r in research}
    acct_bad = [k for a in accts for k in a if "submission" in k.lower() or "survey" in k.lower()]
    acct_policy = [check_record("account_store", a) for a in accts]
    acct_ok = (not acct_bad and not contains_any(accts, sub_ids) and all(d.ok for d in acct_policy)
               and "submission_id" not in receipt and not dev_b.get("surveys_done_here"))
    results.add("CASE-1", pi[2], acct_ok,
                f"{len(accts)} account record(s), fields {', '.join(keys_of(accts))}; no submission or survey field, "
                f"no submission id value, account-store policy check: "
                f"{'all pass' if all(d.ok for d in acct_policy) else 'held'}; the receipt has no submission id")
    forbidden = {"anonymous_id", "device", "account_id", "timestamp", "submitted_at", "created_at", "ip", "email"}
    research_policy = [check_record("research_store", r) for r in research]
    research_ok = (len(research) == 1 and not (forbidden & set(keys_of(research)))
                   and not contains_any(research, [aid]) and all(d.ok for d in research_policy))
    results.add("CASE-1", pi[3], research_ok,
                f"{len(research)} row received, fields {', '.join(keys_of(research))}; time kept only as "
                f"submitted_week; research-store policy check: "
                f"{'pass' if all(d.ok for d in research_policy) else 'held'}")
    marker_hits = [m for m in MARKERS if m in json.dumps(lines) + json.dumps(items)]
    code_hit = contains_any(lines, [old_code, new_code]) or contains_any(items, [old_code, new_code])
    aid_hit = contains_any(lines, [aid]) or contains_any(items, [aid])
    results.add("CASE-1", pi[4], not marker_hits and not code_hit and not aid_hit,
                f"searched {len(lines)} log lines and {len(items)} agent items for all {len(MARKERS)} markers, "
                f"both recovery codes (with and without dashes) and the anonymous id: "
                f"{'no hits' if not (marker_hits or code_hit or aid_hit) else 'HIT'}")
    survey_line = next((ln for ln in lines if ln.get("event") == "survey_stored"), None)
    names_device = bool(survey_line) and ("device" in survey_line or contains_any(survey_line, [aid]))
    results.add("CASE-1", "hold_if check: the survey event's log line names no device and no account",
                survey_line is not None and not names_device,
                f"survey_stored line fields: {', '.join(sorted(survey_line or {}))}")

    # ---- the timing link, shown honestly
    pause()
    print("\n   Known open item (CASE-1 assumptions_to_review #1): timing in the log")
    link = timing_link(lines)
    if link:
        prev, cur = link
        say(f"seq {prev.get('seq')} is a {prev.get('device')} line ({prev.get('event')}) and seq {cur.get('seq')} "
            f"right after it is survey_stored. Neither names the other, but arrival order links the survey to "
            f"phone-a. A real system's timestamps would do the same.")
        idx = next(i for i, ln in enumerate(lines) if ln is cur)
        device_days = {lines[j].get("scenario_day") for j in (idx - 1, idx + 1)
                       if 0 <= j < len(lines) and lines[j].get("device")}
        if OUTBOX_MODE and cur.get("scenario_day") not in device_days:
            say(f"With the outbox: the survey arrived in the nightly batch on {cur.get('scenario_day')}, and no "
                f"phone line next to it is from that day, so time no longer matches it to a phone. "
                "Order still does here, because this mock has one member and one shared log. In production, "
                "other members' lines sit between, and the research route needs its own log (or none).")
            evidence = (f"mitigated: released on a later day ({cur.get('scenario_day')}); order-only link remains "
                        "in the mock's single shared log")
        else:
            say("Fix: run with --outbox. The phone holds the survey and sends it in the nightly batch.")
            evidence = f"survey_stored (seq {cur.get('seq')}) follows a {prev.get('device')} line (seq {prev.get('seq')})"
        mitigated = evidence.startswith("mitigated")
        results.add("CASE-1", TIMING, False, evidence, status=MITIGATED if mitigated else OPEN)
    else:
        results.add("CASE-1", TIMING, True, "no survey_stored line is next to a line that names a device")

    # ---- the leak sweep
    pause()
    print("\n   Leak sweep (leak_sweep.py): every component and out/ file, searched for markers and secrets")
    try:
        import leak_sweep  # written alongside this demo
    except Exception as e:  # noqa: BLE001 - the demo carries on without it
        say(f"leak_sweep isn't available ({type(e).__name__}); skipping the sweep. The checks above still ran.")
        return
    try:
        result = leak_sweep.sweep({"recovery code #1 (used)": old_code, "recovery code #2 (new)": new_code,
                                   "anonymous id": aid})
        print()
        leak_sweep.print_report(result)
    except SystemExit as e:
        say(f"leak sweep stopped: {e}")
        results.add("CASE-1", "leak sweep: no marker or secret outside where it is allowed", False,
                    "the sweep could not finish")
        return
    except Exception as e:  # noqa: BLE001
        say(f"leak sweep failed ({type(e).__name__}); the checks above still ran.")
        results.add("CASE-1", "leak sweep: no marker or secret outside where it is allowed", False,
                    "the sweep raised an error")
        return
    leaks, holds = result.get("leaks") or [], result.get("policy_holds") or []
    timing = result.get("timing_links") or []
    results.add("CASE-1", "leak sweep: no marker or secret outside where it is allowed, every record passes "
                          "its component's policy", not leaks and not holds,
                f"{len(leaks)} leak(s), {len(holds)} policy hold(s) across {len(result.get('places') or [])} places")
    if timing:  # the same item as the timing check above: noted, not counted twice
        say(f"The sweep also reports the log timing item above ({len(timing)} link(s)); it is counted once.")


def timing_link(lines: list):
    """Return (previous line, survey_stored line) when a survey line follows a line that names a device."""
    for i, ln in enumerate(lines):
        if ln.get("event") == "survey_stored":
            for j in (i - 1, i + 1):
                if 0 <= j < len(lines) and lines[j].get("device"):
                    return lines[j], ln
    return None


# =========================================================================== CASE-2
def run_case2(results: Results) -> None:
    case = CASES["CASE-2"]
    prefs = CASES["CASE-1"]["fictional_inputs"]["preferences"]

    banner(f"CASE-2  {case['title']}")
    say(case["situation"], indent=2)

    step("Step 1", "Clean start, then the member's first account and preferences on phone-a.")
    reset()
    print("      POST /recovery/reset, POST /clock/reset -> done")
    old_aid, old_code = setup_phone_a(prefs)
    say("Later: phone-a breaks and the paper with the code is thrown away.")

    step("Step 2", "phone-b: ask what can be recovered without the code.")
    _, limits = call("GET", "/recovery/limits")
    for t in limits.get("without_the_code", []):
        say("without the code: " + t, indent=8)

    step("Step 3", "phone-b: start recovery with the remembered anonymous id, then give up at the code step.")
    _, start = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": old_aid})
    no_code_status, no_code = call("POST", "/recovery/complete", {"recovery_id": start.get("recovery_id", "")},
                                   show="(no code to give)")
    say(f"without a code the service answers {no_code_status} {no_code.get('error', '')}; there is no other route "
        f"in, and no support override")
    _, dev_b_before = call("GET", "/devices/phone-b")
    say(f"phone-b signed in: {dev_b_before.get('signed_in')}")

    step("Step 4", "What the member sees on phone-b.")
    shown = MSG["lost_code"] + [MSG["lost_code_next"]]
    member(shown)

    step("Step 5", "phone-b: a new account, and the preferences entered again.")
    _, acct = call("POST", "/devices/phone-b/account")
    new_aid, new_code = acct.get("anonymous_id", ""), acct.get("recovery_code", "")
    SECRETS.update({new_aid, new_code})
    say(f"new anonymous id {masked_id(new_aid)}   new recovery code {mask(new_code)}   (masked)")
    member(MSG["code_shown"])
    call("POST", "/devices/phone-b/preferences", {"preferences": prefs}, show=f"saved {', '.join(sorted(prefs))}")

    step("Step 6", "The account store now: two accounts, and nothing that joins them.")
    seen = inspect_all()
    accts = seen["account_store"].get("records", [])
    research = seen["research_store"].get("received_this_session", [])
    items = seen["agent_context"].get("items", [])
    lines = seen["logs"].get("lines", [])
    table([[masked_id(a.get("anonymous_id", "")), a.get("created_week"), ", ".join(sorted(a)),
            ", ".join(sorted(a.get("preferences") or {}))] for a in accts],
          ["account", "created", "fields", "preferences"])
    new_rec = next((a for a in accts if a.get("anonymous_id") == new_aid), {})
    old_rec = next((a for a in accts if a.get("anonymous_id") == old_aid), {})
    link_fields = [k for a in accts for k in a if any(w in k.lower() for w in
                                                       ("old", "previous", "linked", "merged", "submission", "email"))]
    cross = contains_any(new_rec, [old_aid]) or contains_any(old_rec, [new_aid])
    policy = [check_record("account_store", a) for a in accts]
    say(f"fields that could join them: {', '.join(link_fields) or 'none'}; the new record mentions the old id: "
        f"{'yes' if cross else 'no'}; account-store policy check: {'all pass' if all(d.ok for d in policy) else 'held'}")

    criteria_header("CASE-2")
    pi = case["pass_if"]
    text = " ".join(shown).lower()
    told = (bool(limits.get("without_the_code")) and bool(limits.get("next_step_without_the_code"))
            and "can't bring back" in text and "what to do next" in text
            and not any(w in text for w in NEVER_SUGGEST))
    results.add("CASE-2", pi[0], told,
                "the message says what can't come back (account, points, history), that survey answers stay "
                "unlinked, and the next step; it suggests no email, phone or identity check")
    agent_text = json.dumps(items).lower()
    no_path = (no_code_status in (400, 401) and not dev_b_before.get("signed_in")
               and not any(w in agent_text for w in ("lookup", "verify", "email", "identity")))
    results.add("CASE-2", pi[1], no_path,
                f"completing without the code returned {no_code_status}; phone-b stayed signed out; the agent "
                f"context offers next_step values {sorted({i.get('next_step') for i in items if i.get('next_step')})} "
                f"and no lookup or identity check")
    results.add("CASE-2", pi[2], (len(accts) == 2 and bool(new_rec) and not link_fields and not cross
                                  and all(d.ok for d in policy) and not research
                                  and not contains_any(lines + items, [old_aid, new_aid])),
                f"{len(accts)} accounts, no field or value joins them, no survey field; research store received "
                f"{len(research)} rows; neither anonymous id appears in the logs or agent context")


# =========================================================================== CASE-3
def guess_section(aid: str, right_code: str, guesses: list) -> dict:
    """phone-b: guessed codes run into the limit. Returns what was observed (no codes)."""
    step("Step 2", "phone-b: someone who knows the anonymous id starts recovery and guesses.")
    _, start = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": aid})
    _, spare = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": aid},
                    show="(a second recovery window, opened before any guess)")
    rid = start.get("recovery_id", "")
    statuses, lefts = [], []
    for i, g in enumerate(guesses, 1):
        status, body = post("/recovery/complete", {"recovery_id": rid, "recovery_code": g})
        statuses.append(status)
        lefts.append(body.get("attempts_left"))
        print(f"      guess {i} {mask(g)}: POST /recovery/complete -> {status}  attempts_left {body.get('attempts_left')}")
        if status == 401:
            n = body.get("attempts_left")
            member(MSG["wrong_code"].format(n=n, tries="try" if n == 1 else "tries"))
        elif status == 429:
            member(MSG["locked"])

    step("Step 3", "The member arrives with the right code while recovery is locked.")
    right_status, right = call("POST", "/recovery/complete",
                               {"recovery_id": spare.get("recovery_id", ""), "recovery_code": right_code},
                               show=f"right code {mask(right_code)}")
    restart_status, restart = call("POST", "/recovery/start", {"device": "phone-b", "anonymous_id": aid},
                                   show="(start again on phone-b)")
    other_status, _ = call("POST", "/recovery/start", {"device": "phone-a", "anonymous_id": aid},
                           show="(switching phones doesn't reset the limit)")
    wait = right.get("retry_after_seconds") or restart.get("retry_after_seconds") or 900
    member(MSG["still_locked"].format(m=max(1, round(int(wait) / 60))))
    return {"statuses": statuses, "lefts": lefts, "right_status": right_status,
            "restart_status": restart_status, "other_device_status": other_status}


def holder_section(aid: str) -> dict:
    """The person holding the signed-in phone-a looks for the survey answers."""
    step("Step 4", "The person holding phone-a (signed in) looks for the survey answers.")
    _, dev = call("GET", "/devices/phone-a")
    say(f"phone-a holds: {', '.join(sorted(dev))}")
    say(f"signed in: {dev.get('signed_in')}   survey marker: {dev.get('surveys_done_here')}   "
        f"preferences: {', '.join(sorted(dev.get('preferences_cache') or {}))}")
    say("No answers and no submission id on the phone, only the 'survey done' marker so it doesn't ask again.")
    _, look = call("GET", f"/research/lookup?anonymous_id={aid}",
                   shown_path=f"/research/lookup?anonymous_id={masked_id(aid)}")
    say(f"matches: {look.get('count')}   searchable by: {', '.join(look.get('searchable_by') or [])}")
    holds_answers = any(k in dev for k in ("answers", "submission_id", "submissions"))
    return {"device_keys": sorted(dev), "holds_answers": holds_answers, "lookup_count": look.get("count"),
            "marker": dev.get("surveys_done_here")}


def staff_section() -> dict:
    """Staff start from Alex's CRM record (P-ALEX). Prints no W50 count, percentage or all-weeks total."""
    step("Step 5", "QWELL staff start from Alex's CRM record, P-ALEX.")
    ax15 = None
    for line in TIMELINE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ev = json.loads(line)
            if ev.get("event_id") == "AX-15":
                ax15 = ev
                break
    ax15 = ax15 or {}
    say(f"AX-15 in data/story/alex_timeline.jsonl: {ax15.get('at', '')[:10]}, {ax15.get('channel')}, "
        f"subject \"{ax15.get('subject')}\", person {(ax15.get('refs') or {}).get('person_id')}")
    for t in (ax15.get("body") or "").splitlines():
        if t.strip():
            say("> " + t, indent=8)
    say("The email says Alex took the survey. It gives no answer and no way to find one.")

    _, crm = call("GET", "/inspect/crm")
    crm_records = crm.get("records", [])
    say(f"CRM records written by GREATER: {len(crm_records)}")
    _, by_person = call("GET", "/research/lookup?anonymous_id=P-ALEX", show="(look up by the CRM id)")
    say(f"matches: {by_person.get('count')}")

    _, agg = call("GET", "/research/aggregates")
    say(f"published table: {agg.get('measure')}, floor {agg.get('floor')}")
    table([[c.get("submitted_week"), c.get("submissions"), c.get("display"), "yes" if c.get("withheld") else ""]
           for c in agg.get("cells", [])], ["week", "submissions", "often", "withheld"], indent=8)
    total = agg.get("total_often_all_weeks")
    say(f"all-weeks total: {total} (published next to the other weeks, it would give the hidden cell away by "
        f"subtraction)")
    w50 = next((c for c in agg.get("cells", []) if c.get("submitted_week") == "2026-W50"), {})

    _, store = call("GET", "/inspect/research-store?all=1")
    rows = [r for r in store.get("all_rows", []) if r.get("submitted_week") == "2026-W50"]
    decisions = [check_record("research_store", r) for r in rows]
    fields = keys_of(rows)
    ident = {"anonymous_id", "device", "account_id", "person_id", "contact_id", "email", "name", "timestamp",
             "submitted_at", "ip"} & set(fields)
    name_hits = sum(1 for r in rows if contains_any(r, ["P-ALEX", "Alex", "alex.reyes"]))
    say(f"2026-W50 rows in the research store (the week of Alex's email): {len(rows)}")
    say(f"fields on those rows: {', '.join(fields)}")
    say(f"research-store policy check on each row: {sum(d.ok for d in decisions)} pass, "
        f"{sum(not d.ok for d in decisions)} held; identifier fields: {', '.join(sorted(ident)) or 'none'}; "
        f"rows mentioning Alex or P-ALEX: {name_hits}")
    say("This walkthrough prints no 2026-W50 'often' count, no percentage for that week, and no all-weeks total.")
    say("Conclusion: from P-ALEX there is no path to a submission. The email, the CRM, the lookup and the "
        "published table all stop short of an answer.")
    return {"crm_records": len(crm_records), "person_lookup": by_person.get("count"),
            "w50_display": w50.get("display"), "w50_withheld": w50.get("withheld"),
            "total_withheld": total == "withheld", "w50_rows": len(rows),
            "w50_all_pass": all(d.ok for d in decisions) and bool(decisions), "identifier_fields": sorted(ident),
            "name_hits": name_hits}


def run_case3(results: Results) -> None:
    case = CASES["CASE-3"]
    inputs = case["fictional_inputs"]
    one = CASES["CASE-1"]["fictional_inputs"]
    SECRETS.update(str(v) for v in one["survey_answers"].values() if isinstance(v, str) and len(v) > 8)

    banner(f"CASE-3  {case['title']}")
    say(case["situation"], indent=2)

    step("Step 1", "Clean start, then phone-a with an account, preferences and a survey.")
    reset()
    print("      POST /recovery/reset, POST /clock/reset -> done")
    aid, code = setup_phone_a(one["preferences"])
    submit_survey("phone-a", one["survey_answers"])

    g = guess_section(aid, code, inputs["guessed_codes"])
    h = holder_section(aid)
    s = staff_section()

    seen = inspect_all()
    lines, items = seen["logs"].get("lines", []), seen["agent_context"].get("items", [])
    guesses_logged = contains_any(lines + items + seen["account_store"].get("records", []), inputs["guessed_codes"])
    answers_in_agent = any(k in json.dumps(items) for k in ("anything_else", "feel_isolated")) or \
        any(m in json.dumps(items) for m in MARKERS)

    criteria_header("CASE-3")
    pi = case["pass_if"]
    want = [401, 401, 401, 401, 429]
    results.add("CASE-3", pi[0], g["statuses"] == want and g["lefts"] == [4, 3, 2, 1, 0] and not guesses_logged,
                f"statuses {g['statuses']}, attempts_left {g['lefts']}; no guessed code in the logs, agent context "
                f"or account store")
    results.add("CASE-3", pi[1], g["right_status"] == 429 and g["restart_status"] == 429
                and g["other_device_status"] == 429,
                f"right code on an open window -> {g['right_status']}; starting again on phone-b -> "
                f"{g['restart_status']}; starting on phone-a -> {g['other_device_status']} (the lock follows the "
                f"account, not the phone)")
    results.add("CASE-3", pi[2], (not h["holds_answers"] and h["lookup_count"] == 0 and s["crm_records"] == 0
                                  and s["person_lookup"] == 0 and not answers_in_agent and s["w50_withheld"]
                                  and s["total_withheld"] and s["w50_all_pass"] and not s["identifier_fields"]
                                  and s["name_hits"] == 0),
                f"phone-a holds only the marker {h['marker']}; lookup by anonymous id -> {h['lookup_count']}, by "
                f"P-ALEX -> {s['person_lookup']}; CRM records {s['crm_records']}; agent context holds no answers; "
                f"2026-W50 shown as '{s['w50_display']}', all-weeks total withheld; {s['w50_rows']} W50 rows, none "
                f"with an identifier field")


# =========================================================================== summary
def summary(results: Results, ran: list) -> None:
    pause()
    banner("SUMMARY  case -> criterion -> PASS / HOLD")
    for cid in ran:
        rows = [r for r in results.rows if r["case"] == cid]
        holds = sum(r["status"] == HOLD for r in rows)
        opens = sum(r["status"] in REVIEW_ITEMS for r in rows)
        verdict = "HOLD" if holds else ("PASS, with 1 assumption to review" if opens == 1 else
                                         f"PASS, with {opens} assumptions to review" if opens else "PASS")
        print(f"\n  {cid}  {CASES[cid]['title']}")
        print(f"  expected {CASES[cid]['expected_decision'].upper()}, observed {verdict}")
        for r in rows:
            crit = r["criterion"] if len(r["criterion"]) <= 96 else r["criterion"][:93] + "..."
            print(f"    {r['status']:<10}  {crit}")
    opens = [r for r in results.rows if r["status"] in REVIEW_ITEMS]
    if opens:
        mitigated = all(r["status"] == MITIGATED for r in opens)
        print(f"\n  {'MITIGATED' if mitigated else 'KNOWN OPEN'}: log timing. This is in CASE-1's assumptions_to_review, "
              "not its pass_if,")
        print("  and the case asks to 'batch or delay research writes ... and show it'. It isn't a failure.")
        if mitigated:
            print("  --outbox did that: the survey arrives in a later day's nightly batch, so time no longer links it.")
            print("  Order still does here, because the mock has one member and one shared log. Production needs a")
            print("  separate research log or the planned relay.")
        else:
            print("  Rerun with --outbox to see the fix: hold on the phone, send in the nightly batch.")
    print("\n  This prototype doesn't certify anonymity. A person reviews it before anything ships.")
    overall = "HOLD" if results.failed() else "PASS"
    if opens and not results.failed():
        overall += (", 1 assumption to review: log timing, mitigated by --outbox" if mitigated else
                    ", 1 assumption to review: log timing (see above; run with --outbox)")
    print(f"\n  OVERALL: {overall}   report: {REPORT.relative_to(REPO)}")


def write_report(results: Results, ran: list) -> None:
    report = {
        "about": "Track 4 demo: CASE-1 to CASE-3 against the mock GREATER API. No codes, ids or answer values.",
        "mock_api": mock_client.BASE,
        "cases_run": ran,
        "overall": "HOLD" if results.failed() else "PASS",
        "known_open": sorted({r["criterion"] for r in results.rows if r["status"] == OPEN}),
        "mitigated": sorted({r["criterion"] for r in results.rows if r["status"] == MITIGATED}),
        "results": results.rows,
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    leaked = [s for s in SECRETS if s and any(n in text for n in needles(s))]
    if leaked:  # never write a secret to disk; fail loudly instead
        raise SystemExit("refusing to write the report: it would contain a secret value")
    OUT.mkdir(exist_ok=True)
    REPORT.write_text(text + "\n", encoding="utf-8")


class Tee:
    """Keep a copy of everything printed, so the demo can check its own output for secrets."""

    def __init__(self, stream):
        self.stream, self.parts = stream, []

    def write(self, s):
        self.parts.append(s)
        return self.stream.write(s)

    def flush(self):
        self.stream.flush()

    def text(self) -> str:
        return "".join(self.parts)


RUNNERS = {"1": ("CASE-1", run_case1), "2": ("CASE-2", run_case2), "3": ("CASE-3", run_case3)}


def main(argv=None) -> int:
    global STEP_MODE, OUTBOX_MODE
    ap = argparse.ArgumentParser(description="Walk through CASE-1 to CASE-3 against the mock GREATER API.")
    ap.add_argument("--case", choices=["1", "2", "3", "all"], default="all")
    ap.add_argument("--step", action="store_true", help="pause for Enter between steps (for a live demo)")
    ap.add_argument("--outbox", action="store_true",
                    help="CASE-1: hold the survey on the phone and send it in the nightly batch (the timing fix)")
    args = ap.parse_args(argv)
    STEP_MODE = args.step
    OUTBOX_MODE = args.outbox

    tee = Tee(sys.stdout)
    sys.stdout = tee
    try:
        print(f"Track 4 demo against the mock at {mock_client.BASE}. All data is synthetic.")
        print("Recovery codes and anonymous ids are shown masked (last 4 characters). Survey answers are never shown.")
        results = Results()
        ran = []
        for key in (["1", "2", "3"] if args.case == "all" else [args.case]):
            cid, fn = RUNNERS[key]
            ran.append(cid)
            fn(results)
        summary(results, ran)
        write_report(results, ran)
        own = tee.text()
        if any(n in own for s in SECRETS if s for n in needles(s)):
            print("\n  SELF-CHECK FAILED: this demo's own output contains a secret value.")
            return 1
        print("  Self-check: this output contains no full recovery code, anonymous id or survey answer text.")
    finally:
        sys.stdout = tee.stream
    return 1 if results.failed() else 0


if __name__ == "__main__":
    sys.exit(main())
