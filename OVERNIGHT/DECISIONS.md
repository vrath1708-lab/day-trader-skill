# Decisions made without the user

Each entry: the choice, the safer alternative considered, and why.

1. **SESSION_HANDOFF.txt stays where it is and is git-ignored; the repo test skips git-ignored root entries.**
   Moving or copying it was the other option. Copying a personal note into OVERNIGHT/ would put it in a commit;
   moving it changes the user's file layout. Ignoring keeps the file untouched and never committed, and the test
   still checks every committed root entry exactly. The `trader/` data folder is covered the same way.

2. **No 2027 holidays were added.** No official 2027 list exists offline. The existing fail-closed refusal was kept as
   the guard (stricter than any new switch would be), with a clearer message and a 31-day advance warning.
