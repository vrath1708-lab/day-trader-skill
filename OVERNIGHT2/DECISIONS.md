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
