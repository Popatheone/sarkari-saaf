import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';

const root = process.cwd();
const reportFile = path.join(root, 'reports', 'launch-readiness.md');
const checks = [
  ['Content validation and freshness', ['npm', ['run', 'validate']]],
  ['Vitest suite', ['npm', ['test']]],
  ['Production build and dist scan', ['npm', ['run', 'build']]],
  ['Dist asset gate', ['node', ['scripts/check-dist.mjs']]],
  ['Headers policy', ['npm', ['run', 'check-headers']]],
  ['Secret scan (tracked and untracked)', ['npm', ['run', 'scan-secrets']]],
  ['Domain audit', ['npm', ['run', 'audit-domains']]],
  ['Live official-link check', ['npm', ['run', 'check-links']]],
  ['Parser pytest suite', [process.platform === 'win32' ? 'py' : 'python', ['-m', 'pytest', '-q', 'parser/tests']]],
  ['Python syntax compilation', [process.platform === 'win32' ? 'py' : 'python', ['-m', 'compileall', '-q', 'parser/src', 'parser/tests']]],
];

function run(command, args) {
  const windowsNpm = process.platform === 'win32' && command === 'npm';
  const executable = windowsNpm ? 'cmd.exe' : command;
  const commandArgs = windowsNpm
    ? ['/d', '/s', '/c', `npm ${args.join(' ')}`]
    : args;
  const result = spawnSync(executable, commandArgs, { cwd: root, encoding: 'utf8', shell: false });
  const output = `${result.stdout ?? ''}${result.stderr ?? ''}${result.error ? `\n${result.error.message}` : ''}`.trim();
  return { ok: result.status === 0, output, status: result.status };
}

const results = [];
for (const [name, [command, args]] of checks) {
  console.log(`\n▶ ${name}`);
  const result = run(command, args);
  console.log(result.output || (result.ok ? 'passed' : `failed (status ${result.status})`));
  results.push({ name, ...result });
}

const sorted = [...results].sort((a, b) => Number(a.ok) - Number(b.ok));
const generated = [
  '# Launch readiness',
  '',
  `Generated: ${new Date().toISOString()}`,
  '',
  'Failing checks appear first. This automated report does not complete account, domain, contact, or stale-content tasks listed in `DEPLOY.md`.',
  '',
  '| Status | Check |',
  '| --- | --- |',
  ...sorted.map(({ ok, name }) => `| ${ok ? 'PASS' : 'FAIL'} | ${name} |`),
  '',
  '## Remaining manual launch decisions',
  '',
  '- [ ] Supply the real GitHub username or team for `.github/CODEOWNERS`.',
  '- [ ] Supply a security contact email before creating `public/.well-known/security.txt`.',
  '- [ ] Review `reports/strict-hosts-diff.md` and explicitly approve making strict exact-host mode the website default.',
  '- [ ] Refresh or clearly mark the two postings with missing/stale review metadata.',
  '- [ ] Complete the account, Cloudflare, registrar, preview, and CSP checklist in `DEPLOY.md`.',
  '',
  '## Notes',
  '',
  ...results.flatMap(({ name, ok, output }) => [
    `### ${ok ? 'PASS' : 'FAIL'} — ${name}`,
    '',
    output ? '```text\n' + output.replaceAll('```', "'''" ) + '\n```' : 'No output.',
    '',
  ]),
].join('\n');

fs.mkdirSync(path.dirname(reportFile), { recursive: true });
fs.writeFileSync(reportFile, generated, 'utf8');
console.log(`\nWrote ${path.relative(root, reportFile)}`);
if (results.some(({ ok }) => !ok)) process.exitCode = 1;
