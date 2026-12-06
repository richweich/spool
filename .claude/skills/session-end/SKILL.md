---
name: session-end
description: Wrap up a PayGuard work session. Use when the user says they're done for the day, "let's wrap up", or "end session".
---

Wrap up the session. Light mode (ADR-0009): about ten minutes.

1. Make sure the work is in a safe state: tests pass or the failure is written down, changes are
   committed on a branch, nothing billable is running in AWS (check, don't assume).
2. Update `docs/ROADMAP.md`: tick finished boxes, add tasks we discovered.
3. Update `docs/LEARNING.md` only when there is something to log: a drill we ran (what we broke,
   what we expected, what happened, what caught it), or a good interview question from today
   (two-line model answer). No explain-it-back questions until the M0 catch-up review.
4. Rewrite `docs/STATUS.md` (keep it under about 40 lines): current phase, what changed, the exact
   next step, half-done work, my open `(you)` tasks, blockers, and the review queue (topics to
   cover at the M0 catch-up review; add anything I skipped or hand-waved today).
5. If we made a real decision today and there's no ADR for it, write one.
6. Open the wrap-up PR, wait for CI, and finish with one line: what I should do or read before
   next session, if anything.
