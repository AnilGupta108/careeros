# Bundled fonts

Served locally from `/static/fonts/`; no font is fetched from a CDN at runtime. The `@font-face` rules are at the top of `../app.css`.

| Family (CSS name) | Files | Package / version | Licence |
|---|---|---|---|
| `Geist` | `geist-latin-wght-normal.woff2` (28,384 B), `geist-latin-ext-wght-normal.woff2` (15,676 B) | `@fontsource-variable/geist` 6.0.0 | SIL OFL 1.1 — `LICENSE-Geist.txt` |
| `Geist Mono` | `geist-mono-latin-wght-normal.woff2` (22,152 B), `geist-mono-latin-ext-wght-normal.woff2` (13,612 B) | `@fontsource-variable/geist-mono` 6.0.0 | SIL OFL 1.1 — `LICENSE-GeistMono.txt` |

- Variable weight axis 100–900, upright only (no italic files bundled; browsers synthesise italics).
- Subsets: latin and latin-ext only. Cyrillic, Vietnamese and other glyphs fall back to the next font in the `--font`/`--mono` stacks.
- Upstream: Geist Project Authors, <https://github.com/vercel/geist-font>.
- Downloaded 2026-12-27 with curl from jsDelivr, e.g. `https://cdn.jsdelivr.net/npm/@fontsource-variable/geist@6.0.0/files/geist-latin-wght-normal.woff2` and `https://cdn.jsdelivr.net/npm/@fontsource-variable/geist@6.0.0/LICENSE` (same paths under `geist-mono@6.0.0`).
- SHA-256:
  - `geist-latin-wght-normal.woff2` `D1BE403247B5EE7CB136B88A600508B6A6F5FFD8076C26D34547624FB16818EE`
  - `geist-latin-ext-wght-normal.woff2` `E97E0DB85896722435B3691A5947A0F8E9699B103A1C62FD007D8B991F7DCB89`
  - `geist-mono-latin-wght-normal.woff2` `C78BB3035AB0693EBBA08F31D5EB6C98AFD7AEDC587A8D5D46F2D9D6E5D80C9C`
  - `geist-mono-latin-ext-wght-normal.woff2` `88E9892B7B8BA6FDF650DC2C25E21A76F410887EA9AAFDFD711F83E920FE5BA0`

The OFL permits bundling and redistribution with software; the licence files must stay alongside the fonts. The fonts must not be sold on their own.
