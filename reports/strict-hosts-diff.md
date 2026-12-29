# Exact-host allowlist review

The current website allowlist uses the `.gov.in` suffix for production content. Exact-host mode is available but remains disabled for normal site validation and discovery.

Current production content uses these hosts:

| Host | Current matching rule | Exact-host candidate |
| --- | --- | --- |
| `hppsc.hp.gov.in` | `.gov.in` suffix | yes |
| `hpscb.bank.in` | explicit domain `hpscb.bank.in` | yes |

The shared rules currently contain `hosts: ["hppsc.hp.gov.in", "hpscb.bank.in"]` and `strictHosts: false`. The parser's publish gate forces exact-host validation for the draft being published. The public website default remains unchanged pending the user's review of this host set.

To change the website default, set `strictHosts` to `true` in `shared/allowed-domains.json` after confirming every production URL hostname is listed. Then run `npm run validate`, `npm test`, `npm run audit-domains`, and `npm run build`.
