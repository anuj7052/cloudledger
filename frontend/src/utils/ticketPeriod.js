/** Ticket report periods. Dates are local YYYY-MM-DD; the financial year runs April–March. */
export const FIRST_YEAR = 2019;

export const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const monthEnd = (y, m) => new Date(y, m + 1, 0);

/** Period presets → { start, end } as YYYY-MM-DD (local dates). */
export function periodRange(kind, value, now = new Date()) {
  const y = now.getFullYear();
  const m = now.getMonth();
  if (kind === 'month') {
    const [yy, mm] = value.split('-').map(Number);
    return { start: `${value}-01`, end: iso(monthEnd(yy, mm - 1)) };
  }
  if (kind === 'rolling') return { start: iso(new Date(y, m - Number(value) + 1, 1)), end: iso(now) };
  if (kind === 'fy') {
    const s = Number(value);
    return { start: `${s}-04-01`, end: `${s + 1}-03-31` };
  }
  if (kind === 'all') return { start: `${FIRST_YEAR}-01-01`, end: iso(now) };
  return value;
}

