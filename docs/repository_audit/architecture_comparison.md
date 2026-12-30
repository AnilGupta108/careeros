# Architecture comparison

**Status:** Preliminary structural comparison from repository metadata/root listings only.

| Pattern observed | Candidates (examples) | Potential value | Constraints / open questions |
|---|---|---|---|
| Python backend + JS/TS frontend | JobNavigator, JobPilot, AutoApply, Simply Apply | Aligns with FastAPI + browser/document ecosystem | Verify dependency weight, API boundaries, test quality, Windows setup |
| TypeScript full-stack/monorepo | applypack, jobsync, dossier, OSApplyTrack | Shared contracts and UI/API packaging | May increase Node runtime footprint; inspect persistence and worker model |
| Python scraping/adapters | ats-scrapers, JobForager, JobSpy | Potential source-specific discovery knowledge | Verify source terms, coverage, stability, and returned-data provenance |
| Focused resume/communication tools | Resume-Matcher, email triage projects | Reusable concepts or isolated adapter ideas | Different licenses/data models; avoid feature duplication and candidate-data leakage |
| Browser frameworks | Playwright, Stagehand, browser-use, browser-harness | Deterministic foundation plus optional higher-level tools | Human takeover, third-party policy, runtime footprint, license/version checks |
| Workflow/model frameworks | LangGraph, LiteLLM | Possible resumability and provider abstraction | Do not add until the lightweight internal workflow needs are proven |

## Provisional recommendation

Use the simplest modular monolith consistent with the requirements: typed UI, FastAPI domain/API, SQLite initially, durable single-worker queue, and explicit adapter contracts. Keep Playwright behind a feature boundary. Treat LangGraph/LiteLLM as optional until source review and a measured use case justify them.

This recommendation is not final: no candidate implementation or complete dependency graph was examined.
