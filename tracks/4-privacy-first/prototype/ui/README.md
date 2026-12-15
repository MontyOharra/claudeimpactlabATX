# Track 4 presenter page

One page that walks the seven steps of the full brief, plus the rewards open item, in `tracks/4-privacy-first/README.md`. Each step makes real calls to the mock and shows the raw evidence underneath: requests, store contents, logs and checks.

## Run

```bash
python tracks/4-privacy-first/prototype/ui/serve.py
```

Open http://127.0.0.1:8765, not the file on disk: a page opened as a file can't reach the mock, so it jumps to that address. `serve.py` uses a mock already running on `MOCK_API`, 8787 or 8799, or starts `mock-api/server.py` itself and stops it on exit. The page reaches the mock through `/mock/*` on the same address, so there's no port to match. `?api=http://127.0.0.1:PORT` still points it at a mock of your choice.

Press **Run** on each step, or **Run all steps**. **Reset** clears the mock (`/recovery/reset`, `/clock/reset`) and the rewards model for a clean start.

## The steps

1. On phone-a, save a preference and, separately, submit a survey. Shows the account record and the survey row side by side: no account ID, device or exact time on the row.
2. On phone-b, recover with the code. The preference comes back, phone-a is signed out, the old code stops working, and a new code is shown once.
3. Inspect the account store, research store, logs, agent context and CRM. Searches all of them for the six markers, both recovery codes and the account ID. The log row that sits next to a phone line is highlighted: that's the known timing item.
4. Phone access gives no lookup path: lookup by the account ID or by Alex's CRM record (P-ALEX) finds 0. The weekly table shows W50 as "Fewer than 5" and withholds the all-weeks total.
5. Wrong codes count down, the 5th wrong code locks recovery (429), and the right code is refused during the lock. The old code retried in step 2 counts as wrong try 1. Also shows the limits and the next step for a lost code.
6. `/privacy/check` passes the approved event and holds `lat`/`lng` and `note`. A `home_lat` preference is refused and not stored. The log records field names only, and the step is timed.
7. Points for the survey without telling the account which survey (the open item in the traps). phone-b gets a blind-signed token for the week, spends it with the survey, and trades the blind credit for 10 points. A second token that week is refused, and joining the two servers' records finds 0 matches. This uses `../anon_credit.py` through `serve.py`'s `/api/rewards/*`.
8. Pass or hold per feature, with assumptions and what needs a person before deployment.

The arrow between the phones shows what moved with the recovery code and what never did.
