import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseDocument } from 'yaml';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const jobsDir = path.join(root, 'src', 'content', 'jobs');
const rules = JSON.parse(fs.readFileSync(path.join(root, 'shared', 'allowed-domains.json'), 'utf8'));
const hosts = new Map();

function urlsFrom(job) {
  return [
    ...(job.links ?? []).map((item) => item.url),
    ...(job.syllabusPdf ? [job.syllabusPdf] : []),
    ...(job.sources ?? []),
  ];
}

function matchHost(host) {
  const explicit = rules.explicit.some((item) => host === item || host.endsWith(`.${item}`));
  if (explicit) return `explicit domain (${rules.explicit.includes(host) ? 'exact' : 'subdomain'})`;
  const suffix = rules.suffixes.find((item) => host.endsWith(item));
  return suffix ? `suffix ${suffix}` : 'NOT ALLOWED';
}

for (const name of fs.readdirSync(jobsDir).filter((item) => item.endsWith('.yaml')).sort()) {
  const source = fs.readFileSync(path.join(jobsDir, name), 'utf8');
  const document = parseDocument(source, { customTags: ['timestamp'], schema: 'core' });
  if (document.errors.length) throw document.errors[0];
  const job = document.toJS();
  for (const value of urlsFrom(job)) {
    const url = new URL(value);
    const host = url.hostname.toLowerCase().replace(/\.$/, '');
    const match = matchHost(host);
    const exactCandidate = rules.hosts?.some((item) => item.toLowerCase() === host)
      ? 'exact-host candidate'
      : 'not in exact-host candidate list';
    const existing = hosts.get(host) ?? new Set();
    existing.add(`active: ${match}; ${exactCandidate}; ${url.protocol.slice(0, -1)}`);
    hosts.set(host, existing);
  }
}

if (hosts.size === 0) console.log('No production content hosts found.');
for (const [host, matches] of [...hosts.entries()].sort(([a], [b]) => a.localeCompare(b))) {
  console.log(`${host}: ${[...matches].sort().join(', ')}`);
}
