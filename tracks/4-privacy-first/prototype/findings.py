#!/usr/bin/env python3
"""Four privacy weaknesses in the mock GREATER design, reproduced live, for QWELL's CTO (track 4).

    python mock-api/server.py                                        # leave it running
    python tracks/4-privacy-first/prototype/findings.py              # all four findings
    python tracks/4-privacy-first/prototype/findings.py --only 1     # one finding
    python tracks/4-privacy-first/prototype/findings.py --step       # pause for Enter (live demo)
    MOCK_API=http://127.0.0.1:8795 python tracks/4-privacy-first/prototype/findings.py

Passing CASE-1 to CASE-4 shows the design does what the cases ask. These findings are what the
cases didn't ask about:

  1  The lockout can be used as an attack: 5 wrong codes from anyone keep the owner out.
  2  The same week links the survey to the account: created_week matches submitted_week.
  3  The old phone keeps the preferences cache after it's signed out.
  4  Free text that isn't a known marker could get into the logs: a max_length-only field.

Each finding starts from POST /recovery/reset and POST /clock/reset, so they're independent and
rerunnable. The evidence is what the mock actually returned: field names, status codes and
counts. A recovery code, an anonymous id or a survey answer is never printed and never written
to out/findings.json. This is evidence for a person to review, not a certification, so the exit
code is 0 whether or not a finding reproduces. The CTO decides what to fix.

Standard library only. It talks only to the local mock, through mock_client.
"""
from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mock_client  # noqa: E402
from mock_client import get, mask, post, reset  # noqa: E402
import privacy_gate  # noqa: E402

REPORT = privacy_gate.OUT / "findings.json"
WIDTH = 78
STEP_MODE = False
WHO_DECIDES = "the CTO"

# Values that must never reach the screen or the report. Filled in as the run learns them.
SECRETS: set = set()

# A harmless survey with no free text: these findings never need an answer's value.
SURVEY = {"lack_companionship": 2, "feel_left_out": 2, "feel_isolated": 2,
          "part_of_a_community": "unsure", "feel_valued_member": 3}
PREFS = {"language": "es", "text_size": "large", "topics": ["housing", "healthcare"]}
FREE_TEXT = "not out to my family"
LOCKED_DOWN = ("logs", "analytics", "agent_context")  # components where free text is never wanted


# --------------------------------------------------------------------------- output helpers
def remember(*values) -> None:
    for v in values:
        if v:
            SECRETS.add(str(v))


def scrub(text: str) -> str:
    """Last line of defence: a secret that somehow reached a line is masked before printing."""
    for s in sorted(SECRETS, key=len, reverse=True):
        text = text.replace(s, mask(s))
    return text


def say(text: str = "", indent: int = 0) -> None:
    pad = " " * indent
    text = scrub(text)
    if not text:
        print()
        return
    for para in text.split("\n"):
        print(textwrap.fill(para, WIDTH, initial_indent=pad, subsequent_indent=pad + "  ") if para else "")


def pause(label: str) -> None:
    if STEP_MODE:
        try:
            input(f"  [Enter] {label} ")
        except EOFError:
            pass


class Finding:
    """One finding: its evidence comes from the live mock, the verdict from that evidence."""

    def __init__(self, n: int, title: str, severity: str, severity_reason: str, fix: list, note: str = ""):
        self.n, self.title, self.severity, self.severity_reason = n, title, severity, severity_reason
        self.fix, self.note = fix, note
        self.evidence: list = []
        self.reproduced = False
        self.extra: dict = {}

    def ev(self, line: str) -> None:
        self.evidence.append(scrub(line))

    def show(self) -> None:
        say("=" * WIDTH)
        say(f"FINDING {self.n}: {self.title}")
        say("=" * WIDTH)
        say(f"Severity: {self.severity}. {self.severity_reason}")
        say(f"Reproduced: {'yes' if self.reproduced else 'no'} (from the live mock at {mock_client.BASE})")
        say("Evidence:")
        for line in self.evidence:
            say(f"- {line}", indent=2)
        if self.note:
            say(f"Note: {self.note}")
        say("Recommended fix:")
        for b in self.fix:
            say(f"- {b}", indent=2)
        say(f"Who decides: {WHO_DECIDES}")
        say()

    def as_dict(self) -> dict:
        return {"finding": self.n, "title": self.title, "severity": self.severity,
                "severity_reason": self.severity_reason, "reproduced": self.reproduced,
                "evidence": self.evidence, "note": self.note, "recommended_fix": self.fix,
                "who_decides": WHO_DECIDES, **self.extra}


def _new_account(device: str = "phone-a") -> tuple:
    st, body = post(f"/devices/{device}/account")
    aid, code = body.get("anonymous_id"), body.get("recovery_code")
    remember(aid, code)
    return st, aid, code


def _start(device: str, aid: str) -> tuple:
    st, body = post("/recovery/start", {"device": device, "anonymous_id": aid})
    remember(body.get("recovery_id"))
    return st, body


def _complete(rid, code) -> tuple:
    st, body = post("/recovery/complete", {"recovery_id": rid, "recovery_code": code})
    remember(body.get("anonymous_id"), body.get("new_recovery_code"))
    return st, body


def _wrong_code(right: str) -> str:
    """A well-formed code that isn't the right one. Never printed."""
    wrong = "RC-WXYZ-WXYZ-WXYZ-WXYZ"
    return wrong if wrong != right else "RC-ZYXW-ZYXW-ZYXW-ZYXW"


# --------------------------------------------------------------------------- finding 1
def finding_1() -> Finding:
    f = Finding(
        1, "The lockout can be used as an attack",
        "high", "Anyone who learns a member's anonymous id, for example by looking at their phone, can keep "
                "them from moving to a new phone with 5 requests every 15 minutes. Short of starting over with a new "
                "account, the member has no way around it.",
        ["Lock per device and slow down globally (exponential backoff on each failure), instead of a hard lock "
         "per anonymous id that a stranger's phone can trigger.",
         "Let the owner's signed-in phone always rotate its code, and use longer codes, so guessing stays "
         "hopeless without needing a low attempt cap.",
         "Optionally, next time the member is signed in, show how many recovery attempts failed: a count only, "
         "with no device details."],
        note=("This is a trade-off, not a mistake. The lockout stops anyone guessing a code, which is good. "
              "But it can also deny access to the person who holds the right code."))
    reset()
    st, aid, code = _new_account("phone-a")
    f.ev(f"phone-a creates the member's account: {st}. The anonymous id and code are known only to this run "
         "and are never printed.")
    # The owner has already started moving to a new phone; the attacker strikes before they finish.
    st, body = _start("phone-a", aid)
    owner_rid = body.get("recovery_id")
    f.ev(f"The owner starts recovery on phone-a: {st}, attempts_left {body.get('attempts_left')}.")
    pause("attacker on phone-b")

    st, body = _start("phone-b", aid)
    rid = body.get("recovery_id")
    f.ev(f"An attacker on phone-b starts recovery with the same id: {st}. The mock gives the same answer "
         "whether or not the id exists, so the attacker only needs the id.")
    wrong = _wrong_code(code)
    statuses, lefts = [], []
    for _ in range(5):
        st, body = _complete(rid, wrong)
        statuses.append(st)
        lefts.append(body.get("attempts_left"))
    f.ev(f"5 wrong codes from phone-b: statuses {statuses}, attempts_left {lefts}.")
    attacker_locked = statuses[-1] == 429
    st, logs = get("/inspect/logs")
    attack_lines = [x.get("event") for x in logs.get("lines", [])
                    if x.get("device") == "phone-b" and x.get("event") in ("recovery_failed", "recovery_locked")]
    pause("the real owner tries")

    st_right, body_right = _complete(owner_rid, code)
    f.ev(f"The owner completes their own recovery with the RIGHT code: {st_right} "
         f"({body_right.get('error', 'ok')}, retry_after_seconds {body_right.get('retry_after_seconds')}).")
    st_a, body_a = _start("phone-a", aid)
    st_b, body_b = _start("phone-b", aid)
    f.ev(f"The owner starts again on phone-a: {st_a}; on phone-b: {st_b}. Refused before a code is even asked.")
    st, dev = get("/devices/phone-a")
    f.ev(f"phone-a is still signed_in: {dev.get('signed_in')}. The attack doesn't take the account; it blocks "
         "the move to a new phone.")
    failed, locked = attack_lines.count("recovery_failed"), attack_lines.count("recovery_locked")
    f.ev(f"The attack left {failed} recovery_failed and {locked} recovery_locked log line(s). None names the "
         "account (good), so today nothing can tell the owner it happened.")
    f.ev("Again and again: when the lock ends, the failure count starts from 0, so another 5 requests lock it "
         "again. That's read from the mock's code; this run doesn't wait the 15 minutes.")
    f.reproduced = attacker_locked and st_right == 429 and st_a == 429 and st_b == 429
    f.extra = {"attacker_statuses": statuses, "owner_right_code_status": st_right,
               "owner_restart_status": {"phone-a": st_a, "phone-b": st_b}}
    return f


# --------------------------------------------------------------------------- finding 2
def finding_2() -> Finding:
    f = Finding(
        2, "The same week links the survey to the account",
        "medium", "Neither store names the other, but a matching week is a join key, and with few sign-ups "
                  "a week it narrows a survey row to one or two accounts.",
        ["Drop created_week from the account store (recovery doesn't need it), or coarsen it to a quarter.",
         "Publish research weeks only through the 5-floor aggregates, never as row-level weeks.",
         "Release surveys in one batch at the end of the week, so the week a row lands in isn't the week "
         "the member was active."],
        note=("phone_outbox.py holds a survey for 1 to 24 hours and then until the next 02:00 batch. That "
              "fixes the order in the log, but it rarely changes the week: only for a survey finished in the "
              "last day or so of a week."))
    reset()
    st, aid, code = _new_account("phone-a")
    f.ev(f"phone-a creates an account: {st}.")
    st, body = post("/devices/phone-a/survey", {"answers": SURVEY})
    f.ev(f"phone-a submits the survey: {st}. The receipt carries no submission id (good). Answers not shown.")
    pause("compare the two stores")

    st, acc = get("/inspect/account-store")
    records = acc.get("records", [])
    mine = next((r for r in records if r.get("anonymous_id") == aid), {})
    created = mine.get("created_week")
    st, res = get("/inspect/research-store?all=1")
    new_rows = res.get("received_this_session", [])
    submitted = new_rows[0].get("submitted_week") if new_rows else None
    f.ev(f"/inspect/account-store fields: {sorted(mine)}; created_week = {created}.")
    f.ev(f"/inspect/research-store new row fields: {sorted(new_rows[0]) if new_rows else []}; "
         f"submitted_week = {submitted}.")
    same = bool(created) and created == submitted
    f.ev(f"created_week == submitted_week: {same}.")
    accounts_that_week = sum(1 for r in records if r.get("created_week") == created)
    rows_that_week = sum(1 for r in res.get("all_rows", []) if r.get("submitted_week") == submitted)
    f.ev(f"Accounts created in {created}: {accounts_that_week}. Research rows from {submitted} "
         f"(preloaded sample plus this run): {rows_that_week}.")
    f.ev("So anyone who can read both stores, and assumes a new member answers in their first week (when an "
         f"app usually asks), has {accounts_that_week} candidate account(s) for this run's row.")
    f.reproduced = same and 0 < accounts_that_week < 5
    f.extra = {"week": created, "weeks_match": same, "accounts_created_that_week": accounts_that_week,
               "research_rows_that_week": rows_that_week}
    return f


# --------------------------------------------------------------------------- finding 3
def finding_3() -> Finding:
    f = Finding(
        3, "The old phone keeps the preferences cache after it's signed out",
        "medium", "It needs the old phone in hand, but for a member who isn't out, a sold, shared or checked "
                  "phone that still lists topics like housing and healthcare can say enough on its own.",
        ["Wipe the local preferences cache on sign-out, and when recovery signs the old phone out remotely "
         "(the next time that phone talks to the server).",
         "Keep profile data in encrypted per-device storage that is erased with the session, as GREATER's "
         "December revision already plans for profile answers."])
    reset()
    st, aid, code = _new_account("phone-a")
    f.ev(f"phone-a creates an account: {st}.")
    st, body = post("/devices/phone-a/preferences", {"preferences": PREFS})
    f.ev(f"phone-a saves preferences {sorted(PREFS)}: {st}.")
    pause("move to phone-b")
    st, body = _start("phone-b", aid)
    st, done = _complete(body.get("recovery_id"), code)
    f.ev(f"phone-b recovers the account with the code: {st}; signed_out_devices {done.get('signed_out_devices')}.")
    st, dev = get("/devices/phone-a")
    cache = dev.get("preferences_cache") or {}
    topics = cache.get("topics") or []
    f.ev(f"GET /devices/phone-a: signed_in = {dev.get('signed_in')}, anonymous_id present = "
         f"{bool(dev.get('anonymous_id'))}.")
    f.ev(f"...but preferences_cache is still there, with fields {sorted(cache)} and {len(topics)} topic(s): "
         f"{', '.join(topics) or 'none'}.")
    f.ev("The phone has forgotten whose account it was, but not what that person was looking for.")
    f.reproduced = dev.get("signed_in") is False and bool(cache) and bool(topics)
    f.extra = {"old_phone_signed_in": dev.get("signed_in"), "cache_fields_left": sorted(cache),
               "topics_left": len(topics)}
    return f


# --------------------------------------------------------------------------- finding 4
def _free_text_fields(policy: dict) -> list:
    """Every string field (nested too) in logs, analytics and agent context with no enum and no pattern."""
    found = []

    def walk(comp, fields, prefix):
        for name, spec in fields.items():
            item = spec.get("items", {}) if spec.get("type") == "list" else spec
            if item.get("type") == "string" and "enum" not in item and "pattern" not in item:
                found.append((f"{comp}.{prefix}{name}", item.get("max_length")))
            if spec.get("type") == "object":
                walk(comp, spec.get("fields", {}), f"{prefix}{name}.")

    for comp in LOCKED_DOWN:
        walk(comp, policy.get("components", {}).get(comp, {}).get("fields", {}), "")
    return found


def finding_4() -> Finding:
    f = Finding(
        4, "Free text that isn't a known marker could get into the logs",
        "low", "The live route refuses unknown components before it logs, so nothing gets in today. The gap "
               "is in the policy, and the next code path that logs a max_length-only field would let it through.",
        ["Give every log, analytics and agent-context string field an enum or a pattern.",
         "Treat a string field with only a max_length as free text, and hold it in those components.",
         "Keep the marker search as a second net, not the only one: it catches 6 known strings, not "
         "everything a member might type."])
    reset()
    st, policy = get("/privacy/policy")
    loose = _free_text_fields(policy)
    shown = ", ".join(f"{n} (max_length {m})" for n, m in loose) or "none"
    f.ev(f"Policy string fields in {', '.join(LOCKED_DOWN)} with no enum and no pattern: {shown}.")
    pause("try to inject free text through the route")

    st, logs = get("/inspect/logs")
    before = len(logs.get("lines", []))
    st_inj, body = post("/privacy/check", {"component": FREE_TEXT, "record": {"event": "resource_view"}})
    st, logs = get("/inspect/logs")
    after = logs.get("lines", [])
    in_logs = FREE_TEXT in json.dumps(after)
    route_blocks = st_inj == 404 and len(after) == before and not in_logs
    f.ev(f'POST /privacy/check with component "{FREE_TEXT}": {st_inj} ({body.get("error", "ok")}). '
         f"Log lines before {before}, after {len(after)}; the text is in the logs: {in_logs}.")
    f.ev("So the route can't be used to inject it: the mock checks the component name before it logs."
         if route_blocks else "The route let the text reach the logs.")
    pause("run the mock's own policy on that log line")

    line = {"seq": 1, "component": "privacy_check", "event": "privacy_check", "checked_component": FREE_TEXT}
    st, mock_res = post("/privacy/check", {"component": "logs", "record": line})
    mock_decision = mock_res.get("decision")
    f.ev(f"The mock's policy on a log line whose checked_component is that text: {st}, decision "
         f"{mock_decision}{'' if mock_decision == 'hold' else ' (the policy would let it be logged)'}.")
    gate = privacy_gate.check_record("logs", line)
    gate_decision = gate.decision
    if gate_decision == "hold":
        f.ev(f"Our privacy_gate.check_record on the same line: hold ({gate.message}; rules "
             f"{sorted({r for x in gate.rules for r in x['rules']})}). The stricter rule closes the gap.")
    else:
        f.ev("Our privacy_gate.check_record on the same line: pass. Our gate has the same gap today; the "
             "stricter free-text rule isn't in yet.")
    f.reproduced = mock_decision == "pass"
    f.extra = {"route_rejects_unknown_component": route_blocks, "route_status": st_inj,
               "mock_policy_decision": mock_decision, "our_gate_decision": gate_decision,
               "max_length_only_fields": [n for n, _ in loose]}
    return f


FINDINGS = {1: finding_1, 2: finding_2, 3: finding_3, 4: finding_4}


# --------------------------------------------------------------------------- report
def summary(results: list) -> None:
    say("SUMMARY: what the cases missed (evidence for the CTO's review, not a certification)")
    say("-" * WIDTH)
    say(f"{'#':<3}{'Finding':<52}{'Severity':<10}{'Reproduced':<10}")
    for f in results:
        title = f.title if len(f.title) <= 50 else f.title[:47] + "..."
        say(f"{f.n:<3}{title:<52}{f.severity:<10}{'yes' if f.reproduced else 'no':<10}")
    say("-" * WIDTH)
    for f in results:
        if f.n == 4:
            x = f.extra
            say(f"Finding 4: the route refuses unknown components before logging: "
                f"{'yes' if x.get('route_rejects_unknown_component') else 'no'}. On the free-text log line, "
                f"the mock's policy says {x.get('mock_policy_decision')} and our gate says "
                f"{x.get('our_gate_decision')}.")
    say(f"Who decides on every fix: {WHO_DECIDES}. Report written to {REPORT.relative_to(privacy_gate.REPO)}.")


def write_report(results: list) -> None:
    data = {"about": ("Privacy weaknesses in the mock GREATER design, reproduced live against the local mock. "
                      "Evidence for QWELL's CTO to review, not a certification of anonymity. No recovery code, "
                      "anonymous id or survey answer is recorded here."),
            "who_decides": WHO_DECIDES,
            "findings": [f.as_dict() for f in results]}
    text = json.dumps(data, indent=2)
    text = scrub(text)  # nothing should match; this is the same last line of defence as the screen
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(text + "\n", encoding="utf-8")


def main(argv=None) -> int:
    global STEP_MODE
    ap = argparse.ArgumentParser(description="Reproduce four privacy weaknesses in the mock GREATER design.")
    ap.add_argument("--only", type=int, choices=sorted(FINDINGS), help="run one finding")
    ap.add_argument("--step", action="store_true", help="pause for Enter between steps")
    args = ap.parse_args(argv)
    STEP_MODE = args.step
    SECRETS.clear()

    say("QWELL privacy findings for GREATER: what passing the cases didn't show")
    say(f"Mock: {mock_client.BASE}. Synthetic data only. Codes and anonymous ids are never shown.")
    say()
    results = []
    for n in ([args.only] if args.only else sorted(FINDINGS)):
        pause(f"run finding {n}")
        f = FINDINGS[n]()
        f.show()
        results.append(f)
    reset()  # leave the mock clean for whoever runs next
    pause("summary")
    summary(results)
    write_report(results)
    return 0  # a report, not a test: exit 0 whether or not a finding reproduced


if __name__ == "__main__":
    sys.exit(main())
