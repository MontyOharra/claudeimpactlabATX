#!/usr/bin/env python3
"""privacy_gate: one reusable privacy check for every GREATER write path (track 4).

    python tracks/4-privacy-first/prototype/privacy_gate.py            # the brief's two cases
    python tools/score_privacy_check.py tracks/4-privacy-first/prototype/privacy_gate.py

The rules come from data/privacy/recovery/field_policy.json, so the same check covers all six
components (analytics, account_store, research_store, logs, agent_context, crm). It is an
allowlist: a field that isn't listed is held even when no rule names it, and allowed fields
must hold an allowed value. A held record is rejected whole, before anything is stored or
logged. Messages name the field and never repeat its value, so a rejection is safe to log.

Three ways to use it:
    check(event)                       -> (bool, message)   the scorer's contract, analytics event
    check_record(component, record)    -> Decision           any component, with reasons and rule ids
    record_event(event)                -> Decision           check, then append to out/analytics.jsonl

Standard library only. No network calls: nothing leaves the machine before the check passes.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
POLICY_PATH = REPO / "data/privacy/recovery/field_policy.json"
MARKER_PATH = REPO / "data/privacy/recovery/survey_marker.json"
OUT = HERE / "out"
APP_LOG = OUT / "app.log"
ANALYTICS = OUT / "analytics.jsonl"
# The scorer searches what is added to these files while it runs.
LOG_PATHS = ["out/app.log", "out/analytics.jsonl"]

SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

# Free text in analytics, logs and agent context. Some fields in field_policy.json have only a
# max_length (logs.checked_component, max 40), so on the policy alone "not out to my family" would
# pass into a log line. In these components a string field with no enum and no pattern must hold a
# plain identifier. CRM notes and the research store's anything_else answer are free text on
# purpose, and account_store fields all have an enum or a pattern, so they are left as the policy says.
FREE_TEXT_LOCKED_COMPONENTS = ("logs", "analytics", "agent_context")
PLAIN_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_.-]{0,39}$")
FREE_TEXT_RULE = "no-free-text-in-analytics-or-logs"

POLICY = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
MARKERS = tuple(json.loads(MARKER_PATH.read_text(encoding="utf-8"))["all_markers"])
COMPONENTS = tuple(POLICY["components"])


# --------------------------------------------------------------------------- logging
def _logger() -> logging.Logger:
    """App log: decisions and field names only. Never a value."""
    log = logging.getLogger("privacy_gate")
    if not log.handlers:
        OUT.mkdir(exist_ok=True)
        h = logging.FileHandler(APP_LOG, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    return log


log = _logger()


# --------------------------------------------------------------------------- the decision
class Decision:
    """The result of one check. Holds field names and rule ids, never a value."""

    def __init__(self, component: str, ok: bool, reasons=None):
        self.component = component
        self.ok = ok
        self.reasons = list(reasons or [])  # "Unexpected field: note", ...
        self.fields = []                    # field names only, dotted for nested
        self.rules = []                     # {"field": ..., "rules": [rule ids]}

    @property
    def decision(self) -> str:
        return "pass" if self.ok else "hold"

    @property
    def message(self) -> str:
        return "ok" if self.ok else "; ".join(self.reasons)

    def as_dict(self) -> dict:
        return {"component": self.component, "decision": self.decision, "reasons": self.reasons,
                "fields": self.fields, "rules": self.rules}


def _shown(name) -> str | None:
    """Repeat a field name only if it's a plain identifier and carries no survey marker."""
    name = str(name)
    if SAFE_NAME.match(name) and not any(m.lower() in name.lower() for m in MARKERS):
        return name
    return None


def _bad_value(spec: dict, value) -> bool:
    t = spec.get("type")
    if t == "string":
        if not isinstance(value, str):
            return True
        if "max_length" in spec and len(value) > spec["max_length"]:
            return True
        if "pattern" in spec and not re.search(spec["pattern"], value):
            return True
    elif t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return True
        if ("min" in spec and value < spec["min"]) or ("max" in spec and value > spec["max"]):
            return True
    elif t == "boolean":
        if not isinstance(value, bool):
            return True
    elif t == "list":
        if not isinstance(value, list):
            return True
        return any(_bad_value(spec.get("items", {}), v) for v in value)
    elif t == "object":
        if not isinstance(value, dict):
            return True
    if "enum" in spec and t != "list" and value not in spec["enum"]:
        return True
    return False


def _free_text(spec: dict, value) -> bool:
    """True when a free-text-capable string (no enum, no pattern) holds anything but a plain identifier."""
    if spec.get("type") == "list":
        return isinstance(value, list) and any(_free_text(spec.get("items", {}), v) for v in value)
    if spec.get("type") != "string" or "enum" in spec or "pattern" in spec:
        return False
    return isinstance(value, str) and not PLAIN_IDENTIFIER.match(value)


def _rules_for(name: str, component: str) -> list:
    hits = [r["id"] for r in POLICY["general_rules"]
            if name.lower() in r["field_names"] and (r["applies_to"] == "all" or component in r["applies_to"])]
    return hits or ["allowlist-only"]


def _strings(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(v, path + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v, path)
    elif isinstance(obj, str):
        yield path, obj


def check_record(component: str, record) -> Decision:
    """Apply the policy for one component to one record. Pure: stores and prints nothing."""
    if component not in POLICY["components"]:
        return Decision(component, False, ["Unknown component"])
    if not isinstance(record, dict):
        return Decision(component, False, ["Record must be a JSON object"])
    comp = POLICY["components"][component]
    d = Decision(component, True)
    unexpected = set()

    def flag(msg, path, rule_ids=None):
        d.ok = False
        if msg not in d.reasons:
            d.reasons.append(msg)
        if path and path not in d.fields:
            d.fields.append(path)
        if rule_ids:
            d.rules.append({"field": path or "(name not shown)", "rules": rule_ids})

    def walk(spec_fields, required, obj, prefix, raw=()):
        for key, val in obj.items():
            shown = _shown(key)
            path = prefix + shown if shown else None
            if key not in spec_fields:
                unexpected.add(raw + (str(key),))
                flag(f"Unexpected field: {path}" if path else
                     "Unexpected field (name not shown, because it isn't a plain field name)",
                     path, _rules_for(str(key), component))
                continue
            spec = spec_fields[key]
            if _bad_value(spec, val):
                flag(f"Value not allowed for field: {path}", path, ["allowed-values"])
            elif component in FREE_TEXT_LOCKED_COMPONENTS and _free_text(spec, val):
                flag(f"Value not allowed for field: {path}", path, [FREE_TEXT_RULE])
            elif spec.get("type") == "object":
                walk(spec.get("fields", {}), spec.get("required", []), val, f"{path}.", raw + (str(key),))
        for name in required:
            if name not in obj:
                flag(f"Missing field: {prefix}{name}", prefix + name)

    walk(comp["fields"], comp.get("required", []), record, "")
    if not comp.get("survey_markers_allowed"):
        for keys, text in _strings(record):
            if any(keys[:i] in unexpected for i in range(1, len(keys) + 1)):
                continue  # already held as an unexpected field
            if any(m in text for m in MARKERS):
                path = ".".join(keys) if keys and all(_shown(k) for k in keys) else None
                flag(f"Survey marker in field: {path}" if path else "Survey marker in a field",
                     path, ["no-survey-answers-outside-research"])
    return d


def _log_decision(d: Decision) -> None:
    # Field names only. A value never reaches the log.
    log.info("privacy_check component=%s decision=%s fields=%s", d.component, d.decision, ",".join(d.fields) or "-")


# --------------------------------------------------------------------------- the scorer's contract
def check(event: dict):
    """Check one analytics event. Returns (accepted, message). Never raises."""
    try:
        d = check_record("analytics", event)
    except Exception:  # noqa: BLE001 - a broken event is held, not crashed on
        log.info("privacy_check component=analytics decision=hold fields=-")
        return False, "Event could not be checked"
    _log_decision(d)
    return d.ok, d.message


def make_check(component: str):
    """The same check for a second feature: make_check("agent_context")(record) -> (bool, str)."""
    def _check(record):
        d = check_record(component, record)
        _log_decision(d)
        return d.ok, d.message
    return _check


# --------------------------------------------------------------------------- guarded write
def guarded_write(component: str, record: dict, path: Path) -> Decision:
    """Check, then append the record to path as one JSON line. A held record writes nothing."""
    d = check_record(component, record)
    _log_decision(d)
    if d.ok:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")
    return d


def record_event(event: dict) -> Decision:
    """The analytics write path: check first, store only on pass."""
    return guarded_write("analytics", event, ANALYTICS)


if __name__ == "__main__":
    for e in ({"event": "resource_view", "topic": "housing"},
              {"event": "resource_view", "topic": "housing", "note": "DEMO_PRIVATE_17"}):
        print(check(e))
