---
name: add-job-posting
description: Guide for discovering, drafting, reviewing, and validating government recruitment YAML postings in Sarkari Saaf, including the Himachal Pradesh official source parser pipeline.
---

# Adding a Job Posting

Follow this workflow whenever adding a new recruitment cycle to `src/content/jobs/`. Every posting must follow [`.agents/rules/job-data.md`](../../rules/job-data.md) and pass `npm run validate` before merging or building.

## Option A: Run the Himachal Pradesh Official Source Parser

Use the modular HP parser to discover new notices from official HP recruitment boards registered in [`data/sources/hp-sources.yaml`](../../../data/sources/hp-sources.yaml).

1. **Dry-run first (recommended):** Preview discovered notices and duplicate detection without writing files.
   ```bash
   node scripts/parse-hp-sources.mjs --dry-run
   ```
   To check a single board or limit output:
   ```bash
   node scripts/parse-hp-sources.mjs --source hppsc --limit 10 --dry-run
   node scripts/parse-hp-sources.mjs --source hprca --source hpbose
   ```

2. **Generate draft YAML files:**
   ```bash
   node scripts/parse-hp-sources.mjs --out data/drafts/hp
   ```
   The script:
   - Fetches official HTML listings with proper `User-Agent` headers and per-request timeouts.
   - Applies graceful fallback for legacy TLS / HTTP `.hp.gov.in` endpoints (logging a `[warn]` line when fallback mode is used).
   - Extracts notice titles, publication dates normalized to `YYYY-MM-DD`, advertisement numbers, and direct PDF/notification URLs.
   - Verifies every source URL, redirect target, and extracted link against `shared/allowed-domains.json`.
   - Deduplicates against existing entries in `src/content/` by URL, advertisement number, and normalized title.
   - Writes review-ready drafts and a `summary.json` report to `data/drafts/hp/` (never directly into `src/content/jobs/`).

3. **Review and complete each draft:**
   Open the generated draft YAML and the linked official PDF before promoting it:
   - Verify `title`, `shortTitle`, `cycle`, and `advertisementNumber`.
   - Replace placeholder/unverified dates (any date marked with *"Publication date was not detected on the listing page"*) and fill in `application-start`, `application-end` (with optional `time`, e.g., `17:00 IST`), `exam`, and other known dates. Leave unknown dates as `null`.
   - Verify `vacancies`, `fees`, `eligibility` (`ageMin`/`ageMax`, `dobMin`/`dobMax`, `ageAsOn`, `education`), `selectionProcess`, and `links`. Never invent missing figures.
   - Ensure the filename matches `id` in lowercase kebab-case with a `.yaml` extension (one file per recruitment cycle).
   - Confirm `sample: false`.

## Option B: Create a Posting Manually

Use the template generator for non-HP or manually researched notifications:
```bash
npm run new-job -- <job-id>
```
This scaffolds a file based on `templates/job.template.yaml`.

## Validate Generated YAML Files

1. **Validate a single draft file before moving it into `src/content/jobs/`:**
   - PowerShell (Windows):
     ```powershell
     $env:SARKARI_SAAF_VALIDATE_FILE="data/drafts/hp/<job-id>.yaml"; npm run validate
     ```
   - Bash / macOS / Linux:
     ```bash
     SARKARI_SAAF_VALIDATE_FILE=data/drafts/hp/<job-id>.yaml npm run validate
     ```

2. **Promote the reviewed draft:**
   Move the approved file into `src/content/jobs/<job-id>.yaml` (rename both filename and `id` if you refine the slug).

3. **Run full validation and tests:**
   ```bash
   npm run validate
   npm test
   ```
   Validation checks YAML syntax, `jobSchema` conformance, `id` === filename matching, date ordering, `relatedCycles` references, and official domain allowlist compliance (`*.gov.in` / `*.hp.gov.in`, `*.nic.in`, and verified statutory/university/bank domains in `shared/allowed-domains.json`).

4. **Check live links (optional):**
   ```bash
   npm run check-links
   ```

## Hard Constraints

- Never invent URLs, dates, fees, or vacancy counts.
- Never bypass domain allowlist errors — only add verified official domains to `shared/allowed-domains.json` and `.agents/rules/job-data.md`.
- Always use `YYYY-MM-DD` dates computed in `Asia/Kolkata` timezone.
- Keep one YAML file per recruitment cycle/year.
