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
