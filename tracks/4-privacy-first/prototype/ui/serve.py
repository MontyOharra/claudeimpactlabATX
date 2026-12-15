#!/usr/bin/env python3
"""Serve the Track 4 phone UI and put the anonymous-rewards model behind HTTP.

    python tracks/4-privacy-first/prototype/ui/serve.py            # http://127.0.0.1:8765
    python tracks/4-privacy-first/prototype/ui/serve.py --port 9000

The mock API (python mock-api/server.py) still handles accounts, recovery and the survey. This
server adds the rewards routes the UI calls, backed by ../anon_credit.py (RSA blind signatures):

    POST /api/rewards/token   {device, account, date}  the signed-in phone gets this week's token
    POST /api/rewards/spend   {device, survey_id}      the phone spends it with its survey; gets a blind credit
    POST /api/rewards/redeem  {device, account}        the phone trades a credit for points
    GET  /api/rewards/state                            what the account server and research store each hold
    GET  /api/rewards/join                             pool both servers' records: can any be tied together?
    POST /api/rewards/reset

The account server learns THAT an account earned a research credit, never WHICH survey or WHAT
was answered. The research store learns answers, never accounts. Demo-grade crypto: see
anon_credit.py. Standard library only. State lives in memory.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import anon_credit as ac  # noqa: E402

BITS = 2048
LOCK = threading.Lock()
S: dict = {}


def reset() -> None:
    store = ac.ResearchStore(ac.RSAKey(BITS))
    S.clear()
    S.update(store=store, acct=ac.AccountServer(store.credit_public(), BITS), phones={}, last_period=None)


def period_for(date: str) -> str:
    y, w, _ = dt.date.fromisoformat(date[:10]).isocalendar()
    return f"{y}-W{w:02d}"


def phone(device: str, account: str | None = None) -> ac.Phone:
    ph = S["phones"].get(device)
    if ph is None or (account and ph.account != account):
        ph = S["phones"][device] = ac.Phone(account or "")
    return ph


def mask(s: str) -> str:
    return ("•" * max(0, len(s) - 4) + s[-4:]) if s else s


def state() -> dict:
    av, rv = S["acct"].view(), S["store"].view()
    return {
        "points_per_credit": ac.POINTS_PER_CREDIT,
        "account_server": {
            "knows": "which account earned how many research credits, and which weeks it was given a token",
            "never_knows": "which survey, what was answered, or which research record is whose",
            "accounts": [{"account": mask(a), "account_full": a, "weeks_token_issued": av["issued_token_for_period"].get(a, []),
                          "credits_redeemed": av["research_credits_redeemed"].get(a, 0), "points": av["points"].get(a, 0)}
                         for a in sorted(set(av["issued_token_for_period"]) | set(av["points"]))],
            "blinded_values_seen": len(av["blinded_values_seen"]),
        },
        "research_store": {
            "knows": "survey answers and a hash of each spent token, so one record per person per week",
            "never_knows": "any account, device or sign-in",
            "submissions": rv["submissions"],
            "spent_tokens": sum(len(v) for v in rv["spent_token_hashes"].values()),
            "blind_credits_signed": len(rv["blinded_credits_signed"]),
        },
        "wallets": {d: {"account": mask(p.account), "account_full": p.account, "token_weeks": sorted(p.tokens),
                        "credits_waiting": len(p.credits)} for d, p in S["phones"].items()},
    }


def route(method: str, path: str, body: dict) -> tuple[int, dict]:
    with LOCK:
        if method == "GET" and path == "/api/rewards/state":
            return 200, state()
        if method == "POST" and path == "/api/rewards/reset":
            reset()
            return 200, {"reset": True}
        if method == "POST" and path == "/api/rewards/token":
            device, account, date = body.get("device"), body.get("account"), body.get("date")
            if not (device and account and date):
                return 400, {"error": "device, account and date required"}
            period = period_for(date)
            S["store"].trust_period(period, S["acct"].open_period(period))
            S["last_period"] = period
            try:
                phone(device, account).get_token(S["acct"], period)
            except ac.Refused as e:
                return 409, {"ok": False, "period": period, "reason": str(e)}
            return 200, {"ok": True, "period": period}
        if method == "POST" and path == "/api/rewards/spend":
            ph = phone(body.get("device", ""))
            if not ph.tokens:
                return 409, {"ok": False, "reason": "no token on this phone"}
            period = sorted(ph.tokens)[0]
            try:
                ph.submit(S["store"], period, body.get("survey_id", "wellbeing-short"), {"answers": "kept in the mock research store"})
            except ac.Refused as e:
                return 409, {"ok": False, "reason": str(e)}
            return 200, {"ok": True, "period": period, "credits_waiting": len(ph.credits)}
        if method == "POST" and path == "/api/rewards/redeem":
            ph = phone(body.get("device", ""))
            if body.get("account") and ph.account != body["account"]:
                return 409, {"ok": False, "reason": "these credits belong to a different account"}
            if not ph.credits:
                return 409, {"ok": False, "reason": "no credit waiting on this phone"}
            try:
                pts = ph.redeem(S["acct"])
            except ac.Refused as e:
                return 409, {"ok": False, "reason": str(e)}
            return 200, {"ok": True, "points": pts, "credits_waiting": len(ph.credits)}
        if method == "GET" and path == "/api/rewards/join":
            if not S["last_period"]:
                return 200, {"note": "no tokens issued yet"}
            return 200, ac.try_join(S["acct"], S["store"], S["acct"].period_public(S["last_period"]))
    return 404, {"error": "not found"}


class Handler(SimpleHTTPRequestHandler):
    def _json(self, status: int, data: dict) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._json(*route("GET", self.path.split("?")[0], {}))
        return super().do_GET()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._json(400, {"error": "invalid JSON"})
        return self._json(*route("POST", self.path.split("?")[0], body if isinstance(body, dict) else {}))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def log_message(self, fmt, *args):  # quiet: no request lines, so nothing about members is logged
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    print(f"Generating the research store's {BITS}-bit credit key ...", flush=True)
    reset()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), partial(Handler, directory=str(HERE)))
    print(f"Phone UI + rewards on http://127.0.0.1:{a.port}  (start the mock too: python mock-api/server.py)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
