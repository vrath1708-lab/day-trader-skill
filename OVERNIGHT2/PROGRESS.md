# Overnight 2 progress log

Times are IST, 17 Dec 2026. Branch `overnight-2`, made from
`overnight-daytrader` (4f35f07). Nothing is pushed; `main` and
`overnight-daytrader` are not touched.

## 05:50 Task 1: hygiene and merge prep (about 15 min)
- Done: `.gitignore` ignores `*.pyc` as well as `__pycache__/`.
- Done: merge rehearsed on a throwaway branch from `main`; it applied cleanly
  and matched `overnight-daytrader` exactly. See MERGE_PLAN.md.
- Found: the only files the branch deletes against `main` are the 8 stray
  `.pyc` files from 20026a7.
- Next: holiday data.

## 06:10 Task 2: holiday data (about 20 min)
- Found: no official 2027 NSE/BSE list in the repo or anywhere offline.
  Fail-closed behaviour kept: 2027 is still refused.
- Done: `validate_calendar()` in market_calendar_data.py (ISO dates, right
  year, no weekend trading holidays, names, sources and verified_on per year).
  Source-level test for date order and duplicate keys (a Python dict would
  silently keep only the last duplicate).
- Done: `docs/holidays_TEMPLATE.py` with step-by-step TODOs; a test checks it
  stays empty and is never imported.
- Bug found (baseline): `test_entry` `test_still_busy_is_one_plain_error`
  expired today. It used the real date, and 19 Oct is now past Yahoo's
  60-day 5-minute window. Pinned the clock; added a regression test for the
  real "too far back" message.
- Suite: 618 OK.
- Next: conservative cost defaults.
