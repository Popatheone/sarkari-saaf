# Sarkari Saaf — Phase 6.1 Security Audit

**Audit date:** 26 Dec 2026  
**Scope:** current working tree, static build output, public job data, Git history metadata, GitHub Actions, parser fetch/LLM/GUI/export code, allowlist behavior, and response headers.  
**Phase:** 6.1 audit only. No hardening changes were made.

## Executive summary

The current static build does not appear to contain parser files, source data, drafts, PDFs, YAML files, source maps, or parser provider/key marker strings. This is a positive result for the current build, but the repository ignore rules do not protect all draft/database/virtual-environment paths, and `reports/` is ignored.

The highest-risk issues are in the local parser and publishing paths:

1. The Python fetcher follows redirects without rechecking the allowlist, has no private-IP/SSRF defense, and buffers PDF responses without a size cap.
2. The Python allowlist accepts placeholder `example.gov.in` in production and differs from the website rules.
3. The local GUI has no Host-header, CSRF, or Origin protection. It binds to loopback by default, but `--host` can expose it on another interface without an explicit opt-in or access token.
4. Both Python export paths can publish without the website validator, allowlist check, link check, or audit log. `--force` bypasses only the approval-state check, but it does so silently.
5. PDF/LLM-derived data is embedded into the model prompt without a clear untrusted-data boundary, and model-returned URLs are not verified against the document.

No key-shaped credential was identified by the tracked-file scan. The two initial assignment-pattern matches were obvious placeholders in `parser/.env.example` and `parser/README.md`; their values were not printed. No real `.env` file was found in the added-file history scan. This is a pattern scan, not a guarantee that every possible secret format is covered.

## Detailed findings

Statuses below apply to the current checkout. **FAIL** means the requested protection is absent or has a concrete gap; **UNKNOWN** means this audit could not establish the behavior completely.

### 1. Static build contents

**PASS — Current generated `dist/` scan.** `npm run build` completed successfully: Astro generated 31 routes and Pagefind indexed 4 pages in English and Hindi. The resulting `dist/` contained 61 files. The scan found no paths under `parser/`, `data/`, `drafts/`, or `inbox/`; no `.env*`, database, PDF, YAML, or `.map` files; and none of the checked marker strings `GEMINI`, `NVIDIA`, `API_KEY`, `sample: true`, or `SAMPLE DATA`.

**UNKNOWN — Durable build gate.** There is no `postbuild` check or `check-dist` script in `package.json`. The passing result describes this build only and does not prevent a later build from copying a forbidden file or string.

References: `package.json`; build output in the local audit run.

### 2. Ignore rules and report tracking

**PASS — Covered:** `parser/.env` through `.env` / `.env.*`; `parser/data/`; `parser/drafts/`; `parser/inbox/`; `node_modules/`; `dist/`; `.astro/`; and `reports/` are covered by `.gitignore` patterns.

**FAIL — Not covered:** `data/drafts/`, `*.db`, `*.sqlite`, `*.sqlite3`, and `.venv/` have no ignore rule. In particular, HP scraper drafts under `data/drafts/` can be added to Git accidentally. The configured parser database is currently under the ignored `parser/data/` path, but a database elsewhere is not covered.

**FAIL — Audit report is ignored.** `reports/` is ignored, so `reports/security-audit.md` will not appear as an ordinary untracked file in `git status`. The report is kept at the requested path; whether reports should be tracked needs a deliberate policy. A security audit is useful as a reviewed internal artifact, while generated link-check reports are disposable and may contain URLs/status details. A later change could unignore only this audit report if that is the desired policy.

Reference: `.gitignore`.

### 3. Tracked credential files and history

**PASS — No real credential file found by filename/history scan.** The tracked file inventory includes `parser/.env.example`, but no `parser/.env` or root `.env`. The history scan for added environment, database, and key-file names found the example file, not an actual `.env` file.

**PASS — Tracked-file content pattern scan.** No private-key block, AWS key ID, GitHub token, Google API key, or non-placeholder known-provider assignment was reported. Two broad known-variable assignment matches were classified as placeholders: `parser/.env.example:2` and `parser/README.md:20`. No matched value was emitted.

**UNKNOWN — Full secret assurance.** The scan covered common formats and known variable names, not every possible provider-specific or custom token format. There is no reusable secret scanner in the repository.

References: `parser/.env.example`; `parser/README.md`; Git tracked-file and history metadata.

### 4. Python and website allowlist parity

**FAIL — `sampleOnly` mismatch confirmed.** `shared/allowed-domains.json` lists `example.gov.in` as sample-only. Website validation rejects that placeholder in production through `src/lib/domains.ts` and `src/config/allowedDomains.ts`. Python `is_allowed_url()` ignores `sampleOnly`; because `.gov.in` is an allowed suffix, it accepts `https://example.gov.in/...` in normal parser operation.

**FAIL — Policy differences beyond sample mode.** The Python and TypeScript implementations both allow HTTP and HTTPS and use suffix rules, but Python strips a leading `www.` before explicit-host matching and treats suffixes independently. TypeScript permits subdomains of each explicit domain with `matchesHostOrSubdomain()`. For example, TypeScript treats a subdomain of `hpscb.bank.in` as allowed by the explicit entry; Python does not match that explicit rule (unless another suffix rule matches). Neither implementation supports the planned exact-host/strict mode. Neither implementation rejects a URL solely because it contains a non-default port.

References: `shared/allowed-domains.json`; `src/config/allowedDomains.ts`; `src/lib/domains.ts`; `parser/src/parser/config.py` (`load_allowed_domains`, `is_allowed_url`).

### 5. Hosts used by production job content

**PASS — Current hosts match the current website allowlist.** All URLs found in `src/content/jobs/**` use HTTPS. Distinct hosts:

| Host | Current match |
| --- | --- |
| `hppsc.hp.gov.in` | suffix rule (`.gov.in`; `.hp.gov.in` is also configured but redundant under `.gov.in`) |
| `hpscb.bank.in` | exact-host entry (the TypeScript implementation also accepts its subdomains) |

There are two production job files in `src/content/jobs/`. This is a point-in-time inventory; no domain takeover assessment or live DNS ownership verification was performed.

References: `src/content/jobs/*.yaml`; `shared/allowed-domains.json`; `src/lib/domains.ts`.

### 6. GitHub Actions

**FAIL — Actions are tag-pinned, not SHA-pinned.** Neither workflow pins third-party actions to full commit SHAs. No `pull_request_target` trigger was found.

| Workflow | Trigger | Permissions | Secrets / notable steps |
| --- | --- | --- | --- |
| `.github/workflows/link-check.yml` | daily schedule and manual dispatch | workflow-wide `contents: read`, `issues: write` | no repository secret used; installs with `npm ci`; runs validation and link checking; uploads reports; `actions/github-script` creates/updates an issue |
| `.github/workflows/scheduled-rebuild.yml` | daily schedule and manual dispatch | no explicit `permissions` block; relies on repository/org default token permissions | reads `CLOUDFLARE_DEPLOY_HOOK` into step environment and invokes `curl -fsS -X POST`; does not echo the URL |

**PASS — No obvious secret echo.** The scheduled workflow checks whether the variable is empty and prints only the variable name in its error. It passes the value to `curl` as a quoted argument and does not enable shell tracing. The URL is still present in the process argument while `curl` runs, which is inherent in this invocation style.

**FAIL — No CI workflow.** The current workflow set does not include a pull-request CI job for tests, build, or secret scanning. `issues: write` is granted at workflow level in the link-check workflow rather than scoped to only the issue-management step/job.

References: `.github/workflows/link-check.yml`; `.github/workflows/scheduled-rebuild.yml`.

### 7. Parser review GUI

**FAIL — Bind control is incomplete.** The default bind address is `127.0.0.1`, which is appropriate for a local tool. The CLI accepts an arbitrary `--host`, and `create_server()` binds directly to it. There is no explicit remote-bind opt-in or access token.

**FAIL — Request-origin defenses absent.** The handler does not validate the `Host` header. State-changing POST routes (`/api/settings/api-key`, `/api/run`, `/api/drafts/<id>/status`, `/api/drafts/<id>/export`) do not require a CSRF token or validate `Origin`/`Referer`.

**PASS with caveat — Dynamic text escaping.** The GUI is not a server-side template engine, so Jinja-style autoescaping and `|safe`/`Markup()` do not apply. Client-rendered draft fields and raw extraction/YAML preview use a local `escapeHtml()` before insertion into `innerHTML`; `safeUrl()` restricts links to HTTP(S), and generated anchors include `noopener noreferrer`. The GUI URL helper does not enforce the official-domain allowlist. No file-serving endpoint was found.

**FAIL — Response headers incomplete.** GUI responses set `Cache-Control: no-store`, but do not set `X-Content-Type-Options` or a Content-Security-Policy header. Request body size is not capped.

**PASS — No subprocess calls in Python parser.** No Python `subprocess`/`Popen` invocation was found. `scripts/promote-drafts.mjs` uses `spawnSync()` with an argument array and does not set `shell: true`; it has no explicit timeout.

References: `parser/src/parser/gui.py` (default `serve_gui`/`create_server`, routes and escaping); `parser/src/parser/cli.py` (`gui` options); `scripts/promote-drafts.mjs` (`runValidateScript`).

### 8. Fetcher and SSRF defenses

**FAIL — Scheme and source URL checks.** PDF links discovered in listing pages are restricted to `.pdf` paths and checked by `is_allowed_url()` before download. However, the configured listing URL is requested without a prior allowlist or HTTPS-only check. Python allows both HTTP and HTTPS.

**FAIL — Redirects.** `httpx.AsyncClient` uses `follow_redirects=True`. The final listing/PDF URL is not checked again after redirects. A permitted government URL can therefore redirect the fetcher to a non-allowlisted host.

**FAIL — SSRF protection absent.** There is no DNS resolution check or block for private, loopback, link-local, or metadata IP addresses. This applies to configured source URLs and redirect destinations.

**FAIL — Resource and content controls incomplete.** Requests use a configured 30-second timeout and a max-PDFs-per-source count, but there is no download byte cap and response content is fully buffered. The fetcher checks `content.startswith(b"%PDF")`, which is weaker than requiring the `%PDF-` signature. It does not verify content type or stream with a size limit. PDF page/OCR limits exist later in extraction configuration, but the fetch stage itself has no document byte limit.

**PASS — Hash storage and TLS verification.** Download names are derived from SHA-256 rather than remote filenames. The legacy-TLS option uses a default SSL context and does not disable certificate verification; source-level `allowLegacyTls` is configured for some sources. This option broadens protocol compatibility and should remain per-host and reviewed.

References: `parser/src/parser/fetch.py`; `parser/src/parser/config.py`; `parser/config.yaml`; `parser/sources.yaml`.

### 9. Export and promotion paths

**FAIL — Python `parse export --force` bypasses the publish gate.** In `parser/src/parser/cli.py`, `--force` skips the approved-status check. Export then calls `export_draft_yaml()` and marks the record published. It does not run the website schema/date/domain validator, a link check, or an audit-log write. The force path does not print a loud warning. Without `--force`, the only additional gate is that the draft status must be approved; that status check does not itself validate the output.

**FAIL — GUI export duplicates the path.** `/api/drafts/<id>/export` calls `ParserGUIApp.export_draft()`. Its `force` flag similarly bypasses approval status, and it performs no schema/domain/link validation or audit-log write. It also has no loud warning for force export.

**FAIL — `promote-drafts` validates some things, but not the full gate.** `scripts/promote-drafts.mjs` maps to the shared JSON schema, strips internal/unknown fields, and runs `scripts/validate.ts` on a temporary YAML file before writing. That validator checks schema, dates, and the website allowlist. It has no `--force` option. Promotion does not check links on the network and does not write a publication audit log. It does not check the parser draft’s SQLite approval status; it selects YAML files from `parser/drafts/` directly.

The repository therefore has multiple independently reachable routes from a draft to published content, with different checks.

References: `parser/src/parser/cli.py`; `parser/src/parser/gui.py`; `parser/src/parser/draft.py`; `scripts/promote-drafts.mjs`; `scripts/validate.ts`.

### 10. API-key loading and error handling

**PASS — Intended key sources.** The parser loads environment variables from `parser/.env` through `python-dotenv` without overriding already-set process environment variables. Provider calls read the configured environment variable and pass the key to the provider client. The GUI can write a key to `parser/.env` and returns a masked hint, not the full key.

**FAIL — Error redaction is not guaranteed.** Gemini extraction re-raises the provider exception; Nemotron errors also propagate. `pipeline.py` catches exceptions and sends `str(exc)` to progress logs; the GUI stores and returns the exception string in its run state. There is no explicit API-key redaction filter for provider errors or tracebacks. No actual key value was found by the audit scan.

References: `parser/src/parser/config.py`; `parser/src/parser/llm.py`; `parser/src/parser/pipeline.py`; `parser/src/parser/gui.py`; `parser/config.yaml`.

### 11. HTTP response headers and crawler files

**FAIL — No Cloudflare Pages `_headers` file.** `public/_headers` is absent. There are no repository-defined security headers or cache rules for the deployed static site.

**PASS — Current generated robots file exposes only the public site.** `dist/robots.txt` allows `/` and points to the production sitemap. It does not name parser or draft paths. The sitemap generated by this build lists site pages, not private tooling.

**UNKNOWN — Deployed header behavior.** No live Cloudflare deployment was inspected, so platform-level headers or dashboard configuration cannot be confirmed.

References: `public/`; `dist/robots.txt`; `dist/sitemap.xml`; `astro.config.mjs`.

## Priority findings for Phase 6.2 onward

1. Fix Python/TypeScript allowlist parity, including sample-only domains, then add shared test vectors.
2. Harden fetch redirects, source URL validation, SSRF/DNS resolution, byte limits, and PDF signature checks.
3. Make one validated publish path; ensure force can bypass only approval state and still validates, link-checks, and logs.
4. Add GUI Host/Origin/CSRF protections and remote-bind guard; redact provider exceptions.
5. Add durable built-output checks, ignore-rule fixes, least-privilege workflow permissions, SHA-pinned actions, and CI.
6. Add static-site headers and verify the final generated output under the policy.

## Audit limitations

This was a code and local-build audit. It did not contact the provider APIs, inspect a deployed Cloudflare site, run Python parser tests, test the GUI over HTTP, crawl every government host, resolve DNS for SSRF checks, or verify every extracted candidate against its source PDF. No dependency was installed and no code hardening was performed in this sub-phase.

## Phase 6 remediation status (29 Dec 2026)

This section records follow-up work; the findings above remain the original 6.1 snapshot.

- **Static output and headers:** `npm run build` now runs the dist scanner and generated header check. The latest completed build scanned 67 files and passed. A report-only CSP and cache/security headers are present; CSP still needs a browser click-through before enforcement.
- **Allowlist and redirects:** Python/TypeScript parity vectors and tests were added. Production content currently uses `hppsc.hp.gov.in` and `hpscb.bank.in`. Exact-host mode remains off for general site validation pending review; parser publishing forces it. Same-allowlist redirects are recorded as warnings; off-allowlist redirects fail.
- **Freshness:** validation warns for both current postings because each lacks a cycle and `lastReviewed`; values were not invented. The site displays missing/stale review status.
- **Parser and GUI:** fetch size/redirect/DNS checks (with validated IP pinning + SNI/Host preservation and failure warning logs), PDF signature check, OCR bounds, prompt-injection boundary, provider-key redaction, cloud input-path guard, GUI Host/Origin/CSRF checks, and the shared publish gate were added.
- **Verification:** TypeScript tests, build and dist scan, headers check, secret scan, domain audit, and live link check pass. Python sources compile; `pytest` is not available in this environment and is deferred per project owner. No dependency was installed.
- **Remaining decisions:** confirm whether to add any additional security contact email in `public/.well-known/security.txt`; review the exact-host diff (`strictHosts` left `false` for now); choose CSP enforcement mode after hosting; complete the deployment account checklist; refresh the two postings later.
