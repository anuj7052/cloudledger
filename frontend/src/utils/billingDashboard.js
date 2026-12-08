const pad = value => String(value).padStart(2, '0');
export function monthRange(year, month) {
  const days = new Date(Date.UTC(Number(year), Number(month), 0)).getUTCDate();
  return { from: `${year}-${pad(month)}-01`, to: `${year}-${pad(month)}-${pad(days)}` };
}

/** Indian financial year starting 1 April of `start`. */
export function fyStart(date = new Date()) {
  return date.getMonth() >= 3 ? date.getFullYear() : date.getFullYear() - 1;
}
export function fyRange(start) {
  return { from: `${start}-04-01`, to: `${start + 1}-03-31` };
}
export function fyLabel(start) {
  return `FY ${String(start).slice(2)}-${String(start + 1).slice(2)}`;
}

export function dashboardFilters(params, now = new Date()) {
  // With no period in the link the overview opens on the current financial year.
  const defaults = fyRange(fyStart(now));
  const asked = params.get('mode');
  const mode = ['range', 'rolling', 'month', 'fy'].includes(asked) ? asked : params.get('from') ? 'month' : 'fy';
  return { mode, rolling: Number(params.get('rolling')) || 0,
    from: params.get('from') || defaults.from, to: params.get('to') || defaults.to,
    source: params.get('source') === 'invoices' ? 'invoices' : 'ledger',
    currency: params.get('currency') || '', customer: params.get('customer') || '' };
}

export function exactDays(from, to) {
  const first = Date.parse(`${from}T00:00:00Z`), last = Date.parse(`${to}T00:00:00Z`);
  return Number.isFinite(first) && Number.isFinite(last) && last >= first ? Math.round((last - first) / 86400000) + 1 : null;
}

export function dashboardPayload(filters) {
  return { from_date: filters.from, to_date: filters.to, currency: filters.currency, source: filters.source, customer_id: filters.customer };
}

/** Rolling N months: the first day N-1 months back through the end of this month. */
export function rollingRange(months, now = new Date()) {
  const start = new Date(Date.UTC(now.getFullYear(), now.getMonth() - (months - 1), 1));
  const end = monthRange(now.getFullYear(), now.getMonth() + 1).to;
  return { from: start.toISOString().slice(0, 10), to: end };
}
