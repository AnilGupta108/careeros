# Design system direction

**Status:** Implemented in the vanilla-JS UI (`src/careeros/static/`), 2026-12-27. Visually checked only on login, `#home`, `#hunt`, `#mail` and `#cloud` with throwaway test data at 1440 / 1024 / 768 px in light and dark themes. Other pages inherit the theme but were not visually checked. No automated visual-regression or accessibility audit has been run.

## Principles (original brief, still applies)

- Professional, accessible enterprise operations UI with restrained color, typography, spacing, and motion.
- Light and dark themes; keyboard-first navigation, visible focus, semantic controls, and WCAG-oriented contrast.
- Shared page templates and design tokens; responsive layouts without sacrificing dense data readability.
- All screens need real loading, empty, partial-failure, error, and success states.
- Tables require server-side pagination/filtering/sorting for large datasets; virtualization only where measurements justify it.
- Charts must come from persisted, permission-scoped data and disclose empty/unavailable states; no fabricated sample statistics in production.
- Destructive and external actions require clear confirmation and outcome reporting.
- Avoid decorative controls, unsupported claims, and animations that impair ordinary hardware.

The implemented system is described below.

## Files

- `app.css` — fonts, tokens, base, layout, components, page styles, motion/a11y, responsive (sections 0–7 in the file header).
- `app.mail-cloud.css` — Email and Cloud page styles (`mc-*` classes aliased to the main tokens).
- `core.js` — DOM helper `h()` (untrusted text inserted only as text nodes), icons, theme contract (`setTheme`).
- `pages.js` — shell, navigation, command palette, most pages; `page_*.js` — Outreach, Enrich, Copilot/Status, Cloud.

## Tokens (`:root`, overridden by `[data-theme=dark]`)

- Surfaces: `--canvas`, `--surface`, `--surface-2`, `--surface-3`; hairlines `--hairline`/`--hairline-strong` (legacy aliases `--bg`, `--panel`, `--line` kept).
- Text: `--text`, `--text2`, `--mute`, `--faint` (zinc scale).
- Accent: cobalt-indigo `--accent` (`#3e47c9` in light), used sparingly; `--brand*` aliases.
- Semantic: `--good`, `--warn`, `--bad`, `--info`, each with a `-soft` background.
- Depth: `--shadow-xs` … `--shadow-lg`, `--highlight`, focus `--ring`, `--scrim`.
- Shape/spacing: radii 8/10/12 px; spacing `--s1`…`--s6` (4–24 px); sidebar `--side` 240 px; `--container` 1360 px.
- Motion: `--dur` 150 ms, `--ease` `cubic-bezier(0.16,1,0.3,1)`.

## Typography

- `--font`: `"Geist"`, then Inter / Segoe UI Variable / system-ui. `--mono`: `"Geist Mono"`, then JetBrains Mono / Cascadia Code / Consolas.
- Geist and Geist Mono are bundled as variable WOFF2 (weights 100–900, latin + latin-ext, 79,824 bytes total, SIL OFL 1.1) in `src/careeros/static/fonts/` with `font-display: swap`; the main sans file is preloaded in `index.html`. No CDN at runtime. Provenance and hashes: `src/careeros/static/fonts/README.md`.
- Mono with tabular figures for numbers (KPIs, counts, timestamps, keys).

## Themes

- Light (default) and dark via `<html data-theme>`, persisted in `localStorage["theme"]`; every toggle (`data-theme-toggle`) stays in sync and exposes `aria-pressed`.
- The first visit does not follow the OS `prefers-color-scheme`; it is light until toggled.
- `prefers-contrast: more` strengthens hairlines and muted text.

## Motion

- Short fades/rises (about 150 ms) for pages, drawers, popovers and toasts; pulses on live indicators.
- `prefers-reduced-motion: reduce` collapses animation/transition durations and disables the button sheen.

## Accessibility

- Visible `:focus-visible` outlines; skip link.
- Command palette: modal dialog (`role=dialog`, `aria-modal`) with arrow keys, Ctrl+Home/End, Enter and Esc; opened with `Ctrl K` / `⌘K` or the search button.
- Health dots and status pills carry text labels (`aria-label` or visible text); colour is not the only signal.
- `aria-live` on Email/Cloud hints and status areas; print styles hide the app chrome.
- Not done: toasts are not in an `aria-live` region (not announced by screen readers); no screen-reader walkthrough, automated axe/Lighthouse audit, or measured WCAG contrast.

## Components

App shell (sidebar nav with badges, top bar with live-sync pill, search, theme toggle, user menu), page header, cards, KPI tiles with deltas, tables, chips/tags, pills, buttons (primary, sheen, icon, small), prefixed inputs, switches, segmented controls, tabs, drawers, confirm dialog, toasts, empty states, score rings, progress bars, steppers, monogram avatars, keyboard hints (`.kbd`), tooltips, disclosure panels.

Pages built on it: login, Command Center (`#home`), Job Hunt (`#hunt`), Email (`#mail`: connect panel and mailbox), Cloud (`#cloud`: provider cards, health dots, cost summaries, Supabase sign-in panel).

## Responsive

Breakpoints at 1280, 1100, 1024, 768 and 480 px (plus 1180 and 900 px in `app.mail-cloud.css`). Hover-only row actions become always visible on touch devices (`hover: none`).

## Known gaps

- Pages other than login, `#home`, `#hunt`, `#mail` and `#cloud` were restyled by the shared theme only and not visually checked.
- Connected-mailbox states (real message list/reader) not visually checked.
- Changing the URL hash in the address bar, or browser back/forward, does not switch pages until reload (see [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)).
- No italic font files bundled (browsers synthesise italics); non-latin scripts fall back to system fonts.
- Dark mode does not follow the OS preference on first visit.
