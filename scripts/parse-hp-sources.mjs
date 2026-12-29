#!/usr/bin/env node
/**
 * Modular Himachal Pradesh official recruitment source parser.
 *
 * Fetches HTML listing pages defined in data/sources/hp-sources.yaml,
 * extracts notice titles, publication dates (YYYY-MM-DD), advertisement
 * numbers, and direct PDF/notification URLs, deduplicates against existing
 * YAML files in src/content/, and emits review-ready draft YAML files that
 * conform to src/lib/jobSchema.ts and .agents/rules/job-data.md.
 *
 * Usage:
 *   node scripts/parse-hp-sources.mjs
 *   node scripts/parse-hp-sources.mjs --source hppsc --dry-run
 *   node scripts/parse-hp-sources.mjs --out data/drafts/hp --limit 10
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import process from 'node:process';
import { parse as parseYaml, stringify as stringifyYaml } from 'yaml';

const ROOT_DIR = process.cwd();
const DEFAULT_SOURCES_FILE = path.join(ROOT_DIR, 'data', 'sources', 'hp-sources.yaml');
const DEFAULT_ALLOWED_DOMAINS_FILE = path.join(ROOT_DIR, 'shared', 'allowed-domains.json');
const DEFAULT_CONTENT_DIR = path.join(ROOT_DIR, 'src', 'content');
const DEFAULT_OUT_DIR = path.join(ROOT_DIR, 'data', 'drafts', 'hp');
const MAX_REDIRECTS = 5;

const BLOCKED_PLACEHOLDER_DOMAINS = [
  'example.gov.in',
  'example.com',
  'example.org',
  'example.net',
  'localhost',
];

const RECRUITMENT_KEYWORDS = [
  'recruitment',
  'advertisement',
  'advt',
  'vacancy',
  'vacancies',
  'post',
  'posts',
  'walk-in',
  'walk in',
  'application',
  'corrigendum',
  'admit card',
  'result',
  'answer key',
];

const RECRUITMENT_KEYWORD_REGEX = new RegExp(
  `\\b(?:${RECRUITMENT_KEYWORDS.map((kw) => kw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+')).join('|')})\\b`,
  'i',
);

const NOISE_LINK_TEXT = [
  'home',
  'contact us',
  'contact',
  'about us',
  'about',
  'sitemap',
  'site map',
  'privacy policy',
  'terms',
  'disclaimer',
  'feedback',
  'accessibility',
  'screen reader',
  'skip to main',
  'rti',
  'tender',
  'tenders',
  'gallery',
  'login',
  'sign in',
  'register',
];

const MONTHS = {
  jan: 1,
  january: 1,
  feb: 2,
  february: 2,
  mar: 3,
  march: 3,
  apr: 4,
  april: 4,
  may: 5,
  jun: 6,
  june: 6,
  jul: 7,
  july: 7,
  aug: 8,
  august: 8,
  sep: 9,
  sept: 9,
  september: 9,
  oct: 10,
  october: 10,
  nov: 11,
  november: 11,
  dec: 12,
  december: 12,
};

function printHelp() {
  console.log(`Usage: node scripts/parse-hp-sources.mjs [options]

Options:
  --sources <path>      Path to source registry YAML (default: data/sources/hp-sources.yaml)
  --source <id>         Parse only the specified source id (can be repeated)
  --content-dir <path>  Existing content directory for deduplication (default: src/content)
  --out <path>          Output directory for draft YAML files (default: data/drafts/hp)
  --timeout <ms>        Override per-request timeout in milliseconds
  --limit <n>           Maximum draft notices to emit per source (default: 20)
  --browser             Enable optional playwright-core fallback via system Edge/Chrome
  --verbose             Print detailed attempt errors and HTML diagnostics
  --dry-run             Parse and report without writing draft YAML files
  --help                Show this help message
`);
}

function parseArgs(argv) {
  const options = {
    sourcesFile: DEFAULT_SOURCES_FILE,
    sourceIds: [],
    contentDir: DEFAULT_CONTENT_DIR,
    outDir: DEFAULT_OUT_DIR,
    timeoutMs: null,
    limitPerSource: 20,
    browser: false,
    verbose: false,
    dryRun: false,
    help: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') {
      options.help = true;
    } else if (arg === '--dry-run') {
      options.dryRun = true;
    } else if (arg === '--browser') {
      options.browser = true;
    } else if (arg === '--verbose' || arg === '-v') {
      options.verbose = true;
    } else if (arg === '--sources' && argv[i + 1]) {
      options.sourcesFile = path.resolve(argv[++i]);
    } else if (arg === '--source' && argv[i + 1]) {
      options.sourceIds.push(argv[++i]);
    } else if (arg === '--content-dir' && argv[i + 1]) {
      options.contentDir = path.resolve(argv[++i]);
    } else if (arg === '--out' && argv[i + 1]) {
      options.outDir = path.resolve(argv[++i]);
    } else if (arg === '--timeout' && argv[i + 1]) {
      const parsed = Number.parseInt(argv[++i], 10);
      if (Number.isFinite(parsed) && parsed > 0) options.timeoutMs = parsed;
    } else if (arg === '--limit' && argv[i + 1]) {
      const parsed = Number.parseInt(argv[++i], 10);
      if (Number.isFinite(parsed) && parsed > 0) options.limitPerSource = parsed;
    } else {
      throw new Error(`Unknown or incomplete argument: ${arg}`);
    }
  }

  return options;
}

function getTodayIst() {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date());
}

function loadAllowedDomains(filePath = DEFAULT_ALLOWED_DOMAINS_FILE) {
  const raw = JSON.parse(fs.readFileSync(filePath, 'utf-8'));
  return {
    suffixes: (raw.suffixes ?? []).map((s) => s.toLowerCase()),
    explicit: (raw.explicit ?? []).map((d) => d.toLowerCase()),
  };
}

function normalizeHost(hostname) {
  return hostname.trim().toLowerCase().replace(/\.$/, '');
}

function matchesHostOrSubdomain(host, domain) {
  return host === domain || host.endsWith(`.${domain}`);
}

function isAllowedUrl(rawUrl, allowlist) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { allowed: false, reason: 'Invalid URL syntax' };
  }

  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') {
    return { allowed: false, reason: `Unsupported protocol ${parsed.protocol}` };
  }

  const host = normalizeHost(parsed.hostname);
  if (!host) {
    return { allowed: false, reason: 'Missing hostname' };
  }

  if (BLOCKED_PLACEHOLDER_DOMAINS.some((d) => matchesHostOrSubdomain(host, d))) {
    return { allowed: false, reason: `Placeholder domain ${host} is disallowed` };
  }

  if (allowlist.explicit.some((d) => matchesHostOrSubdomain(host, d))) {
    return { allowed: true, hostname: host };
  }

  if (allowlist.suffixes.some((s) => host.endsWith(s) && host.length > s.length)) {
    return { allowed: true, hostname: host };
  }

  return { allowed: false, hostname: host, reason: `Domain "${host}" is not in official allowlist` };
}

function normalizeUrlForDedup(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    parsed.hash = '';
    const host = normalizeHost(parsed.hostname);
    const pathname = parsed.pathname.replace(/\/+$/, '') || '/';
    return `${parsed.protocol}//${host}${pathname}${parsed.search}`;
  } catch {
    return String(rawUrl).trim().toLowerCase();
  }
}

function normalizeTextForDedup(text) {
  return String(text ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function isTlsError(err) {
  const code = err?.code ?? '';
  const message = String(err?.message ?? '');
  return (
    /^(UNABLE_TO_VERIFY_LEAF_SIGNATURE|DEPTH_ZERO_SELF_SIGNED_CERT|SELF_SIGNED_CERT_IN_CHAIN|CERT_HAS_EXPIRED|ERR_TLS_|ERR_SSL_|EPROTO|UNABLE_TO_GET_ISSUER_CERT)/.test(
      code,
    ) || /certificate|tls|ssl|handshake|wrong version number|dh key too small/i.test(message)
  );
}

function mergeSetCookies(cookieJar, setCookieHeader) {
  const entries = Array.isArray(setCookieHeader)
    ? setCookieHeader
    : setCookieHeader
      ? [setCookieHeader]
      : [];

  for (const raw of entries) {
    const firstPair = String(raw).split(';', 1)[0]?.trim();
    if (!firstPair) continue;
    const eqIdx = firstPair.indexOf('=');
    if (eqIdx <= 0) continue;
    const name = firstPair.slice(0, eqIdx).trim();
    const value = firstPair.slice(eqIdx + 1).trim();
    if (name) cookieJar.set(name, value);
  }
}

function formatCookieHeader(cookieJar) {
  if (!cookieJar || cookieJar.size === 0) return null;
  return [...cookieJar.entries()].map(([k, v]) => `${k}=${v}`).join('; ');
}

function createHttpsAgent(transportMode) {
  if (transportMode === 'tls12-legacy') {
    return new https.Agent({
      minVersion: 'TLSv1.2',
      maxVersion: 'TLSv1.2',
      ciphers: 'DEFAULT:@SECLEVEL=1',
      keepAlive: false,
      rejectUnauthorized: false,
      secureOptions: crypto.constants.SSL_OP_LEGACY_SERVER_CONNECT ?? 0,
    });
  }

  if (transportMode === 'legacy-tls') {
    return new https.Agent({
      rejectUnauthorized: false,
      minVersion: 'TLSv1',
      ciphers: 'DEFAULT@SECLEVEL=0',
      keepAlive: false,
      secureOptions:
        (crypto.constants.SSL_OP_LEGACY_SERVER_CONNECT ?? 0) |
        (crypto.constants.SSL_OP_ALLOW_UNSAFE_LEGACY_RENEGOTIATION ?? 0),
    });
  }

  return undefined;
}

function performRequest(targetUrl, { headers, timeoutMs, transportMode }) {
  return new Promise((resolve, reject) => {
    const parsed = new URL(targetUrl);
    const isHttps = parsed.protocol === 'https:';
    const lib = isHttps ? https : http;

    const requestOptions = {
      method: 'GET',
      headers,
      timeout: timeoutMs,
    };

    if (isHttps && transportMode) {
      const agent = createHttpsAgent(transportMode);
      if (agent) requestOptions.agent = agent;
    }

    const req = lib.request(parsed, requestOptions, (res) => {
      const status = res.statusCode ?? 0;
      const setCookie = res.headers['set-cookie'];
      if (status >= 300 && status < 400 && res.headers.location) {
        res.resume();
        resolve({
          redirectUrl: new URL(res.headers.location, parsed).href,
          status,
          setCookie,
        });
        return;
      }

      const chunks = [];
      let totalBytes = 0;
      const maxBytes = 5 * 1024 * 1024; // 5 MB safety cap

      res.on('data', (chunk) => {
        totalBytes += chunk.length;
        if (totalBytes <= maxBytes) {
          chunks.push(chunk);
        } else {
          req.destroy(new Error(`Response exceeded ${maxBytes} bytes`));
        }
      });

      res.on('end', () => {
        resolve({
          status,
          finalUrl: parsed.href,
          contentType: String(res.headers['content-type'] ?? ''),
          setCookie,
          body: Buffer.concat(chunks).toString('utf-8'),
        });
      });
    });

    req.on('timeout', () => {
      req.destroy(new Error(`Request timed out after ${timeoutMs}ms`));
    });

    req.on('error', (err) => {
      reject(err);
    });

    req.end();
  });
}

function extractMetaRefreshUrl(html, baseUrl) {
  const match = String(html ?? '').match(
    /<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*url\s*=\s*([^"';\s>]+)[^"']*["'][^>]*>/i,
  );
  if (!match?.[1]) return null;
  try {
    return new URL(decodeHtmlEntities(match[1]).replace(/^['"]|['"]$/g, ''), baseUrl).href;
  } catch {
    return null;
  }
}

async function fetchUrlFollowingRedirects(initialUrl, { headers, timeoutMs, transportMode, allowlist }) {
  let currentUrl = initialUrl;
  let referer = headers.Referer ?? null;
  const cookieJar = new Map();

  for (let hop = 0; hop <= MAX_REDIRECTS; hop += 1) {
    const check = isAllowedUrl(currentUrl, allowlist);
    if (!check.allowed) {
      throw new Error(`Refusing disallowed URL "${currentUrl}": ${check.reason}`);
    }

    const hopHeaders = { ...headers };
    if (referer) hopHeaders.Referer = referer;
    const cookieHeader = formatCookieHeader(cookieJar);
    if (cookieHeader) hopHeaders.Cookie = cookieHeader;

    const result = await performRequest(currentUrl, {
      headers: hopHeaders,
      timeoutMs,
      transportMode,
    });
    mergeSetCookies(cookieJar, result.setCookie);

    if (result.redirectUrl) {
      referer = currentUrl;
      currentUrl = result.redirectUrl;
      continue;
    }

    if (result.status < 200 || result.status >= 300) {
      throw new Error(`HTTP ${result.status} from ${currentUrl}`);
    }

    // Follow HTML <meta http-equiv="refresh"> redirects on thin shell pages.
    if (Buffer.byteLength(result.body, 'utf-8') < 4096) {
      const metaUrl = extractMetaRefreshUrl(result.body, result.finalUrl);
      if (metaUrl && metaUrl !== currentUrl) {
        referer = currentUrl;
        currentUrl = metaUrl;
        continue;
      }
    }

    return result;
  }

  throw new Error(`Too many redirects (>${MAX_REDIRECTS}) from ${initialUrl}`);
}

async function fetchSourceWithFallback(source, defaults, allowlist) {
  const timeoutMs = source.timeoutMs ?? defaults.timeoutMs ?? 20000;
  const userAgent =
    source.userAgent ??
    defaults.userAgent ??
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
  const allowLegacyTls = source.allowLegacyTls ?? defaults.allowLegacyTls ?? false;
  const allowHttpFallback = source.allowHttpFallback ?? defaults.allowHttpFallback ?? false;
  const configuredTransport = source.transportMode ?? defaults.transportMode ?? null;

  let defaultReferer;
  try {
    defaultReferer = `${new URL(source.url).origin}/`;
  } catch {
    defaultReferer = source.url;
  }

  const headers = {
    'User-Agent': userAgent,
    Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
    Referer: source.referer ?? defaultReferer,
    'Cache-Control': 'no-cache',
    'Upgrade-Insecure-Requests': '1',
  };

  const candidates = [source.url, ...(source.fallbackUrls ?? [])];
  if (allowHttpFallback && source.url.startsWith('https://')) {
    const httpUrl = source.url.replace(/^https:\/\//, 'http://');
    if (!candidates.includes(httpUrl)) {
      candidates.push(httpUrl);
    }
  }

  const attempts = [];
  for (const candidateUrl of candidates) {
    const isHttps = candidateUrl.startsWith('https://');
    const primaryTransport = isHttps ? configuredTransport : null;
    const primaryModeLabel = !isHttps
      ? 'http-fallback'
      : primaryTransport === 'tls12-legacy'
        ? 'tls12-legacy'
        : 'https-strict';

    // 1. Primary attempt (strict HTTPS, configured tls12-legacy, or HTTP fallback)
    try {
      const response = await fetchUrlFollowingRedirects(candidateUrl, {
        headers,
        timeoutMs,
        transportMode: primaryTransport,
        allowlist,
      });
      return {
        ...response,
        mode: primaryModeLabel,
        attempts,
      };
    } catch (err) {
      attempts.push({ url: candidateUrl, mode: primaryModeLabel, error: err.message });

      // 2. Graceful legacy TLS retry for .hp.gov.in / legacy govt servers
      if (
        allowLegacyTls &&
        isHttps &&
        primaryTransport !== 'tls12-legacy' &&
        isTlsError(err)
      ) {
        try {
          const response = await fetchUrlFollowingRedirects(candidateUrl, {
            headers,
            timeoutMs,
            transportMode: 'legacy-tls',
            allowlist,
          });
          return {
            ...response,
            mode: 'https-legacy-tls',
            attempts,
          };
        } catch (tlsErr) {
          attempts.push({ url: candidateUrl, mode: 'legacy-tls', error: tlsErr.message });
        }
      }
    }
  }

  const lastError = attempts.at(-1)?.error ?? 'All fetch attempts failed';
  const error = new Error(lastError);
  error.attempts = attempts;
  throw error;
}

function findSystemBrowserExecutable() {
  const candidates =
    process.platform === 'win32'
      ? [
          path.join(process.env['ProgramFiles(x86)'] ?? 'C:\\Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
          path.join(process.env.ProgramFiles ?? 'C:\\Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
          path.join(process.env.ProgramFiles ?? 'C:\\Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe'),
          path.join(process.env['ProgramFiles(x86)'] ?? 'C:\\Program Files (x86)', 'Google', 'Chrome', 'Application', 'chrome.exe'),
          ...(process.env.LOCALAPPDATA
            ? [path.join(process.env.LOCALAPPDATA, 'Google', 'Chrome', 'Application', 'chrome.exe')]
            : []),
        ]
      : [
          '/usr/bin/google-chrome',
          '/usr/bin/chromium',
          '/usr/bin/chromium-browser',
          '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
          '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        ];

  return candidates.find((p) => fs.existsSync(p)) ?? null;
}

async function fetchSourceWithBrowser(source, defaults, allowlist) {
  const executablePath = findSystemBrowserExecutable();
  if (!executablePath) {
    throw new Error('No system-installed Edge or Chrome executable found for --browser fallback.');
  }

  let chromium;
  try {
    ({ chromium } = await import('playwright-core'));
  } catch {
    throw new Error(
      'Optional package "playwright-core" is not installed. Run "npm install --no-save playwright-core" to use --browser fallback.',
    );
  }

  const check = isAllowedUrl(source.url, allowlist);
  if (!check.allowed) {
    throw new Error(`Refusing disallowed URL "${source.url}": ${check.reason}`);
  }

  const timeoutMs = source.timeoutMs ?? defaults.timeoutMs ?? 25000;
  let browser;
  try {
    browser = await chromium.launch({
      executablePath,
      headless: true,
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
    const page = await browser.newPage();
    await page.goto(source.url, { waitUntil: 'networkidle', timeout: timeoutMs });
    const finalUrl = page.url();
    const finalCheck = isAllowedUrl(finalUrl, allowlist);
    if (!finalCheck.allowed) {
      throw new Error(`Refusing disallowed redirect URL "${finalUrl}": ${finalCheck.reason}`);
    }
    const body = await page.content();
    return {
      status: 200,
      finalUrl,
      contentType: 'text/html',
      body,
      mode: 'browser-playwright',
      attempts: [],
    };
  } finally {
    if (browser) await browser.close();
  }
}

function decodeHtmlEntities(input) {
  return String(input ?? '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => {
      const code = Number.parseInt(hex, 16);
      return Number.isFinite(code) ? String.fromCodePoint(code) : '';
    })
    .replace(/&#(\d+);/g, (_, dec) => {
      const code = Number.parseInt(dec, 10);
      return Number.isFinite(code) ? String.fromCodePoint(code) : '';
    });
}

function stripTags(html) {
  return decodeHtmlEntities(
    String(html ?? '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/\s+/g, ' ')
      .trim(),
  );
}

function sanitizeHtml(html) {
  return String(html ?? '')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, ' ');
}

function isValidCalendarDate(year, month, day) {
  if (year < 2000 || year > 2100 || month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const dt = new Date(Date.UTC(year, month - 1, day));
  return (
    dt.getUTCFullYear() === year &&
    dt.getUTCMonth() === month - 1 &&
    dt.getUTCDate() === day
  );
}

function toIsoDate(year, month, day) {
  const y = String(year).padStart(4, '0');
  const m = String(month).padStart(2, '0');
  const d = String(day).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export function extractIsoDate(text) {
  const clean = String(text ?? '').replace(/\s+/g, ' ');

  // 1. YYYY-MM-DD or YYYY/MM/DD
  const isoMatch = clean.match(/\b(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b/);
  if (isoMatch) {
    const year = Number.parseInt(isoMatch[1], 10);
    const month = Number.parseInt(isoMatch[2], 10);
    const day = Number.parseInt(isoMatch[3], 10);
    if (isValidCalendarDate(year, month, day)) return toIsoDate(year, month, day);
  }

  // 2. DD-MM-YYYY, DD/MM/YYYY, DD.MM.YYYY
  const dmyMatch = clean.match(/\b(0?[1-9]|[12]\d|3[01])[-/.](0?[1-9]|1[0-2])[-/.](20\d{2})\b/);
  if (dmyMatch) {
    const day = Number.parseInt(dmyMatch[1], 10);
    const month = Number.parseInt(dmyMatch[2], 10);
    const year = Number.parseInt(dmyMatch[3], 10);
    if (isValidCalendarDate(year, month, day)) return toIsoDate(year, month, day);
  }

  // 3. DD Mon YYYY / DD Month YYYY
  const dMonYMatch = clean.match(
    /\b(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})[.,]?\s+(20\d{2})\b/,
  );
  if (dMonYMatch) {
    const day = Number.parseInt(dMonYMatch[1], 10);
    const monthKey = dMonYMatch[2].toLowerCase();
    const month = MONTHS[monthKey];
    const year = Number.parseInt(dMonYMatch[3], 10);
    if (month && isValidCalendarDate(year, month, day)) return toIsoDate(year, month, day);
  }

  // 4. Mon DD, YYYY / Month DD, YYYY
  const monDYMatch = clean.match(
    /\b([A-Za-z]{3,9})\s+(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?,\s*(20\d{2})\b/,
  );
  if (monDYMatch) {
    const monthKey = monDYMatch[1].toLowerCase();
    const month = MONTHS[monthKey];
    const day = Number.parseInt(monDYMatch[2], 10);
    const year = Number.parseInt(monDYMatch[3], 10);
    if (month && isValidCalendarDate(year, month, day)) return toIsoDate(year, month, day);
  }

  return null;
}

export function extractAdvertisementNumber(text) {
  const clean = String(text ?? '').replace(/\s+/g, ' ');
  const patterns = [
    /\b(?:Advt\.?|Advertisement|Adv\.?)\s*(?:No\.?|Number)?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9/\-._()]{2,40})/i,
    /\b(?:Notification|Notice)\s*No\.?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9/\-._()]{2,40})/i,
    /\bNo\.?\s*([A-Z]{2,}[A-Za-z0-9/\-._()]{2,40})/,
  ];

  for (const pattern of patterns) {
    const match = clean.match(pattern);
    if (match?.[1]) {
      return match[1].replace(/[.,;:]+$/, '');
    }
  }

  return null;
}

function getBaseUrl(html, fallbackUrl) {
  const baseMatch = html.match(/<base\b[^>]*href\s*=\s*["']([^"']+)["'][^>]*>/i);
  if (baseMatch?.[1]) {
    try {
      return new URL(decodeHtmlEntities(baseMatch[1]), fallbackUrl).href;
    } catch {
      return fallbackUrl;
    }
  }
  return fallbackUrl;
}

function isLikelyRecruitmentNotice(title, url) {
  const lowerTitle = title.toLowerCase();
  const lowerUrl = url.toLowerCase();

  if (!title || title.length < 6) return false;
  if (NOISE_LINK_TEXT.includes(lowerTitle.trim())) return false;
  if (/^(mailto:|tel:|javascript:|#)/i.test(lowerUrl)) return false;

  return RECRUITMENT_KEYWORD_REGEX.test(lowerTitle) || RECRUITMENT_KEYWORD_REGEX.test(lowerUrl);
}

function extractSurroundingContext(html, matchIndex, matchLength) {
  const before = html.slice(Math.max(0, matchIndex - 320), matchIndex);
  const after = html.slice(matchIndex + matchLength, matchIndex + matchLength + 320);

  // Prefer the enclosing <tr> or <li> block when available.
  const trStart = before.lastIndexOf('<tr');
  const trEnd = after.indexOf('</tr>');
  if (trStart !== -1 && trEnd !== -1) {
    return stripTags(before.slice(trStart) + html.slice(matchIndex, matchIndex + matchLength) + after.slice(0, trEnd + 5));
  }

  const liStart = before.lastIndexOf('<li');
  const liEnd = after.indexOf('</li>');
  if (liStart !== -1 && liEnd !== -1) {
    return stripTags(before.slice(liStart) + html.slice(matchIndex, matchIndex + matchLength) + after.slice(0, liEnd + 5));
  }

  return stripTags(before + html.slice(matchIndex, matchIndex + matchLength) + after);
}

export function extractNoticesFromHtml(html, pageUrl, allowlist) {
  const cleaned = sanitizeHtml(html);
  const baseUrl = getBaseUrl(cleaned, pageUrl);
  const notices = [];
  const seenUrls = new Set();

  const anchorRegex = /<a\b([^>]*?)href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))([^>]*)>([\s\S]*?)<\/a>/gi;
  let match;

  while ((match = anchorRegex.exec(cleaned)) !== null) {
    const rawHref = decodeHtmlEntities(match[2] ?? match[3] ?? match[4] ?? '').trim();
    if (!rawHref || /^(mailto:|tel:|javascript:|#)/i.test(rawHref)) continue;

    let resolvedUrl;
    try {
      resolvedUrl = new URL(rawHref, baseUrl).href;
    } catch {
      continue;
    }

    const domainCheck = isAllowedUrl(resolvedUrl, allowlist);
    if (!domainCheck.allowed) continue;

    const attrs = `${match[1] ?? ''} ${match[5] ?? ''}`;
    const titleAttrMatch = attrs.match(/\btitle\s*=\s*(?:"([^"]*)"|'([^']*)')/i);
    const linkText = stripTags(match[6]);
    const isGenericActionText = /^(view|download|click here|read more|more|link|pdf|open|details?)$/i.test(linkText);
    const titleAttr = decodeHtmlEntities(titleAttrMatch?.[1] ?? titleAttrMatch?.[2] ?? '').trim();
    const context = extractSurroundingContext(cleaned, match.index, match[0].length);

    let title;
    if (linkText && linkText.length >= 6 && !isGenericActionText) {
      title = linkText;
    } else if (titleAttr && titleAttr.length >= 6 && !/^(view|download|click here|read more|pdf)$/i.test(titleAttr)) {
      title = titleAttr;
    } else {
      title = context
        .replace(/^\d+\s+/, '')
        .replace(/\s+(?:view|download|click here|read more)$/i, '')
        .trim();
    }

    if (!isLikelyRecruitmentNotice(title, resolvedUrl)) continue;

    const dedupKey = normalizeUrlForDedup(resolvedUrl);
    if (seenUrls.has(dedupKey)) continue;
    seenUrls.add(dedupKey);

    const publishedDate = extractIsoDate(title) ?? extractIsoDate(context);
    const advertisementNumber =
      extractAdvertisementNumber(title) ?? extractAdvertisementNumber(context);

    notices.push({
      title: title.slice(0, 220),
      url: resolvedUrl,
      isPdf: /\.pdf($|\?|#)/i.test(resolvedUrl),
      publishedDate,
      advertisementNumber,
    });
  }

  return notices;
}

function collectYamlFiles(dirPath) {
  if (!fs.existsSync(dirPath)) return [];
  const files = [];
  for (const entry of fs.readdirSync(dirPath, { withFileTypes: true })) {
    const fullPath = path.join(dirPath, entry.name);
    if (entry.isDirectory()) {
      files.push(...collectYamlFiles(fullPath));
    } else if (entry.isFile() && /\.(yaml|yml)$/i.test(entry.name)) {
      files.push(fullPath);
    }
  }
  return files;
}

function buildExistingIndex(contentDir) {
  const index = {
    ids: new Set(),
    urls: new Set(),
    advertisementNumbers: new Set(),
    titles: new Set(),
  };

  for (const filePath of collectYamlFiles(contentDir)) {
    try {
      const raw = fs.readFileSync(filePath, 'utf-8');
      const doc = parseYaml(raw);
      if (!doc || typeof doc !== 'object') continue;

      if (doc.id) index.ids.add(String(doc.id).trim().toLowerCase());
      if (doc.title) index.titles.add(normalizeTextForDedup(doc.title));
      if (doc.advertisementNumber) {
        index.advertisementNumbers.add(normalizeTextForDedup(doc.advertisementNumber));
      }
      if (doc.syllabusPdf) index.urls.add(normalizeUrlForDedup(doc.syllabusPdf));
      for (const link of Array.isArray(doc.links) ? doc.links : []) {
        if (link?.url) index.urls.add(normalizeUrlForDedup(link.url));
      }
      for (const src of Array.isArray(doc.sources) ? doc.sources : []) {
        if (typeof src === 'string') index.urls.add(normalizeUrlForDedup(src));
      }
    } catch (err) {
      console.warn(`[warn] Could not read existing content file ${filePath}: ${err.message}`);
    }
  }

  return index;
}

function isDuplicateNotice(notice, existingIndex) {
  const normUrl = normalizeUrlForDedup(notice.url);
  if (existingIndex.urls.has(normUrl)) return 'url';

  if (notice.advertisementNumber) {
    const normAdv = normalizeTextForDedup(notice.advertisementNumber);
    if (normAdv && existingIndex.advertisementNumbers.has(normAdv)) return 'advertisementNumber';
  }

  const normTitle = normalizeTextForDedup(notice.title);
  if (normTitle && existingIndex.titles.has(normTitle)) return 'title';

  return null;
}

function slugifyId(sourceId, notice, fallbackDate) {
  const year = (notice.publishedDate ?? fallbackDate).slice(0, 4);
  const slugBase = notice.title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
    .replace(/-+$/, '');
  const hash = crypto
    .createHash('sha1')
    .update(normalizeUrlForDedup(notice.url))
    .digest('hex')
    .slice(0, 6);

  return `${sourceId}-${slugBase || 'notice'}-${year}-${hash}`
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-+|-+$/g, '');
}

function buildDraftJob(source, notice, todayIst) {
  const id = slugifyId(source.id, notice, todayIst);
  const cycleYear = (notice.publishedDate ?? todayIst).slice(0, 4);
  const hasExtractedDate = Boolean(notice.publishedDate);
  const notificationDate = notice.publishedDate ?? todayIst;

  const draft = {
    id,
    title: notice.title,
    shortTitle: notice.title.length > 72 ? `${notice.title.slice(0, 69).trim()}...` : notice.title,
    cycle: cycleYear,
    ...(notice.advertisementNumber ? { advertisementNumber: notice.advertisementNumber } : {}),
    organization: source.organization,
    department: source.department,
    category: source.category ?? ['state'],
    state: 'Himachal Pradesh',
    vacancies: null,
    status: 'auto',
    summary: `Draft extracted from ${source.name}. Review the official notification before publishing.`,
    importantDates: [
      {
        label: 'Notification released',
        type: 'notification',
        date: notificationDate,
        ...(hasExtractedDate
          ? {}
          : {
              note: 'Publication date was not detected on the listing page; verify from the official PDF before publishing.',
            }),
      },
      {
        label: 'Last date to apply',
        type: 'application-end',
        date: null,
        note: 'Verify exact closing date and time from the official notification.',
      },
    ],
    links: [
      {
        label: notice.isPdf ? 'Official notification (PDF)' : 'Official notice link',
        stage: 'notification',
        url: notice.url,
        lastVerified: todayIst,
      },
      ...(normalizeUrlForDedup(notice.url) !== normalizeUrlForDedup(source.url)
        ? [
            {
              label: `${source.name} portal`,
              stage: 'other',
              url: source.url,
              lastVerified: todayIst,
            },
          ]
        : []),
    ],
    updates: [
      {
        date: todayIst,
        text: `Draft discovered by parse-hp-sources.mjs from ${source.id}. Pending human review.`,
      },
    ],
    sources: [source.url],
    sample: false,
    lastReviewed: todayIst,
  };

  return draft;
}

function loadSourcesRegistry(sourcesFile) {
  const raw = fs.readFileSync(sourcesFile, 'utf-8');
  const data = parseYaml(raw);
  if (!data || !Array.isArray(data.sources)) {
    throw new Error(`Invalid sources registry in ${sourcesFile}: expected "sources" array.`);
  }
  return {
    defaults: data.defaults ?? {},
    sources: data.sources,
  };
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  if (options.help) {
    printHelp();
    return;
  }

  const todayIst = getTodayIst();
  const allowlist = loadAllowedDomains();
  const registry = loadSourcesRegistry(options.sourcesFile);
  const existingIndex = buildExistingIndex(options.contentDir);

  const selectedSources =
    options.sourceIds.length > 0
      ? registry.sources.filter((s) => options.sourceIds.includes(s.id))
      : registry.sources;

  if (selectedSources.length === 0) {
    throw new Error(`No matching sources found for filter: ${options.sourceIds.join(', ')}`);
  }

  if (!options.dryRun) {
    fs.mkdirSync(options.outDir, { recursive: true });
  }

  const report = {
    generatedAtIst: todayIst,
    dryRun: options.dryRun,
    sourcesFile: path.relative(ROOT_DIR, options.sourcesFile),
    outputDir: path.relative(ROOT_DIR, options.outDir),
    sources: [],
    totalDrafts: 0,
    totalDuplicates: 0,
  };

  for (const source of selectedSources) {
    const sourceReport = {
      id: source.id,
      url: source.url,
      status: 'ok',
      fetchMode: null,
      extracted: 0,
      duplicates: 0,
      drafts: [],
      error: null,
    };

    try {
      const effectiveDefaults = {
        ...registry.defaults,
        ...(options.timeoutMs ? { timeoutMs: options.timeoutMs } : {}),
      };
      let fetched = await fetchSourceWithFallback(source, effectiveDefaults, allowlist);
      let notices = extractNoticesFromHtml(fetched.body, fetched.finalUrl, allowlist);

      if (options.browser && notices.length === 0 && source.browserFallback) {
        try {
          const browserFetched = await fetchSourceWithBrowser(source, effectiveDefaults, allowlist);
          fetched = browserFetched;
          notices = extractNoticesFromHtml(fetched.body, fetched.finalUrl, allowlist);
        } catch (browserErr) {
          console.warn(`[warn] ${source.id}: --browser fallback unavailable: ${browserErr.message}`);
        }
      }

      sourceReport.fetchMode = fetched.mode;

      if (fetched.mode !== 'https-strict') {
        console.warn(`[warn] ${source.id}: fetched via fallback mode "${fetched.mode}" (${fetched.finalUrl})`);
      }

      sourceReport.extracted = notices.length;

      let emittedForSource = 0;
      for (const notice of notices) {
        const dupReason = isDuplicateNotice(notice, existingIndex);
        if (dupReason) {
          sourceReport.duplicates += 1;
          report.totalDuplicates += 1;
          continue;
        }

        if (emittedForSource >= options.limitPerSource) break;

        const draft = buildDraftJob(source, notice, todayIst);
        const fileName = `${draft.id}.yaml`;
        const filePath = path.join(options.outDir, fileName);

        // Register in index to avoid duplicates within the same run.
        existingIndex.ids.add(draft.id);
        existingIndex.urls.add(normalizeUrlForDedup(notice.url));
        if (notice.advertisementNumber) {
          existingIndex.advertisementNumbers.add(normalizeTextForDedup(notice.advertisementNumber));
        }
        existingIndex.titles.add(normalizeTextForDedup(notice.title));

        if (!options.dryRun) {
          const header = [
            '# DRAFT generated by scripts/parse-hp-sources.mjs',
            '# Review dates, fees, eligibility, vacancies, and PDF contents before moving to src/content/jobs/',
            '',
          ].join('\n');
          fs.writeFileSync(filePath, `${header}${stringifyYaml(draft, { lineWidth: 100 })}`, 'utf-8');
        }

        sourceReport.drafts.push({
          id: draft.id,
          file: fileName,
          title: draft.title,
          publishedDate: notice.publishedDate,
          advertisementNumber: notice.advertisementNumber,
          url: notice.url,
        });
        emittedForSource += 1;
        report.totalDrafts += 1;
      }

      console.log(
        `[ok] ${source.id}: mode=${fetched.mode}, extracted=${sourceReport.extracted}, duplicates=${sourceReport.duplicates}, drafts=${sourceReport.drafts.length}`,
      );
      if (options.verbose && sourceReport.extracted === 0) {
        const anchorCount = (fetched.body.match(/<a\b/gi) ?? []).length;
        const pdfCount = (fetched.body.match(/\.pdf\b/gi) ?? []).length;
        const titleMatch = fetched.body.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
        const pageTitle = titleMatch ? stripTags(titleMatch[1]).slice(0, 80) : '(no title)';
        console.log(
          `       url=${fetched.finalUrl}, bytes=${Buffer.byteLength(fetched.body, 'utf-8')}, contentType=${fetched.contentType || 'unknown'}, anchors=${anchorCount}, pdfRefs=${pdfCount}, title="${pageTitle}"`,
        );
      }
    } catch (err) {
      sourceReport.status = 'error';
      sourceReport.error = err.message;
      sourceReport.attempts = err.attempts ?? [];
      console.error(`[error] ${source.id}: ${err.message}`);
      if (options.verbose || (err.attempts && err.attempts.length > 1)) {
        for (const attempt of err.attempts ?? []) {
          console.error(`        - [${attempt.mode}] ${attempt.url}: ${attempt.error}`);
        }
      }
    }

    report.sources.push(sourceReport);
  }

  if (!options.dryRun) {
    const summaryPath = path.join(options.outDir, 'summary.json');
    fs.writeFileSync(summaryPath, `${JSON.stringify(report, null, 2)}\n`, 'utf-8');
  }

  console.log(
    `\nFinished: ${report.totalDrafts} draft(s) ${options.dryRun ? 'found (dry-run)' : `written to ${report.outputDir}`}, ${report.totalDuplicates} duplicate(s) skipped.`,
  );
}

main().catch((err) => {
  console.error(`[fatal] ${err.message}`);
  process.exit(1);
});
