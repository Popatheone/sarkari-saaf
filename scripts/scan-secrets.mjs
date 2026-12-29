import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const root = process.cwd();
const knownEnvNames = [
  'GEMINI_API_KEY',
  'NVIDIA_API_KEY',
  'CLOUDFLARE_DEPLOY_HOOK',
  'SARKARI_GUI_ACCESS_TOKEN',
];
const patterns = [
  ['private-key-block', /-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----/g],
  ['AWS-access-key-id', /\bAKIA[0-9A-Z]{16}\b/g],
  ['GitHub-token', /\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b/g],
  ['Google-API-key', /\bAIza[0-9A-Za-z_-]{30,}\b/g],
  ['Cloudflare-token', /\bv1\.0-[A-Za-z0-9_-]{30,}\b/g],
];
const textExtensions = new Set([
  '.astro', '.bat', '.cmd', '.css', '.env', '.example', '.html', '.js', '.json', '.md', '.mjs',
  '.ps1', '.py', '.sh', '.toml', '.ts', '.txt', '.yaml', '.yml', '.xml', '',
]);

function gitNames(args) {
  return execFileSync('git', args, { cwd: root, encoding: 'buffer' })
    .toString('utf8')
    .split('\0')
    .filter(Boolean);
}

export function shouldScanFile(file) {
  const normalized = file.replaceAll('\\', '/');
  if (/(^|\/)\.env\.example$/i.test(normalized)) return false;
  return textExtensions.has(path.extname(normalized).toLowerCase());
}

export function scanText(text) {
  const findings = [];
  const lines = text.split(/\r?\n/);
  lines.forEach((line, index) => {
    for (const [type, regex] of patterns) {
      regex.lastIndex = 0;
      if (regex.test(line)) findings.push({ line: index + 1, type });
    }
    for (const envName of knownEnvNames) {
      const match = line.match(new RegExp(`\\b${envName}\\s*[:=]\\s*(['"]?)([^\\s#'"]+)`, 'i'));
      if (!match) continue;
      if (/^(?:your|replace|insert|example|placeholder|\$\{|\$env:|<)/i.test(match[2])) continue;
      findings.push({ line: index + 1, type: `known-secret-assignment:${envName}` });
    }
  });
  return findings;
}

const staged = process.argv.includes('--staged');
const tracked = process.argv.includes('--tracked');
const files = staged
  ? gitNames(['diff', '--cached', '--name-only', '-z'])
  : tracked
    ? gitNames(['ls-files', '-z'])
    : [
        ...new Set([
          ...gitNames(['ls-files', '-z']),
          ...gitNames(['ls-files', '--others', '--exclude-standard', '-z']),
        ]),
      ];
const findings = [];

for (const file of files) {
  if (!shouldScanFile(file)) continue;
  const full = path.resolve(root, file);
  if (!full.startsWith(`${root}${path.sep}`) || !fs.existsSync(full) || !fs.statSync(full).isFile()) continue;
  const source = fs.readFileSync(full, 'utf8');
  for (const finding of scanText(source)) findings.push({ file, ...finding });
}

if (findings.length) {
  for (const finding of findings) console.error(`FAIL ${finding.file}:${finding.line} ${finding.type}`);
  console.error(`Secret scan found ${findings.length} possible secret(s). Values are never displayed.`);
  process.exitCode = 1;
} else {
  console.log(
    `Secret scan passed (${files.length} path(s) considered; ${staged ? 'staged' : tracked ? 'tracked' : 'tracked and untracked'}).`,
  );
}
