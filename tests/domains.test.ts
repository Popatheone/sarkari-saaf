import { describe, expect, it } from 'vitest';
import { isAllowedUrl } from '../src/lib/domains.ts';

describe('isAllowedUrl', () => {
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
