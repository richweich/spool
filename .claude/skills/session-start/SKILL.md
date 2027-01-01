---
name: session-start
description: Start a PayGuard work session. Use at the beginning of a session, or when the user says "let's start", "where were we", or "what's next".
---

Start the session. Light mode (ADR-0009): about five minutes, a few lines of text.

1. `docs/STATUS.md` is already loaded. Open `docs/ROADMAP.md` at the current phase and run
   `git status` and `git log --oneline -5`. If they disagree with STATUS, say so first.
2. Recap in three lines: current phase, what was finished last time, anything half-done.
3. Propose the plan: the next tasks in roadmap order, plus a short concept briefing first if the
   phase's briefing hasn't been given yet. Don't ask how much time I have: we work until I say
   "session end". If a task is in a "first one by hand" area or is a `(you)` task, say that I'm
   driving.
4. Wait for my OK before changing files. After that, keep going task after task (stop only for a
   design decision, a `(you)` task, a drill prediction or "session end").

No review or exit questions until the M0 catch-up review (ADR-0009).
