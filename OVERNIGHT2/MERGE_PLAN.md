# Merge plan

Nothing here has been merged or pushed. These are the steps for you to run
after you have reviewed the branches.

## Branch picture (17 Dec 2026)

```
main (20026a7, 3 commits not yet on GitHub)
  └── overnight-daytrader (13 commits, ends 4f35f07)
        └── overnight-2 (this run)
```

`main` is the merge base of both branches, so merging is a fast-forward: no
conflicts are possible.

## What the merge removes from main

Rehearsed on a throwaway branch (`scratch-merge-rehearsal`, created from
`main`, merged `overnight-daytrader` with `--no-ff`, then deleted):

- The merge applied cleanly, and the result was identical to
  `overnight-daytrader` (0 files differ).
- The only files deleted compared with `main` are the 8 compiled Python files
  that commit 20026a7 added by mistake:
  `__pycache__/market_cache`, `market_calendar_data`, `market_config`,
  `market_context`, `market_costs`, `market_data`, `market_indicators` and
  `trade_scoring` (`.cpython-314.pyc` each).
- No source, test, fixture or documentation file is deleted.
- `.gitignore` now ignores `__pycache__/` and `*.pyc`, so they cannot come
  back.

## Steps (from the project folder)

```
git checkout main
git merge --ff-only overnight-2      # takes both overnight branches at once
python3 -m unittest discover -s tests
python3 scripts/smoke_india.py
```

If you want to keep the overnight work logs out of `main`, delete the folders
before merging, on the branch:

```
git checkout overnight-2
git rm -r OVERNIGHT OVERNIGHT2
git commit -m "Drop overnight work logs"
```

The repo layout test allows both folders but does not require them.

Push only when you are happy: `git push origin main`.
