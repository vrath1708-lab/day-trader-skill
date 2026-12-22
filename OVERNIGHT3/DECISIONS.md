# Overnight 3: decisions made without you

## D1. 2027 holidays: NSE only, no settlement list (task 1)
- **Decision:** I added the 10 dates you supplied, citing NSE/CMTR/78111, to the NSE calendar only. BSE stays unverified for 2027, so a BSE profile still refuses 2027.
- **Why:** the circular is NSE's. NSE and BSE usually match, but I didn't assume it. Add a BSE notice when you have one.
- **Not added:** 2027 settlement (clearing) holidays; no clearing circular was supplied. They only affect settlement notes, never whether the market is open.
- **Not fetched:** the tool didn't fetch the circular itself. The source entry is marked "user-supplied list citing the circular".
- **Weekend holidays:** every date you listed is a weekday, so there were no weekend holidays to record.

## D2. 29 Oct 2027 Muhurat (task 1)
- **Decision:** the day is a holiday (no normal session) with a special session whose timings are TBA. Every refusal reason says "SPECIAL SESSION: ... timings TBA ... is not a normal trading day and is not modeled".

## D3. Push and merge (end of night)
- **Decision:** I'll push and merge only after the full suite and the smoke test are green.
- **Why:** the pasted prompt said never push or merge, but your own message after it said "and push to git and merge", and your own words win. I'll merge the chain overnight-daytrader → overnight-2 → overnight-3 into main as a fast-forward and push main plus the branches, never with force.

## D4. Reduced-liquidity day (task 4)
- **Rule:** a trading day followed by 3 or more closed days. A normal weekend is 2 closed days and isn't flagged; Thu 24 Dec 2026 (closed Fri 25 to Sun 27) is.
- **What it does:** trader-budget cuts the size it would otherwise give to 50%, rounded down. This shows as a "thin day" row in the limits table and in the order's "why", with the reason printed. `morning` prints a WARN.
- **When the cut leaves 0 shares:** the trade is refused in plain words; it is never rounded up.
- **Your limits:** unchanged. The cut can only make a position smaller, never bigger.
- **Turning it off:** `"reduced_liquidity_day": false` in trader/config.json. `reduced_liquidity_min_closed_days` (3) and `reduced_liquidity_size_factor` (0.5) tune it, and a bad value fails loudly.
- **Unverified next year:** when the next session falls in an unverified year, it says nothing rather than guess. That year's tools already refuse to run.
- **Why on by default:** the session before a long closure is thin and can gap at the next open, so the more conservative default is on.

## D5. Entry-window edges (task 3)
- **Cut-off minute:** at `no_entries_after` itself (15:00) entries are still allowed, and from 15:01 they're refused. That was already trader-risk's rule and now has tests.
- **Entry timer:** after the cut-off or the close, it says ENTRY WINDOW CLOSED instead of "Next: set the stop".
- **Machine clock:** `date.today()` and `datetime.now()` are used only in trader-analyst and trader-pelosi (US filings tools, nothing to do with session timing). I left them alone.
