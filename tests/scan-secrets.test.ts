import { describe, expect, it } from 'vitest';
import { scanText, shouldScanFile } from '../scripts/scan-secrets.mjs';

describe('secret scanner', () => {
  it('detects planted key-shaped fixtures without returning their values', () => {
    const planted = ['AIza', 'A'.repeat(35)].join('');
    const results = scanText(`const apiKey = "${planted}";`);
    expect(results).toEqual([{ line: 1, type: 'Google-API-key' }]);
  });

  it('ignores documented .env.example templates', () => {
    expect(shouldScanFile('parser/.env.example')).toBe(false);
  });
});
