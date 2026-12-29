import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isAllowedUrl } from '../src/lib/domains.ts';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const distDir = path.join(root, 'dist');
const siteOrigin = new URL(process.env.SITE_URL ?? 'https://sarkari-saaf.pages.dev').origin;
const allowedExternalServices = JSON.parse(
  fs.readFileSync(path.join(root, 'shared', 'allowed-domains.json'), 'utf8'),
).externalServices ?? [];
const forbiddenName = /(^|\/)(?:parser|data|drafts|inbox)(\/|$)|(^|\/)\.env(?:\.|$)|\.(?:db|sqlite\d*|pdf|ya?ml|map)$/i;
const textExtensions = new Set(['.html', '.js', '.mjs', '.json', '.txt', '.xml', '.css', '.svg', '.webmanifest']);
const secretPatterns = [
  { type: 'private-key-block', regex: /-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----/ },
  { type: 'AWS-access-key-id', regex: /\bAKIA[0-9A-Z]{16}\b/ },
  { type: 'GitHub-token', regex: /\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b/ },
  { type: 'Google-API-key', regex: /\bAIza[0-9A-Za-z_-]{30,}\b/ },
  { type: 'Cloudflare-token', regex: /\bv1\.0-[A-Za-z0-9_-]{30,}\b/ },
];
const parserEnvNames = ['GEMINI_API_KEY', 'NVIDIA_API_KEY', 'CLOUDFLARE_DEPLOY_HOOK'];

function walk(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    return entry.isDirectory() ? walk(full) : entry.isFile() ? [full] : [];
  });
}

function getAttribute(tag, name) {
  const match = tag.match(new RegExp(`\\b${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i'));
  return match ? (match[1] ?? match[2] ?? match[3] ?? '') : null;
}

function checkHtml(html, file, errors, mailto) {
  for (const match of html.matchAll(/<a\b[^>]*>/gi)) {
    const tag = match[0];
    const hrefRaw = getAttribute(tag, 'href');
    const target = getAttribute(tag, 'target');
    const rel = (getAttribute(tag, 'rel') ?? '').toLowerCase().split(/\s+/).filter(Boolean);
    if (target?.toLowerCase() === '_blank' && (!rel.includes('noopener') || !rel.includes('noreferrer'))) {
      errors.push(`${file}: target="_blank" without rel containing noopener and noreferrer`);
    }
    if (!hrefRaw) continue;
    const href = hrefRaw.replaceAll('&amp;', '&').trim();
    if (/^javascript:/i.test(href)) errors.push(`${file}: inline javascript: URL`);
    if (/^mailto:/i.test(href)) {
      mailto.add(href.slice('mailto:'.length).split(/[?]/)[0]);
      continue;
    }
    let url;
    try { url = new URL(href, siteOrigin); } catch { continue; }
    if (url.origin === siteOrigin) continue;
    const serviceAllowed = allowedExternalServices.some((host) =>
      url.hostname.toLowerCase() === host.toLowerCase(),
    );
    const allowed = isAllowedUrl(url.href).allowed || serviceAllowed;
    if (!allowed) errors.push(`${file}: off-allowlist external anchor (${url.hostname})`);
    if (url.protocol !== 'https:') errors.push(`${file}: external anchor is not HTTPS (${url.hostname})`);
    if (!rel.includes('noopener') || !rel.includes('noreferrer')) {
      errors.push(`${file}: external anchor lacks rel noopener noreferrer (${url.hostname})`);
    }
  }

  for (const match of html.matchAll(/<iframe\b[^>]*>/gi)) {
    const src = getAttribute(match[0], 'src');
    if (!src) continue;
    let url;
    try { url = new URL(src, siteOrigin); } catch {
      errors.push(`${file}: invalid iframe source`);
      continue;
    }
    if (url.origin !== siteOrigin && !isAllowedUrl(url.href).allowed) {
      errors.push(`${file}: iframe from non-allowlisted origin (${url.hostname})`);
    }
  }
}

export function scanDist(directory = distDir, { includeSamples = process.env.PUBLIC_INCLUDE_SAMPLES === 'true' } = {}) {
  const errors = [];
  const mailto = new Set();
  const files = walk(directory);
  if (!fs.existsSync(directory)) errors.push('dist/: directory does not exist');

  for (const full of files) {
    const rel = path.relative(directory, full).replaceAll(path.sep, '/');
    if (forbiddenName.test(rel)) errors.push(`${rel}: forbidden output path or extension`);
    if (!textExtensions.has(path.extname(full).toLowerCase())) continue;
    const contents = fs.readFileSync(full, 'utf8');
    if (/<html\b/i.test(contents)) checkHtml(contents, rel, errors, mailto);
    for (const item of secretPatterns) {
      if (item.regex.test(contents)) errors.push(`${rel}: secret-looking content (${item.type})`);
    }
    for (const name of parserEnvNames) {
      if (contents.includes(name)) errors.push(`${rel}: parser secret variable name present (${name})`);
    }
    if (!includeSamples) {
      for (const marker of ['example.gov.in', 'SAMPLE DATA', 'sample: true']) {
        if (contents.toLowerCase().includes(marker.toLowerCase())) {
          errors.push(`${rel}: sample/placeholder content present (${marker})`);
        }
      }
    }
  }

  return { errors, mailto: [...mailto].sort(), files: files.length };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const result = scanDist();
  for (const address of result.mailto) console.log(`Review mailto address: ${address}`);
  if (result.errors.length) {
    for (const error of result.errors) console.error(`FAIL ${error}`);
    console.error(`check-dist failed with ${result.errors.length} issue(s).`);
    process.exitCode = 1;
  } else {
    console.log(`check-dist passed (${result.files} files scanned).`);
  }
}
