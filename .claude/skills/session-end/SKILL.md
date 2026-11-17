---
name: session-end
description: Wrap up a PayGuard work session. Use when the user says they're done for the day, "let's wrap up", or "end session".
---

Wrap up the session.

1. Make sure the work is in a safe state: tests pass or the failure is written down, changes are
   committed on a branch, nothing billable is running in AWS (check, don't assume).
2. Update `docs/ROADMAP.md`: tick finished boxes, add tasks we discovered.
3. Ask me two or three "explain it back" questions about what we built today, one at a time. Mix
   "why" questions with "what would happen if" questions. Be honest about weak answers.
4. Update `docs/LEARNING.md`:
   - tick concepts I explained well;
   - add any good question from today to the interview bank with a two-line model answer;
   - log any drill we ran (what we broke, what we expected, what happened, what caught it).
5. Rewrite `docs/STATUS.md` (keep it under about 40 lines): current phase, what changed, the exact
   next step, half-done work, my open `(you)` tasks, blockers, and a review queue holding anything
   I answered poorly in step 3.
6. If we made a real decision today and there's no ADR for it, write one.
7. Finish with one line: what I should do or read before next session, if anything.
