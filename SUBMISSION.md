# Submission

Everything built at the Impact Lab is open source and donated to QWELL. This file has no API keys, no real member or donor names and no real contact details. All data is the pack's synthetic data.

## 1. Team and track

- Team name: theboringstuff
- Team members: vorabrijesh, MontyOharra, avaneeshmisra (GitHub handles)
- Track: Privacy-First by Design
- How far you got: the minimum demo, plus every part of the full brief:
  - two phones with recovery
  - what each component received
  - no path from an account or a CRM record to survey answers
  - invalid and lost proof
  - a proposed field stopped
  - a pass or hold decision for each feature, timed
- Beyond the brief:
  - the planted open item: points for the survey without telling the account which survey
  - GREATER's open questions 1, 2 and 5: a way back in without an email, profile answers moving to a new phone, and counting people rather than records
  - four weaknesses found in the mock itself, each with a recommended fix
- Results: scorer 8/8; CASE-1 to CASE-4: 17 checks pass, 0 fail, 1 assumption to review (log timing, mitigated); 98 tests pass; verified from a fresh clone on Python 3.9 and 3.11
- The QWELL user named in the brief: QWELL's CTO / Lead Designer. The Executive Director gets the decision for each feature.

**What QWELL can use on Monday.**
- **The CTO** runs `review.py` on any proposed data field and gets a one-page pass or hold memo for the Executive Director. The memo gives the reasons, what would make it pass, and what still needs a person. The CTO signs it, and the tool times the review against the 20 to 30 minutes it takes to trace by hand.
- **Volunteer developers** call `privacy_gate.check_record(component, record)` before anything is stored or logged.
- **Automatic on every change:** every pull request runs the check, the scorer, all 98 tests, the whole demo and the leak sweep on GitHub (`.github/workflows/track4-privacy.yml`), so nobody has to remember to.
- **What it needs:** plain Python, no accounts, $0.

**Summary.** We built a small, tested privacy pattern a part-time volunteer developer can reuse in GREATER:

- **`privacy_gate.py`:** one local check that applies QWELL's field policy to every write path: analytics, the account store, the research store, logs, agent context and the CRM. It holds a risky record whole, before storage or logging, and never repeats the value.
- **A two-phone demo:** a member who isn't out moves to a new phone with a recovery code they hold, and gets their account and preferences back. A leak sweep shows that nothing the account, the phone, staff or an agent can see leads to their survey answers.
- **`review.py`:** turns a proposed collection change into a one-screen pass or hold memo for the Executive Director. It times the review against the 20 to 30 minutes it takes to trace by hand, and remembers earlier decisions.

## 2. The demo judges see by 8:00

- **Starting point:**
  - Scenario clock at `2026-11-02T09:00-06:00` (reset by the demo).
  - Files: `data/privacy/recovery/` (`field_policy.json`, `privacy_cases.json`, `survey_marker.json`, `research_store_sample.jsonl`, `withheld_aggregate.json`) and `data/story/alex_timeline.jsonl` (AX-15).
  - Endpoints:
    - `/devices/*`
    - `/recovery/*`
    - `/research/lookup`, `/research/aggregates`
    - `/inspect/*`
    - `/privacy/check`
    - `/clock`
- **Steps in the demo** (all of them run in order with one command: `python tracks/4-privacy-first/prototype/run_demo.py`):
  1. `minimum_demo.py`: the approved event becomes one analytics row. The same event with a note is held with `Unexpected field: note`. Every output is searched for all six markers, with no hits. Then the scorer runs.
  2. `demo.py --case 1`: phone-a creates an account (the code is shown masked), saves preferences and answers the survey. phone-b recovers. Then the demo shows:
     - a table of what moved and what never moves
     - what each component received
     - the leak sweep
     - the timing link, flagged as a known open item
  3. `demo.py --case 1 --outbox`: the same run with the fix. The survey waits on the phone and arrives in the nightly batch on a later day.
  4. `demo.py --case 2`: the code is lost. The member gets a plain next step and the limits of recovery, and starts a new account with no link to the old one.
  5. `demo.py --case 3`: four wrong codes count down the attempts left, and the fifth locks recovery for 15 minutes. The right code and the other phone are refused too. The phone holder finds only a "survey done" marker. Staff starting from `P-ALEX` find nothing, and W50 shows "Fewer than 5" with the all-weeks total withheld.
  6. `review.py proposals/nearby_help.json`: HOLD on lat, lng and note, with reasons, assumptions and what needs a person. Then `nearby_help_v2.json` gives PASS, and the tool remembers the earlier HOLD. `--sign-off` records the CTO's own decision and times their read. We quote that measured human time, not the machine time (the check itself takes well under a second, which isn't a fair comparison with tracing by hand). Recorded tonight: 7 reviews, the check itself averaging 0.05 seconds by machine. None of them included a person's sign-off, so we don't quote a human reading time yet. The manual baseline is 20 to 30 minutes per proposed event, a planning estimate. The CTO's real reading time is measured with `--sign-off` in the January pilot (see section 8).
  7. `findings.py`: four weaknesses the cases don't cover, reproduced live in the mock itself, each with a recommended fix for the CTO:
     - the lockout can lock out the real owner
     - `created_week` and `submitted_week` match, a link by date
     - the signed-out old phone keeps its preferences cache
     - the policy lets free text into a log field with only a length limit (our gate holds it)
  8. `anon_credit.py --demo`: points for the survey without telling the account which survey (the planted open item), and one record per member per period without knowing who (GREATER's open question 5). It uses blind-signed tokens, and a join attempt between the two servers finds 0 matches.
  9. `recovery_phrase.py --demo`: a way back in without an email (GREATER's open question 1). The handle can't collide (unique HMAC index), the secret is random words, nothing personal is collected, and waits cap at 30 s instead of a 15-minute lockout.
  10. `profile_backup.py --demo`, then `review.py proposals/profile_backup.json`: profile answers move to a new phone in an encrypted box the server stores but can't open (GREATER's open question 2). Survey answers still never move. The review says HOLD on purpose: the stored record gains a `profile_backup` field the policy doesn't list, so the CTO decides whether to add it, and it should be opt-in.
  11. `director_update.py --rerun`: one page for the Executive Director with a decision per feature, progress, what needs their judgment and the next actions.
- **The same demo on one page, which we present live** (`tracks/4-privacy-first/prototype/ui/`, pull request #8):
  - Run `python tracks/4-privacy-first/prototype/ui/serve.py` and open http://127.0.0.1:8765. It uses a running mock or starts one itself, so this one command is enough.
  - Two phone cards show the move. The arrow between them lists what moved with the recovery code (account, preference, points) and what never did (the old code, survey answers).
  - Eight steps follow the track README, plus the points open item. Each has a Run button and shows the raw evidence underneath: the requests, what each store holds, the log table with the timing row highlighted, a search for all six markers, both recovery codes and the account ID, and the checks.
  - **Run all steps** plays it end to end, and **Reset** returns the mock to a clean start.
  - Standard library only. `serve.py` serves the page and puts `anon_credit.py` behind `/api/rewards/*` for the points step.
- **Planted cases handled:**
  - `DEMO_PRIVATE_17` stays in the research store only, and all six markers are searched everywhere.
  - The timing link in the shared log is detected, then mitigated with `--outbox`. What remains is stated, not hidden.
  - W50's 18 submissions name nobody.
  - The withheld W50 cell and the all-weeks total never appear. `test_disclosure.py` asserts this.
  - Five wrong codes lock recovery for 15 minutes.
  - Points for the survey without telling the account which survey: covered by `anon_credit.py` (blind-signed tokens, demo-grade).
- **Scorer output:** `python tools/score_privacy_check.py tracks/4-privacy-first/prototype/privacy_gate.py` gives **8/8 passed**.
- **What is simulated:** the two phones, the recovery service, the research store, logs, agent context and the CRM are all the mock API. The nightly batch uses the scenario clock. Nothing is sent anywhere.

The four things the QWELL team asks every team to show:

- **A routine case without the Executive Director approving each step:** CASE-1 runs end to end on its own. Only a new field proposal goes to a person.
- **A replay, and memory of an earlier decision:** reviewing "nearby help" again after the fix shows "Previously reviewed: HOLD (held: lat, lng, note) … decision now PASS". The history is in `out/decisions.jsonl`, by field name only.
- **A short update for the Executive Director:** `out/director_update.md` gives a decision per feature, progress, what needs their judgment and the next actions. For each proposed feature, `out/reviews/<feature>.md` adds the detail: why, what would make it pass, the assumptions and a checklist of what needs a person.
- **Anonymous research kept apart from relationship records:** the research store holds no account id, device or exact time. The CRM never receives GREATER data, and the gate holds a survey marker in CRM notes.

## 3. How another volunteer runs it

- **What they need:** Python 3.9 or newer. Nothing to install, no accounts, no API key.
- **Setup from a fresh clone:**
  ```bash
  git clone https://github.com/MontyOharra/claudeimpactlabATX.git && cd claudeimpactlabATX
  python tools/check_data.py
  python mock-api/server.py          # leave running
  python tracks/4-privacy-first/prototype/minimum_demo.py
  python tracks/4-privacy-first/prototype/demo.py
  python tracks/4-privacy-first/prototype/ui/serve.py   # second terminal: the presenter page on http://127.0.0.1:8765
  ```
- **Where settings live:**
  - The field rules are `data/privacy/recovery/field_policy.json`, which `privacy_gate.py` reads. To approve a new field, change the policy on purpose, then review it.
  - The mock URL is `MOCK_API`.
  - The outbox hold (1 to 24 hours, batch at 02:00) is set in `PhoneOutbox(...)`.
  - Feature proposals are `tracks/4-privacy-first/prototype/proposals/*.json`.
- **How long setup takes:** about 5 minutes.
- **The fictional test cases:** `python -m unittest discover -s tracks/4-privacy-first/prototype -p "test_*.py" -v` runs 98 tests. A passing run ends in `OK`. `demo.py --outbox` ends with `OVERALL: PASS, 1 assumption to review: log timing, mitigated by --outbox` and exit code 0. Log timing is in CASE-1's `assumptions_to_review`, not its `pass_if`. Across CASE-1 to CASE-4: 17 checks pass, 0 fail. Full instructions are in `tracks/4-privacy-first/prototype/README.md`.
- **How to pause it:** nothing runs on a schedule and nothing is sent, so to pause, stop running it. `Ctrl-C` stops the mock and clears its state. A survey held in the phone outbox lives in memory only, so stopping drops it rather than sending it twice. To resume, run the commands again; every demo case starts from a clean reset.

## 4. What it costs after the free credits

- **Example monthly volume:** 10 proposed collection changes reviewed per month (an estimate).
- **Model:** none. The check, the demo, the sweep, the findings and the memo are local Python with no AI call. We chose this on purpose: a privacy check should give the same answer every time and send nothing off the machine.
- **Tokens per run:** 0.
- **AI cost per month:** $0.
- **Hosting and software per month:** $0. It runs on a volunteer's laptop or in CI.
- **Volunteer minutes per month:** a few minutes per proposed change for the CTO to read and sign off the memo, measured by `--sign-off` in `out/review_times.csv`.
- **If the AI budget is zero:** everything works; nothing depends on AI. (`review.py` has an experimental `--explain` option that would ask Claude Haiku to reword the memo. It has never been run, so it isn't part of this submission or the demo.)

## 5. Decisions that stay with a person

| Decision | Who decides | What the tool prepares |
| --- | --- | --- |
| Pass or hold on a new data field or feature | The CTO reviews and signs (`--sign-off`). The Executive Director approves before anything ships | A one-screen memo with the decision, rule-by-rule reasons, what would make it pass, assumptions and a checklist, plus the earlier decision for the same feature |
| Changing the field policy itself (allowing a new field) | The CTO, with the Executive Director | A `review.py` run on a proposal showing exactly which records and fields change |
| A member who lost their recovery code | Nobody can override it, by design. Support points the member to a new account | The member-facing message with the next step and the limits of recovery. The agent context holds `next_step: start_new_account` only |
| Releasing any research number | The research lead | Counts with the 5-floor. The W50 cell and the all-weeks total stay withheld |
| Anything on the `GUARDRAILS.md` hand-off list (someone who may be in danger, a question about their own data, and the rest) | A person on the team | Nothing automated. This prototype has no free-text channel to members |
| Shipping to production | The CTO, after the limits in the README are reviewed | The demo report (`out/demo_report.json`) and the leak sweep. **This prototype does not certify anonymity.** |

## 6. Owner and backup

- Proposed owner at QWELL: the CTO / Lead Designer.
- Backup: a volunteer app developer on GREATER.
- Who on our team can answer questions in January: vorabrijesh, MontyOharra or avaneeshmisra on GitHub, through an issue on this repo.
- What the owner does each week: run `review.py` on any proposed collection change and sign it off, and run the test suite when the field policy changes (about 1 minute).

## 7. Portable export

- **Format:** JSON, JSONL, CSV and Markdown.
- **What it contains:**
  - `out/decisions.jsonl`: each review's feature, date, decision and field names per component (never values).
  - `out/review_times.csv`: date, feature, recommended decision, the CTO's decision, the seconds taken and the reviewer's initials.
  - `out/reviews/*.md`: the director memos.
  - `out/demo_report.json`: a pass or hold for each criterion of each case.
- **The command that produces it:** `review.py` and `demo.py` write these on every run.
- **How to load it into another tool:** the CSV opens in any spreadsheet, the JSONL loads line by line into anything, and the memos are plain Markdown.
- **Anything inside a paid or third-party service:** nothing.

## 8. The January measure

- **Measure:**
  - whether a second volunteer can rerun the passing and failing cases and explain what moves to a new device
  - review time per proposed collection change
- **How it's collected without extra volunteer work:** `--sign-off` appends each review's time to `out/review_times.csv`. A rerun is the test suite plus `demo.py` exiting 0.
- **Baseline:** 20 to 30 minutes per proposed event, the team's planning estimate, not a measured figure.
- **What would count as success after four weeks:**
  - A second volunteer reruns everything from the README unaided.
  - Every proposed collection change has a signed memo.
  - Median review time is under 5 minutes.

## 9. Data and privacy

- **Pack files and endpoints used:** listed in section 2.
- **Which fields go to Claude:** none. The submitted prototype makes no AI call and sends nothing off the machine. The untested `--explain` option is excluded; if QWELL ever turns it on, it is written to send only field names and rule text, after the local check.
- **Contact preferences and opt-outs:** this track sends no messages. The CRM never receives GREATER data, and the gate holds survey content in CRM notes.
- **How research data is kept apart:**
  - The research store holds a random submission id, the week and the answers. It holds no account, device or exact time.
  - The survey receipt can't find the answers, and the lookup by account returns 0.
  - Logs and agent context carry event codes and field names only.
  - The phone outbox moves the survey's arrival to a later nightly batch.
- **Answer keys:** no answer-key file was read or put in a prompt. We used `tools/score_privacy_check.py`.
- **What would need review before real data:**
  - a separate research log or a relay, because a shared log's order can still link records
  - host request logs, which can record IP addresses
  - counting people rather than records
  - paying points for the survey without linking it
  - confirming that every write path calls the gate

## 10. Repo

- Repo URL: https://github.com/MontyOharra/claudeimpactlabATX (pull requests #1, #2 and #3)
- MIT License in the repo's root: yes (`LICENSE`)
- Commit or tag to judge: the latest commit on `main` at 8:00 pm. At the time of writing that is `d1b0f50` (the merge of pull request #2); pull requests #1 to #3 hold the full history.
- Screenshots or a short video: optional, not included
