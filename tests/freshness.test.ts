import { describe, expect, it } from 'vitest';
import {
  getFreshnessThreshold,
  getNewestReviewDate,
  hasOpenOrUpcoming,
  isReviewStale,
} from '../src/lib/freshness.ts';

describe('content freshness', () => {
  it('marks review dates older than the configurable day threshold', () => {
    expect(isReviewStale('2026-11-01', '2026-12-02', 30)).toBe(true);
    expect(isReviewStale('2026-11-02', '2026-12-02', 30)).toBe(false);
    expect(isReviewStale(undefined, '2026-12-02', 30)).toBe(true);
  });

  it('finds the newest valid review date and validates threshold configuration', () => {
    expect(getNewestReviewDate(['2026-01-01', undefined, '2026-02-03'])).toBe('2026-02-03');
    expect(getNewestReviewDate([undefined])).toBeUndefined();
    expect(getFreshnessThreshold('45')).toBe(45);
    expect(getFreshnessThreshold('-1')).toBe(30);
  });

  it('shows the empty-open-jobs state when no open or upcoming jobs exist', () => {
    expect(hasOpenOrUpcoming([])).toBe(false);
    expect(hasOpenOrUpcoming(['closed', 'result-out'])).toBe(false);
    expect(hasOpenOrUpcoming(['upcoming'])).toBe(true);
  });
});
