#!/usr/bin/env node
/**
 * Promote reviewed parser draft YAMLs from `parser/drafts/` into `src/content/jobs/<slug>.yaml`.
 *
 * Usage:
 *   node scripts/promote-drafts.mjs --all [--dry-run]
 *   node scripts/promote-drafts.mjs --slug <name> [--dry-run]
 *   npm run promote -- --all --dry-run
 */

import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseDocument, stringify } from 'yaml';

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(SCRIPT_DIR, '..');
const DRAFTS_DIR = path.join(ROOT_DIR, 'parser', 'drafts');
const JOBS_DIR = path.join(ROOT_DIR, 'src', 'content', 'jobs');
const SCHEMA_PATH = path.join(ROOT_DIR, 'shared', 'job.schema.json');
const VALIDATE_SCRIPT = path.join(ROOT_DIR, 'scripts', 'validate.ts');

const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

// Optional fields in jobSchema that are NOT nullable (null must be stripped).
function allowsNull(schema) {
  if (!schema || typeof schema !== 'object') return false;
  if (schema.type === 'null') return true;
  if (Array.isArray(schema.anyOf)) {
    return schema.anyOf.some((branch) => allowsNull(branch));
  }
  return false;
}

function parseArgs(argv) {
  let all = false;
  let dryRun = false;
  const slugs = [];

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--all') {
      all = true;
    } else if (arg === '--dry-run') {
      dryRun = true;
    } else if (arg === '--slug') {
      const value = argv[i + 1];
      if (!value || value.startsWith('--')) {
        throw new Error('Missing value for --slug <name>');
      }
      slugs.push(value.trim());
      i += 1;
    } else if (arg.startsWith('--slug=')) {
      const value = arg.slice('--slug='.length).trim();
      if (!value) {
        throw new Error('Missing value for --slug=<name>');
      }
      slugs.push(value);
    } else if (arg === '--help' || arg === '-h') {
      printUsage();
      process.exit(0);
    } else {
      throw new Error(`Unknown flag: ${arg}`);
    }
  }

  if (!all && slugs.length === 0) {
    printUsage();
    process.exit(1);
  }

  return { all, dryRun, slugs: [...new Set(slugs)] };
}

function printUsage() {
  console.log(
    [
      'Usage:',
      '  node scripts/promote-drafts.mjs --all [--dry-run]',
      '  node scripts/promote-drafts.mjs --slug <name> [--dry-run]',
      '',
      'Options:',
      '  --all          Process all draft YAML files in parser/drafts/',
      '  --slug <name>  Process a specific draft slug (may be repeated)',
      '  --dry-run      Validate and preview without writing to src/content/jobs/',
      '  -h, --help     Show this help message',
    ].join('\n'),
  );
}

/**
 * Discover draft YAML files under `parser/drafts/`.
 * Supports both `parser/drafts/<slug>/<slug>.yaml` (parser output)
 * and flat `parser/drafts/<slug>.yaml`.
 */
function discoverDrafts() {
  if (!fs.existsSync(DRAFTS_DIR)) {
    return [];
  }

  const drafts = [];
  const entries = fs.readdirSync(DRAFTS_DIR, { withFileTypes: true }).sort((a, b) =>
    a.name.localeCompare(b.name),
  );

  for (const entry of entries) {
    if (entry.name.startsWith('.')) continue;

    if (entry.isDirectory()) {
      const slug = entry.name;
      const expectedYaml = path.join(DRAFTS_DIR, slug, `${slug}.yaml`);
      if (fs.existsSync(expectedYaml)) {
        drafts.push({ slug, filePath: expectedYaml });
        continue;
      }
      const nestedYamls = fs
        .readdirSync(path.join(DRAFTS_DIR, slug), { withFileTypes: true })
        .filter((f) => f.isFile() && f.name.endsWith('.yaml') && !f.name.startsWith('.'))
        .map((f) => f.name)
        .sort();
      if (nestedYamls.length > 0) {
        const picked = nestedYamls[0];
        drafts.push({
          slug: picked.replace(/\.yaml$/, ''),
          filePath: path.join(DRAFTS_DIR, slug, picked),
        });
      }
    } else if (entry.isFile() && entry.name.endsWith('.yaml')) {
      const slug = entry.name.replace(/\.yaml$/, '');
      drafts.push({ slug, filePath: path.join(DRAFTS_DIR, entry.name) });
    }
  }

  return drafts;
}

function parseYamlFile(raw) {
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

function normalizeDates(value) {
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value.toISOString().slice(0, 10);
  }
  if (Array.isArray(value)) {
    return value.map((item) => normalizeDates(item));
  }
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = normalizeDates(v);
    }
    return out;
  }
  return value;
}

/**
 * Map a parsed object strictly to `shared/job.schema.json`, stripping any
 * unknown/internal parser-only fields and pruning undefined/disallowed nulls.
 */
function mapToSchema(value, rule, pathPrefix, strippedFields) {
  if (value === undefined) return undefined;

  if (value === null) {
    return allowsNull(rule) ? null : undefined;
  }

  if (rule && rule.type === 'object' && rule.properties && typeof value === 'object' && !Array.isArray(value)) {
    const mapped = {};
    const requiredSet = new Set(Array.isArray(rule.required) ? rule.required : []);

    for (const [key, propVal] of Object.entries(value)) {
      if (!(key in rule.properties)) {
        strippedFields.push(pathPrefix ? `${pathPrefix}.${key}` : key);
        continue;
      }

      const propRule = rule.properties[key];
      const nextPath = pathPrefix ? `${pathPrefix}.${key}` : key;
      const cleaned = mapToSchema(propVal, propRule, nextPath, strippedFields);

      if (cleaned === undefined) continue;
      if (cleaned === null && !allowsNull(propRule)) continue;

      if (!requiredSet.has(key)) {
        if (Array.isArray(cleaned) && cleaned.length === 0) continue;
        if (
          cleaned &&
          typeof cleaned === 'object' &&
          !Array.isArray(cleaned) &&
          Object.keys(cleaned).length === 0
        ) {
          continue;
        }
      }

      mapped[key] = cleaned;
    }

    return mapped;
  }

  if (rule && rule.type === 'array' && Array.isArray(value)) {
    const itemRule = rule.items;
    return value
      .map((item, idx) => mapToSchema(item, itemRule, `${pathPrefix}[${idx}]`, strippedFields))
      .filter((item) => item !== undefined);
  }

  return value;
}

function isValidHttpUrl(value) {
  if (typeof value !== 'string') return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

/**
 * Synthesize a schema-conforming `links` array from known source/notification/apply URL
 * fields when a draft is missing `links` or has an empty `links` array.
 */
function synthesizeLinks(normalized, mapped) {
  const candidates = [];

  if (typeof normalized.official_notification_url === 'string') {
    candidates.push({ label: 'Official Notification', stage: 'notification', url: normalized.official_notification_url });
  }
  if (typeof normalized.notification_url === 'string') {
    candidates.push({ label: 'Official Notification', stage: 'notification', url: normalized.notification_url });
  }
  if (typeof normalized.apply_url === 'string') {
    candidates.push({ label: 'Apply Online', stage: 'apply', url: normalized.apply_url });
  }
  if (typeof normalized.applyUrl === 'string') {
    candidates.push({ label: 'Apply Online', stage: 'apply', url: normalized.applyUrl });
  }
  if (typeof normalized.source_url === 'string') {
    candidates.push({ label: 'Official Notification', stage: 'notification', url: normalized.source_url });
  }
  if (typeof normalized.sourceUrl === 'string') {
    candidates.push({ label: 'Official Notification', stage: 'notification', url: normalized.sourceUrl });
  }

  const sources = Array.isArray(mapped.sources)
    ? mapped.sources
    : Array.isArray(normalized.sources)
      ? normalized.sources
      : [];
  for (const src of sources) {
    if (typeof src === 'string') {
      candidates.push({ label: 'Official Notification', stage: 'notification', url: src });
    }
  }

  const seen = new Set();
  const links = [];
  for (const candidate of candidates) {
    const url = candidate.url.trim();
    if (!isValidHttpUrl(url) || seen.has(url)) continue;
    seen.add(url);
    links.push({ label: candidate.label, stage: candidate.stage, url });
  }
  return links;
}

function mapDraftToJob(rawData, targetSlug, schema) {
  const strippedFields = [];
  const normalized = normalizeDates(rawData);

  if (!normalized || typeof normalized !== 'object' || Array.isArray(normalized)) {
    throw new Error('Draft YAML root must be a mapping/object.');
  }

  const mapped = mapToSchema(normalized, schema, '', strippedFields);

  // Align id with the promoted filename slug if valid.
  if (typeof mapped.id !== 'string' || mapped.id !== targetSlug) {
    mapped.id = targetSlug;
  }

  // Synthesize `links` when missing or empty using available source/notification/apply URLs.
  if (!Array.isArray(mapped.links) || mapped.links.length === 0) {
    const synthesized = synthesizeLinks(normalized, mapped);
    if (synthesized.length > 0) {
      mapped.links = synthesized;
    }
  }

  // Ensure schema defaults match production conventions.
  if (mapped.status === undefined) {
    mapped.status = 'auto';
  }
  if (mapped.sample === undefined) {
    mapped.sample = false;
  }

  // Order keys cleanly using the schema property order.
  const ordered = {};
  const schemaKeys = Object.keys(schema.properties ?? {});
  for (const key of schemaKeys) {
    if (key in mapped) {
      ordered[key] = mapped[key];
    }
  }
  for (const [key, val] of Object.entries(mapped)) {
    if (!(key in ordered)) {
      ordered[key] = val;
    }
  }

  return { data: ordered, strippedFields };
}

function serializeJobYaml(job) {
  return stringify(job, {
    indent: 2,
    lineWidth: 0,
    singleQuote: false,
  });
}

function parseValidatorErrors(output) {
  const lines = output.split(/\r?\n/);
  const errors = [];
  for (const line of lines) {
    const match = line.match(/^\s*-\s*\[([^\]]+)\]\s*(.+)$/);
    if (match) {
      errors.push({ file: match[1], message: match[2] });
    }
  }
  return errors;
}

function runValidateScript(targetFile) {
  const env = { ...process.env };
  if (targetFile) {
    env.SARKARI_SAAF_VALIDATE_FILE = targetFile;
  } else {
    delete env.SARKARI_SAAF_VALIDATE_FILE;
  }

  const result = spawnSync(process.execPath, [VALIDATE_SCRIPT], {
    cwd: ROOT_DIR,
    env,
    encoding: 'utf-8',
  });

  const combined = `${result.stdout ?? ''}${result.stderr ?? ''}`.trim();
  const errors = parseValidatorErrors(combined);
  return {
    ok: result.status === 0,
    status: result.status ?? 1,
    output: combined,
    errors,
  };
}

function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`Error: ${err instanceof Error ? err.message : String(err)}`);
    printUsage();
    process.exit(1);
  }

  if (!fs.existsSync(SCHEMA_PATH)) {
    console.error(`Schema not found: ${SCHEMA_PATH}`);
    process.exit(1);
  }

  const schema = JSON.parse(fs.readFileSync(SCHEMA_PATH, 'utf-8'));
  const allDrafts = discoverDrafts();
  const draftsBySlug = new Map(allDrafts.map((d) => [d.slug, d]));

  let selectedDrafts = [];
  let missingSlugs = [];

  if (options.all) {
    selectedDrafts = allDrafts;
  } else {
    for (const slug of options.slugs) {
      const found = draftsBySlug.get(slug);
      if (found) {
        selectedDrafts.push(found);
      } else {
        missingSlugs.push(slug);
      }
    }
  }

  if (selectedDrafts.length === 0 && missingSlugs.length === 0) {
    console.log('No draft YAML files found in parser/drafts/.');
    process.exit(0);
  }

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'sarkari-promote-'));
  const results = [];
  const promotedFiles = [];

  try {
    for (const missing of missingSlugs) {
      results.push({
        slug: missing,
        status: 'FAIL',
        errors: [`Draft not found in parser/drafts/ for slug "${missing}"`],
        strippedFields: [],
      });
    }

    for (const draft of selectedDrafts) {
      if (!SLUG_PATTERN.test(draft.slug)) {
        results.push({
          slug: draft.slug,
          status: 'FAIL',
          errors: [`Invalid slug "${draft.slug}" (must be lowercase kebab-case)`],
          strippedFields: [],
        });
        continue;
      }

      let rawContent;
      let parsed;
      try {
        rawContent = fs.readFileSync(draft.filePath, 'utf-8');
        parsed = parseYamlFile(rawContent);
      } catch (err) {
        results.push({
          slug: draft.slug,
          status: 'FAIL',
          errors: [`YAML parse error: ${err instanceof Error ? err.message : String(err)}`],
          strippedFields: [],
        });
        continue;
      }

      let mapped;
      let strippedFields;
      try {
        const mappedResult = mapDraftToJob(parsed, draft.slug, schema);
        mapped = mappedResult.data;
        strippedFields = mappedResult.strippedFields;
      } catch (err) {
        results.push({
          slug: draft.slug,
          status: 'FAIL',
          errors: [err instanceof Error ? err.message : String(err)],
          strippedFields: [],
        });
        continue;
      }

      const yamlText = serializeJobYaml(mapped);
      const tempYamlPath = path.join(tmpDir, `${draft.slug}.yaml`);
      fs.writeFileSync(tempYamlPath, yamlText, 'utf-8');

      const check = runValidateScript(tempYamlPath);
      if (!check.ok) {
        const messages =
          check.errors.length > 0
            ? check.errors.map((e) => e.message)
            : [check.output || `Validator exited with code ${check.status}`];
        results.push({
          slug: draft.slug,
          status: 'FAIL',
          errors: messages,
          strippedFields,
        });
        continue;
      }

      const destPath = path.join(JOBS_DIR, `${draft.slug}.yaml`);
      if (!options.dryRun) {
        fs.mkdirSync(JOBS_DIR, { recursive: true });
        fs.writeFileSync(destPath, yamlText, 'utf-8');
        promotedFiles.push(destPath);
      }

      results.push({
        slug: draft.slug,
        status: options.dryRun ? 'PASS (dry-run)' : 'PROMOTED',
        errors: [],
        strippedFields,
        destPath,
      });
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  console.log(
    options.dryRun
      ? `\nDry-run draft promotion check (${results.length} file(s)):\n`
      : `\nDraft promotion results (${results.length} file(s)):\n`,
  );

  for (const r of results) {
    const strippedNote =
      r.strippedFields.length > 0
        ? ` [stripped: ${r.strippedFields.join(', ')}]`
        : '';
    if (r.errors.length === 0) {
      console.log(`  PASS  ${r.slug}.yaml (${r.status})${strippedNote}`);
    } else {
      console.log(`  FAIL  ${r.slug}.yaml${strippedNote}`);
      for (const msg of r.errors) {
        console.log(`        - ${msg}`);
      }
    }
  }

  const passedCount = results.filter((r) => r.errors.length === 0).length;
  const failedCount = results.length - passedCount;
  console.log(`\nSummary: ${passedCount} passed, ${failedCount} failed.`);

  // Run full repository validator after promoting real files.
  let finalValidationOk = true;
  if (!options.dryRun && promotedFiles.length > 0) {
    console.log('\nRunning full validation (node scripts/validate.ts)...');
    const fullCheck = runValidateScript(null);
    if (fullCheck.ok) {
      console.log(`PASS  ${fullCheck.output}`);
    } else {
      finalValidationOk = false;
      console.error('FAIL  Full validation failed:');
      if (fullCheck.errors.length > 0) {
        for (const err of fullCheck.errors) {
          console.error(`  - [${err.file}] ${err.message}`);
        }
      } else {
        console.error(fullCheck.output);
      }
    }
  } else if (options.dryRun) {
    console.log('\nDry-run complete. No files were copied to src/content/jobs/.');
  }

  if (!finalValidationOk || failedCount > 0) {
    process.exit(1);
  }
}

main();
