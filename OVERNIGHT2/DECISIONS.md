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
