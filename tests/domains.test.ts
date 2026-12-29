import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isAllowedUrl } from '../src/lib/domains.ts';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const vectors = JSON.parse(fs.readFileSync(path.join(root, 'shared/domain-test-vectors.json'), 'utf8')) as Array<{
  name: string;
  url: string;
  expectedAllowed: boolean;
  strictAllowed: boolean;
  sampleAllowed: boolean;
}>;

describe('isAllowedUrl', () => {
  it('matches the shared Node/Python domain vectors', () => {
    for (const vector of vectors) {
      expect(isAllowedUrl(vector.url).allowed, vector.name).toBe(vector.expectedAllowed);
      expect(isAllowedUrl(vector.url, { strictHosts: true }).allowed, `${vector.name} (strict)`).toBe(
        vector.strictAllowed,
      );
      expect(isAllowedUrl(vector.url, { sampleMode: true }).allowed, `${vector.name} (sample)`).toBe(
        vector.sampleAllowed,
      );
    }
  });

  it('allows .gov.in, .nic.in, subdomains, and explicit domains', () => {
    expect(isAllowedUrl('https://ssc.gov.in/portal').allowed).toBe(true);
    expect(isAllowedUrl('https://joinindianarmy.nic.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://upsconline.nic.in/form').allowed).toBe(true);
    expect(isAllowedUrl('https://www.ibps.in/crp-po/').allowed).toBe(true);
    expect(isAllowedUrl('https://sub.rrbcdg.gov.in/cen.pdf').allowed).toBe(true);
  });

  it('allows verified HP statutory, university, and bank domains', () => {
    expect(isAllowedUrl('https://hppsc.hp.gov.in/Home').allowed).toBe(true);
    expect(isAllowedUrl('https://hprca.hp.gov.in/homepage?id=2').allowed).toBe(true);
    expect(isAllowedUrl('https://highcourt.hp.gov.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://forp.hp.gov.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://hpbose.org/').allowed).toBe(true);
    expect(isAllowedUrl('https://hpseb.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://hpscb.bank.in/careers').allowed).toBe(true);
    expect(isAllowedUrl('https://aiimsbilaspur.edu.in/recruitment').allowed).toBe(true);
    expect(isAllowedUrl('https://recruitment.hpushimla.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://yspuniversity.ac.in/').allowed).toBe(true);
    expect(isAllowedUrl('https://uhf.ac.in/').allowed).toBe(true);
  });

  it('rejects non-official domains and unsupported protocols', () => {
    expect(isAllowedUrl('https://sarkariresult.com/fake').allowed).toBe(false);
    expect(isAllowedUrl('https://gov.in.evil.com/phish').allowed).toBe(false);
    expect(isAllowedUrl('javascript:alert(1)').allowed).toBe(false);
    expect(isAllowedUrl('ftp://ssc.gov.in/file').allowed).toBe(false);
  });

  it('strictly rejects example.gov.in and other placeholder domains', () => {
    expect(isAllowedUrl('https://example.gov.in/sample').allowed).toBe(false);
    expect(isAllowedUrl('https://sub.example.gov.in/file.pdf').allowed).toBe(false);
    expect(isAllowedUrl('https://example.com/notice').allowed).toBe(false);
    expect(isAllowedUrl('https://example.org/notice').allowed).toBe(false);
    expect(isAllowedUrl('http://localhost:3000/apply').allowed).toBe(false);
  });
});
