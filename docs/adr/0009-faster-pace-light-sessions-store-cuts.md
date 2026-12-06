# ADR-0009: Faster pace: light sessions, store scope cuts, exit questions deferred to M0

- **Status:** Accepted
- **Date:** 2026-12-06
- **Phase:** S2 - Cart and checkout

## Context
At 3-5 hours a week the roadmap estimated 42-54 more weeks to M3 and about 10.5 months from the
start to M2 (resume-ready). I want to get there sooner. The levers, with their costs:

| Lever | Saves | Costs |
|---|---|---|
| More hours per week | The most | My time; not decided here |
| Cut store features that add no fraud signal | 4-6 weeks | A less complete shop |
| Claude takes the store `(you)` tasks | 2-3 weeks | Shallower understanding of those parts |
| Lighter session start and end (about 25 → 10 min) | About 1 week | Less repetition between sessions often a week apart |
| Skip exit questions and review | A lot | The ability to defend the system, which is the project's goal |

## Decision
1. **Cut store scope** to what the fraud story needs. Deferred until after M2: `/buy-now`, the
   order tracking page and shipped/delivered emails, split pairs, voice messages, admin pages
   beyond the review queue and decision page, and Phase S8. The 3DS path is tested by the order
   state-machine tests instead of Playwright. The list lives in `docs/ROADMAP.md`.
2. **Light sessions.** Start: repo check, three-line recap, task proposal. End: safe state,
   roadmap, STATUS, LEARNING only for drills and interview questions, ADR if needed, wrap-up PR.
3. **Exit questions and review are deferred, not dropped.** They stay unchecked in
   `docs/LEARNING.md`. One catch-up review at M0 (end of S7, before Phase 1) covers every unchecked
   exit question and the STATUS review queue.
4. Store `(you)` and by-hand tasks stay mine (the lever was offered, not chosen).

## Alternatives
- **Only add hours.** Keeps everything but depends on time I may not have.
- **Drop exit questions for good.** Fastest, but a system I can't explain fails the goal in
  CLAUDE.md. Claude advised against even deferring; deferring to M0 caps the risk.
- **Keep the full store.** A more impressive shop, but for ML roles the fraud system is the
  story, and the cut features add no fraud patterns.

## Consequences
- Milestone estimates move: M0 about 4.5 months, M2 about 9.5 months from the start.
- Knowledge gaps from S1-S7 surface at the M0 review instead of along the way; the review may take
  one or two sessions, and gaps found there come back with less context than when they happened.
- The store looks like a focused demo shop, which fits "the store exists to generate fraud
  traffic".
- Revisit at M0: if the catch-up review goes badly, bring back one review question per session.
