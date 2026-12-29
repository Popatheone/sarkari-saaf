# Sarkari Saaf handoff

**Last updated:** 29 Dec 2026  
**Workspace:** `Y:\sarkari-saaf`  
**Working state:** Phase 6 implementation is in the working tree; nothing has been committed or pushed.

## User intent and constraints

Continue Phase 6 (`docs/prompts/PHASE6_PROMPT.md`) without restarting the audit or discarding current work. Repository invariants are in `AGENTS.md`.

- No commits, pushes, or history rewrites unless explicitly requested.
- Do not print secrets or invent government URLs, dates, vacancy data, contact emails, dashboard paths, or GitHub identities.
- Do not add dependencies beyond existing project declarations without asking.
- Keep unofficial branding/disclaimer and do not claim deployment has occurred.
- `pytest` cannot be run on this environment; skip attempting to install Python test tooling here.

## What was implemented

### Website/content integrity

- Added `scripts/check-dist.mjs`, fixtures in `tests/check-dist.test.ts`, and a `postbuild` that generates headers then scans the built output.
- Added shared URL vectors and TypeScript/Python parity changes; `npm run audit-domains` lists current URL hosts.
- Added optional exact-host allowlist mode (`strictHosts: false` by default). Current content hosts are `hppsc.hp.gov.in` and `hpscb.bank.in`.
- Fixed `scripts/check-links.ts` and `src/lib/linkCheck.ts` to follow redirects manually (checking the allowlist before connecting to each hop) and propagate `SARKARI_SAAF_STRICT_HOSTS` into redirect validation.
- Added link-check `unverified` status for legacy TLS renegotiation; it is never represented as verified.
- Updated `src/content/jobs/assistant-professor-college-cadre-physics.yaml`: removed misleading `lastVerified: '2026-12-24'`, added `verificationStatus: unverified`, and removed the duplicate `ASSISTANT PROFESSOR (PHYSICS)` vacancy entry (`vacancies: 10`).
- Added freshness warnings and stale notices. Both current postings intentionally still lack `cycle` and `lastReviewed` (to be updated later).

### Headers/privacy/CI/docs

- Added `public/_headers` with report-only CSP and response/cache headers; `scripts/generate-headers.mjs` conditionally adds Cloudflare Analytics CSP origins when enabled.
- Added bilingual privacy pages (including Google Fonts request disclosure) and changed font/language preferences to `sessionStorage`; checklist remains `localStorage`.
- Added root/parser `.env.example`, secret scanner, Windows-compatible hooks, CI workflow, Dependabot, SHA-pinned existing Actions, and scheduled deploy-hook workflow.
- Populated `.github/CODEOWNERS` with `@arlescizzy` and `@stalwart-ps`.
- Created `public/.well-known/security.txt` with `arlescizzy@aol.com` and `vashishatprateek@gmail.com` (confirm whether another email should be added).
- Removed old `PARSER_PROMPT.md` (keeping the current Gemini/NVIDIA cloud-capable parser model); renamed `PHASE8_PROMPT.md` to `PHASE6_PROMPT.md`, organized prompt and guide docs under `docs/` (`docs/prompts/` for prompts/plans, `docs/` for guides/reviews), and updated Phase 8 references to Phase 6 in docs/audit.
- Added `SECURITY.md`, rewrote `DEPLOY.md`, and retained the historical audit at `reports/security-audit.md` with a remediation addendum.

### Parser/GUI

- Hardened fetcher with HTTPS/allowlist, manual redirect revalidation, DNS public-IP checks with validated IP pinning (`Host` header + `sni_hostname` `str` extension to eliminate the DNS-rebinding TOCTOU race), warning logs on skipped/failed fetches, bounded listing/download sizes, PDF magic check, metadata preservation, and configured caps.
- Bounded PDF/OCR page/image sizes, separated untrusted PDF content from system instructions, redacted provider keys from surfaced errors, and constrained cloud extraction to PDFs under `parser/data/pdfs/` with official HTTPS source metadata.
- Added GUI Host and Origin checks, per-session CSRF tokens, remote-bind/token requirements, no-store/security headers, bounded request bodies, and HTML/URL escaping.
- Added truncation warnings/acknowledgement. CLI and GUI call `parser/src/parser/publish.py` for the same publication path (exact-host validation, schema/date checks, live link check, local JSONL audit). `--force` bypasses only approval state. Clarified `cli.py` `--out` help text.
- Removed `scripts/promote-drafts.mjs` and the `npm run promote` entry.
- Pipeline bug fixed: checks `all_chunks` before assignment.

## Saved-later list

1. **Additional security contact email:** Ask later whether to add any other email to `public/.well-known/security.txt` beyond `arlescizzy@aol.com` and `vashishatprateek@gmail.com`.
2. **CSP enforcement:** Keeping `Content-Security-Policy-Report-Only` for the first deploy; switch to enforcing after live click-through and console review.
3. **Exact-host default:** `shared/allowed-domains.json` keeps `strictHosts: false` for now (`reports/strict-hosts-diff.md`).
4. **Content freshness:** Add `cycle` and `lastReviewed` / refresh or archive both postings later.
5. **Hosting & account checklist:** Deploy first, then complete `DEPLOY.md` account/Cloudflare/GitHub/DNS items.
6. **Parser pytest:** Deferred — cannot be run in this environment (`pytest` / `uv` unavailable).

## Important files

- Phase specification: `docs/prompts/PHASE6_PROMPT.md`
- Audit: `reports/security-audit.md`
- Latest readiness report: `reports/launch-readiness.md` (regenerate on a machine with pytest or run individual Node checks)
- Exact-host diff: `reports/strict-hosts-diff.md`
- Parser publish gate: `parser/src/parser/publish.py`
- Security/deployment docs: `SECURITY.md`, `DEPLOY.md`
- Launch runner: `scripts/launch-check.mjs`
