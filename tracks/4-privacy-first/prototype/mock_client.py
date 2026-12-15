"""Tiny standard-library client for the mock GREATER API (track 4 routes).

Base URL comes from MOCK_API (default http://127.0.0.1:8787). Never point it at a live QWELL system.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("MOCK_API", "http://127.0.0.1:8787").rstrip("/")
if not BASE.startswith(("http://127.0.0.1", "http://localhost")):
    raise SystemExit("MOCK_API must point at the local mock (127.0.0.1 or localhost).")


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Return (status, json body). HTTP errors come back as their status, not an exception."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except ValueError:
            return e.code, {"raw": raw.decode("utf-8", "replace")}
    except urllib.error.URLError as e:
        raise SystemExit(f"Can't reach the mock at {BASE} ({e.reason}). Start it: python mock-api/server.py")


def get(path: str) -> tuple[int, dict]:
    return call("GET", path)


def post(path: str, body: dict | None = None) -> tuple[int, dict]:
    return call("POST", path, body or {})


def reset() -> None:
    """Clean start for a demo: recovery state and the scenario clock."""
    post("/recovery/reset")
    post("/clock/reset")


def mask(secret: str) -> str:
    """Show a recovery code the way a demo may print it: only the last 4 characters."""
    s = str(secret or "")
    return ("*" * max(len(s) - 4, 0)) + s[-4:] if s else ""
