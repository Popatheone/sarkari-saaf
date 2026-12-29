# Deploying Sarkari Saaf on Cloudflare Pages

Use Cloudflare Pages Git integration with `main` as the production branch. The project builds a static Astro site; the parser and its secrets are not part of the deployment.

## Build configuration

- Build command: `npm run build`
- Output directory: `dist`
- Node.js: pin `NODE_VERSION` to `22` in the production and preview build environments. Verify the selected version against the current Cloudflare Pages runtime before launch.
- Production branch: `main`
- Keep preview deployments protected or disabled until access controls are confirmed.

## Environment variables

| Variable | Production | Preview | Purpose |
| --- | --- | --- | --- |
| `NODE_VERSION` | `22` | `22` | Node runtime for build scripts |
| `SITE_URL` | Public production origin | Preview origin if canonical links are needed | Canonical URL, sitemap, and robots metadata |
| `PUBLIC_INCLUDE_SAMPLES` | Unset or `false` | Optional `true` for deliberate sample previews | Sample content switch; must be off in production |
| `PUBLIC_CF_ANALYTICS_TOKEN` | Optional | Optional | Enables Cloudflare Web Analytics and adds its origins to the report-only CSP |
| `PUBLIC_JOB_STALE_AFTER_DAYS` | Optional; default is defined by the app | Same policy as production | Review freshness threshold |

Never set parser provider keys in the Pages project. The local parser uses `GEMINI_API_KEY` or `NVIDIA_API_KEY` from its private environment; the project has not chosen a provider policy in this deployment document.

## Scheduled rebuild

The scheduled workflow can call a Cloudflare Pages deploy hook using the GitHub Actions secret `CLOUDFLARE_DEPLOY_HOOK`. Create or rotate the hook in the Pages project, then store only its URL as that Actions secret. The workflow posts it without echoing the value. If no scheduled rebuild is needed, leave the secret unset and disable the workflow.

## Preview and production checks

Before launch, confirm the production branch, preview access controls, environment values, HTTPS behavior, and the latest successful `npm run launch-check` report. Perform a click-through of English and Hindi home, search, listing, detail, privacy, and not-found pages. Inspect the browser console for CSP report-only violations, then decide whether to move to enforcing CSP after correcting legitimate violations.

## Rollback

If a bad link or content change reaches production, use the Pages deployment history to restore the last known-good deployment. Correct the source YAML, run validation and link checks, rebuild, and deploy the correction. Follow the incident steps in [SECURITY.md](SECURITY.md), including an `updates` note on the affected job.

## Manual launch checklist

- [ ] Enable 2FA on GitHub, Cloudflare, the domain registrar, and the email account used for these services.
- [ ] Protect `main` with pull request review and passing CI for `shared/`, `.github/`, and `src/content/` changes.
- [ ] Enable GitHub secret scanning and push protection, Dependabot alerts, and least-privilege default Actions token permissions.
- [ ] Confirm the repository is private and review secret scan/history results. Rotate any credential that may have appeared in history.
- [ ] Rotate parser API keys if there is any doubt. If using a Cloudflare API token, scope it to the Pages operation required. Store a deploy hook only as a GitHub Actions secret.
- [ ] Confirm HTTPS-only behavior, DNSSEC, protected or disabled preview deployments, and production samples disabled.
- [ ] Lock the domain registrar. Configure SPF, DKIM, and DMARC to reject spoofed mail if the domain sends mail.
- [ ] Review every page type and browser console, then switch CSP from report-only to enforcing after resolving violations.
- [ ] Provide a real security contact email before creating `security.txt`.
- [ ] Confirm the two current postings with missing review metadata are refreshed or clearly shown as closed historical records.
- [ ] Provide the GitHub username or team to place in `.github/CODEOWNERS`.
- [ ] Review the exact-host list in `reports/strict-hosts-diff.md` before making strict host mode the website default.
