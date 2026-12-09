import { describe, expect, it } from 'vitest';
import { periodRange } from './ticketPeriod';

describe('ticket periods', () => {
  const now = new Date(2026, 11, 9);
  it('covers a calendar month, rolling months, a financial year and all time', () => {
    expect(periodRange('month', '2026-02', now)).toEqual({ start: '2026-02-01', end: '2026-02-28' });
    expect(periodRange('rolling', '3', now)).toEqual({ start: '2026-10-01', end: '2026-12-09' });
    expect(periodRange('rolling', '12', now)).toEqual({ start: '2026-01-01', end: '2026-12-09' });
    expect(periodRange('fy', '2025', now)).toEqual({ start: '2025-04-01', end: '2026-03-31' });
    expect(periodRange('all', '', now)).toEqual({ start: '2019-01-01', end: '2026-12-09' });
  });
});
