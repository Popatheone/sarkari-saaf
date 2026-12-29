# Launch readiness

Generated: 2026-12-27T09:47:39.841Z

Failing checks appear first. This automated report does not complete account, domain, contact, or stale-content tasks listed in `DEPLOY.md`.

| Status | Check |
| --- | --- |
| FAIL | Parser pytest suite |
| PASS | Content validation and freshness |
| PASS | Vitest suite |
| PASS | Production build and dist scan |
| PASS | Dist asset gate |
| PASS | Headers policy |
| PASS | Secret scan (tracked and untracked) |
| PASS | Domain audit |
| PASS | Live official-link check |
| PASS | Python syntax compilation |

## Remaining manual launch decisions

- [ ] Supply the real GitHub username or team for `.github/CODEOWNERS`.
- [ ] Supply a security contact email before creating `public/.well-known/security.txt`.
- [ ] Review `reports/strict-hosts-diff.md` and explicitly approve making strict exact-host mode the website default.
- [ ] Refresh or clearly mark the two postings with missing/stale review metadata.
- [ ] Complete the account, Cloudflare, registrar, preview, and CSP checklist in `DEPLOY.md`.

## Notes

### PASS — Content validation and freshness

```text
> sarkari-saaf@0.1.0 validate
> node scripts/export-schema.ts && node scripts/validate.ts

Exported website job schema to shared\job.schema.json
Validated 2 production job file(s) (schema, dates, and official domains).
WARN [assistant-professor-college-cadre-physics.yaml] missing recruitment cycle.
WARN [assistant-professor-college-cadre-physics.yaml] missing lastReviewed date.
WARN [recruitment-of-system-analyst-and-junior-system-analyst.yaml] missing recruitment cycle.
WARN [recruitment-of-system-analyst-and-junior-system-analyst.yaml] missing lastReviewed date.
```

### PASS — Vitest suite

```text
> sarkari-saaf@0.1.0 test
> vitest run


 RUN  v5.1.2 Y:/sarkari-saaf


 Test Files  9 passed (9)
      Tests  32 passed (32)
   Start at  15:17:24
   Duration  1.01s (import 52%, transform 22%, tests 18%, worker 8%)
```

### PASS — Production build and dist scan

```text
> sarkari-saaf@0.1.0 prebuild
> npm run validate


> sarkari-saaf@0.1.0 validate
> node scripts/export-schema.ts && node scripts/validate.ts

Exported website job schema to shared\job.schema.json
Validated 2 production job file(s) (schema, dates, and official domains).

> sarkari-saaf@0.1.0 build
> astro build && node scripts/build-search.mjs

15:17:31 [content] Syncing content
15:17:31 [content] Synced content
15:17:31 [types] Generated 958ms
15:17:31 [build] output: "static"
15:17:31 [build] mode: "static"
15:17:31 [build] directory: Y:\sarkari-saaf\dist\
15:17:31 [build] Collecting build info...
15:17:31 [build] ✓ Completed in 1.03s.
15:17:31 [build] Building static entrypoints...
15:17:32 [vite] ✓ built in 616ms
15:17:32 [vite] ✓ built in 41ms
15:17:32 [build] Rearranging server assets...

 generating static routes 
15:17:32   ├─ /404.html (+18ms) 
15:17:32   ├─ /about/index.html (+8ms) 
15:17:32   ├─ /closing-soon/index.html (+9ms) 
15:17:32   ├─ /department/defence/index.html (+6ms) 
15:17:32   ├─ /department/railway/index.html (+5ms) 
15:17:32   ├─ /department/ssc/index.html (+29ms) 
15:17:32   ├─ /department/banking/index.html (+4ms) 
15:17:32   ├─ /department/police/index.html (+4ms) 
15:17:32   ├─ /department/teaching/index.html (+5ms) 
15:17:32   ├─ /department/psc/index.html (+5ms) 
15:17:32   ├─ /department/psu/index.html (+5ms) 
15:17:32   ├─ /department/state/index.html (+7ms) 
15:17:32   ├─ /hi/about/index.html (+17ms) 
15:17:32   ├─ /hi/closing-soon/index.html (+13ms) 
15:17:32   ├─ /hi/department/defence/index.html (+6ms) 
15:17:32   ├─ /hi/department/railway/index.html (+4ms) 
15:17:32   ├─ /hi/department/ssc/index.html (+5ms) 
15:17:32   ├─ /hi/department/banking/index.html (+5ms) 
15:17:32   ├─ /hi/department/police/index.html (+5ms) 
15:17:32   ├─ /hi/department/teaching/index.html (+6ms) 
15:17:32   ├─ /hi/department/psc/index.html (+28ms) 
15:17:32   ├─ /hi/department/psu/index.html (+5ms) 
15:17:32   ├─ /hi/department/state/index.html (+5ms) 
15:17:32   ├─ /hi/jobs/assistant-professor-college-cadre-physics/index.html (+31ms) 
15:17:32   ├─ /hi/jobs/recruitment-of-system-analyst-and-junior-system-analyst/index.html (+6ms) 
15:17:32   ├─ /hi/privacy/index.html (+10ms) 
15:17:32   ├─ /hi/search/index.html (+8ms) 
15:17:32   ├─ /hi/index.html (+17ms) 
15:17:32   ├─ /jobs/assistant-professor-college-cadre-physics.ics (+11ms) 
15:17:32   ├─ /jobs/recruitment-of-system-analyst-and-junior-system-analyst.ics (+21ms) 
15:17:32   ├─ /jobs/assistant-professor-college-cadre-physics/index.html (+49ms) 
15:17:32   ├─ /jobs/recruitment-of-system-analyst-and-junior-system-analyst/index.html (+6ms) 
15:17:32   ├─ /privacy/index.html (+8ms) 
15:17:32   ├─ /robots.txt (+4ms) 
15:17:32   ├─ /search/index.html (+8ms) 
15:17:32   ├─ /sitemap.xml (+9ms) 
15:17:32   ├─ /index.html (+49ms) 
15:17:32 ✓ Completed in 541ms.

15:17:32 [build] ✓ Completed in 1.31s.
15:17:32 [build] 33 page(s) built in 2.37s
15:17:32 [build] Complete!

Running Pagefind v1.6.0 (Extended)
Running from: "Y:\\sarkari-saaf"
Source:       "dist"
Output:       "dist\\pagefind"

[Walking source directory]
Found 33 files matching **/*.{html}

[Parsing files]
Found a data-pagefind-body element on the site.
↳ Ignoring pages without this tag.

[Reading languages]
Discovered 2 languages: en, hi

[Building search indexes]
Total: 
  Indexed 2 languages
  Indexed 6 pages
  Indexed 310 words
  Indexed 0 filters
  Indexed 0 sorts

Finished in 0.152 seconds

> sarkari-saaf@0.1.0 postbuild
> node scripts/generate-headers.mjs && node scripts/check-dist.mjs

Generated dist\_headers response-header rules.
check-dist passed (67 files scanned).
WARN [assistant-professor-college-cadre-physics.yaml] missing recruitment cycle.
WARN [assistant-professor-college-cadre-physics.yaml] missing lastReviewed date.
WARN [recruitment-of-system-analyst-and-junior-system-analyst.yaml] missing recruitment cycle.
WARN [recruitment-of-system-analyst-and-junior-system-analyst.yaml] missing lastReviewed date.
```

### PASS — Dist asset gate

```text
check-dist passed (67 files scanned).
```

### PASS — Headers policy

```text
> sarkari-saaf@0.1.0 check-headers
> node scripts/check-headers.mjs

Header policy check passed.
```

### PASS — Secret scan (tracked and untracked)

```text
> sarkari-saaf@0.1.0 scan-secrets
> node scripts/scan-secrets.mjs

Secret scan passed (380 path(s) considered; tracked and untracked).
```

### PASS — Domain audit

```text
> sarkari-saaf@0.1.0 audit-domains
> node scripts/audit-domains.mjs

hppsc.hp.gov.in: active: suffix .gov.in; exact-host candidate; https
hpscb.bank.in: active: explicit domain (exact); exact-host candidate; https
```

### PASS — Live official-link check

```text
> sarkari-saaf@0.1.0 check-links
> node scripts/check-links.ts

Link check complete: 2 URL(s) across 2 job(s). ok=1, redirected=0, blocked/manual-verify=0, unverified=1, server-error=0, unreachable/timeout=0, not-found=0, fatal=0.
Reports written to reports\link-check.md and reports\link-check.json.
```

### FAIL — Parser pytest suite

```text
C:\Users\razne\AppData\Local\Python\pythoncore-3.14-64\python.exe: No module named pytest
```

### PASS — Python syntax compilation

No output.
