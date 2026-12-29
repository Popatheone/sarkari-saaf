const DAY_MS = 24 * 60 * 60 * 1000;

export function isReviewStale(lastReviewed: string | undefined, today: string, thresholdDays = 30): boolean {
  if (!lastReviewed || !/^\d{4}-\d{2}-\d{2}$/.test(lastReviewed)) return true;
  const ageDays = Math.floor((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${lastReviewed}T00:00:00Z`)) / DAY_MS);
  return ageDays > Math.max(0, thresholdDays);
}

export function getNewestReviewDate(dates: Array<string | undefined>): string | undefined {
  return dates.filter((value): value is string => Boolean(value)).sort().at(-1);
}

export function hasOpenOrUpcoming(statuses: readonly string[]): boolean {
  return statuses.some((status) => status === 'open' || status === 'closing-soon' || status === 'upcoming');
}

export function getFreshnessThreshold(raw: string | undefined): number {
  if (!raw) return 30;
  const value = Number(raw);
  return Number.isInteger(value) && value >= 0 ? value : 30;
}
