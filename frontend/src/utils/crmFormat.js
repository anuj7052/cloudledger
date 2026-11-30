/* Formatting helpers for the CRM billing views (kept apart from components for fast refresh). */

export const CUSTOMER_STATUS = {
  active: { label: 'Active', className: 'bg-emerald-500/10 text-emerald-600 ring-emerald-500/30' },
  prospect: { label: 'Prospect', className: 'bg-sky-500/10 text-sky-600 ring-sky-500/30' },
  on_hold: { label: 'On hold', className: 'bg-amber-500/10 text-amber-600 ring-amber-500/30' },
  churned: { label: 'Churned', className: 'bg-slate-500/10 text-slate-500 ring-slate-500/30' },
};

export function initials(name = '') {
  const parts = name.replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || '?') + (parts.length > 1 ? parts[parts.length - 1][0] : parts[0]?.[1] || '')).toUpperCase();
}

export const num = v => (v == null || v === '' ? null : Number(v));

/** Compact money: ₹12.4L / ₹3.2Cr in INR, $12.4K otherwise. Full value goes in the title. */
export function compactMoney(value, currency = 'INR') {
  const n = num(value);
  if (n == null || !Number.isFinite(n)) return '—';
  const sign = n < 0 ? '−' : '';
  const a = Math.abs(n);
  const symbol = { INR: '₹', USD: '$', EUR: '€', GBP: '£' }[currency] || `${currency} `;
  if (currency === 'INR') {
    if (a >= 1e7) return `${sign}${symbol}${(a / 1e7).toFixed(2)}Cr`;
    if (a >= 1e5) return `${sign}${symbol}${(a / 1e5).toFixed(2)}L`;
  } else if (a >= 1e6) return `${sign}${symbol}${(a / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${sign}${symbol}${(a / 1e3).toFixed(1)}K`;
  return `${sign}${symbol}${a.toFixed(0)}`;
}

export function fullMoney(value, currency = 'INR') {
  const n = num(value);
  if (n == null) return 'Not recorded';
  try { return new Intl.NumberFormat('en-IN', { style: 'currency', currency, minimumFractionDigits: 2 }).format(n); } catch { return `${currency} ${n.toFixed(2)}`; }
}

export function relativeTime(stamp) {
  if (!stamp) return '—';
  const then = new Date(String(stamp).replace(' ', 'T') + (String(stamp).includes('Z') || String(stamp).includes('+') ? '' : 'Z'));
  const days = Math.floor((Date.now() - then.getTime()) / 86400000);
  if (!Number.isFinite(days)) return '—';
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

