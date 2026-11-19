# Spool brand

Spool is a gift shop for long-distance couples. The mark is a spool whose thread unwinds into a
heart: one thread, two places.

![Logo, button and favicon on light and dark backgrounds](preview.png)

## Name check (2026-11-19)
Fine for a portfolio demo that never trades (the store shows a "demo store" banner).
- Web: no gift shop or long-distance brand called Spool. Unrelated apps use the name (a
  2011 read-later app, a music video editor, 3D-printing filament trackers).
- USPTO (via trademark aggregators): no live plain "SPOOL" mark for retail (Class 35). Closest is
  **KNOT + SPOOL** (Reg. 7618667, live, Class 35 home decor retail). A real launch would need a
  proper clearance search on USPTO TSDR; for a demo it doesn't matter.
- GitHub: the repo is `richweich/spool`; no conflict for a personal repo.

## Assets
| File | Use |
|---|---|
| `mark.svg` | Logo mark, 24 px and up. Pair with the wordmark. |
| `favicon.svg` | Simplified mark for 16-32 px (favicon, tab icon). |

Copied into `apps/web/public/` when the frontend exists; this folder stays the source.

Wordmark: "spool", lowercase, **Fraunces 600**, letter-spacing -0.01em, ink color. Mark height
about 1.5x the wordmark's cap height, gap 0.25x the mark height. Set in code with `next/font`,
not as an image.

## Colors
Coral is for the mark and illustrations only: white text on it fails WCAG AA (3.75:1).
Interactive elements use **Thread** (light) or **Thread light** (dark).

| Token | Light | Dark | Use | Contrast |
|---|---|---|---|---|
| `background` | `#FBF6EF` cream | `#1E1A19` | Page | |
| `foreground` | `#2B2523` ink | `#F3EDE6` | Body text | 14.0 / 14.9 |
| `muted` | `#6B5F59` | `#A89C94` | Secondary text | 5.7 on cream |
| `primary` | `#B53D2B` Thread | `#EE7A65` Thread light | Buttons, links | white on it 5.7 / dark text on it 6.3 |
| `coral` | `#E2553F` | `#E2553F` | Logo, illustrations only | 3.5 on cream: not for text |
| `walnut` | `#A0704A` | `#A0704A` | Logo flanges, accents | 4.0 on cream: not for body text |

## Type
- Display / headings: Fraunces (Google Fonts, variable, weight 600).
- UI and body: Inter (400, 600).

## Voice
Warm, short, never cheesy. "For the miles in between." Not "Love knows no distance!!"
