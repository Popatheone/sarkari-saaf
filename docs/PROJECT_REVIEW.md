# Sarkari Saaf — Complete Project Review

**Review date:** 24 Dec 2026  
**Review scope:** Astro website, content/schema, HP source scraper, Python parser rewrite, review/export paths, tests, deployment automation, and current local setup.

## Executive assessment

The website builds and its existing automated tests pass. The current published content is very small and both application windows have ended. The parser is **not ready to rely on yet**: the current Python implementation is a cloud-backed rewrite that conflicts with the earlier parser requirements, its default source registry is missing, its extraction records have no per-field evidence, and its runtime dependencies are not installed in this environment.

There are currently three separate data paths:

1. `scripts/parse-hp-sources.mjs` reads `data/sources/hp-sources.yaml` and writes candidate YAML into `data/drafts/hp/`.
2. `parser/` reads its own `parser/config.yaml` and expects a `parser/sources.yaml` file for online fetching; it stores review items in SQLite.
3. `scripts/promote-drafts.mjs` promotes files from `parser/drafts/`, while the Python CLI has its own `parse export` command that writes to `src/content/jobs/`.

These paths do not currently form one reliable scrape → parse → review → publish workflow.

## Checks run

| Check | Result |
|---|---|
| `npm run validate` (also run by the build) | Passed: 2 production job files validated |
| `npm test` | Passed: 5 files, 17 tests |
| `npm run build` | Passed: 31 static pages; Pagefind indexed 4 pages across English and Hindi |
| `npm run check-links` | 2 URLs checked: 1 HTTP 200, 1 unreachable due to HPPSC TLS renegotiation, 0 fatal failures |
| Python parser tests / runtime | Not run: `uv`, parser virtualenv, and most Python dependencies are absent |

The build regenerated `shared/job.schema.json`; it is now a working-tree change and should be retained if that file is intended to track the current Zod schema.

## Findings

### P0 — Parser architecture conflicts with its governing requirements

The current parser uses Google Gemini by default and offers NVIDIA Nemotron as an API alternative (`parser/src/parser/llm.py`, `parser/config.yaml`). `PARSER_PROMPT.md` requires local Ollama, no cloud APIs, and evidence for every extracted value. The newer `PARSER_REWRITE_PLAN.md` proposes cloud services, so the repository has two conflicting specifications.

The current extraction model stores a document-level confidence score, but the fields do not carry cited page numbers and exact quotes. There is no deterministic quote verification layer. The prompt says “never guess,” but that instruction alone does not verify model output. As written, a confident but unsupported date or vacancy could enter a draft.

**Decision needed:** choose the provider/privacy contract and make one parser spec authoritative. If local-only remains the requirement, remove the cloud API dependency and restore evidence-bearing fields plus deterministic verification before using real notices.

### P1 — The Python parser’s default scrape path has no source registry

`parser/config.yaml` points to `sources.yaml`, but `parser/sources.yaml` is absent. `load_sources()` silently returns an empty list when the file is missing. Therefore `uv run parse run` can finish without fetching any configured HP source. The separate 12-source registry is `data/sources/hp-sources.yaml`, which is read by the JavaScript scraper, not by the Python parser.

The Python fetcher only extracts links whose URL path ends with `.pdf`. The HP source registry contains sites that need browser fallback or special handling, and PDF endpoints may not end in `.pdf`. The JS scraper and Python parser therefore have different capabilities and source configurations.

The saved scrape summary at `data/drafts/hp/summary.json` is dated 15 Dec 2026. It records an HPPSC TLS failure, zero extracted HPRCA links, and 62 HPBOSE candidates. Examples in those candidates include exam-centre lists, admit-card pages, results, board information, and unrelated notices. The current candidate filter needs a recruitment-specific review stage before these are treated as jobs.

**Decision needed:** select one canonical source registry and one orchestration command. Keep source-specific fetch adapters where a site needs browser or endpoint handling; do not let the two registries drift.

### P1 — Scraped candidates are not safe to promote in bulk

`data/drafts/hp/` contains 85 generated YAML files. The saved scrape summary shows broad page discovery, not 85 verified recruitment notifications. These files are outside the current Python SQLite review queue and are not the inputs to `scripts/promote-drafts.mjs` unless moved or copied into `parser/drafts/`.

Keep the current human approval step. Add a recruitment classification and an explicit review state for scraper-only candidates; do not bulk-promote the 85 files.

### P1 — Parser allowlist behavior does not match the website

`shared/allowed-domains.json` declares `example.gov.in` as `sampleOnly`. The website’s domain validator blocks placeholder domains. The Python `is_allowed_url()` checks the `.gov.in` suffix and does not check `sampleOnly`, so it accepts `example.gov.in` as an ordinary government URL. The parser and website currently disagree about a core safety rule.

**Decision/action:** make the Python URL validator reject `sampleOnly` domains for production parser data and add parity coverage against the website rules.

### P1 — Parser output is much narrower than the website job schema

The Gemini output currently targets exam name, organization, application start/end, posts, an apply URL, advertisement number, and confidence. It does not extract or verify many fields the website is designed to show: qualification, age rules, fee, selection stages, exam pattern, syllabus, document requirements, helpline, sources, and updates. The export path fills some website fields with defaults or leaves them absent.

That can still support an initial minimal notice card, but it does not meet the full job-page data contract. The review UI needs to make missing fields obvious and must not present inferred defaults as notification facts.

### P1 — Parser has not been installed or exercised here

The machine has Python 3.14.3, but no `uv`, no `parser/.venv`, no `parser/.env`, and no installed parser runtime stack. `pypdf`, PyMuPDF, pytesseract, Pillow, google-genai, httpx, SQLAlchemy, Typer, Rich, pytest, reportlab, and Ruff were not found in the active Python environment. Tesseract and `ocrmypdf` are also not on PATH. Only PyYAML and Pydantic were present among the queried parser packages.

The Python integration tests exist but were not run. The test suite uses a mocked extraction function; it does not demonstrate Gemini API access, OCR installation, real source fetching, or extraction accuracy on actual notices.

**Setup needed:** install `uv`, run `uv sync` from `parser/`, install Tesseract with `eng` and `hin` data, and configure `parser/.env` with the selected provider key. Then run `uv run pytest` and `uv run parse run --inbox` on a reviewed synthetic fixture. Do not treat the model as validated until real local/provider extraction and review cases have been assessed.

### P1 — Current published listings are stale

There are two production postings in `src/content/jobs/`. The HPSCB System Analyst posting has an application deadline of 11 Jun 2025. The HPPSC Assistant Professor Physics posting has a deadline of 14 Jul 2026. Both dates are in the past as of this review. Neither posting has a cycle field, and the link-check report consequently shows the HPPSC cycle as undefined.

The site can display closed historical notices, but the current homepage should not be mistaken for a current vacancies feed. The HPSCB notification URL returned HTTP 200. The HPPSC URL could not be checked because the Node fetch client rejected the server’s legacy TLS renegotiation; this is inconclusive, not proof the link is dead.

### P2 — Chunk limits can omit later notification content

`parser/config.yaml` limits processing to 25 pages, 10 OCR pages, and 3 LLM chunks per PDF. `pipeline.py` truncates the chunk list to the first three. Long notices can put eligibility, fees, upload specs, or later corrigenda beyond that range. The current output does not report which pages were skipped to reviewers.

Expose a clear truncation warning in the draft report, and either raise the chunk limit deliberately or route relevant pages by topic before using the results for complete postings.

### P2 — Review and publishing paths need one documented contract

The Python CLI supports `list`, `show`, `approve`, `reject`, `export`, and `gui`. `export` writes to the content directory by default and has a `--force` bypass. The Node `promote-drafts.mjs` script expects YAML files under `parser/drafts/` and validates before writing. Meanwhile, the current README describes SQLite approval/export. This leaves unclear which command is the supported publication gate and whether every export runs validation and link checks.

**Decision needed:** designate one publishing path. It should require explicit approval, validate the final YAML and allowed domains, check links, and record what was published. Document any force option as an exceptional manual override.

### P2 — Review-plan and implementation docs are out of sync

`PARSER_REWRITE_PLAN.md` contains proposed pseudocode and decisions that differ from the checked-in code. `PARSER_PROMPT.md` still describes the previous Ollama/evidence architecture. `parser/README.md` describes the Gemini/SQLite implementation. The HP scraper has a third set of source and output conventions.

Update or archive superseded docs after deciding the target architecture. Until then, a developer cannot tell which requirements are binding.

### P2 — Website verification is good at build time, incomplete at product-quality level

The website currently builds 31 pages and its 17 existing unit tests pass. This does not establish Lighthouse targets, keyboard-only operation, Hindi copy quality, contrast across status badges, zero layout shift, or a visual pass on mobile. No Lighthouse or accessibility audit was run in this review.

The site has a persistent disclaimer and no detected gradients or national-emblem/Ashoka Chakra references in source. The review was code-based; it did not include a browser-by-browser visual or assistive-technology audit.

## Decisions to make before calling the project production-ready

1. **Parser model/privacy:** local Ollama, or explicit approval of a cloud extraction provider and revised privacy/spec language.
2. **One source registry:** wire the Python pipeline to the maintained HP registry or move that registry into its canonical config; remove the competing path.
3. **Evidence bar:** decide that every publishable field needs page + exact quote and deterministic verification, or explicitly accept a lower bar. The current implementation does not meet the former.
4. **Recruitment scope:** define which notices count as a job posting versus admit-card, result, exam, education, tender, office, and other notices.
5. **One review/publish path:** choose the SQLite GUI/CLI export or the YAML promotion script and make validation/check-link behavior mandatory there.
6. **Content freshness:** refresh the two published entries and mark their cycle/review metadata, or label them clearly as closed historical records.
7. **Runtime setup:** install the parser toolchain and provider/OCR requirements, then run its tests and a small reviewed fixture batch.

## Recommended order

1. Resolve provider/privacy and source-of-truth decisions.
2. Fix source wiring and placeholder-domain parity.
3. Add per-field evidence verification and a clear truncated-document warning.
4. Exercise the parser tests, OCR, one scrape per source, and the review/export path.
5. Review and clean the 85 scraper candidates; promote only individually verified postings.
6. Refresh published records, then complete accessibility, mobile, and Lighthouse checks.

## Review limitations

This review validated the website locally and checked the two currently published links. It did not run Python tests, call Gemini/Nemotron, install OCR tools, perform the scheduled Cloudflare deployment, crawl all configured HP sites, or verify every candidate YAML against the original government documents. The saved HP source summary is historical (15 Dec 2026), so source reachability and notice counts may have changed.
