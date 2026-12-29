import fs from 'node:fs';
import path from 'node:path';

export function parseHeaders(source) {
  const rules = new Map();
  let current = null;
  for (const line of source.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.startsWith('/')) {
      current = trimmed;
      rules.set(current, new Map());
    } else if (current) {
      const split = trimmed.indexOf(':');
      if (split < 1) throw new Error(`Invalid header rule line under ${current}`);
      rules.get(current).set(trimmed.slice(0, split).toLowerCase(), trimmed.slice(split + 1).trim());
    } else {
      throw new Error('Header value appears before a path rule.');
    }
  }
  return rules;
}

export function checkHeaders(file = path.resolve('public/_headers')) {
  if (!fs.existsSync(file)) throw new Error(`${file} is missing`);
  const rules = parseHeaders(fs.readFileSync(file, 'utf8'));
  const common = rules.get('/*');
  if (!common) throw new Error('Missing /* header rule');
  for (const name of [
    'x-content-type-options',
    'referrer-policy',
    'permissions-policy',
    'x-frame-options',
    'content-security-policy-report-only',
  ]) {
    if (!common.has(name)) throw new Error(`Missing required header: ${name}`);
  }
  const csp = common.get('content-security-policy-report-only');
  for (const directive of ["default-src 'self'", "script-src 'self' 'wasm-unsafe-eval'", "img-src 'self' data:", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'"]) {
    if (!csp.includes(directive)) throw new Error(`CSP is missing ${directive}`);
  }
  if (!rules.get('/_astro/*')?.get('cache-control')?.includes('immutable')) {
    throw new Error('Hashed /_astro/* files must have immutable caching.');
  }
  return rules;
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve('scripts/check-headers.mjs')) {
  try {
    checkHeaders();
    console.log('Header policy check passed.');
  } catch (error) {
    console.error(`Header policy check failed: ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  }
}
