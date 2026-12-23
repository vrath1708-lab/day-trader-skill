# Overnight 3: morning report (Wed 23 Dec 2026)

## Summary

The tool is ready for a supervised **paper** session on Thursday 24 Dec. The
market is also open today, Wed 23 Dec.

**Test results:** the full suite passes, now 874 tests, up from 831. The India
offline smoke test passes too. A real `morning` run against live Yahoo at about 07:53
IST ended in GO.

**What changed:**
- **Holidays:** the 10 NSE 2027 holidays you supplied (NSE/CMTR/78111) are in.
  The 29 Oct 2027 Muhurat session is reported as special, and BSE 2027 still
  refuses to run.
- **`morning`:** it now gives a GO / NO-GO verdict. It also checks the Angel One
  token's expiry without printing the token, and `--dry-run` replays a past
  session scan to journal, 9 of 9 stages passing.
- **New warnings:**
  - ENTRY WINDOW CLOSED after the 15:00 cut-off.
  - FEED STALE when bars stop arriving mid-session.
  - STALE QUOTE in alerts.
  - REDUCED-LIQUIDITY DAY, which halves sizes on 24 Dec because it comes before
    a 3-day closure.
- **Scanner:** it lists TRADEABLE hits apart from COST-DOMINATED ones, with
  the minimum stop width on every row.
- **Default path:** `morning` makes swing research the default path at
  ₹50,000.

**Still unproven:** every setup. No Time Machine verdict has ever been better
than INCONCLUSIVE, and every 5-minute breakout on the tested days was
cost-dominated.

**With ₹50,000:** paper trade only, for 2 to 4 weeks, and let the journal
decide.

**Your Angel One token expired on 18 Dec.** Refresh it before 09:15 if you
want Angel One data tomorrow. Your PIN and TOTP secret from the earlier chat
are still exposed: change the PIN.

## Tasks

| # | Task | Status | Commit | Tests added | Blockers |
|---|------|--------|--------|-------------|----------|
| 1 | 2027 holidays | Done | a2d83e4, b2ee081 | 6 net (14 existing tests moved to 2028) | BSE 2027 and 2027 settlement holidays: no source supplied |
| 2 | Morning go/no-go, token status, `--dry-run` | Done | 4891fcc | 8 | none |
| 3 | Entry timer and alert edges | Done | 31fd9b4 | 8 | none |
| 4 | Reduced-liquidity day | Done | d19deb4 | 5 | none |
| 5 | Angel One readiness, live checklist | Done | 41b26d4 | 3 | the live check needs your fresh token |
| 6 | Tradeable vs cost-dominated, swing default | Done | b6fa661 | 5 | none |
| 7 | Failure drills and soak | Done | 8fe2566 | 8 | none |
| 8 | Merge plan, hygiene scan | Done | f71f44e | 0 (rehearsal only) | none |
| 9 | Docs and final pass | Done | (this commit) | 0 | none |

## Bugs found and fixed (each has a regression test)

1. **The entry timer ignored the cut-off for a standing trigger:** after
   15:00, or after the close, it still said TRIGGERED and "Next: set the stop
   and target". It now says ENTRY WINDOW CLOSED.
2. **A feed dropout went unnoticed:** with bars stopping at 11:00 and the clock
   at 12:00, the entry timer read the 10:55 bar as current. It now prints FEED
   STALE when 2 or more bars are missing.
3. **Alerts trusted a stale quote:** a check on a 40-minute-old quote said
   "Nothing hit" with no warning. It now prints STALE QUOTE.
4. **One of my own commits went in with a failing test:** the repo-folder test
   didn't allow `OVERNIGHT3`. The next commit fixed it. My command chain had
   committed without checking the result; every later commit checks it.

## Decisions made without you (details in DECISIONS.md)

- **2027 holidays:** NSE only, since the circular is NSE's. There's no 2027
  settlement list, and the source is marked as your list citing the circular.
- **Muhurat 2027:** a holiday with a special session, timings TBA, never
  treated as a normal day.
- **Reduced-liquidity day:** on by default. It needs 3 or more closed days
  (a normal weekend doesn't count), cuts sizes to 50%, and never raises
  anything.
- **The cut-off minute:** at 15:00 itself, entries are still allowed (trader-risk's
  existing rule). From 15:01 they're refused.
- **Stale quotes:** they're warned about, not dropped, because they were real
  prices.
- **Push and merge:** the pasted prompt said never, but your own message said
  "push to git and merge". I followed your words, only after green checks, and
  as a fast-forward with no force push.

## Review before relying on it

- Compare the 10 dates in `market_calendar_data.py` with NSE/CMTR/78111.
- Run the reduced-liquidity cut once on 24 Dec. If you'd rather not have it,
  set `"reduced_liquidity_day": false`.
- `OVERNIGHT/`, `OVERNIGHT2/` and `OVERNIGHT3/` are work logs. Delete them if
  you don't want them in the repo; the repo test allows them but doesn't need
  them.

## Commands (from your project folder; PATH = the skill folder)

```bash
python3 PATH/scripts/daily.py morning --dry-run          # GO / NO-GO, plus the offline pipeline replay
python3 PATH/scripts/daily.py morning --provider angelone
python3 PATH/trader-swing/swing.py --timeframe daily     # the default research path
python3 PATH/trader-scanner/scan.py orb                  # the intraday path
python3 PATH/scripts/daily.py evening                    # after 15:30
cd PATH && python3 scripts/smoke_india.py                # the offline smoke test
cd PATH && python3 -m unittest discover -s tests         # the full suite
```

The full live-session walkthrough is in `docs/LIVE_TEST_CHECKLIST.md`, and the
merge steps are in `OVERNIGHT3/MERGE_PLAN.md`.

## The first 15 minutes tomorrow (Thu 24 Dec)

1. **Before 09:00, refresh the Angel One token.** Run your login script in your
   own PowerShell window, then reopen the terminal. Skip this if you'll use
   Yahoo only.
2. Run `python3 PATH/scripts/daily.py morning --dry-run`. You should see GO,
   REDUCED-LIQUIDITY DAY, the Angel One token "not expired", and 9 of 9 dry-run
   stages passing.
3. Run `python3 PATH/trader-swing/swing.py --timeframe daily` and look at the
   top scores. They're research, not picks.
4. Run `python3 PATH/trader-news/news.py` and read any earnings, legal or halt
   items.
5. From 09:15 to 09:30, don't trade. The opening range is forming; just run
   `alerts.py clock` to confirm the market is open.
6. After 09:30, run at most one paper trade, following the checklist. Remember
   that sizes are halved today, and stop at any FAIL, STALE or price that looks
   wrong.
