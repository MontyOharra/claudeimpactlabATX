#!/usr/bin/env python3
"""review: a timed pass-or-hold privacy review of one proposed GREATER feature (track 4).

    python tracks/4-privacy-first/prototype/review.py tracks/4-privacy-first/prototype/proposals/nearby_help.json
    python tracks/4-privacy-first/prototype/review.py proposals/nearby_help_v2.json --sign-off
    python tracks/4-privacy-first/prototype/review.py proposals/support_agent_prefs.json --explain

What it does, in order:
  1. Runs every proposed record through privacy_gate.check_record, on this machine.
  2. If the mock GREATER API is running (MOCK_API, default http://127.0.0.1:8787), cross-checks each
     record with POST /privacy/check and reports agreement. If it isn't running, it skips quietly.
  3. Recommends HOLD if any record is held, PASS otherwise. The tool recommends; people decide.
  4. Writes a one-screen memo for the Executive Director to out/reviews/<feature-slug>.md and prints it.
  5. Remembers the review in out/decisions.jsonl (field names only) and, when the same feature comes
     back, says what changed since.
  6. Times the review and appends it to out/review_times.csv. With --sign-off, the CTO types pass or
     hold and initials, and that is the recorded human decision.
  7. Optional --explain asks Claude Haiku 5.5 for a short plain-language note. It sees field names,
     rule ids and rule text only, never a record value, and its reply is checked before use.

The memo and the memory never hold a field's value. A field name that isn't a plain identifier, or that
contains a survey marker, is never echoed. This check does not certify anonymity.

Standard library only, apart from the optional `anthropic` import inside --explain.
Output goes to REVIEW_OUT if set, else to the prototype's out/ folder (or pass --out DIR).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import privacy_gate as pg  # noqa: E402

CASES_PATH = pg.REPO / "data/privacy/recovery/privacy_cases.json"
MANUAL_MINUTES = (20, 30)            # the CTO's estimate for tracing one event by hand
HAIKU = "claude-haiku-5-5"
HAIKU_PRICE = {"input": 0.10, "output": 0.50}  # USD per million tokens
NOT_SHOWN = "(name not shown)"

RULE_TEXT = {r["id"]: r["rule"] for r in pg.POLICY["general_rules"]}
RULE_TEXT.update({
    # Ids the gate uses that aren't general rules in field_policy.json.
    "allowed-values": "Allowed fields hold fixed values only, so a value can't carry free text.",
    "required-field": "Each record carries the fields its component requires.",
    "unknown-component": "A record must go to one of the components the policy knows.",
})

# What would make each rule pass. Plain words for a volunteer developer.
FIXES = {
    "no-precise-location": "Sort nearby places on the phone, and never save or send location.",
    "no-free-text-in-analytics-or-logs": "Drop the free-text field ({fields}). If the question matters, "
                                         "move it into a reviewed research-store question instead.",
    "allowlist-only": "Remove {fields}, or ask the CTO to add it to field_policy.json on purpose, with a reason.",
    "no-persistent-ip": "Don't store or log an IP address ({fields}), and check any tool you add doesn't either.",
    "no-device-fingerprint": "Remove the device identifier ({fields}). Nothing needs to know which phone.",
    "no-third-party-tracking": "Remove the tracking id ({fields}). GREATER has no analytics or ad SDKs.",
    "no-identifiers-in-survey-responses": "Remove {fields} from the survey submission. The week is the finest time it keeps.",
    "no-survey-answers-outside-research": "Keep survey answers in the research store only ({fields}).",
    "no-recovery-secrets-outside-account-store": "Never pass a recovery code or token ({fields}) outside the account store.",
    "no-account-link-in-crm-or-agents": "Don't pass the account id ({fields}). Give the agent outcome codes only.",
    "allowed-values": "Use one of the fixed values the policy lists for {fields}.",
    "required-field": "Add the required field ({fields}).",
    "unknown-component": "Send the record to a component the policy knows.",
}

CHECKLIST = [
    "The CTO confirms every write path for this feature calls the check first: analytics, logs, "
    "agent prompts and exports.",
    "Someone reads the code to confirm held fields are never collected, not stripped later on the server.",
    "Timing and volume: could a passed event still single someone out in a group under 5?",
    "The Executive Director approves before anything ships.",
]

VOCAB = set()  # every fixed value the policy allows; these are public words, not member data


def _collect_vocab(spec):
    if isinstance(spec, dict):
        for k, v in spec.items():
            if k == "enum":
                VOCAB.update(str(x) for x in v)
            else:
                _collect_vocab(v)


_collect_vocab(pg.POLICY["components"])


# --------------------------------------------------------------------------- small helpers
def out_dir(override=None) -> Path:
    return Path(override or os.environ.get("REVIEW_OUT") or pg.OUT)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return s[:60] or "feature"


def safe_name(name) -> str | None:
    """A field name may be shown only if it's a plain identifier with no survey marker in it."""
    name = str(name)
    if pg.SAFE_NAME.match(name) and not any(m.lower() in name.lower() for m in pg.MARKERS):
        return name
    return None


def field_names(record, prefix="") -> set:
    """Every field name in a record, dotted for nested objects. Names only, never values."""
    names = set()
    if not isinstance(record, dict):
        return names
    for k, v in record.items():
        shown = safe_name(k)
        if not shown:
            names.add(NOT_SHOWN)
            continue
        names.add(prefix + shown)
        if isinstance(v, dict):
            names |= field_names(v, f"{prefix}{shown}.")
    return names


def _scalars(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _scalars(v, path + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _scalars(v, path)
    else:
        yield path, obj


def sensitive_values(proposal: dict, held_paths=()) -> set:
    """Strings that must never appear in a memo, the memory or an AI reply: every survey marker,
    every value of a held field, and every other value that isn't one of the policy's fixed words."""
    out = set(pg.MARKERS)
    held_roots = {p.split(".")[0] for p in held_paths}
    for rec in proposal.get("records", []):
        for path, v in _scalars(rec.get("record")):
            if v is None or isinstance(v, bool):
                continue
            s = str(v)
            forms = {s}
            if isinstance(v, (int, float)):
                forms.add(str(abs(v)))
            is_held = bool(path) and path[0] in held_roots
            for f in forms:
                if (is_held and len(f) >= 2) or (len(f) >= 4 and f not in VOCAB):
                    out.add(f)
    return out


def leaks(text: str, values) -> list:
    return sorted(v for v in values if v and v in text)


def clean_text(text, values, fallback: str) -> str:
    """Use a proposal's own words (label, summary) only if they repeat no value."""
    text = " ".join(str(text or "").split())
    return text if text and not leaks(text, values) else fallback


def case4_assumptions() -> list:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
    return next(c["assumptions_to_review"] for c in cases if c["case_id"] == "CASE-4")


def resolve_proposal(path) -> Path:
    p = Path(path)
    if not p.exists() and (HERE / p).exists():
        p = HERE / p
    return p.resolve()


def load_proposal(path) -> dict:
    p = resolve_proposal(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("feature") or not isinstance(data.get("records"), list):
        raise SystemExit(f"{p}: a proposal needs 'feature' and a list of 'records'.")
    return data


# --------------------------------------------------------------------------- checking
def check_records(proposal: dict) -> list:
    rows = []
    for i, item in enumerate(proposal["records"], 1):
        comp = str(item.get("component", ""))
        d = pg.check_record(comp, item.get("record"))
        held = []  # [{"field", "rules"}]
        covered = set()
        for r in d.rules:
            held.append({"field": r["field"], "rules": list(r["rules"])})
            covered.add(r["field"])
        for f in d.fields:
            if f not in covered:  # missing required fields carry no rule id from the gate
                held.append({"field": f, "rules": ["required-field"]})
        if not d.ok and not held:
            held.append({"field": NOT_SHOWN, "rules": ["unknown-component" if comp not in pg.COMPONENTS
                                                       else "allowlist-only"]})
        rows.append({"n": i, "component": comp if safe_name(comp) else NOT_SHOWN, "raw_component": comp,
                     "label": item.get("label", ""), "decision": d.decision, "reasons": d.reasons,
                     "fields": sorted(field_names(item.get("record"))), "held": held,
                     "record": item.get("record")})
    return rows


def mock_cross_check(rows: list, values=()):
    """POST each record to the local mock's /privacy/check, then search what was received for the
    rejected values (CASE-4 step 4). Returns (agree, total, places_searched, hits) or None if the
    mock is unreachable. Only counts come back; a value is never printed."""
    try:
        import mock_client as mc
        status, _ = mc.get("/privacy/policy")
        if status != 200:
            return None
        agree = 0
        for r in rows:
            status, body = mc.post("/privacy/check", {"component": r["raw_component"], "record": r["record"]})
            mock_dec = body.get("decision") if status == 200 else "hold"
            same = mock_dec == r["decision"]
            agree += same
            print(f"  mock check, record {r['n']}: local {r['decision'].upper()}, mock {str(mock_dec).upper()}"
                  f" -> {'agree' if same else 'DISAGREE'}")
        places = {"mock logs": json.dumps(mc.get("/inspect/logs")[1]),
                  "mock agent context": json.dumps(mc.get("/inspect/agent-context")[1])}
        for f in (pg.ANALYTICS, pg.APP_LOG):
            if f.exists():
                places[f"local {f.name}"] = f.read_text(encoding="utf-8")
        hits = sum(len(leaks(text, values)) for text in places.values())
        print(f"  searched {', '.join(places)} for every rejected value: "
              f"{'none found' if not hits else str(hits) + ' FOUND'}")
        return agree, len(rows), list(places), hits
    except (SystemExit, OSError, ValueError):
        return None


# --------------------------------------------------------------------------- memory
def load_memory(base: Path) -> list:
    p = base / "decisions.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def previous_review(base: Path, slug: str):
    hits = [e for e in load_memory(base) if e.get("feature_slug") == slug]
    return hits[-1] if hits else None


def memory_entry(slug, feature, now, rows, decision) -> dict:
    comps, held_by = {}, {}
    for r in rows:
        comps.setdefault(r["component"], set()).update(r["fields"])
        for h in r["held"]:
            held_by.setdefault(r["component"], set()).add(h["field"])
    held = sorted({f for s in held_by.values() for f in s})
    return {"feature_slug": slug, "feature": feature, "date": now.date().isoformat(),
            "reviewed_at": now.isoformat(timespec="seconds"), "decision": decision.upper(),
            "human_decision": None, "reviewer": None,
            "components": {c: sorted(s) for c, s in sorted(comps.items())},
            "held": held, "held_by_component": {c: sorted(s) for c, s in sorted(held_by.items())}}


def describe_changes(prev: dict, cur: dict) -> list:
    """What changed since the last review, as short lines. Field names only."""
    lines = []
    pc, cc = prev.get("components", {}), cur["components"]
    for comp in sorted(set(pc) | set(cc)):
        before, after = set(pc.get(comp, [])), set(cc.get(comp, []))
        if comp not in cc:
            lines.append(f"{comp}: no longer proposed")
            continue
        if comp not in pc:
            lines.append(f"{comp}: newly proposed")
        if before - after:
            lines.append(f"{comp}: {', '.join(sorted(before - after))} removed")
        if after - before and comp in pc:
            lines.append(f"{comp}: {', '.join(sorted(after - before))} added")
    ph, ch = set(prev.get("held", [])), set(cur["held"])
    if ph - ch:
        lines.append(f"no longer held: {', '.join(sorted(ph - ch))}")
    if ch - ph:
        lines.append(f"newly held: {', '.join(sorted(ch - ph))}")
    if prev.get("decision") != cur["decision"]:
        lines.append(f"decision now {cur['decision']} (was {prev.get('decision')})")
    else:
        lines.append(f"decision still {cur['decision']}")
    return lines


def previously_line(prev: dict) -> str:
    held = ", ".join(prev.get("held") or []) or "nothing"
    line = f"Previously reviewed {prev.get('date')}: {prev.get('decision')} (held: {held})"
    if prev.get("human_decision"):
        line += f"; signed off as {prev['human_decision']} by {prev.get('reviewer') or 'the CTO'}"
    return line


# --------------------------------------------------------------------------- the memo
def _secs(s: float) -> str:
    return "under 0.01 seconds" if s < 0.01 else f"{s:.2f} seconds"


def build_memo(proposal, rows, decision, cross, prev, changes, machine_seconds, now, proposal_path, values) -> str:
    feature = clean_text(proposal["feature"], values, "this feature")
    n_held = sum(r["decision"] == "hold" for r in rows)
    L = [f"# Privacy review: {feature}", ""]
    if decision == "hold":
        L.append(f"**Decision: HOLD.** Don't ship \"{feature}\" yet: {n_held} of {len(rows)} proposed "
                 "records would send fields GREATER never keeps.")
    else:
        n = len(rows)
        which = "The one proposed record keeps" if n == 1 else (
            "Both proposed records keep" if n == 2 else f"All {n} proposed records keep")
        L.append(f"**Decision: PASS.** {which} to the field policy. Ready for the checklist below.")
    L += ["", f"Reviewed {now.date().isoformat()} for QWELL's CTO. Proposed by: "
              f"{clean_text(proposal.get('proposed_by'), values, 'not given')}.",
          f"What it does: {clean_text(proposal.get('summary'), values, '(summary not shown: it repeats a value)')}"]
    if prev:
        L += ["", f"**Since last review.** {previously_line(prev)}. Now: {'; '.join(changes)}."]

    if decision == "hold":
        by_rule = {}  # rule id -> [(component, field)]
        for r in rows:
            for h in r["held"]:
                for rid in h["rules"]:
                    by_rule.setdefault(rid, [])
                    if h["field"] not in by_rule[rid]:
                        by_rule[rid].append(h["field"])
        L += ["", "## Why"]
        for rid, fields in by_rule.items():
            L.append(f"- {', '.join(fields)}: {RULE_TEXT.get(rid, 'Held by the field policy.')} ({rid})")
        L += ["", "## What would make it pass"]
        for rid, fields in by_rule.items():
            L.append("- " + FIXES.get(rid, "Remove {fields}.").format(fields=", ".join(fields)))
        L.append(f"- Then rerun the review, which compares with today's: `python {proposal_path}`")

    L += ["", "## What was checked"]
    for r in rows:
        label = clean_text(r["label"], values, f"record {r['n']}")
        why = f" ({'; '.join(r['reasons'])})" if r["reasons"] else ""
        L.append(f"- {r['decision'].upper()} {r['component']}: {label}{why}")
    if cross:
        L.append(f"- Checked on this machine and again by the mock GREATER API: {cross[0]} of {cross[1]} agree.")
        L.append(f"- Searched {', '.join(cross[2])} for every rejected value: "
                 f"{'none found' if not cross[3] else str(cross[3]) + ' found, so treat this as a leak to fix first'}.")
    else:
        L.append("- Checked on this machine (mock GREATER API not running, so no second check).")

    L += ["", "## Assumptions to review"] + [f"- {a}" for a in case4_assumptions()]
    checklist = list(CHECKLIST)
    if decision == "pass":
        checklist[1] = "Someone reads the code to confirm it sends only the fields reviewed here."
    L += ["", "## Needs a person before deployment"] + [f"- [ ] {c}" for c in checklist]
    L += ["", "Who decides: QWELL's CTO reviews this memo and signs pass or hold. "
              "The Executive Director approves before anything ships.",
          "", "This check does not certify anonymity.",
          "", f"Review time: {_secs(machine_seconds)} by machine. Tracing it by hand takes about "
              f"{MANUAL_MINUTES[0]}-{MANUAL_MINUTES[1]} minutes."]
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------- optional AI note
CLAIM = re.compile(r"(guarant|certif|ensur|assur|prov)\w*", re.I)
NEGATION = re.compile(r"\b(not|no|never|cannot|can't|can not|doesn't|does not|isn't|won't)\b", re.I)


def validate_ai_reply(text: str, values) -> list:
    """Return the problems with an AI reply. An empty list means it can be shown."""
    problems = []
    if leaks(text, values):
        problems.append("it repeats a value from the proposal or a survey marker")
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if "anonym" in sentence.lower() and CLAIM.search(sentence) and not NEGATION.search(sentence):
            problems.append("it claims anonymity is guaranteed or certified")
            break
    if not text.strip():
        problems.append("it is empty")
    return problems


def ai_payload(proposal, rows, decision, values) -> dict:
    """Only names, rule ids and rule text. No record values ever reach this dict."""
    held = []
    for r in rows:
        for h in r["held"]:
            held.append({"component": r["component"], "field": h["field"],
                         "rules": [{"id": rid, "text": RULE_TEXT.get(rid, "")} for rid in h["rules"]]})
    return {"feature": clean_text(proposal["feature"], values, "this feature"),
            "decision": decision.upper(),
            "components": sorted({r["component"] for r in rows}),
            "held": held}


def explain(proposal, rows, decision, values):
    """Ask Claude Haiku 5.5 for a short note. Returns the checked text, or None."""
    try:
        import anthropic
    except ImportError:
        print("--explain skipped: the anthropic SDK isn't installed (python -m pip install \"anthropic>=2\").")
        return None
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("--explain skipped: ANTHROPIC_API_KEY isn't set in the environment.")
        return None
    payload = ai_payload(proposal, rows, decision, values)
    sent = json.dumps(payload)
    if leaks(sent, values):  # belt and braces: the payload is built from names only
        print("--explain skipped: the payload would have carried a value.")
        return None
    system = ("You write for QWELL, an LGBTQIA+ community nonprofit in Austin, whose app is GREATER. "
              "Voice: warm, plain and direct. Write 2 or 3 short sentences for QWELL's Executive Director "
              "explaining the privacy review decision below and what the developer should change. Use only "
              "the field names and rules given. Never say the feature or GREATER is anonymous, guaranteed "
              "or certified: a pass covers the listed fields only.")
    try:
        client = anthropic.Anthropic(api_key=key)
        resp = client.messages.create(model=HAIKU, max_tokens=1024, output_config={"effort": "low"},
                                      system=system, messages=[{"role": "user", "content": sent}])
    except Exception as e:  # noqa: BLE001 - the memo is complete without the note
        print(f"--explain skipped: the Claude call failed ({type(e).__name__}).")
        return None
    u = resp.usage
    cost = (u.input_tokens * HAIKU_PRICE["input"] + u.output_tokens * HAIKU_PRICE["output"]) / 1_000_000
    print(f"--explain: {HAIKU}, {u.input_tokens} input tokens, {u.output_tokens} output tokens, "
          f"about ${cost:.5f} for this run.")
    if resp.stop_reason == "refusal":
        print("--explain: Claude declined; the memo stands on its own.")
        return None
    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()
    problems = validate_ai_reply(text, values)
    if problems:
        print(f"--explain: reply rejected because {' and '.join(problems)}. The memo stands on its own.")
        return None
    return text


# --------------------------------------------------------------------------- sign-off and timing
def ask_sign_off(recommended: str, read=input):
    """Returns (decision, initials), or (None, None) if the CTO stops without deciding."""
    try:
        return _ask(recommended, read)
    except (EOFError, KeyboardInterrupt):
        print("\nNo decision typed. It stays pending.")
        return None, None


def _ask(recommended: str, read):
    while True:
        d = read(f"CTO decision (pass/hold) [recommended: {recommended}]: ").strip().lower()
        if d in ("pass", "hold"):
            break
        print("Please type pass or hold.")
    while True:
        initials = read("Your initials: ").strip().upper()
        if re.fullmatch(r"[A-Z]{1,4}", initials):
            return d, initials
        print("Initials are 1 to 4 letters.")


def append_time(base: Path, now, feature_slug, recommended, human, machine_s, human_s, reviewer):
    p = base / "review_times.csv"
    new = not p.exists()
    with p.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "feature", "recommended_decision", "human_decision", "seconds",
                        "machine_seconds", "human_seconds", "reviewer"])
        w.writerow([now.date().isoformat(), feature_slug, recommended.upper(), (human or "pending").upper(),
                    f"{machine_s + (human_s or 0):.1f}", f"{machine_s:.2f}",
                    "" if human_s is None else f"{human_s:.1f}", reviewer or ""])


def comparison(total_s: float, signed: bool = True) -> str:
    lo, hi = MANUAL_MINUTES
    mins = total_s / 60
    if not signed:  # machine time alone isn't a review: a person still reads the memo
        return (f"The check took {total_s:.1f} seconds. The planning estimate for tracing it by hand is "
                f"{lo}-{hi} min; the real comparison needs the CTO's reading time.")
    return (f"This review, including the CTO's read, took {total_s:.1f} seconds ({mins:.1f} min). "
            f"Planning estimate by hand: about {lo}-{hi} min.")


# --------------------------------------------------------------------------- the review
def review(proposal_path, out=None, cross_check=True, sign_off=False, ai=False, now=None, read=input,
           quiet=False) -> dict:
    t0 = time.perf_counter()
    now = now or dt.datetime.now().astimezone()
    base = out_dir(out)
    (base / "reviews").mkdir(parents=True, exist_ok=True)
    say = (lambda *a: None) if quiet else print

    proposal = load_proposal(proposal_path)
    slug = slugify(proposal["feature"])
    rows = check_records(proposal)
    decision = "hold" if any(r["decision"] == "hold" for r in rows) else "pass"
    held_paths = [h["field"] for r in rows for h in r["held"]]
    values = sensitive_values(proposal, held_paths)

    cross = mock_cross_check(rows, values) if cross_check else None
    prev = previous_review(base, slug)
    entry = memory_entry(slug, proposal["feature"], now, rows, decision)
    changes = describe_changes(prev, entry) if prev else []
    if prev:
        say(previously_line(prev))
        say("Since then: " + "; ".join(changes))

    try:
        rel = resolve_proposal(proposal_path).relative_to(pg.REPO)
        memo_cmd = f"tracks/4-privacy-first/prototype/review.py {rel.as_posix()}"
    except ValueError:  # a proposal outside the repo
        memo_cmd = f"tracks/4-privacy-first/prototype/review.py {Path(proposal_path).name}"
    memo_path = base / "reviews" / f"{slug}.md"
    machine_s = time.perf_counter() - t0
    memo = build_memo(proposal, rows, decision, cross, prev, changes, machine_s, now, memo_cmd, values)
    found = leaks(memo, values) + leaks(json.dumps(entry), values)
    if found:  # should never happen: everything above is built from names and rule text
        raise RuntimeError("Refusing to write: the memo or memory would carry a value.")
    memo_path.write_text(memo, encoding="utf-8")
    say("")
    say(memo)

    if ai:
        note = explain(proposal, rows, decision, values)
        if note:
            add = f"\n## A plain-language note (drafted by Claude, checked)\n{note}\n"
            memo += add
            memo_path.write_text(memo, encoding="utf-8")
            say(add)

    human, reviewer, human_s = None, None, None
    if sign_off:
        t1 = time.perf_counter()
        human, reviewer = ask_sign_off(decision.upper(), read)
        human_s = time.perf_counter() - t1
    if human:
        if human != decision:
            say(f"Recorded: you chose {human.upper()} against a {decision.upper()} recommendation. "
                "Please note why for the Executive Director.")
        signed = (f"\nSigned off {now.date().isoformat()}: CTO decision {human.upper()} ({reviewer}), "
                  f"after {human_s / 60:.1f} min of reading. Next: the Executive Director approves.\n")
        memo += signed
        memo_path.write_text(memo, encoding="utf-8")
        entry["human_decision"], entry["reviewer"] = human.upper(), reviewer

    with (base / "decisions.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    append_time(base, now, slug, decision, human, machine_s, human_s, reviewer)
    total = machine_s + (human_s or 0)
    say(comparison(total, signed=sign_off) +("" if sign_off else " Add --sign-off to time the CTO's read and record the decision."))
    say(f"Memo: {memo_path}")
    return {"feature_slug": slug, "decision": decision, "human_decision": human, "rows": rows,
            "held": entry["held"], "memo": memo, "memo_path": memo_path, "previous": prev,
            "changes": changes, "cross_check": cross, "seconds": total}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Timed pass-or-hold privacy review of one proposed feature.")
    ap.add_argument("proposal", help="path to a proposal JSON, e.g. proposals/nearby_help.json")
    ap.add_argument("--sign-off", action="store_true", help="the CTO types pass or hold and initials")
    ap.add_argument("--explain", action="store_true", help="add a short note from Claude Haiku 5.5 (off by default)")
    ap.add_argument("--no-mock", action="store_true", help="skip the cross-check with the mock API")
    ap.add_argument("--out", help="output folder (default: REVIEW_OUT or the prototype's out/)")
    a = ap.parse_args(argv)
    review(a.proposal, out=a.out, cross_check=not a.no_mock, sign_off=a.sign_off, ai=a.explain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
