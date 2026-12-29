import { describe, expect, it } from 'vitest';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkHeaders } from '../scripts/check-headers.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

describe('Cloudflare Pages header policy', () => {
  it('contains required headers and report-only CSP', () => {
    const rules = checkHeaders(path.join(root, 'public', '_headers'));
    const common = rules.get('/*');
    expect(common?.get('content-security-policy-report-only')).toContain("frame-ancestors 'none'");
    expect(rules.get('/_astro/*')?.get('cache-control')).toContain('immutable');
  });
});
