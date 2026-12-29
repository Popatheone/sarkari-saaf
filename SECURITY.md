# Security model and operations

## Public and private data

Cloudflare Pages serves only the static output in `dist/`. The parser, GUI, scraper, SQLite drafts, downloaded PDFs, OCR cache, API keys, and publish audit log are private local tooling and must not be copied into public assets. The parser GUI binds to loopback by default. Remote mode requires explicit opt-in and an access token.

There are no public accounts, server-side database, or user-submitted forms. The main risks are an incorrect or malicious official-looking link, stale posting information, a leaked provider/deployment credential, and a mistakenly published private file.

## Link and content protections

- Job URLs must use HTTPS and match the shared government-domain allowlist. Placeholder hosts are rejected in production.
- Exact-host candidates are `hppsc.hp.gov.in` and `hpscb.bank.in`. The website-wide strict default is still off pending review in [strict-hosts-diff.md](reports/strict-hosts-diff.md); the parser publish gate forces exact-host checks.
- The build scans `dist/` for private paths, source files, secret patterns, sample markers, unsafe URLs, and external-link `rel` attributes.
- Link checks classify allowlist-leaving redirects as failures and same-allowlist redirects as warnings with the final URL recorded. Legacy TLS exceptions retain certificate verification; otherwise a link can be marked unverified.
- Freshness validation warns on missing cycles, missing review dates, and stale review dates. The site shows a stale notice when a review date is missing or over the configured threshold.
- A parser draft cannot publish until pages omitted by chunk/page limits have been acknowledged. CLI and GUI share one publish function that runs schema/domain validation, link checking, and writes a local JSONL audit entry.

## Secrets

Provider keys are read from the process environment or `parser/.env`. Do not put real values in tracked files, drafts, reports, command output, or screenshots. `.env.example` files contain placeholders only. The secret scanner reports path, line, and type, never the matched value.

If a Gemini key may have leaked, revoke it with its provider and replace `GEMINI_API_KEY` in the local parser environment. If an NVIDIA key may have leaked, revoke it and replace `NVIDIA_API_KEY`. If a Cloudflare API token may have leaked, revoke it and create a narrowly scoped replacement for the required Pages operation. If the deploy hook may have leaked, revoke/regenerate it in the Pages project and update the GitHub Actions secret `CLOUDFLARE_DEPLOY_HOOK`. Do not paste credentials into issues or this repository.

## Incident playbook: wrong or malicious link published

1. Roll back to the previous known-good Cloudflare Pages deployment.
2. Correct or remove the affected posting link and verify the source against the official notice.
3. Re-run validation and the live link check, then rebuild and deploy.
4. Add an `updates` note to the affected job explaining the correction and date.
5. Review the source, parser output, reviewer decision, and publish audit record to identify how the link passed; add a regression vector or test before reopening the path.

## Open decisions

- Decision (29 Dec 2026): keep the current Gemini/NVIDIA cloud-capable parser model (`docs/prompts/PARSER_REWRITE_PLAN.md` and `parser/README.md`). The older local-Ollama `PARSER_PROMPT.md` specification has been removed.
- The current implementation checks model-returned apply URLs against processed text and allows model extraction of dates, but does not require per-field page-and-quote evidence. Whether to adopt a stricter evidence model remains open.
- Parser publishing currently permits exact-host allowlisted URLs and checks them live; it does not yet prove every field against a cited quote. Human review remains required.

## Before launch

Complete the manual checklist in [DEPLOY.md](DEPLOY.md). `public/.well-known/security.txt` and `.github/CODEOWNERS` are populated; confirm whether any additional security contact email is needed before launch.
