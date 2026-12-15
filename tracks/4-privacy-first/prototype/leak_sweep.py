#!/usr/bin/env python3
"""leak_sweep: prove what each part of the mock GREATER API received, and catch leaks (track 4).

    python tracks/4-privacy-first/prototype/leak_sweep.py
    python tracks/4-privacy-first/prototype/leak_sweep.py --secret "recovery code #1=RC-..." --secret "anonymous id=anon-..."
    python tracks/4-privacy-first/prototype/leak_sweep.py --json
    python tracks/4-privacy-first/prototype/leak_sweep.py --strict    # for CI: a timing link exits 1 too

Three checks. A leak or a policy hold makes the result FAIL and the exit code 1:
1. Search. Every component (account_store, research_store, logs, agent_context, crm) and every
   out/**/*.jsonl|.log|.md|.csv file is searched for the six survey markers and every secret you
   pass. A marker may sit in the research store and nowhere else. An anonymous id may sit in the
   account store. A recovery code in plain form may sit nowhere. Anything else is a LEAK.
2. Policy. Each record each component received is run through privacy_gate.check_record for that
   component (field_policy.json). Held field names are reported, never values.
3. Timing. The mock's log is one list in arrival order. A survey_stored line next to a line that
   names a device links the survey to that phone, even though neither line names the other.
   This is a known open item of the one-member mock, so it is reported as PASS with a known open
   item (exit 0) and explained. --strict treats it as a failure (exit 1).

Secrets are printed only as their label and mask(value). Marker names are printed: they are the
search terms. The sweep talks only to the local mock (MOCK_API), through mock_client.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mock_client  # noqa: E402
from privacy_gate import MARKERS, OUT, check_record  # noqa: E402

# component -> (inspect route, key holding the records to policy-check)
COMPONENTS = {
    "account_store": ("/inspect/account-store", "records"),
    "research_store": ("/inspect/research-store?all=1", "received_this_session"),
    "logs": ("/inspect/logs", "lines"),
    "agent_context": ("/inspect/agent-context", "items"),
    "crm": ("/inspect/crm", "records"),
}
LOCAL_SUFFIXES = (".jsonl", ".log", ".md", ".csv")
TIMING_WHY = ("arrival order links the survey to the device: anyone reading the log can tell which "
              "phone sent it, even though neither line names the other.")
TIMING_FIX = ("The phone outbox (demo.py --outbox) holds the survey and sends it in a nightly batch on a "
              "later day, so time no longer matches it to the phone; in this mock, with one member and one "
              "shared log, order still does. Production needs a separate research log (or none) or the "
              "planned relay.")
TIMING_MITIGATED = "mitigated by time (different day); order-only link remains"
KNOWN_OPEN_LABEL = "log timing"


def _default_fetch(path: str) -> dict:
    status, body = mock_client.get(path)
    if status != 200:
        raise SystemExit(f"GET {path} returned {status}; is the mock running with the recovery extension?")
    return body


def _kind(label: str, value: str) -> str:
    if value.startswith("anon-") or "anonymous" in label.lower():
        return "anonymous_id"
    if value.upper().startswith("RC-") or "recovery" in label.lower():
        return "recovery_code"
    return "secret"


def _terms(secrets: dict) -> list:
    """Every search term. Secrets carry their value only internally; it never reaches the result."""
    terms = [{"id": "M" + m.rsplit("_", 1)[-1], "label": m, "kind": "marker", "_needles": [m]} for m in MARKERS]
    for i, (label, value) in enumerate((secrets or {}).items(), 1):
        value = str(value)
        needles = {value, value.replace("-", "")} - {""}  # a code may be stored without its dashes
        terms.append({"id": f"S{i}", "label": str(label), "kind": _kind(str(label), value),
                      "masked": mock_client.mask(value), "_needles": sorted(needles)})
    return terms


def _parse(line: str):
    try:
        return json.loads(line)
    except ValueError:
        return None  # check_record holds it: "Record must be a JSON object"


def _allowed(component: str, kind: str) -> bool:
    return (component, kind) in {("research_store", "marker"), ("account_store", "anonymous_id")}


def _timing_links(lines: list) -> list:
    links = []
    for i, line in enumerate(lines):
        if line.get("event") != "survey_stored":
            continue
        seq = line.get("seq", i + 1)
        if "device" in line:
            links.append({"survey_seq": seq, "neighbours": [], "mitigated_by_time": False,
                          "message": f"TIMING LINK: survey_stored (seq {seq}) names a device itself ({line['device']})"})
            continue
        near = [lines[j] for j in (i - 1, i + 1) if 0 <= j < len(lines) and "device" in lines[j]]
        if near:
            parts = [f"a {n['device']} line (seq {n.get('seq', '?')})" for n in near]
            day = line.get("scenario_day")
            # Time no longer matches the survey to a phone when that neighbour's line is from another day.
            neighbours = [{"seq": n.get("seq"), "device": n["device"], "scenario_day": n.get("scenario_day"),
                           "different_day": bool(day and n.get("scenario_day")) and n.get("scenario_day") != day}
                          for n in near]
            links.append({"survey_seq": seq, "scenario_day": day, "neighbours": neighbours,
                          "mitigated_by_time": all(n["different_day"] for n in neighbours),
                          "message": f"TIMING LINK: survey_stored (seq {seq}) sits next to " + " and ".join(parts)})
    return links


def sweep(secrets: dict | None = None, fetch=None, out_dir: Path | None = None) -> dict:
    """Search, policy-check and timing-check everything. Returns a dict with a top-level "ok".

    "ok" is false only for a leak or a policy hold. Timing links are listed in "timing_links" and,
    as the known open item of the one-member mock, in "known_open".
    """
    fetch = fetch or _default_fetch
    out_dir = Path(out_dir) if out_dir else OUT
    terms = _terms(secrets or {})

    # What each place received: (name, searchable text, records to policy-check under that component)
    places = []
    payloads = {}
    for comp, (path, key) in COMPONENTS.items():
        payloads[comp] = fetch(path) or {}
        places.append((comp, json.dumps(payloads[comp], ensure_ascii=False), comp, payloads[comp].get(key) or []))
    for f in sorted(out_dir.rglob("*")) if out_dir.is_dir() else []:
        if f.is_file() and f.suffix in LOCAL_SUFFIXES:
            text = f.read_text(encoding="utf-8", errors="replace")
            rows = []
            if f.name == "analytics.jsonl":  # the analytics write path: every row must pass the analytics policy
                rows = [_parse(x) for x in text.splitlines() if x.strip()]
            places.append(("out/" + f.relative_to(out_dir).as_posix(), text, "analytics", rows))

    grid, leaks, holds, checked = {}, [], [], {}
    for name, text, policy_comp, records in places:
        row = {}
        for t in terms:
            if not any(n in text for n in t["_needles"]):
                row[t["id"]] = "."
            elif _allowed(name, t["kind"]):
                row[t["id"]] = "ok"
            else:
                row[t["id"]] = "LEAK"
                leaks.append({"where": name, "term": t["id"], "label": t["label"], "kind": t["kind"]})
        grid[name] = row
        checked[name] = len(records)
        for i, rec in enumerate(records, 1):
            d = check_record(policy_comp, rec)
            if not d.ok:
                where = f"seq {rec['seq']}" if isinstance(rec, dict) and "seq" in rec else f"item {i}"
                holds.append({"where": name, "item": where, "fields": d.fields, "reasons": d.reasons})

    timing = _timing_links(payloads["logs"].get("lines") or [])
    public_terms = [{k: v for k, v in t.items() if not k.startswith("_")} for t in terms]
    known_open = [{"item": KNOWN_OPEN_LABEL, "survey_seq": t["survey_seq"],
                   "mitigated_by_time": t["mitigated_by_time"]} for t in timing]
    return {"ok": not (leaks or holds), "terms": public_terms, "places": [p[0] for p in places],
            "grid": grid, "leaks": leaks, "policy_holds": holds, "records_checked": checked,
            "timing_links": timing, "timing_why": TIMING_WHY if timing else None, "known_open": known_open,
            "secrets_searched": sum(t["kind"] != "marker" for t in terms)}


def failed(result: dict, strict: bool = False) -> bool:
    """FAIL on a leak or a policy hold; with strict, a timing link fails too."""
    return not result["ok"] or (strict and bool(result["timing_links"]))


def print_report(result: dict, strict: bool = False) -> None:
    terms, places = result["terms"], result["places"]
    width = max(len(p) for p in places) + 2
    print("LEAK SWEEP: what each component received")
    print("Terms: " + ", ".join(f"{t['id']}={t['label']}" for t in terms if t["kind"] == "marker"))
    for t in terms:
        if t["kind"] != "marker":
            print(f"       {t['id']}={t['label']} ({t['kind']}, {t['masked']})")
    if not result["secrets_searched"]:
        print("       (no secrets given, so recovery codes and anonymous ids were not searched; use --secret LABEL=VALUE)")
    print()
    print("".ljust(width) + "".join(t["id"].ljust(6) for t in terms))
    for p in places:
        print(p.ljust(width) + "".join(result["grid"][p][t["id"]].ljust(6) for t in terms))
    print(". not found   ok = found where it is allowed   LEAK = found where it must not be")
    for leak in result["leaks"]:
        print(f"  LEAK: {leak['label'] if leak['kind'] == 'marker' else leak['term'] + ' ' + leak['label']} in {leak['where']}")

    print("\nPolicy (field_policy.json, field names only):")
    for p in places:
        n = result["records_checked"].get(p, 0)
        if n:
            bad = [h for h in result["policy_holds"] if h["where"] == p]
            print(f"  {p}: {n} record(s) checked, " + (f"{len(bad)} held" if bad else "all pass"))
    for h in result["policy_holds"]:
        print(f"  HOLD {h['where']} {h['item']}: {'; '.join(h['reasons'])}")

    print("\nTiming (the log is one list in arrival order):")
    for link in result["timing_links"]:
        print("  " + link["message"])
        for n in link["neighbours"]:
            where = f"{n['device']} line (seq {n['seq']})"
            if n.get("different_day"):
                print(f"    {where}, {n['scenario_day']} vs survey {link['scenario_day']}: {TIMING_MITIGATED}")
            elif n.get("scenario_day"):
                print(f"    {where}: same day ({n['scenario_day']}), so time and order both link it")
    if result["timing_links"]:
        print("  Known open item: the log's " + result["timing_why"])
        print("  " + TIMING_FIX)
    else:
        print("  no survey_stored line sits next to a line that names a device")

    counts = (f"({len(result['leaks'])} leak(s), {len(result['policy_holds'])} policy hold(s), "
              f"{len(result['timing_links'])} timing link(s))")
    n_open = len(result.get("known_open") or [])
    if failed(result, strict):
        verdict = "FAIL" + ("  (--strict: a timing link fails)" if result["ok"] else "")
    elif n_open:
        verdict = f"PASS, {n_open} known open item{'' if n_open == 1 else 's'} ({KNOWN_OPEN_LABEL})"
    else:
        verdict = "PASS"
    print(f"\nRESULT: {verdict}  {counts}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Search every component and out/ file for survey markers and secrets.")
    ap.add_argument("--secret", action="append", default=[], metavar="LABEL=VALUE",
                    help="a secret to search for, e.g. 'recovery code #1=RC-...'; printed only masked")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 on a timing link too (the known open item), for CI")
    args = ap.parse_args(argv)
    secrets = {}
    for s in args.secret:
        label, sep, value = s.partition("=")
        if not sep or not value:
            ap.error("--secret needs LABEL=VALUE")
        secrets[label.strip()] = value.strip()
    result = sweep(secrets)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_report(result, strict=args.strict)
    return 1 if failed(result, args.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
