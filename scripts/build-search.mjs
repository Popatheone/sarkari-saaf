import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const JOBS_DIR = path.resolve(process.cwd(), 'src', 'content', 'jobs');

function collectYamlFiles(dir) {
  if (!fs.existsSync(dir)) {
    return [];
  }

  const results = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectYamlFiles(fullPath));
    } else if (entry.isFile() && /\.(ya?ml)$/i.test(entry.name)) {
      results.push(fullPath);
    }
  }
  return results;
}

function isSamplePosting(filePath) {
  const raw = fs.readFileSync(filePath, 'utf8');
  return /^sample[ \t]*:[ \t]*true(?:[ \t]*(?:#.*)?)?$/m.test(raw);
}

const yamlFiles = collectYamlFiles(JOBS_DIR);
const publishedJobs = yamlFiles.filter((filePath) => !isSamplePosting(filePath));

if (publishedJobs.length === 0) {
  console.log('Skipping Pagefind index: 0 published job postings.');
  process.exit(0);
}

const isWindows = process.platform === 'win32';
const result = spawnSync(
  isWindows ? 'npx.cmd' : 'npx',
  ['pagefind', '--site', 'dist'],
  { stdio: 'inherit', shell: isWindows },
);

if (result.error) {
  console.error(result.error);
  process.exit(1);
}

process.exit(result.status ?? 1);
