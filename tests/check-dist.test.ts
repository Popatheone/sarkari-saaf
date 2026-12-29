import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { scanDist } from '../scripts/check-dist.mjs';

const roots: string[] = [];

function fixture(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'sarkari-check-dist-'));
  roots.push(dir);
  return dir;
}

afterEach(() => {
  for (const dir of roots.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

describe('check-dist', () => {
  it('accepts a clean minimal site', () => {
    const dir = fixture();
    fs.writeFileSync(path.join(dir, 'index.html'), '<html><body><a href="/about">About</a></body></html>');
    expect(scanDist(dir).errors).toEqual([]);
  });

  it.each([
    ['forbidden environment file', '.env', 'KEY=placeholder-value'],
    ['secret-looking content', 'asset.js', 'const key = "' + 'AIza0123456789' + 'abcdefghijklmnopqrstuvwxyz' + '";'],
    ['missing safe external-link relation', 'index.html', '<html><a href="https://ssc.gov.in" target="_blank">go</a></html>'],
    ['off-allowlist external link', 'index.html', '<html><a href="https://example.com/x" rel="noopener noreferrer">go</a></html>'],
    ['sample marker', 'index.html', '<html><p>SAMPLE DATA</p></html>'],
  ])('rejects %s', (_name, filename, contents) => {
    const dir = fixture();
    fs.writeFileSync(path.join(dir, filename), contents);
    expect(scanDist(dir).errors.length).toBeGreaterThan(0);
  });
});
