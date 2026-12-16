# Blockers

Items that could not be finished, with what was tried.

## B1. 2027 NSE/BSE holiday list (Task 2)
- Searched the repo and its offline fixtures: only the 2026 NSE/BSE trading and settlement lists exist
  (`market_calendar_data.py`). No 2027 circular is stored anywhere offline, and the task rules allow only an official
  source. Nothing was guessed.
- What is in place instead: every India intraday tool already refused an unverified year. The refusal now says why and
  how to fix it, and from 1 Dec a WARNING line appears in the scanner, entry timer, risk check and market clock.
- **You must:** add `_TRADING_HOLIDAYS_2027` (and settlement holidays) from the official NSE circular before
  1 Jan 2027, and include 2027 in `calendar_years`.

## B2. No type checker (Task 9)
- mypy/pyright/pyflakes are not installed, and installing packages overnight was out of scope. A small
  standard-library AST check found unused imports and misplaced test main blocks instead.
