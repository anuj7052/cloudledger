import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AlertTriangle, Boxes, ChevronDown, Download, Loader2, RefreshCw } from 'lucide-react';
import * as api from '../api/client';
import { errorMessage } from '../utils/apiError';

/*
 * Every connected tenant and subscription together, month by month.
 * Opens from what is stored in the database (instant), and refreshes from
 * Azure in the background when the stored figures are older than six hours.
 */

const STALE_MS = 6 * 3600 * 1000;
const COLORS = ['#ea580c', '#0ea5e9', '#10b981', '#8b5cf6', '#f59e0b', '#ec4899', '#14b8a6', '#6366f1', '#84cc16', '#ef4444'];
const chip = on => `inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition ${on ? 'border-[#ea580c] bg-[#fff7ed] text-[#c2410c]' : 'border-slate-700 text-slate-400 hover:border-slate-500'}`;
const card = 'rounded-xl border border-slate-800 bg-slate-900';
const money = (v, c) => `${c ? `${c} ` : ''}${Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
const monthName = p => new Date(`${p}-01T00:00:00`).toLocaleString('en', { month: 'short', year: '2-digit' });
const ago = iso => { if (!iso) return 'never'; const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000); return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(iso).toLocaleDateString('en-GB'); };

function Multi({ label, all, options, value, onChange }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = e => { if (box.current && !box.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);
  const allOn = !value.length || value.length === options.length;
  return <div ref={box} className="relative">
    <button type="button" onClick={() => setOpen(v => !v)} className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-200">
      {allOn ? `${all} (${options.length})` : `${value.length} of ${options.length} ${label}`}<ChevronDown className="h-4 w-4 text-slate-500" />
    </button>
    {open && <div className="absolute z-30 mt-1 max-h-80 w-80 overflow-auto rounded-lg border border-slate-700 bg-slate-900 p-1 shadow-xl">
      <label className="flex items-center gap-2 rounded px-2 py-1.5 text-sm font-medium text-slate-100 hover:bg-slate-800"><input type="checkbox" className="accent-[#ea580c]" checked={allOn} onChange={() => onChange([])} />{all}</label>
      {options.map(o => <label key={o.id} className="flex items-center gap-2 rounded px-2 py-1.5 text-sm text-slate-300 hover:bg-slate-800">
        <input type="checkbox" className="accent-[#ea580c]" checked={allOn || value.includes(o.id)} onChange={() => {
          const base = allOn ? options.map(x => x.id) : value;
          const next = base.includes(o.id) ? base.filter(x => x !== o.id) : [...base, o.id];
          onChange(next.length === options.length ? [] : next);
        }} /><span className="min-w-0 flex-1 truncate">{o.name}</span>{o.hint && <span className="text-[11px] text-slate-500">{o.hint}</span>}
      </label>)}
    </div>}
  </div>;
}

export default function AllTenants() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [tenants, setTenants] = useState([]);
  const [subs, setSubs] = useState([]);
  const [months, setMonths] = useState(6);
  const started = useRef(false);

  const load = useCallback(() => api.getEstateCosts().then(d => { setData(d); return d; }).catch(e => { setError(errorMessage(e)); return null; }), []);
  const refresh = useCallback(async () => {
    setRefreshing(true); setError('');
    try { await api.refreshEstateCosts(); } catch (e) { setError(errorMessage(e)); } finally { await load(); setRefreshing(false); }
  }, [load]);
  useEffect(() => {
    load().then(d => {
      if (started.current || !d) return;
      started.current = true;
      const newest = Math.max(0, ...d.tenants.map(t => new Date(t.synced_at || 0).getTime()));
      if (!d.running && (!d.rows.length || Date.now() - newest > STALE_MS)) refresh();
    });
  }, [load, refresh]);

  const rows = useMemo(() => data?.rows || [], [data]);
  const tenantOptions = useMemo(() => {
    const m = new Map();
    for (const r of rows) m.set(r.tenant_id, r.tenant_name || r.tenant_id);
    for (const t of data?.tenants || []) m.set(t.tenant_id, t.tenant_name || t.tenant_id);
    return [...m].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  }, [rows, data]);
  const subOptions = useMemo(() => {
    const m = new Map();
    for (const r of rows) if (!tenants.length || tenants.includes(r.tenant_id)) m.set(r.subscription_id, { id: r.subscription_id, name: r.subscription_name || r.subscription_id, hint: r.tenant_name });
    return [...m.values()].sort((a, b) => a.name.localeCompare(b.name));
  }, [rows, tenants]);
  const periods = useMemo(() => [...new Set(rows.map(r => r.period))].sort().slice(-months), [rows, months]);
  const shown = useMemo(() => rows.filter(r => periods.includes(r.period) && (!tenants.length || tenants.includes(r.tenant_id)) && (!subs.length || subs.includes(r.subscription_id))), [rows, periods, tenants, subs]);
  const currencies = [...new Set(shown.map(r => r.currency).filter(Boolean))];
  const cur = currencies.length === 1 ? currencies[0] : '';

  const view = useMemo(() => {
    const byTenant = new Map();
    const chart = Object.fromEntries(periods.map(p => [p, { period: monthName(p) }]));
    const services = new Map();
    for (const r of shown) {
      const t = byTenant.get(r.tenant_id) || { id: r.tenant_id, name: r.tenant_name || r.tenant_id, total: 0, months: {}, subs: new Map() };
      const s = t.subs.get(r.subscription_id) || { id: r.subscription_id, name: r.subscription_name || r.subscription_id, total: 0, months: {}, currency: r.currency };
      t.total += r.amount; s.total += r.amount;
      t.months[r.period] = (t.months[r.period] || 0) + r.amount;
      s.months[r.period] = (s.months[r.period] || 0) + r.amount;
      t.subs.set(r.subscription_id, s); byTenant.set(r.tenant_id, t);
      chart[r.period][t.name] = (chart[r.period][t.name] || 0) + r.amount;
      services.set(r.service, (services.get(r.service) || 0) + r.amount);
    }
    const list = [...byTenant.values()].map(t => ({ ...t, subs: [...t.subs.values()].sort((a, b) => b.total - a.total) })).sort((a, b) => b.total - a.total);
    return { list, chart: periods.map(p => chart[p]), services: [...services].sort((a, b) => b[1] - a[1]).slice(0, 8), total: list.reduce((x, t) => x + t.total, 0) };
  }, [shown, periods]);
  const last = periods[periods.length - 1];
  const prev = periods[periods.length - 2];
  const sumMonth = p => view.list.reduce((x, t) => x + (t.months[p] || 0), 0);

  const exportCsv = () => {
    const head = ['Tenant', 'Subscription', ...periods, 'Total', 'Currency'];
    const lines = [head, ...view.list.flatMap(t => t.subs.map(s => [t.name, s.name, ...periods.map(p => (s.months[p] || 0).toFixed(2)), s.total.toFixed(2), s.currency]))];
    const csv = lines.map(l => l.map(v => `"${String(v).replace(/"/g, '""').replace(/^([=+\-@])/, "'$1")}"`).join(',')).join('\n');
    const url = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv' }));
    const a = Object.assign(document.createElement('a'), { href: url, download: 'all-tenants-cost.csv' });
    a.click(); URL.revokeObjectURL(url);
  };
  const failing = (data?.tenants || []).filter(t => t.error);
  const synced = (data?.tenants || []).map(t => t.synced_at).filter(Boolean).sort().pop();

  return <div className="space-y-5 p-4 sm:p-6">
    <header className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-100"><Boxes className="h-5 w-5 text-[#ea580c]" />All tenants</h1>
        <p className="text-sm text-slate-500">Every tenant and subscription you connected, together. Stored in the database · updated {ago(synced)}{refreshing && ' · refreshing from Azure…'}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Multi label="tenants" all="All tenants" options={tenantOptions} value={tenants} onChange={v => { setTenants(v); setSubs([]); }} />
        <Multi label="subscriptions" all="All subscriptions" options={subOptions} value={subs} onChange={setSubs} />
        <div className="flex gap-1">{[3, 6, 12].map(n => <button key={n} type="button" className={chip(months === n)} onClick={() => setMonths(n)}>{n} months</button>)}</div>
        <button type="button" onClick={refresh} disabled={refreshing} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:border-[#ea580c] disabled:opacity-50">{refreshing ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}Refresh</button>
        <button type="button" onClick={exportCsv} disabled={!shown.length} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:border-[#ea580c] disabled:opacity-50"><Download className="h-4 w-4" />CSV</button>
      </div>
    </header>

    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {failing.length > 0 && <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-700">{failing.map(t => <p key={t.tenant_id} className="flex items-start gap-1.5"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span><b>{t.tenant_name}</b>: {t.error} Earlier figures are kept.</span></p>)}</div>}
    {!data && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
    {data && !rows.length && <div className={`${card} p-8 text-center text-sm text-slate-400`}>{refreshing ? 'Reading every tenant and subscription from Azure for the first time. This takes a minute; it is stored afterwards so next time it opens instantly.' : 'No cost stored yet. Add tenants in Settings, then press Refresh.'}</div>}

    {rows.length > 0 && <>
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 lg:grid-cols-4">
        {[['Total in period', money(view.total, cur)], [`${last ? monthName(last) : ''} (latest)`, money(sumMonth(last), cur)], ['Previous month', money(sumMonth(prev), cur)], ['Tenants · subscriptions', `${view.list.length} · ${view.list.reduce((x, t) => x + t.subs.length, 0)}`]].map(([l, v]) => <div key={l} className="bg-slate-900 p-4"><p className="text-xs text-slate-500">{l}</p><p className="mt-1 text-lg font-semibold tabular-nums text-slate-100">{v}</p></div>)}
      </div>
      {currencies.length > 1 && <p className="text-xs text-amber-600">These tenants bill in different currencies ({currencies.join(', ')}). Totals add them as they are; filter to one currency's tenants for exact sums.</p>}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_20rem]">
        <section className={`${card} p-4`}>
          <h2 className="mb-3 text-sm font-semibold text-slate-100">Monthly cost by tenant</h2>
          <div className="h-72"><ResponsiveContainer><BarChart data={view.chart}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} /><XAxis dataKey="period" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} tickFormatter={v => money(v)} width={70} /><Tooltip formatter={v => money(v, cur)} /><Legend wrapperStyle={{ fontSize: 11 }} />
            {view.list.map((t, i) => <Bar key={t.id} dataKey={t.name} stackId="a" fill={COLORS[i % COLORS.length]} />)}</BarChart></ResponsiveContainer></div>
        </section>
        <section className={`${card} p-4`}>
          <h2 className="mb-3 text-sm font-semibold text-slate-100">Top services</h2>
          <ul className="space-y-2">{view.services.map(([name, v]) => <li key={name} className="text-xs"><div className="flex justify-between gap-2"><span className="truncate text-slate-300">{name}</span><span className="tabular-nums text-slate-100">{money(v, cur)}</span></div><div className="mt-1 h-1.5 rounded bg-slate-800"><div className="h-1.5 rounded bg-[#ea580c]" style={{ width: `${view.total ? (v / view.total) * 100 : 0}%` }} /></div></li>)}</ul>
        </section>
      </div>
      <section className={`${card} overflow-x-auto`}>
        <table className="w-full min-w-[48rem] text-sm">
          <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">Tenant / subscription</th>{periods.map(p => <th key={p} className="px-2 py-2 text-right font-medium">{monthName(p)}</th>)}<th className="px-4 py-2 text-right font-medium">Total</th></tr></thead>
          {view.list.map(t => <tbody key={t.id} className="border-t border-slate-800">
            <tr className="bg-slate-950/40"><th className="px-4 py-2 text-left font-semibold text-slate-100">{t.name} <span className="text-xs font-normal text-slate-500">· {t.subs.length} subscription{t.subs.length === 1 ? '' : 's'}</span></th>{periods.map(p => <td key={p} className="px-2 py-2 text-right font-semibold tabular-nums text-slate-100">{money(t.months[p])}</td>)}<td className="px-4 py-2 text-right font-semibold tabular-nums text-slate-100">{money(t.total, cur)}</td></tr>
            {t.subs.map(s => <tr key={s.id} className="border-t border-slate-800/50"><td className="px-4 py-1.5 pl-8 text-slate-300">{s.name}</td>{periods.map(p => <td key={p} className="px-2 py-1.5 text-right tabular-nums text-slate-400">{s.months[p] ? money(s.months[p]) : '—'}</td>)}<td className="px-4 py-1.5 text-right tabular-nums text-slate-200">{money(s.total, s.currency)}</td></tr>)}
          </tbody>)}
        </table>
      </section>
    </>}
  </div>;
}
