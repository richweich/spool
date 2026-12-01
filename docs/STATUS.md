# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S1 - Store skeleton (5 of 12 items done; auth: PRs 1, 2, 3a, 3b, 4a merged, 4b left)
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last sessions (2026-11-29 and 2026-12-01; 11-29 had no wrap-up)
- #21 auth 3b: device cookie `spool_device` (set on any `/api/*` response, row only on
  signup/login), `devices`, `login_events` (kind, success, internal failure_reason, user_id,
  `email_hmac` keyed by new required `STORE_API_IDENTIFIER_HMAC_KEY`, device, INET ip,
  event_time), device + ip on `sessions`; 429s not recorded. Injected `Clock` (ADR-0006): data
  times from the Clock, session expiry on DB `now()`.
- #22 auth 4a: Vitest 5.1.2 + happy-dom in `apps/web`, runs in `make web-check`; 6 CSRF client
  tests. happy-dom because Node's `Request` can't parse `/api/...` and jsdom has no fetch.

## Next up
- Auth PR 4b: signup/login pages, header "signed in as", component tests, check in the browser.
- Then: 422 errors in the store format; catalog; my `orders` migration.

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- S1: `orders` table migration and SQLAlchemy model, by hand (after auth; needs `users`).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Notebooks only for EDA; everything a later step depends on lives in the package with tests.

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).
- `web` image CI build took 6m23s on #22 (35s before): on the roadmap to investigate.

## Review queue
- No readiness probe during a rolling deploy: what breaks? (12-01 I answered with liveness
  details. Answer: traffic before the app is up, and a broken version replaces every pod.)
- Test isolation, concretely: which two things force re-importing the API client per test?
  (12-01 too abstract: name `fetch` captured at `createClient`, and the module's token cache.)
- Rewrite baked at build time: what concretely breaks? (`localhost` = the web container itself;
  one build per environment, so the tested image isn't the deployed one.)
- Habit: I skipped every prediction on 12-01 (three). Next session starts with one, no skipping.
- Habit: I keep skipping the "what if we didn't have it?" half. Answer it every time.
