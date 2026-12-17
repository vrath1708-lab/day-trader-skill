# Decisions made without you

Each one picks the safer option; tell me if you want it the other way.

1. **Merge rehearsal on a scratch branch only.** Made
   `scratch-merge-rehearsal` from `main`, merged, compared and deleted it.
   `main` was never checked out with changes and is still 20026a7.
2. **No 2027 holiday dates added.** None were available offline; the prompt
   and your earlier instruction both say never to guess. Added a validator
   and a template instead.
3. **Weekend rule applies to trading holidays only.** The 2026 settlement
   list includes Sundays (for example Mahashivratri, 15 Feb 2026), which is
   correct for bank and clearing holidays.
4. **Slippage 7 bps a side by default**, as the prompt asked. It lowers the
   share counts sizing allows on tight stops (one test: 9 shares became 8)
   and leaves more opening-range breakouts out for costs. Your own
   `trader/config.json` can still override it.
5. **Exchange rate Rs 306.99 per crore** taken from your prompt; I could not
   check it against the NSE circular offline. `check_rates` flags a config
   more than 5 % away, so an old Rs 307 or Rs 322 entry is quiet or flagged
   accordingly; it never rewrites your value.
6. **Fee-arithmetic tests pin slippage to 0** so they keep checking the tax
   arithmetic alone; separate tests check the 7 bps default.
7. **No Angel One login code.** The provider needs a JWT you obtain yourself
   (SmartAPI's login takes your PIN and TOTP; the rules say never to handle
   those). Set ANGELONE_API_KEY and ANGELONE_JWT_TOKEN. Cost: you log in
   outside the tool each day.
8. **Environment variables only, no .env reading.** The prompt allowed "env
   or .env by name"; I picked the narrower option so the tool never opens a
   .env file.
9. **Hourly candles in 30-day windows.** ONE_HOUR's per-request limit was
   not readable in any source; 30 days is the smallest documented limit, so
   it cannot exceed whatever the real one is.
10. **Timestamps must carry an offset.** The candle timestamp format is not
    documented; an offset-free timestamp stops the fetch instead of being
    read as IST.
11. **Placeholder client headers.** The SDK sends local IP, public IP and
    MAC headers; I send 127.0.0.1 and 00:00:00:00:00:00 rather than this
    machine's details. If Angel One rejects that, the first live test will
    show it (see the checklist in the morning report).
12. **NSE equities only.** No index or BSE token mapping is verified, so
    both are refused with a message; use Yahoo for NIFTY charts.
13. **The scanner has no per-symbol fallback.** A broker failure is listed
    as failed instead of quietly switching that one symbol to Yahoo, so a
    scan is never a mix. Entry, exit, swing and the Time Machine honour
    data_fallback per symbol, with a FALLBACK line each time.
14. **COST-DOMINATED is a label, not a block.** The prompt said "mark ...
    skip" and "do not change my risk limits", so sizing still writes the
    order and the risk check is unchanged; the label is printed above the
    order. The threshold reuses the existing `max_cost_share` (0.10).
15. **morning/evening live in scripts/daily.py**, not a new skill folder,
    so the 14-skill layout stays as it is. "Record the day's paper trades"
    means listing what the paper tool already recorded and failing loudly
    on any position still open; it never closes a position for you, since
    that would invent an exit price.
16. **A missing opening-range bar means no breakout level.** Entry used to
    build the range from the bars it had. Now it reports no-data instead of
    guessing; you can still plan from a level you give it.
17. **Frozen-price threshold: 3 bars in a row** with open = high = low =
    close. NSE circuit bands are not in the data, so this is a warning, not
    a stop.
