import fs from 'node:fs';
import path from 'node:path';
import { parseDocument } from 'yaml';
import { getTodayIST } from '../src/lib/dates.ts';
import { extractJobUrls, isAllowedUrl } from '../src/lib/domains.ts';
import { jobSchema, type JobPosting } from '../src/lib/jobSchema.ts';
import {
  buildLinkCheckReport,
  classifyHttpResponse,
  extractErrorMessage,
  formatMarkdownReport,
  isTlsChainError,
  isLegacyRenegotiationError,
  type LinkCheckResult,
} from '../src/lib/linkCheck.ts';

const REQUEST_TIMEOUT_MS = 15_000;
const MAX_RETRIES = 2; // 3 total attempts
const MAX_REDIRECTS = 5;
const CONCURRENCY = 2;
const BACKOFF_MS = [1000, 2500] as const;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const STRICT_HOSTS = process.env.SARKARI_SAAF_STRICT_HOSTS === 'true';

const REALISTIC_HEADERS: Record<string, string> = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
  Accept: 'text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8',
  'Accept-Language': 'en-IN,en;q=0.9,hi;q=0.8',
};

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function parseYamlFile(raw: string): unknown {
  const doc = parseDocument(raw, {
    customTags: ['timestamp'],
    merge: true,
    schema: 'core',
  });
  if (doc.errors.length > 0) {
    throw doc.errors[0];
  }
  if (doc.contents === null) {
    return undefined;
  }
  return doc.toJS();
}

async function fetchWithTimeout(
  url: string,
  method: 'HEAD' | 'GET',
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    return await fetch(url, {
      method,
      headers: REALISTIC_HEADERS,
      redirect: 'manual',
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function fetchFollowAllowlisted(
  initialUrl: string,
  method: 'HEAD' | 'GET',
): Promise<
  | { kind: 'response'; response: Response; finalUrl: string; redirected: boolean }
  | { kind: 'blocked-redirect'; finalUrl: string; httpStatus: number; reason: string }
  | { kind: 'bad-redirect'; finalUrl: string; httpStatus: number; detail: string }
> {
  let currentUrl = initialUrl;
  let currentMethod: 'HEAD' | 'GET' = method;
  let redirected = false;

  for (let hop = 0; hop <= MAX_REDIRECTS; hop += 1) {
    const response = await fetchWithTimeout(currentUrl, currentMethod);
    if (!REDIRECT_STATUSES.has(response.status)) {
      return { kind: 'response', response, finalUrl: currentUrl, redirected };
    }

    const location = response.headers.get('location');
    await response.body?.cancel().catch(() => {});
    if (!location) {
      return {
        kind: 'bad-redirect',
        finalUrl: currentUrl,
        httpStatus: response.status,
        detail: `HTTP ${response.status} redirect missing Location header`,
      };
    }

    let nextUrl: string;
    try {
      nextUrl = new URL(location, currentUrl).toString();
    } catch {
      return {
        kind: 'bad-redirect',
        finalUrl: currentUrl,
        httpStatus: response.status,
        detail: `HTTP ${response.status} redirect has invalid Location URL`,
      };
    }

    const domainCheck = isAllowedUrl(nextUrl, { strictHosts: STRICT_HOSTS });
    if (!domainCheck.allowed) {
      return {
        kind: 'blocked-redirect',
        finalUrl: nextUrl,
        httpStatus: response.status,
        reason: domainCheck.reason ?? 'Disallowed redirect target',
      };
    }

    if (response.status === 303) {
      currentMethod = 'GET';
    }
    currentUrl = nextUrl;
    redirected = true;
  }

  return {
    kind: 'bad-redirect',
    finalUrl: currentUrl,
    httpStatus: 302,
    detail: `Exceeded maximum redirect limit (${MAX_REDIRECTS})`,
  };
}

async function checkSingleUrlOnce(
  url: string,
): Promise<Omit<LinkCheckResult, 'jobId' | 'jobTitle' | 'cycle' | 'field' | 'url' | 'attempts'>> {
  let outcome: Awaited<ReturnType<typeof fetchFollowAllowlisted>>;

  try {
    outcome = await fetchFollowAllowlisted(url, 'HEAD');
    if (outcome.kind === 'response') {
      const shouldFallbackGet =
        outcome.response.status === 405 ||
        outcome.response.status === 403 ||
        outcome.response.status === 400 ||
        outcome.response.status === 501;

      if (shouldFallbackGet) {
        await outcome.response.body?.cancel().catch(() => {});
        outcome = await fetchFollowAllowlisted(url, 'GET');
      }
    }
  } catch (headErr) {
    // Some government servers reset HEAD connections; fall back to GET before classifying
    if (isTlsChainError(headErr)) {
      return {
        status: 'blocked/manual-verify',
        detail: `TLS chain error: ${extractErrorMessage(headErr)}`,
      };
    }
    if (isLegacyRenegotiationError(headErr)) {
      return { status: 'unverified', detail: 'Could not be checked: server requires unsafe legacy TLS renegotiation' };
    }

    try {
      outcome = await fetchFollowAllowlisted(url, 'GET');
    } catch (getErr) {
      if (isTlsChainError(getErr)) {
        return {
          status: 'blocked/manual-verify',
          detail: `TLS chain error: ${extractErrorMessage(getErr)}`,
        };
      }
      if (isLegacyRenegotiationError(getErr)) {
        return { status: 'unverified', detail: 'Could not be checked: server requires unsafe legacy TLS renegotiation' };
      }
      const msg = extractErrorMessage(getErr);
      const isTimeout =
        (getErr instanceof Error && getErr.name === 'AbortError') ||
        msg.toLowerCase().includes('aborted');
      return {
        status: 'unreachable/timeout',
        detail: isTimeout ? `Timed out after ${REQUEST_TIMEOUT_MS / 1000}s` : msg,
      };
    }
  }

  if (outcome.kind === 'blocked-redirect') {
    return {
      status: 'redirected',
      httpStatus: outcome.httpStatus,
      finalUrl: outcome.finalUrl,
      redirectOutsideAllowlist: true,
      detail: `Off-allowlist redirect blocked before connecting to ${outcome.finalUrl} (${outcome.reason})`,
    };
  }

  if (outcome.kind === 'bad-redirect') {
    return {
      status: 'unreachable/timeout',
      httpStatus: outcome.httpStatus,
      finalUrl: outcome.finalUrl,
      detail: outcome.detail,
    };
  }

  const { response, finalUrl, redirected } = outcome;
  try {
    await response.body?.cancel().catch(() => {});
  } catch {
    // Ignore body cancellation errors
  }

  const classified = classifyHttpResponse({
    originalUrl: url,
    finalUrl,
    redirected,
    httpStatus: response.status,
    strictHosts: STRICT_HOSTS,
  });

  return {
    status: classified.status,
    httpStatus: response.status,
    finalUrl: classified.finalUrl,
    redirectOutsideAllowlist: classified.redirectOutsideAllowlist,
    detail: classified.detail,
  };
}

async function checkUrlWithRetries(
  url: string,
): Promise<Omit<LinkCheckResult, 'jobId' | 'jobTitle' | 'cycle' | 'field' | 'url'>> {
  let lastOutcome: Omit<LinkCheckResult, 'jobId' | 'jobTitle' | 'cycle' | 'field' | 'url' | 'attempts'> | null =
    null;

  for (let attempt = 1; attempt <= MAX_RETRIES + 1; attempt += 1) {
    const outcome = await checkSingleUrlOnce(url);
    lastOutcome = outcome;

    const shouldRetry =
      attempt <= MAX_RETRIES &&
      (outcome.status === 'unreachable/timeout' ||
        outcome.status === 'server-error' ||
        outcome.httpStatus === 429);

    if (!shouldRetry) {
      return { ...outcome, attempts: attempt };
    }

    const delayMs = BACKOFF_MS[attempt - 1] ?? 2500;
    await sleep(delayMs);
  }

  return {
    ...(lastOutcome ?? { status: 'unreachable/timeout', detail: 'Unknown failure' }),
    attempts: MAX_RETRIES + 1,
  };
}

function loadTargetJobs(jobsDir: string, filterId?: string, targetFile?: string): JobPosting[] {
  const files = targetFile
    ? [path.resolve(targetFile)]
    : fs.readdirSync(jobsDir, { withFileTypes: true })
        .filter((e) => e.isFile() && e.name.endsWith('.yaml'))
        .map((e) => path.join(jobsDir, e.name))
        .sort();

  const jobs: JobPosting[] = [];

  for (const filePath of files) {
    const fileName = path.basename(filePath);
    const raw = fs.readFileSync(filePath, 'utf-8');
    const parsed = jobSchema.safeParse(parseYamlFile(raw));
    if (!parsed.success) {
      throw new Error(`Invalid YAML schema in ${fileName}; run \`npm run validate\` first.`);
    }

    const job = parsed.data;
    if (filterId && job.id !== filterId) continue;
    jobs.push(job);
  }

  return jobs;
}

async function main(): Promise<void> {
  const args = process.argv.slice(2);
  const idFlagIdx = args.indexOf('--id');
  const filterId = idFlagIdx >= 0 ? args[idFlagIdx + 1] : undefined;

  const rootDir = process.cwd();
  const jobsDir = path.join(rootDir, 'src', 'content', 'jobs');
  const reportsDir = path.join(rootDir, 'reports');
  const targetFile = process.env.SARKARI_SAAF_LINK_CHECK_FILE;

  const jobs = loadTargetJobs(jobsDir, filterId, targetFile);

  interface WorkItem {
    job: JobPosting;
    field: string;
    url: string;
  }

  const workItems: WorkItem[] = [];
  for (const job of jobs) {
    for (const { field, url } of extractJobUrls(job)) {
      workItems.push({ job, field, url });
    }
  }

  // Deduplicate actual network fetches by URL
  const uniqueUrls = Array.from(new Set(workItems.map((item) => item.url)));
  const cachedResults = new Map<
    string,
    Omit<LinkCheckResult, 'jobId' | 'jobTitle' | 'cycle' | 'field' | 'url'>
  >();

  let cursor = 0;
  async function worker(): Promise<void> {
    while (cursor < uniqueUrls.length) {
      const idx = cursor;
      cursor += 1;
      const url = uniqueUrls[idx];
      const res = await checkUrlWithRetries(url);
      cachedResults.set(url, res);
    }
  }

  const workerCount = Math.min(CONCURRENCY, Math.max(1, uniqueUrls.length));
  await Promise.all(Array.from({ length: workerCount }, () => worker()));

  const results: LinkCheckResult[] = workItems.map((item) => {
    const outcome = cachedResults.get(item.url) ?? {
      status: 'unreachable/timeout' as const,
      attempts: 1,
      detail: 'Missing cached outcome',
    };

    return {
      jobId: item.job.id,
      jobTitle: item.job.title,
      cycle: item.job.cycle,
      field: item.field,
      url: item.url,
      ...outcome,
    };
  });

  const report = buildLinkCheckReport({
    results,
    generatedAtUtc: new Date().toISOString(),
    generatedDateIst: getTodayIST(),
  });

  fs.mkdirSync(reportsDir, { recursive: true });
  const mdPath = path.join(reportsDir, 'link-check.md');
  const jsonPath = path.join(reportsDir, 'link-check.json');

  fs.writeFileSync(mdPath, formatMarkdownReport(report), 'utf-8');
  fs.writeFileSync(jsonPath, `${JSON.stringify(report, null, 2)}\n`, 'utf-8');

  console.log(
    `Link check complete: ${report.totals.totalUrls} URL(s) across ${jobs.length} job(s). ` +
      `ok=${report.totals.ok}, redirected=${report.totals.redirected}, ` +
      `blocked/manual-verify=${report.totals['blocked/manual-verify']}, ` +
      `unverified=${report.totals.unverified}, ` +
      `server-error=${report.totals['server-error']}, ` +
      `unreachable/timeout=${report.totals['unreachable/timeout']}, ` +
      `not-found=${report.totals['not-found']}, fatal=${report.totals.fatalCount}.`,
  );
  console.log(`Reports written to ${path.relative(rootDir, mdPath)} and ${path.relative(rootDir, jsonPath)}.`);

  if (report.hasFatalErrors) {
    console.error('Fatal link errors found (404/410 or off-allowlist redirect). Exiting non-zero.');
    process.exit(1);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
