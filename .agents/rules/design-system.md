---
trigger: glob
globs: "**/*.astro, **/*.css"
---

# Design System Rules (HPRCA / UX4G / NIC S3WaaS Institutional Style)

## Visual Aesthetic
- **Reference:** Clean, structured Indian government portal layout (`hprca.hp.gov.in` / UX4G / NIC S3WaaS pattern).
- **Unofficial Independence:** Keep the unofficial guide disclaimer persistent on every page. Never use national emblems, Ashoka Chakra, ministry logos, or tricolor branding.
- **Geometry:** Sharp, structured rectangular containers with a consistent `4px` border radius and `1px solid var(--border-subtle)` borders. No heavy drop shadows, oversized pill cards, glassmorphism, or decorative gradients.
- **Density:** High information density with disciplined whitespace — tabular alignment for dates, advertisement numbers, vacancy counts, fees, and age limits.

## Color Tokens
- `--bg-page: #f3f5f8` (Cool institutional gray page background)
- `--bg-surface: #ffffff` (Crisp white card and table surface)
- `--bg-surface-muted: #eef2f6` (Subtle table zebra / header tint)
- `--brand-navy: #0d3b66` (Primary navbar, section headers, table headers, primary links)
- `--brand-navy-dark: #082642` (Top accessibility utility bar, footer, hover states)
- `--accent-saffron: #d96b14` (Active nav `3px` bottom border, subtle accent bars)
- `--status-open: #15803d` (Active application / New badge — white text, WCAG AA >= 4.5:1)
- `--status-closing: #b45309` (Closing within 7 days badge — white text, WCAG AA >= 4.5:1)
- `--status-upcoming: #0d3b66` (Upcoming cycle badge — white text)
- `--status-closed: #b91c1c` (Closed cycle badge — white text)
- `--status-result: #1d4ed8` (Result out badge — white text)
- `--text-primary: #0f172a` (Body text — >15:1 contrast on white)
- `--text-muted: #475569` (Secondary metadata, advt numbers, file sizes — >7:1 contrast on white)
- `--border-subtle: #cbd5e1` (1px hairline institutional border)

## Typography
- **Font Stack:** `'Noto Sans', 'Noto Sans Devanagari', system-ui, -apple-system, sans-serif` (used for both headings and body).
- **Tabular Numbers:** Apply `font-variant-numeric: tabular-nums` to all dates, advertisement numbers, vacancy counts, and fee tables.
- **Contrast:** Enforce WCAG AA (`>= 4.5:1`) for all text, links, and status badges.

## Component Rules
- **Top Accessibility Strip:** Deep navy (`#082642`) utility bar with `Skip to Main Content` anchor, font-size switcher (`A-`, `A`, `A+`), language switcher (`EN` / `हिं`), and verified `.gov.in` / `.nic.in` source indicator badge.
- **Official Masthead:** Clean white header featuring a non-state geometric portal emblem, bold `Sarkari Saaf` wordmark, and tagline.
- **Primary Navbar:** Full-width `#0d3b66` horizontal navigation (`Home`, `Latest Jobs`, `Admit Cards`, `Results`, `Answer Keys`, `Syllabus`) with a `3px solid #d96b14` bottom border on the active route.
- **Split Homepage Grid:** Desktop `2:1` ratio (`2fr 1fr`), stacked on mobile:
  - Left column: **Latest Notifications Board** with structured rows (`Advt No.`, `Job Title`, `Post Count`, `Last Date`, and clean `New` / `Closing Soon` badges).
  - Right column: **Candidate Corner** with stacked quick-action cards (`Apply Online / OTR`, `Download Admit Card`, `Check Results`, `Exam Calendar`) featuring left accent borders.
- **Institutional Footer:** Dark navy (`#082642`) footer with quick directory links, source verification disclaimer, unofficial notice, and last-updated IST timestamp.

## Strict Exclusions
- No ad clutter, gradients, glassmorphism, floating chat widgets, hero illustrations, blinking text, or `<marquee>` tickers.
- Keep Astro static-first with semantic HTML and minimal vanilla TypeScript islands (no UI frameworks or unnecessary JS animations).
