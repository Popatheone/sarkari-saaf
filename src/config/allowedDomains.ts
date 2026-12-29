import domains from '../../shared/allowed-domains.json' with { type: 'json' };

/**
 * Official domain allowlist for Sarkari Saaf.
 *
 * Every link in `links[].url`, `syllabusPdf`, and `sources[]` must match
 * either an explicit domain or an allowed official suffix below.
 *
 * Placeholder domains (including `example.gov.in`) are strictly rejected.
 */

export const ALLOWED_DOMAIN_SUFFIXES: readonly string[] = domains.suffixes;

export const ALLOWED_EXPLICIT_DOMAINS: readonly string[] = domains.explicit;

export const BLOCKED_PLACEHOLDER_DOMAINS: readonly string[] = [
  'example.gov.in',
  'example.com',
  'example.org',
  'example.net',
  'localhost',
];

export const ALLOWED_EXACT_HOSTS: readonly string[] = domains.hosts ?? [];
export const STRICT_EXACT_HOSTS = domains.strictHosts ?? false;
