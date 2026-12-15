"""Phone-side survey outbox: the fix for the timing trap (CASE-1's first assumption).

The mock's log is one list in arrival order. If a survey is sent the moment the member
finishes it, its `survey_stored` line lands right after that phone's own lines and links them
by time. GREATER's December revision answers this on the phone:

  1. Hold.    The phone keeps the finished survey for a random 1 to 24 hours (scenario time),
              in memory only, then until the next nightly batch (02:00). Nothing is sent and
              nothing is logged while it waits, and it always lands on a later day.
  2. Check.   Before release the record is checked locally against the research_store policy,
              so an identifier never leaves the phone.
  3. Batch.   Due submissions go out together, in shuffled order, so order inside a batch says
              nothing about who sent what.
  4. Apart.   Our own record of the release goes to out/research_relay.log, apart from the app
              log, and says only how many records went out for which week. No device, no account.

What this can't fix inside the mock (say so in the demo): the mock has one member, and its
single shared log can't be split from outside. A survey released hours later still sits next
to *some* line. In production, hundreds of members' lines sit between, and the research route
should write to its own log or none (the relay planned in GREATER-identity.md). That stays on
the CTO's review list.
"""
from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

import privacy_gate as pg

RELAY_LOG = pg.OUT / "research_relay.log"
_rng = random.SystemRandom()


def _week(iso: str) -> str:
    y, w, _ = dt.date.fromisoformat(iso[:10]).isocalendar()
    return f"{y}-W{w:02d}"


class PhoneOutbox:
    """One per phone. Holds finished surveys in memory until their random release time."""

    def __init__(self, device: str, min_hours: int = 1, max_hours: int = 24, batch_hour: int = 2):
        self.device = device
        self.min_hours, self.max_hours, self.batch_hour = min_hours, max_hours, batch_hour
        self._held = []  # [{"answers": {...}, "release_at": datetime}]

    def hold(self, answers: dict, now_iso: str) -> dict:
        """Queue a survey. Returns what the member is told. Answers never leave the phone here."""
        rel = dt.datetime.fromisoformat(now_iso) + dt.timedelta(hours=_rng.randint(self.min_hours, self.max_hours))
        batch = rel.replace(hour=self.batch_hour, minute=0, second=0, microsecond=0)
        rel = batch if batch >= rel else batch + dt.timedelta(days=1)  # the next nightly batch
        self._held.append({"answers": dict(answers), "release_at": rel})
        return {"held": True, "count": len(self._held),
                "message": ("Thanks. Your answers are saved on this phone for now and will be sent "
                            "without your account in the next nightly batch.")}

    def pending(self) -> int:
        return len(self._held)

    def latest_release_at(self) -> str | None:
        return max(h["release_at"] for h in self._held).isoformat() if self._held else None

    def release_due(self, now_iso: str, send) -> dict:
        """Send every due survey through send(answers) -> (status, body), checked and shuffled.

        send is the only call that touches the research store. Returns a summary with counts only.
        """
        now = dt.datetime.fromisoformat(now_iso)
        due = [h for h in self._held if h["release_at"] <= now]
        self._held = [h for h in self._held if h["release_at"] > now]
        _rng.shuffle(due)
        sent = held = 0
        for h in due:
            probe = {"submission_id": "sub_000000000000", "survey_id": "wellbeing-short",
                     "survey_version": "2026-11", "submitted_week": _week(now_iso), "answers": h["answers"]}
            if not pg.check_record("research_store", probe).ok:
                held += 1  # never sent; field names would be shown to the member, not logged here
                continue
            status, _ = send(h["answers"])
            sent += status == 200
        if due:
            RELAY_LOG.parent.mkdir(exist_ok=True)
            with RELAY_LOG.open("a", encoding="utf-8") as f:
                f.write(f"released={sent} held_by_check={held} week={_week(now_iso)}\n")
        return {"sent": sent, "held_by_check": held, "still_waiting": len(self._held)}
