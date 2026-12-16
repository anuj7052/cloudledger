import { useEffect, useMemo, useState } from 'react';
import { BookOpen, Loader2, Search } from 'lucide-react';
import { listCostNotes } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import { CostStrip } from '../components/Layout/CostNavigation';
import { isPoNote, noteColor, shiftDay, todayIso } from '../utils/costNotes';
import { errorMessage } from '../utils/apiError';

/*
 * Day book: every cost note of the selected tenant, newest day first. The
 * Dashboard shows only the last two days; everything stays here.
 */
const RANGES = [['30', 'Last 30 days'], ['90', 'Last 90 days'], ['365', 'Last 12 months'], ['790', 'Everything (2 years)']];
const field = 'h-9 rounded-lg border border-slate-700 bg-slate-900 px-2.5 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const longDay = d => new Date(`${d}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });

export default function DayBook() {
  const tenantId = useAppStore(s => s.selectedTenantId);
  const tenants = useAppStore(s => s.tenants);
  const subscriptions = useAppStore(s => s.subscriptions);
  const [range, setRange] = useState('90');
  const [sub, setSub] = useState('');
  const [q, setQ] = useState('');
  const key = `${tenantId}|${range}`;
  const [result, setResult] = useState({ key: '', notes: [], error: '' });

  useEffect(() => {
    if (!tenantId) return undefined;
    let live = true;
    const today = todayIso();
    listCostNotes({ tenant_id: tenantId, from_date: shiftDay(today, -Number(range)), to_date: shiftDay(today, 30) })
      .then(list => { if (live) setResult({ key, notes: list || [], error: '' }); })
      .catch(e => { if (live) setResult({ key, notes: [], error: errorMessage(e) }); });
    return () => { live = false; };
  }, [tenantId, range, key]);
  const notes = useMemo(() => (!tenantId ? [] : result.key === key ? result.notes : null), [tenantId, result, key]);
  const error = result.key === key ? result.error : '';

  const names = useMemo(() => Object.fromEntries((subscriptions || []).map(s => [s.subscription_id, s.display_name])), [subscriptions]);
  const tenantName = (tenants || []).find(t => t.tenant_id === tenantId)?.tenant_name || '';
  const shown = useMemo(() => {
    const words = q.trim().toLowerCase();
    return (notes || []).filter(n => (!sub || (sub === '-' ? !n.subscription_id : n.subscription_id === sub))
      && (!words || `${n.body} ${n.author_name} ${n.linked_service?.name || ''}`.toLowerCase().includes(words)));
  }, [notes, sub, q]);
  const days = useMemo(() => {
    const by = {};
    for (const n of shown) (by[n.note_date] ||= []).push(n);
    return Object.entries(by).sort((a, b) => b[0].localeCompare(a[0]));
  }, [shown]);

  return (
    <div className="mx-auto max-w-screen-xl space-y-5 p-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold text-white"><BookOpen className="h-6 w-6 text-[#ea580c]" />Day book</h1>
        <p className="mt-1 text-sm text-slate-400">Every note on why cost changed{tenantName ? ` for ${tenantName}` : ''}, day by day. The Dashboard shows only the last 2 days.</p>
      </div>
      <CostStrip />
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Period" className={field} value={range} onChange={e => setRange(e.target.value)}>{RANGES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        <select aria-label="Subscription" className={field} value={sub} onChange={e => setSub(e.target.value)}>
          <option value="">All subscriptions</option><option value="-">Whole tenant notes</option>
          {(subscriptions || []).map(s => <option key={s.subscription_id} value={s.subscription_id}>{s.display_name}</option>)}
        </select>
        <label className="relative"><Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-500" />
          <input aria-label="Search notes" className={`${field} w-64 pl-8`} placeholder="Search notes" value={q} onChange={e => setQ(e.target.value)} /></label>
        <span className="ml-auto text-xs text-slate-500">{notes ? `${shown.length} note${shown.length === 1 ? '' : 's'} on ${days.length} day${days.length === 1 ? '' : 's'}` : ''}</span>
      </div>
      {error && <p className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">{error}</p>}
      {!tenantId ? <p className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">Choose a tenant at the top to see its notes.</p>
        : notes === null ? <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading notes…</p>
          : !days.length ? <p className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-sm text-slate-400">No notes in this period. Add notes on the cost charts (click a day).</p>
            : <ol className="space-y-4">{days.map(([d, list]) => (
              <li key={d} className="rounded-2xl border border-slate-800 bg-slate-900 p-4">
                <h2 className="mb-2 text-sm font-semibold text-slate-100">{d === todayIso() ? 'Today · ' : ''}{longDay(d)} <span className="font-normal text-slate-500">· {list.length}</span></h2>
                <ul className="space-y-2">{list.map(n => {
                  const tone = isPoNote(n) ? noteColor('orange') : noteColor(n.color);
                  return (
                    <li key={n.id} className="rounded-xl px-4 py-2.5" style={{ background: tone.bg, color: tone.text, borderLeft: `4px solid ${tone.dot}` }}>
                      {isPoNote(n) && <span className="mr-2 inline-block rounded-full bg-[#ea580c] px-2 py-0.5 text-[10px] font-semibold uppercase text-[#ffffff]">PO / BOQ</span>}
                      <p className="inline whitespace-pre-wrap text-sm">{n.body}</p>
                      {n.linked_service && <p className="mt-1 text-xs font-semibold">↳ {n.linked_service.name}{n.linked_service.po_number ? ` · PO ${n.linked_service.po_number}` : ''}</p>}
                      <p className="mt-0.5 text-[11px] opacity-70">{n.author_name} · {n.subscription_id ? names[n.subscription_id] || 'Unnamed subscription' : 'Whole tenant'}</p>
                    </li>
                  );
                })}</ul>
              </li>
            ))}</ol>}
    </div>
  );
}
