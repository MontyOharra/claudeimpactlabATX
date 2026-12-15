"""QWELL x Claude Code Impact Lab, track 4 (Privacy-First by Design): the demo as a web page.

    pip install streamlit && streamlit run streamlit_app.py

Each button runs one section of tracks/4-privacy-first/prototype/run_demo.py against a private copy
of the mock GREATER API that this app starts for itself. All data is synthetic, nothing is sent
anywhere, and this demo does not certify anonymity.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import streamlit as st

REPO = Path(__file__).resolve().parent
P = "tracks/4-privacy-first/prototype"
PY = sys.executable

SECTIONS = [
    ("The check: minimum demo and the track's scorer",
     "One local check for every write path. The approved event becomes one row; the same event with a note "
     "is held whole, before storage or logging.",
     [[f"{P}/minimum_demo.py"], ["tools/score_privacy_check.py", f"{P}/privacy_gate.py"]]),
    ("CASE-1: moving to a new phone (with the phone outbox)",
     "Account and preferences come back on phone-b; survey answers never move. The leak sweep shows what every "
     "component received. Log timing is an assumption to review, mitigated by the outbox.",
     [[f"{P}/demo.py", "--case", "1", "--outbox"]]),
    ("CASE-2 and CASE-3: lost code, wrong codes, staff starting from Alex's CRM record",
     "Nobody can override recovery without the code. Five wrong codes lock it. Staff starting from P-ALEX "
     "find no survey answers; W50 and the all-weeks total stay withheld.",
     [[f"{P}/demo.py", "--case", "2"], [f"{P}/demo.py", "--case", "3"]]),
    ("CASE-4: the CTO reviews a proposed field",
     "'Nearby help' wants lat, lng and a free-text note: HOLD. The revised version passes, and the tool "
     "remembers the earlier hold.",
     [[f"{P}/review.py", f"{P}/proposals/nearby_help.json"], [f"{P}/review.py", f"{P}/proposals/nearby_help_v2.json"]]),
    ("What the cases missed: four weaknesses in the mock itself",
     "Each reproduced live, with a recommended fix for the CTO.",
     [[f"{P}/findings.py"]]),
    ("Open questions: recovery phrase, profile backup, points for the survey",
     "A way back in without an email that can't collide; profile answers moving in a box the server can't "
     "open; points without telling the account which survey.",
     [[f"{P}/recovery_phrase.py", "--demo"], [f"{P}/profile_backup.py", "--demo"], [f"{P}/anon_credit.py", "--demo"]]),
    ("The Executive Director's one-page update",
     "A decision per feature, progress, what needs their judgment and the next actions.",
     [[f"{P}/director_update.py", "--rerun"]]),
]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _up(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/clock", timeout=1) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


@st.cache_resource
def mock_api() -> dict:
    """One private mock for this app, on a local port, plus a lock so runs don't overlap."""
    port = _free_port()
    proc = subprocess.Popen([PY, "mock-api/server.py", "--port", str(port)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        if _up(base):
            break
        time.sleep(0.1)
    return {"base": base, "proc": proc, "lock": threading.Lock(), "reviews": tempfile.mkdtemp(prefix="reviews-")}


def run(cmd: list, env: dict) -> tuple:
    r = subprocess.run([PY, *cmd], cwd=REPO, env=env, capture_output=True, text=True, timeout=240)
    return r.returncode, (r.stdout + (("\n" + r.stderr) if r.stderr.strip() else "")).strip()


st.set_page_config(page_title="QWELL track 4: privacy-first demo", layout="wide")
st.title("Privacy-first by design: moving to a new phone without a link to survey answers")
st.caption("QWELL x Claude Code Impact Lab, track 4. All data is synthetic and runs against a private mock of "
           "GREATER inside this app. Nothing is sent anywhere. This demo does not certify anonymity: QWELL's CTO "
           "reviews before anything ships.")

m = mock_api()
env = {**os.environ, "MOCK_API": m["base"], "REVIEW_OUT": m["reviews"], "PYTHONUNBUFFERED": "1"}
st.sidebar.success(f"Mock GREATER API running ({'up' if _up(m['base']) else 'starting'})")
st.sidebar.markdown("**Results:** scorer 8/8 · CASE-1 to CASE-4: 17 checks pass, 0 fail, 1 assumption to "
                    "review (log timing, mitigated) · 98 tests pass")
st.sidebar.markdown("[Code and README on GitHub](https://github.com/MontyOharra/claudeimpactlabATX/tree/main/"
                    "tracks/4-privacy-first/prototype)")

for i, (title, say, cmds) in enumerate(SECTIONS, 1):
    with st.expander(f"{i}. {title}", expanded=(i == 1)):
        st.write(say)
        if st.button("Run", key=f"run{i}"):
            with m["lock"], st.spinner("Running against the mock..."):
                for cmd in cmds:
                    code, out = run(cmd, env)
                    st.markdown(f"`python {' '.join(cmd)}` → {'ok' if code == 0 else f'exit {code}'}")
                    if cmd[0].endswith("director_update.py") and code == 0:
                        st.markdown(out)  # it prints Markdown
                    else:
                        st.code(out[-20000:] or "(no output)", language="text")
                    if cmd[0].endswith("review.py"):
                        memo = Path(m["reviews"]) / "reviews" / "nearby-help.md"
                        if memo.exists():
                            st.markdown("**The memo the CTO reads:**")
                            st.markdown(memo.read_text(encoding="utf-8"))
