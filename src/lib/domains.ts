import {
  ALLOWED_EXACT_HOSTS,
  ALLOWED_DOMAIN_SUFFIXES,
  ALLOWED_EXPLICIT_DOMAINS,
  BLOCKED_PLACEHOLDER_DOMAINS,
  STRICT_EXACT_HOSTS,
} from '../config/allowedDomains.ts';

export interface DomainCheckResult {
  allowed: boolean;
  hostname?: string;
  reason?: string;
}

function normalizeHost(hostname: string): string {
  return hostname.trim().toLowerCase().replace(/\.$/, '');
}

function matchesHostOrSubdomain(host: string, domain: string): boolean {
  return host === domain || host.endsWith(`.${domain}`);
}

export function isPlaceholderHostname(hostname: string): boolean {
  const host = normalizeHost(hostname);
  return BLOCKED_PLACEHOLDER_DOMAINS.some((domain) => matchesHostOrSubdomain(host, domain));
}

export interface AllowlistOptions {
  sampleMode?: boolean;
  strictHosts?: boolean;
}

export function isAllowedUrl(rawUrl: string, options: AllowlistOptions = {}): DomainCheckResult {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { allowed: false, reason: 'Invalid URL syntax' };
  }

  if (parsed.protocol !== 'https:') {
    return {
      allowed: false,
      hostname: parsed.hostname,
      reason: `Unsupported URL protocol "${parsed.protocol}" (expected https:)`,
    };
  }

  if ((parsed.username || parsed.password) || (parsed.port && parsed.port !== '443')) {
    return { allowed: false, hostname: parsed.hostname, reason: 'URL credentials or nonstandard port are not allowed' };
  }

  const host = normalizeHost(parsed.hostname);
  if (!host) {
    return { allowed: false, reason: 'URL is missing a hostname' };
  }

  if (/[\u0080-\uffff]/.test(host) || host.split('.').some((label) => label.startsWith('xn--'))) {
    return { allowed: false, hostname: host, reason: 'Internationalized or punycode hostnames are not allowed' };
  }

  const sampleMode = options.sampleMode ?? false;
  if (isPlaceholderHostname(host) && !sampleMode) {
    return {
      allowed: false,
      hostname: host,
      reason: `"${host}" is a placeholder domain and is strictly disallowed in production`,
    };
  }

  if (isPlaceholderHostname(host) && sampleMode) return { allowed: true, hostname: host };

  if (options.strictHosts ?? STRICT_EXACT_HOSTS) {
    const allowed = ALLOWED_EXACT_HOSTS.some((allowedHost) => host === normalizeHost(allowedHost));
    return allowed
      ? { allowed: true, hostname: host }
      : { allowed: false, hostname: host, reason: `Host "${host}" is not in the exact-host list` };
  }

  const matchesExplicit = ALLOWED_EXPLICIT_DOMAINS.some((domain) =>
    matchesHostOrSubdomain(host, domain.toLowerCase()),
  );
  if (matchesExplicit) {
    return { allowed: true, hostname: host };
  }

  const matchesSuffix = ALLOWED_DOMAIN_SUFFIXES.some((suffix) => {
    const normalizedSuffix = suffix.toLowerCase();
    return host.endsWith(normalizedSuffix) && host.length > normalizedSuffix.length;
  });
  if (matchesSuffix) {
    return { allowed: true, hostname: host };
  }

  return {
    allowed: false,
    hostname: host,
    reason: `Domain "${host}" is not in the official domain allowlist`,
  };
}

export interface JobUrlField {
  field: string;
  url: string;
}

export function extractJobUrls(job: {
  links: Array<{ url: string; label?: string }>;
  syllabusPdf?: string | null;
  sources?: string[];
}): JobUrlField[] {
  const urls: JobUrlField[] = [];

  job.links.forEach((link, idx) => {
    urls.push({ field: `links[${idx}].url`, url: link.url });
  });

  if (job.syllabusPdf) {
    urls.push({ field: 'syllabusPdf', url: job.syllabusPdf });
  }

  (job.sources ?? []).forEach((url, idx) => {
    urls.push({ field: `sources[${idx}]`, url });
  });

  return urls;
}
