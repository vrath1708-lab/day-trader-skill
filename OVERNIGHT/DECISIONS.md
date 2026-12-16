# Decisions made without the user

Each entry: the choice, the safer alternative considered, and why.

1. **SESSION_HANDOFF.txt stays where it is and is git-ignored; the repo test skips git-ignored root entries.**
   Moving or copying it was the other option. Copying a personal note into OVERNIGHT/ would put it in a commit;
   moving it changes the user's file layout. Ignoring keeps the file untouched and never committed, and the test
   still checks every committed root entry exactly. The `trader/` data folder is covered the same way.

2. **No 2027 holidays were added.** No official 2027 list exists offline. The existing fail-closed refusal was kept as
   the guard (stricter than any new switch would be), with a clearer message and a 31-day advance warning.

3. **Setup tags live in a new shared module, `trade_setup.py`,** rather than being copied into four tools. The repo
   layout test was updated to allow it.
4. **The tag version defaults to 1 when an approval is made from an older orders.json** (whose plan carries only a
   bare `setup` name). The version describes the tag format at approval time, not market data, so this invents no
   data. Records written before this change carry no version and none is added when they are read.
5. **Python bytecode removed from the branch.** Commit 20026a7 on main accidentally included 8 `__pycache__/*.pyc`
   files. They are deleted on this branch and `__pycache__/` is now ignored. main itself is untouched.

6. **Only the two identical fetch loops were merged.** Folding the scanner, Time Machine and alerts loops into one
   would change retry timing and user-facing messages that tests pin down, which the task rules forbid ("behaviour
   must not change except for the added warnings"). They stay separate; all already share market_cache.

7. **Default slippage left at 0 bps.** Raising it would be more realistic and more conservative, but it changes every
   cost figure, the risk check's net loss and the Time Machine's net R, and the task said "report only". The report
   recommends setting `slippage_bps` to 5 or 10 in your config.
8. **Exchange transaction rate left at 0.00307%.** I believe NSE's current rate is a little lower, but I could not
   verify it offline, and guessing is not allowed. Flagged in the report.
9. **Scanner cost filter now uses trader-budget's position caps.** A correctness fix, and it can only make the filter
   stricter (a higher cost share), never looser.

10. **"Holdout touched once" is a user declaration (`--holdout-once`), not something the tool can check.** The
    output says so. Without the flag a positive result can at best be PROMISING.
11. **Benchmarks are gross R; the evidence verdict uses net R.** Comparing the rule's gross R with gross benchmarks
    keeps the comparison like for like; costs are already in the verdict's expectancy.
