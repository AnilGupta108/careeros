# Resume Studio

CareerOS → Profile → **Resume Studio**. Builds a resume for a specific job (or a general one) from the user's **verified**
facts only, checks it the way an applicant tracking system (ATS) would, and shows the exact PDF a recruiter's system reads.
Every change, including one-click suggestions, is re-validated against the facts before it is saved.

## Ground rules

- **No invented claims.** Every line cites fact ids. A skill or number that is not in a verified fact is refused (HTTP 422).
  Gaps (posting keywords the user has no fact for) are reported, never filled. "Add as a fact to verify" creates a
  *proposed* fact that must be verified in Profile & facts before it can appear.
- **The score is an approximation.** No ATS vendor publishes its ranking. The studio's score is explainable and
  reproducible; it reaches 90+ only when verified facts really cover the posting.
- **The PDF is the source of truth.** Keyword and parse checks run on text re-extracted from the rendered PDF and DOCX,
  not on the editor's data.
- **Nothing is sent from here.** Submitting applications still goes through Approvals.

## Features

| # | Feature | Plan |
|---|---|---|
| 1 | Auto-build from verified facts, ranked by posting keywords (skills, experience bullets, projects, education) | all |
| 2 | ATS match score with seven weighted components and bands | all |
| 3 | Keyword chips: found in parsed PDF / missing required / missing nice-to-have | all |
| 4 | Suggestions with predicted impact: lead skills with posting keywords, add a verified skill or experience line that covers a keyword, mirror the job title in the summary, action-verb openers, remove first-person pronouns, reorder bullets, remove duplicates, add missing verified contacts or education, trim or switch to Compact to fit one page; wording issues such as clichés are flagged for manual editing | all (free sees 3) |
| 5 | **Apply** one suggestion in one click; the resume is rewritten, re-validated, re-scored and saved as a new version | all |
| 6 | **Apply selected / Apply all safe** in one go | Pro+ |
| 7 | "Last change" diff with score before → after and **Undo** | all |
| 8 | PDF preview in the page (same-origin iframe); phones get *Open PDF* plus an HTML replica | all |
| 9 | **Recruiter view**: plain text a parser extracts from the PDF, the fields it fills (name, email, phone, LinkedIn, GitHub), detected sections and dates, keyword counts | all |
| 10 | Keyword heatmap over the extracted text | Premium |
| 11 | Recruiter checks: one page, contacts, action verbs, pronouns, bullet length, clichés, duplicates, date format, keyword stuffing, numbers in bullets | all |
| 12 | Manual editor: summary, reorder/add/remove skills (verified only), edit/move/remove/add bullets, include or exclude sections; refused edits show the exact problem | all (daily limit) |
| 13 | Version history with score sparkline and restore | all |
| 14 | Compare any two versions | Premium |
| 15 | Six single-column, text-based templates; switch template without rebuilding | see below |
| 16 | Downloads: PDF, Word, TXT named `Name_Company`, and a zip with the parsed text | all |
| 17 | Evidence-checked cover letter PDF | Premium |
| 18 | Optional AI polish (kept only if it still validates and keeps every keyword) | Pro+ (needs an AI provider) |
| 19 | Bulk build for top unbuilt matches | Pro (5) / Premium (25) |
| 20 | All resumes: search, preview, download, duplicate, delete | all |
| 21 | Score any resume: paste text, score against a job or structure only | all |
| 22 | Keyboard: P PDF, L page, R recruiter, E edit, V versions, A apply first suggestion | all |
| 23 | **Fix everything → 90+**: applies every safe suggestion in repeated rounds (never lowers the score), shows now / the verified ceiling after safe fixes / conditional score if missing skills are confirmed, and lets you tick missing posting skills you really have. Ticked skills need an attestation and are saved as verified facts with `resume-studio-confirmation` evidence under your name; unticked gaps are never added. One new version, undoable. | Pro+ |

## Templates

| Template | Tier | Notes |
|---|---|---|
| Jake's Resume | Free | Layout idea from Jake Gutierrez's Overleaf template (MIT). Reimplemented; no source copied. |
| Classic | Free | Conservative serif, summary first. |
| Modern | Pro | Sans-serif, cobalt headings. |
| Compact | Pro | Tighter margins and type for one-page fit. |
| Mono Engineer | Premium | Single-column take on the Deedy look (Apache-2.0); two columns avoided for ATS safety. |
| Executive | Premium | Summary-led serif for senior roles. |

All templates are single column, use standard fonts, real text (no images or layout tables) and plain section headings,
so parsers read them in order.

## Plans

Plans are enforced on the server per user per day. **There is no billing**: an administrator assigns plans with the
*Plans* button (or `PUT /api/studio/plan`). Admins default to Premium; others default to `CAREEROS_DEFAULT_PLAN` or Free.

| | Free | Pro | Premium |
|---|---|---|---|
| Builds per day | 3 | 25 | 200 |
| Edits and applies per day | 10 | 200 | 1000 |
| Templates | 2 | 4 | 6 |
| Suggestions shown | 3 safe suggestions plus all gaps | all | all |
| Multi-apply, AI polish, bulk build | – | yes | yes |
| Compare versions, keyword heatmap, cover letter PDF | – | – | yes |

Locked features return 402; daily limits return 429.

## ATS score (approximation)

| Component | Weight | Measures |
|---|---|---|
| Keyword match | 36% | Required (1.0) and nice-to-have (0.5) posting terms found in the text re-extracted from the PDF |
| Skills coverage | 13% | Required terms present in the Skills section |
| Job title match | 13% | Title in summary (100), in a role title (75), or partial word overlap |
| Sections | 13% | Contact, summary, skills, experience, education |
| Dates | 5% | Experience entries with dates |
| Parse integrity | 10% | PDF and DOCX round-trip keep headings, contacts and keywords |
| Content depth | 10% | Words in the parsed resume text, up to 360 words |

Components that cannot be scored are left out of the denominator. Bands: ≥90 excellent, ≥75 good, ≥60 fair. Safe-fix estimates use the full score, including PDF/DOCX parse integrity and content depth. Fix everything reports a **verified ceiling** after safe fixes using current verified facts. Missing skills have separate **conditional** projections; they remain gaps and are never added unless the user explicitly confirms them with the required attestation.

## API

| Method & path | Purpose |
|---|---|
| `GET /api/studio/plan`, `PUT /api/studio/plan` (admin), `GET /api/studio/plans` (admin) | Plan, limits and usage; assign a plan; list users' plans |
| `GET /api/studio/templates`, `GET /api/studio/templates/{id}/sample.pdf` | Templates with lock state; sample PDF |
| `GET /api/studio/jobs?q=` | Open jobs to target |
| `POST /api/studio/build` `{job_id, template, ai_polish}`, `POST /api/studio/bulk` | Build one; bulk build |
| `GET /api/studio/builds?q=`, `GET/PUT/DELETE /api/studio/builds/{id}` | List; detail; manual edit; delete |
| `POST /api/studio/builds/{id}/apply` `{suggestion_ids}` | Apply suggestions |
| `GET /api/studio/builds/{id}/optimize`, `POST …/optimize` `{confirm_skills, attest}` | Preview / run one-click optimise (Pro+; skills need `attest: true`) |
| `POST /api/studio/builds/{id}/score`, `/duplicate`, `/revert/{v}` | Re-score; duplicate; restore a version |
| `GET /api/studio/builds/{id}/versions`, `/compare?a=&b=`, `/recruiter-view` | History; diff; parsed view |
| `GET /api/studio/builds/{id}/file/{pdf\|docx\|txt}?inline=1&template=` | Download or preview (inline PDFs may be framed by the app itself only) |
| `GET /api/studio/builds/{id}/bundle.zip`, `/cover.pdf` | Zip of all files; cover letter |
| `POST /api/studio/score-text`, `POST /api/studio/facts/propose` | Score pasted text; propose a gap as an unverified fact |

## Code

| File | Role |
|---|---|
| `src/careeros/resume_render.py` | Templates, layout model, PDF (reportlab), DOCX, text, PDF text extraction, file names |
| `src/careeros/ats.py` | Score, recruiter checks, parser view |
| `src/careeros/studio.py` | Build, suggestions, apply, edit, versions, plans, files |
| `src/careeros/api/ext_studio.py` | HTTP routes |
| `src/careeros/static/page_studio.js` | UI |
| `tests/test_studio.py` | Truthfulness, apply/revert, 422 on invented claims, PDF parsing for every template, DOCX/zip, plans, framing headers |

## Known limits

- Built-in PDF fonts cover Western European text only; other scripts render as "?" until a TTF font is embedded.
- Scanned (image-only) resumes need OCR, which is not implemented.
- Some phone browsers cannot show a PDF inside a page; the studio offers *Open PDF* and an HTML replica there.
- Keyword extraction uses the built-in skill vocabulary plus cached AI analysis; uncommon phrases may be missed.
