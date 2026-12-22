# Merge plan: overnight-daytrader → overnight-2 → overnight-3 → main

## Shape of the history (checked 23 Dec 2026)

- **The branches form one straight line:** `origin/main` → `main` → `overnight-daytrader` → `overnight-2` → `overnight-3`. Each branch is an ancestor of the next.
- **Fast-forward:** merging means moving `main` forward to `overnight-3`. No merge commits and no conflicts.
- **Size:** `main` is 3 commits ahead of `origin/main`, and `overnight-3` is 39 commits ahead of `main`. That's 102 files, about 10,000 lines added and 490 removed.
- **Rehearsal:** I ran it on a scratch branch `merge-rehearsal`, created from `main`, moved forward to each branch in order, then deleted. Every step fast-forwarded. On the result, the full suite passed and so did the India offline smoke test.

## What to review in each step

1. **main (3 local commits: eb42d02, fc79648, 20026a7):** your own work from before the overnight runs. Commit 20026a7 tracked 8 stray `.pyc` files, and `overnight-daytrader` removes them.
2. **overnight-daytrader (11 commits):**
   - Setup tagging, and the "Setups compared" journal view.
   - Shared Yahoo handling that flags gaps instead of filling them.
   - The cost-floor report, the evidence verdict in Time Machine, and the static test that no order endpoint exists.
   - Notes: `OVERNIGHT/MORNING_REPORT.md`.
3. **overnight-2 (20 commits):**
   - The Angel One provider and the `--provider` switch, with fallback off by default.
   - The 7 bps default slippage.
   - The COST-DOMINATED label, the `morning` and `evening` commands, the journal analytics and the failure drills.
   - The fixes from the 17 and 22 Dec QA runs, among them the Yahoo 1-day close recheck, the late-entry refusal and the after-close Angel One candle.
   - Notes: `OVERNIGHT2/MORNING_REPORT.md`.
4. **overnight-3 (this night):**
   - The NSE 2027 holidays: check the 10 dates against the circular yourself.
   - `morning` gets GO / NO-GO, the token expiry check and `--dry-run`.
   - ENTRY WINDOW CLOSED, the reduced-liquidity day, TRADEABLE versus COST-DOMINATED in the scanner, and swing as the default path.
   - FEED STALE and STALE QUOTE warnings, and the soak test.
   - Notes: `OVERNIGHT3/MORNING_REPORT.md` and `OVERNIGHT3/DECISIONS.md`.

## Hygiene checks

- **.gitignore:** has `__pycache__/` and `*.pyc`, `/trader/` (your config, plans and paper ledger) and `/SESSION_HANDOFF.txt`.
- **No tracked file** matches `.pyc`, `__pycache__`, `handoff`, `.env`, `secret`, `token` or `credential` in its name.
- **Credential-like strings in tracked files.** I report file and line only, never the values:
  - `tests/test_daily.py:305`, `tests/test_daily.py:340`: made-up test values (`test-key`, `k`, a fake expiry-only JWT).
  - `trader-broker/claude_desktop_config.example.json:7`: the placeholder `YOUR_P...`.
  - No JWT-like strings, base32 secrets or private keys were found.

## Commands

```bash
cd "E:/trader skill/day-trader-skill"
git checkout main
git merge --ff-only overnight-daytrader
git merge --ff-only overnight-2
git merge --ff-only overnight-3
python3 -m unittest discover -s tests     # must say OK
python3 scripts/smoke_india.py            # must say passed
git push origin main overnight-daytrader overnight-2 overnight-3
```

**Undo before pushing:** `git checkout main && git reset --hard 20026a7`. This puts
`main` back where it was. The overnight branches keep all their commits.
