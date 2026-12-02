# ADR-0007: CI builds arm64 images only on main, not on pull requests

- **Status:** Accepted
- **Date:** 2026-12-01
- **Phase:** S1 - Skeleton

## Context
Every image must build for amd64 (CI, AWS) and arm64 (the Mac we develop on). The `images` job
built both on every pull request. GitHub's standard runners are amd64, so the arm64 build ran
under QEMU emulation. Measured on #27 (only web code changed, dependency layers cached):
`pnpm build` took 25 s for amd64 and 127 s for arm64, so the web image job took about 4 minutes,
and about 5 minutes when the cache missed. Every web pull request waited for it.

## Decision
- Pull requests build **amd64 only**. QEMU isn't even set up.
- Pushes to `main` build **both**, as before.
- arm64 is also built natively by every local `make up` on the Mac.

## Alternatives considered
- **Keep both on every PR:** catches an arm64-only break before merge, for about 2.5 minutes on
  every web PR. Rejected: the same break shows up locally on the next `make up`.
- **Native arm64 runners:** the cleanest fix, but GitHub's free arm64 runners are for public
  repositories, and this one is private.
- **Cross-build** (`FROM --platform=$BUILDPLATFORM`: run `next build` natively, copy its output
  into each architecture's runtime image): fast, and both architectures stay checked on PRs. But
  native modules (`sharp`, which next/image uses for product photos) would be built for the build
  machine and break at runtime in the other architecture's image. That's fixable but subtle, and
  the failure would only show at runtime. Worth revisiting if we deploy to arm64 servers
  (Graviton).

## Consequences
- An arm64-only break (say, a dependency without an arm64 build) gets past PR CI. It is caught
  on the next local `make up`, or at the latest by the build on `main` right after the merge.
  Nothing deploys arm64 today, so the worst case is a red `main` and a fix-up PR.
- Web PRs wait about 1.5 minutes for images instead of 4 to 5.
- If arm64 becomes a deploy target, revisit: cross-build, or arm64 runners if the repo goes
  public.
