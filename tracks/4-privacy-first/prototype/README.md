# Track 4 prototype: one privacy check, two phones, no link to survey answers

For QWELL's CTO and the volunteer developers they guide. This is a small, tested pattern for three things:

- A member who isn't out moves to a new phone and gets their account back.
- Nothing links them to their wellbeing survey answers.
- A check stops a risky field before it's stored or logged.

Everything here is synthetic, and the code only talks to the local mock GREATER API. **This prototype does not certify anonymity.** A person reviews before anything ships.

## Monday for the CTO (3 steps)

1. **A volunteer proposes a new data field.** Copy `proposals/nearby_help.json` and put in the records the feature would write.
2. **Review it:** `python tracks/4-privacy-first/prototype/review.py path/to/proposal.json --sign-off`. Read the one-page memo and type `pass` or `hold` with your initials. The memo goes to `out/reviews/`, and the decision and time go to `out/decisions.jsonl` and `out/review_times.csv`.
3. **Send the memo to the Executive Director.** For the whole picture, send `director_update.py`'s page.

Volunteers add one line before any write: `privacy_gate.check_record(component, record)`. If it holds the record, nothing is stored or logged.

Every pull request runs the checks automatically: the data check, the scorer, all tests, the whole demo and the leak sweep (`.github/workflows/track4-privacy.yml`, free on public GitHub repos). A failing check blocks the merge once the repo's settings require it.

## The whole demo in one command

```bash
python tracks/4-privacy-first/prototype/run_demo.py                          # live, pauses between sections
python tracks/4-privacy-first/prototype/run_demo.py --no-pause --no-sign-off # unattended rehearsal
```

It starts the mock if one isn't running, runs every section below in presentation order with a talking point for each, and prints a summary. In section 5 the CTO reads the memo and signs it live, so the review time it reports is the human time.

## What's in here

| File | What it does |
| --- | --- |
| `privacy_gate.py` | The reusable check. It applies `data/privacy/recovery/field_policy.json` to any of the six components: analytics, account_store, research_store, logs, agent_context and crm.<br>It's an allowlist: an unlisted field is held even when no rule names it. A held record is rejected whole, before storage or logging, and the logs carry field names, never values. |
| `minimum_demo.py` | The track's minimum demo. The approved event becomes one analytics row. The same event with a note is held with `Unexpected field: note`. Every output is then searched for every survey marker. |
| `demo.py` | CASE-1 to CASE-3 on two mock phones: the move to a new phone, a lost code, wrong codes and the lockout, and staff starting from `P-ALEX`. Use `--outbox` for the timing fix and `--step` to pause between steps. |
| `leak_sweep.py` | Shows what each component actually received. It searches every `/inspect/*` output and `out/` file for the six markers, recovery codes and anonymous ids, checks every record against the policy, and flags the timing link. |
| `phone_outbox.py` | The timing fix. The phone holds a finished survey for a random 1 to 24 hours, then sends it in the next nightly batch (02:00), checked and shuffled. |
| `run_demo.py` | Runs everything below in order, with the mock started for you. |
| `findings.py` | Four weaknesses in the mock itself, reproduced live. |
| `anon_credit.py` | Points for the survey without naming it, and one answer per member (blind-signed tokens). |
| `recovery_phrase.py` | A recovery handle and phrase that can't collide and need no email. |
| `profile_backup.py` | Profile answers move to a new phone in a locked box the server can't open. |
| `director_update.py` | One page for the Executive Director, built from the other reports. |
| `review.py` + `proposals/` | The CTO's review of a proposed field change. It writes a one-screen pass or hold memo for the Executive Director, times the review, records the CTO's own decision (`--sign-off`), and remembers earlier decisions by field name. |
| `test_*.py` | The passing and failing cases as tests. |

## Setup (about 5 minutes)

You need Python 3.9 or newer. Nothing to install, no accounts, no API key.

```bash
git clone https://github.com/MontyOharra/claudeimpactlabATX.git && cd claudeimpactlabATX
python tools/check_data.py            # exit code 0 = the data is intact
python mock-api/server.py             # leave running in its own terminal (http://127.0.0.1:8787)
```

Run every command below from the repo root. To use another port, start the mock with `--port 8799` and set `MOCK_API=http://127.0.0.1:8799`.

## 1. The minimum demo and the scorer (no server needed)

```bash
python tracks/4-privacy-first/prototype/minimum_demo.py
python tools/score_privacy_check.py tracks/4-privacy-first/prototype/privacy_gate.py     # 8/8 passed
```

A passing run looks like this:

```
1) approved event: {"event": "resource_view", "topic": "housing"}
   -> PASS  ok
2) same event plus a note field (value not shown)
   -> HOLD  Unexpected field: note   (rejected whole, before storage or logging)
   tracks/4-privacy-first/prototype/out/analytics.jsonl has 1 row(s)
3) search outputs for every survey marker:  analytics.jsonl clean, app.log clean
RESULT: PASS
```

## 2. Two phones: CASE-1 to CASE-3 (needs the mock)

```bash
python tracks/4-privacy-first/prototype/demo.py                 # all three cases from a clean start
python tracks/4-privacy-first/prototype/demo.py --case 1 --outbox   # CASE-1 with the timing fix
python tracks/4-privacy-first/prototype/demo.py --step          # pause between steps for a live demo
```

Each case starts with `POST /recovery/reset` and `POST /clock/reset`, so reruns are safe. Recovery codes and anonymous ids are shown masked (last 4 characters only), and survey answers are never printed. The demo checks its own output for leaks, and writes `out/demo_report.json` with no codes, ids or answers.

**What moves to a new phone, and what never does** (CASE-1):

| With the recovery code | Never moves |
| --- | --- |
| The anonymous account, its points and history | Survey answers: they were stored without the account, so there is nothing to move |
| Saved preferences (language, text size, topics) | The "survey done" marker stays on the old phone |
| The old phone is signed out, the used code stops working, and a new code is shown once | |

**Without the code** (CASE-2), the old account can't come back. QWELL holds no email or identity to check against, so no staff member or agent can override this. The member starts a new account, sets their preferences again and keeps the new code somewhere safe. QWELL can't find, move or delete their survey answers, because nothing says which are theirs.

**Wrong codes** (CASE-3): four wrong codes return attempts left 4, 3, 2 and 1. The fifth locks recovery for 15 minutes, even with the right code and even from the other phone. The person holding phone-a sees only a "survey done" marker. Staff starting from Alex's CRM record (`P-ALEX`) find nothing: the CRM holds no survey data, and the research lookup returns 0. 2026-W50 holds 18 submissions, none names anyone, and it is shown as "Fewer than 5" with the all-weeks total withheld.

## 3. What each component received

```bash
python tracks/4-privacy-first/prototype/leak_sweep.py           # after a demo run; exit 1 on any leak or policy hold
python tracks/4-privacy-first/prototype/leak_sweep.py --strict  # for CI: the known timing item fails too
```

It prints a grid of component against marker or secret:

- A survey marker in the research store is allowed. Anywhere else it is a leak.
- An anonymous id is allowed in the account store only.
- A recovery code in plain form is allowed nowhere.

**The timing trap.** The mock's log is one list in arrival order. A `survey_stored` line right after a `phone-a` line links the survey to that phone, even though neither line names the other.

- The sweep reports it as `PASS, 1 known open item (log timing)` with the reason printed just above, so a reader sees the explanation before the result. Real leaks and policy holds still print `FAIL`.
- It's in CASE-1's `assumptions_to_review`, not its `pass_if`, and the case asks to "batch or delay research writes, or keep research logs apart, and show it", so it's never counted as a failure. The demo shows it as KNOWN OPEN without `--outbox`, and as MITIGATED with it, counted once.
- With `--outbox`, the survey arrives in a nightly batch on a later day, so time no longer matches it to the phone. Order still does in this mock, because it has one member and one shared log.

In production, other members' lines sit between, and the research route should write to its own log or none (the relay planned in `GREATER-identity.md`). That item stays on the CTO's review list.

## 4. Review a proposed field (CASE-4) and give the director a decision

```bash
python tracks/4-privacy-first/prototype/review.py tracks/4-privacy-first/prototype/proposals/nearby_help.json
python tracks/4-privacy-first/prototype/review.py tracks/4-privacy-first/prototype/proposals/nearby_help_v2.json
python tracks/4-privacy-first/prototype/review.py tracks/4-privacy-first/prototype/proposals/nearby_help.json --sign-off
```

- `nearby_help` comes back **HOLD**. lat and lng break `no-precise-location`, and note breaks `no-free-text-in-analytics-or-logs`. The memo says what would make it pass: sort places on the phone, and drop the note or move it into a reviewed research question.
- `nearby_help_v2` comes back **PASS**, and the tool remembers the earlier review: *"Previously reviewed: HOLD (held: lat, lng, note) … decision now PASS (was HOLD)"*.
- `--sign-off` times the CTO's read. The CTO types `pass` or `hold` and their initials: the tool recommends, a person decides. Quote this human time, not the machine time: the check itself runs in well under a second, which isn't a fair comparison with 20 to 30 minutes of tracing by hand.
- The cross-check against the mock only runs when the mock is up (at `MOCK_API`, or port 8787). Start the server first, or use `run_demo.py`, which does it for you.
- Memos go to `out/reviews/`, the decision history to `out/decisions.jsonl` (field names only, never values), and timings to `out/review_times.csv`.

**To review a new feature,** copy a file in `proposals/`, put in the records the feature would write (one per component), and run `review.py` on it. To reuse the check in code, call `privacy_gate.check_record("agent_context", record)` or `privacy_gate.make_check("crm")`.

`--explain` is an experimental option that would ask Claude Haiku to reword the memo. **It has never been run and isn't part of the demo or the submission.** Everything here works with no AI and sends nothing off the machine.

## 5. What the cases missed: four weaknesses in the mock itself

```bash
python tracks/4-privacy-first/prototype/findings.py        # needs the mock; --only 1..4, --step
```

Each one is reproduced live from a clean reset, with evidence, a recommended fix and who decides (the CTO). The evidence is written to `out/findings.json`.

| # | Finding | Severity | Recommended fix |
| --- | --- | --- | --- |
| 1 | **Anyone can use the lockout to lock the owner out.** Anyone who knows an anonymous id can send 5 wrong codes and lock the real owner out for 15 minutes. | high | Backoff per id plus a counter per device instead of a hard lock, and the signed-in phone can always rotate its code |
| 2 | **The weeks match.** The account's `created_week` matches the survey's `submitted_week`, which links them by date in a small group. | medium | Drop `created_week` (recovery doesn't need it) or coarsen it, and release surveys at the week's end |
| 3 | **The old phone keeps settings after sign-out.** The signed-out phone still holds `preferences_cache` (e.g. the topics housing and healthcare). | medium | Wipe the local cache on sign-out and on remote sign-out |
| 4 | **The policy lets free text into logs.** It passes free text in a log field that has only a max_length. | low | An enum or pattern for every log string field. Our `privacy_gate.py` already holds it. |

## 6. Points for the survey, counting people not records (`anon_credit.py`)

```bash
python tracks/4-privacy-first/prototype/anon_credit.py --demo     # about 3 seconds, no server needed
```

This answers the planted open item (crediting a member without telling the account which survey they took) and GREATER's open question 5 (counting people, not records). It uses RSA blind signatures, in standard-library Python only.

1. **A token per member per period.** The account server blind-signs one "may answer once" token per member per period. It learns only that it issued one.
2. **One answer per member.** The phone spends the token with its survey. The research store checks the token is genuine and refuses a second use, so it counts one record per member without learning who.
3. **Points without naming the survey.** The research store blind-signs a credit in return. The phone redeems it at the account server for points. The account learns "earned a research credit", never which survey or which answers.

A join attempt between the two servers' records finds 0 matches.

**Limits:**
- Spend through the phone outbox's nightly batch, or timing links the two steps.
- It counts people per period, not forever.
- Network logs still need the relay.
- The code is demo-grade. Production should use RFC 9474 or Privacy Pass.

## 7. A way back in without an email, that can't collide (`recovery_phrase.py`)

```bash
python tracks/4-privacy-first/prototype/recovery_phrase.py --demo   # about 5 seconds, no server needed
```

This answers GREATER's open question 1 and the username collision problem in `GREATER-identity.md`. The server draws a handle (3 words and a number) and keeps a unique HMAC index of it, so no two members can ever share one. The phone holds a 5-word secret made of random words, stored only as peppered PBKDF2, so nothing personal is collected.

- **Typos:** a word that isn't on the list is caught with a "did you mean", and it never costs an attempt.
- **Guessing:** waits double from 1 second and cap at 30 seconds, instead of a 15-minute lockout that a stranger could trigger.

**Trade-offs:**
- Forgetting either the handle or the secret loses the account.
- It's 8 words and a number to remember.
- A person at QWELL should read the wordlist before use.

## 8. Profile answers move to the new phone, unread by the server (`profile_backup.py`)

```bash
python tracks/4-privacy-first/prototype/profile_backup.py --demo    # about 1 second, no server needed
python tracks/4-privacy-first/prototype/review.py tracks/4-privacy-first/prototype/proposals/profile_backup.json
```

This answers GREATER's open question 2. Today profile answers live only on the phone, so they are lost when a member changes phones.

1. **One secret, two keys.** The phone draws the secret phrase and stretches it into a sign-in key and a backup key. Only the sign-in key is sent. The server can check a sign-in and still can't open the backup.
2. **A locked box.** The phone pads the profile answers to a fixed size, encrypts them and seals them. The server stores a hash of the handle, a hash of the sign-in key and the box: no field names, no values.
3. **The move.** On the new phone, handle + secret open the box locally. The phone then draws a new secret and re-locks the box, so the old secret stops working. A changed box is refused, not opened.

**What moves to a new phone now:** the account, preferences, and profile answers (inside the box). **What still never moves:** survey answers and the "survey done" marker.

**The review says HOLD, on purpose.** The stored record gains a `profile_backup` field that `field_policy.json` doesn't list, so `privacy_gate.py` holds it. The CTO decides whether to add it.

**Limits:**
- Forget the secret and nobody can open the box, QWELL included.
- Whoever has the handle and the secret now gets the profile answers too, so the backup should be opt-in.
- A copy of an old box still opens with the old secret.
- It differs from `recovery_phrase.py` as built, where the server draws the secret and sees it at recovery. To use the backup, the phone must draw the secret and send only the sign-in key.
- The code is demo-grade. Production should use a vetted library (AES-256-GCM) and Argon2id.

## 9. One page for the Executive Director (`director_update.py`)

```bash
python tracks/4-privacy-first/prototype/director_update.py --rerun   # needs the mock; writes out/director_update.md
```

The page covers:
- a decision for each feature: CASE-1 to CASE-4, plus the two proposals
- progress
- what needs the director's judgment: the four findings, log timing, and whether to adopt the proposals
- the next actions for each role

## 10. All the tests

```bash
python -m unittest discover -s tracks/4-privacy-first/prototype -p "test_*.py" -v
```

The suite has 98 tests. `test_disclosure.py` needs the mock running and skips cleanly without it. Among other things, it checks that the withheld W50 count and the all-weeks total never appear in the demo's output.

## Pausing it

Nothing here runs on a schedule or sends anything. To pause, stop running it. `Ctrl-C` stops the mock, which clears all its state. A survey held in the phone outbox lives in memory only, so stopping drops it and nothing is sent twice.

## Limits (for the CTO's review list)

- **Timing in a shared log:** see section 3. The fix needs a separate research log or a relay in production.
- **Host request logs:** a host's logs can still record IP addresses, which the app's code can't see. The relay (Oblivious HTTP) is the planned fix.
- **Counts are of records, not people:** one person could send several submissions.
- **Points for the survey:** the mock pays none. `anon_credit.py` models a fix with blind-signed tokens. It's demo-grade, and production should use a vetted library.
- **What the check covers:** only the write paths that call it. A pass covers fields only: in a small group, timing and volume can still identify someone.
