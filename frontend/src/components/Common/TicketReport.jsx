import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Download, Loader2, RefreshCw, Search } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { fyLabel, fyStart } from '../../utils/billingDashboard';
import { downloadBlob } from '../../utils/csv';
import { FIRST_YEAR, iso, periodRange } from '../../utils/ticketPeriod';
import { TicketDialog } from './CrmTickets';

/*
 * Freshdesk ticket report for the billing customers linked to Freshsales:
 * how many tickets came in and how many were resolved in a period (month,
 * rolling months, financial year or custom dates), with resolution times,
 * a month-by-month chart, and breakdowns by customer and priority.
 * Months and days follow India time; the financial year runs April–March.
 */

const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const chip = active => `h-8 rounded-lg px-2.5 text-xs font-medium transition ${active ? 'bg-[#ffedd5] font-semibold text-[#9a3412] ring-1 ring-[#fdba74]' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-100'}`;
const input = 'h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';

const hours = h => {
  if (h == null) return '—';
  if (h < 1) return `${Math.round(h * 60)} min`;
  if (h < 48) return `${h.toFixed(1)} h`;
  return `${(h / 24).toFixed(1)} days`;
};
const monthLabel = m => { const [y, mm] = m.split('-').map(Number); return new Date(y, mm - 1, 1).toLocaleString('en', { month: 'short', year: '2-digit' }); };
const day = d => (d ? new Date(d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const DONE_CODES = [4, 5];

function Kpi({ label, value, hint }) {
  return <div className="rounded-xl border border-slate-800 bg-slate-900 px-4 py-3"><p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</p><p className="mt-1 text-xl font-semibold text-slate-100">{value}</p>{hint && <p className="mt-0.5 text-[11px] text-slate-500">{hint}</p>}</div>;
}

function csv(rows) {
  const head = ['Ticket', 'Customer', 'Subject', 'Type', 'Status', 'Priority', 'Requester', 'Assigned to', 'Tags', 'Looks like', 'Opened', 'Resolved', 'Resolution hours', 'Open days'];
  const esc = v => `"${String(v ?? '').replace(/"/g, '""')}"`;
  return [head, ...rows.map(t => [t.id, t.customer, t.subject, t.type, t.status, t.priority, t.requester, t.agent, (t.tags || []).join('; '), t.suggested, t.opened_at, t.resolved_at, t.resolution_hours, t.open_days])].map(r => r.map(esc).join(',')).join('\n');
}

export default function TicketReport({ customerId = '', canEdit = false, compact = false }) {
  const now = useMemo(() => new Date(), []);
  const thisFy = fyStart(now);
  const [kind, setKind] = useState('fy');
  const [value, setValue] = useState(String(thisFy));
  const [custom, setCustom] = useState({ start: iso(new Date(now.getFullYear(), now.getMonth(), 1)), end: iso(now) });
  const [customer, setCustomer] = useState(customerId);
  const [customers, setCustomers] = useState([]);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [show, setShow] = useState('range');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [type, setType] = useState('');
  const [requester, setRequester] = useState('');
  const [agent, setAgent] = useState('');
  const [tag, setTag] = useState('');
  const [suggested, setSuggested] = useState('');

  const range = kind === 'custom' ? custom : periodRange(kind, value, now);
  const load = useCallback(() => {
    if (!range.start || !range.end || range.end < range.start) return;
    setLoading(true);
    const filters = Object.fromEntries(Object.entries({ customer_id: customer, type, requester, agent, tag, suggested }).filter(([, v]) => v));
    api.getTicketReport({ start: range.start, end: range.end, ...filters })
      .then(d => { setData(d); setError(''); })
      .catch(e => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, [range.start, range.end, customer, type, requester, agent, tag, suggested]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (!customerId) api.listBillingCustomers().then(r => setCustomers((r.items || r || []).filter(c => c.crm_account_id))).catch(() => {}); }, [customerId]);

  const syncAll = async () => {
    setSyncing(true);
    try {
      const r = await api.syncAllCrm(false);
      toast.success(r.started ? 'Fetching all tickets for every linked customer. The first run loads the full history and can take a few minutes; refresh this page after that.' : r.message, { duration: 9000 });
    } catch (e) { toast.error(errorMessage(e)); } finally { setSyncing(false); }
  };

  const tickets = useMemo(() => {
    const words = q.trim().toLowerCase();
    return (data?.tickets || []).filter(t => {
      const isOpen = !DONE_CODES.includes(t.status_code);
      if (show === 'range' && !t.in_range) return false;
      if (show === 'open' && !isOpen) return false;
      if (show === 'resolved' && (isOpen || !t.in_range)) return false;
      return !words || `${t.id} ${t.subject} ${t.customer} ${t.requester} ${t.agent} ${(t.tags || []).join(' ')} ${t.type}`.toLowerCase().includes(words);
    });
  }, [data, show, q]);

  const months = [];
  for (let i = 0; i < 24; i += 1) { const d = new Date(now.getFullYear(), now.getMonth() - i, 1); months.push(iso(d).slice(0, 7)); }
  const fys = [];
  for (let s = thisFy; s >= FIRST_YEAR; s -= 1) fys.push(s);
  const t = data?.totals;

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-slate-800 bg-slate-900 p-2">
      <button type="button" className={chip(kind === 'month')} onClick={() => { setKind('month'); setValue(months[0]); }}>Month</button>
      {['3', '6', '12'].map(n => <button key={n} type="button" className={chip(kind === 'rolling' && value === n)} onClick={() => { setKind('rolling'); setValue(n); }}>Last {n} months</button>)}
      <button type="button" className={chip(kind === 'fy')} onClick={() => { setKind('fy'); setValue(String(thisFy)); }}>Financial year</button>
      <button type="button" className={chip(kind === 'all')} onClick={() => { setKind('all'); setValue(''); }}>All time</button>
      <button type="button" className={chip(kind === 'custom')} onClick={() => setKind('custom')}>Custom</button>
      {kind === 'month' && <select aria-label="Month" className={input} value={value} onChange={e => setValue(e.target.value)}>{months.map(m => <option key={m} value={m}>{new Date(`${m}-01T00:00:00`).toLocaleString('en', { month: 'long', year: 'numeric' })}</option>)}</select>}
      {kind === 'fy' && <select aria-label="Financial year" className={input} value={value} onChange={e => setValue(e.target.value)}>{fys.map(s => <option key={s} value={s}>{fyLabel(s)} (Apr {s} – Mar {s + 1})</option>)}</select>}
      {kind === 'custom' && <><input type="date" aria-label="From" className={input} value={custom.start} max={custom.end} onChange={e => setCustom(c => ({ ...c, start: e.target.value }))} /><span className="text-xs text-slate-500">to</span><input type="date" aria-label="To" className={input} value={custom.end} min={custom.start} onChange={e => setCustom(c => ({ ...c, end: e.target.value }))} /></>}
      {!customerId && <select aria-label="Customer" className={`${input} ml-auto max-w-[16rem]`} value={customer} onChange={e => setCustomer(e.target.value)}><option value="">All customers</option><option value="__unlinked__">Not linked to a customer</option>{customers.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
      <button type="button" className={`${btn} ${customerId ? 'ml-auto' : ''}`} onClick={load} disabled={loading} title="Reload the report">{loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}Refresh</button>
      {canEdit && !customerId && <button type="button" className={btn} onClick={syncAll} disabled={syncing || data?.sync?.running} title="Fetch every ticket (full history the first time, then only changes) from Freshdesk">{syncing || data?.sync?.running ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}Fetch all tickets</button>}
    </div>

    {(data?.type_options?.length > 0 || type) && <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-slate-800 bg-slate-900 p-2" role="group" aria-label="Ticket type">
      <span className="px-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Type</span>
      <button type="button" aria-pressed={!type} className={chip(!type)} onClick={() => setType('')}>All types</button>
      {[...new Set([...(data?.type_options || []), ...(type ? [type] : [])])].map(o => <button key={o} type="button" aria-pressed={type === o} className={chip(type === o)} onClick={() => setType(o)}>{o}</button>)}
    </div>}

    {data && <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 p-2" role="group" aria-label="Ticket filters">
      <FilterSelect label="Requester" all="All requesters" value={requester} onChange={setRequester} options={data.requester_options} />
      <FilterSelect label="Assigned to" all="All agents" value={agent} onChange={setAgent} options={data.agent_options} />
      <FilterSelect label="Tag" all="All tags" value={tag} onChange={setTag} options={data.tag_options} />
      <FilterSelect label="Looks like" all="Any area" value={suggested} onChange={setSuggested} options={data.suggested_options} />
      <button type="button" aria-pressed={agent === 'Unassigned'} className={chip(agent === 'Unassigned')} onClick={() => setAgent(a => (a === 'Unassigned' ? '' : 'Unassigned'))}
        title="Tickets nobody is assigned to">
        Unassigned only{(() => { const n = data.agent_options?.find(o => o.value === 'Unassigned')?.count; return n ? ` (${n})` : ''; })()}
      </button>
      {(requester || agent || tag || suggested) && <button type="button" className={btn} onClick={() => { setRequester(''); setAgent(''); setTag(''); setSuggested(''); }}>Clear filters</button>}
    </div>}

    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {!data && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading tickets…</p>}

    {data && <>
      <p className="text-xs text-slate-500">
        {day(data.start)} – {day(data.end)} · {data.sync.with_tickets} of {data.sync.linked} linked customer{data.sync.linked === 1 ? '' : 's'} have tickets stored
        {data.sync.last_synced && <> · last fetched {new Date(data.sync.last_synced).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</>}
        {data.sync.stored > 0 && <> · <b className="text-slate-300">{data.sync.stored.toLocaleString('en-IN')}</b> tickets stored from Freshdesk</>}
        {data.sync.stored > 0 && !data.sync.all_read && <> (still reading the full history{data.sync.read_until ? `, up to ${day(data.sync.read_until)}` : ''})</>}
        {data.sync.error && <span className="text-rose-600"> · {data.sync.error}</span>}
        {data.sync.running && <> · fetching now…</>}
        {!data.sync.linked && <> · <Link to="/azure-billing" className="text-[#c2410c] underline">link customers to Freshsales</Link> first</>}
      </p>
      <div className={`grid gap-3 ${compact ? 'grid-cols-2 lg:grid-cols-4' : 'grid-cols-2 md:grid-cols-4 xl:grid-cols-7'}`}>
        <Kpi label="Created" value={t.created} hint="new tickets in the period" />
        <Kpi label="Resolved" value={t.resolved} hint={t.resolution_rate_pct != null ? `${t.resolution_rate_pct}% of created` : 'resolved or closed in the period'} />
        <Kpi label="Open now" value={t.open_now} hint={`${t.open_from_range} from this period`} />
        <Kpi label="Avg resolution" value={hours(t.avg_resolution_hours)} hint={`median ${hours(t.median_resolution_hours)}`} />
        {!compact && <Kpi label="First response" value={hours(t.avg_first_response_hours)} hint="average" />}
        {!compact && <Kpi label="Resolved in 24 h" value={t.resolved_within_24h_pct != null ? `${t.resolved_within_24h_pct}%` : '—'} hint="of resolved tickets" />}
        {!compact && <Kpi label="Customers" value={data.customers.length} hint="with tickets" />}
      </div>

      {data.months.length > 1 && <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <p className="mb-2 text-sm font-semibold text-slate-100">Tickets by month</p>
        <div className="h-60">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.months.map(m => ({ ...m, label: monthLabel(m.month) }))} margin={{ top: 4, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
              <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#64748b' }} interval="preserveStartEnd" />
              <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748b' }} />
              <Tooltip cursor={{ fill: 'rgba(234,88,12,0.06)' }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="created" name="Created" fill="#fb923c" radius={[3, 3, 0, 0]} />
              <Bar dataKey="resolved" name="Resolved" fill="#16a34a" radius={[3, 3, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>}

      <div className={`grid gap-4 ${compact || customer ? '' : 'xl:grid-cols-3'}`}>
        {!customer && <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 xl:col-span-2">
          <p className="border-b border-slate-800 px-4 py-2.5 text-sm font-semibold text-slate-100">By customer</p>
          <div className="max-h-80 overflow-auto"><table className="w-full text-sm">
            <thead className="sticky top-0 bg-slate-900 text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2">Customer</th><th className="px-3 py-2 text-right">Created</th><th className="px-3 py-2 text-right">Resolved</th><th className="px-3 py-2 text-right">Open now</th><th className="px-4 py-2 text-right">Avg resolution</th></tr></thead>
            <tbody>{data.customers.map(c => <tr key={c.customer_id} className="border-t border-slate-800 hover:bg-slate-800/50">
              <td className="px-4 py-2"><button type="button" className="text-left font-medium text-slate-100 hover:text-[#c2410c]" onClick={() => setCustomer(c.customer_id || '__unlinked__')}>{c.name || c.customer_id}</button></td>
              <td className="px-3 py-2 text-right tabular-nums">{c.created}</td><td className="px-3 py-2 text-right tabular-nums">{c.resolved}</td>
              <td className={`px-3 py-2 text-right tabular-nums ${c.open_now ? 'text-amber-600' : ''}`}>{c.open_now}</td><td className="px-4 py-2 text-right">{hours(c.avg_resolution_hours)}</td></tr>)}
              {!data.customers.length && <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-500">No tickets in this period.</td></tr>}</tbody>
          </table></div>
        </div>}
        <div className="space-y-4">
        {!type && data.types?.length > 0 && <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
          <p className="border-b border-slate-800 px-4 py-2.5 text-sm font-semibold text-slate-100">By type</p>
          <table className="w-full text-sm">
            <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2">Type</th><th className="px-3 py-2 text-right">Created</th><th className="px-3 py-2 text-right">Resolved</th><th className="px-4 py-2 text-right">Open now</th></tr></thead>
            <tbody>{data.types.map(x => <tr key={x.type} className="border-t border-slate-800 hover:bg-slate-800/50"><td className="px-4 py-2"><button type="button" className="text-left font-medium text-slate-100 hover:text-[#c2410c]" onClick={() => setType(x.type)}>{x.type}</button></td><td className="px-3 py-2 text-right tabular-nums">{x.created}</td><td className="px-3 py-2 text-right tabular-nums">{x.resolved}</td><td className={`px-4 py-2 text-right tabular-nums ${x.open_now ? 'text-amber-600' : ''}`}>{x.open_now}</td></tr>)}</tbody>
          </table>
        </div>}
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
          <p className="border-b border-slate-800 px-4 py-2.5 text-sm font-semibold text-slate-100">By priority</p>
          <table className="w-full text-sm">
            <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2">Priority</th><th className="px-3 py-2 text-right">Created</th><th className="px-3 py-2 text-right">Resolved</th><th className="px-4 py-2 text-right">Open now</th></tr></thead>
            <tbody>{data.priorities.filter(p => p.created || p.resolved || p.open_now).map(p => <tr key={p.priority} className="border-t border-slate-800"><td className="px-4 py-2">{p.priority}</td><td className="px-3 py-2 text-right tabular-nums">{p.created}</td><td className="px-3 py-2 text-right tabular-nums">{p.resolved}</td><td className="px-4 py-2 text-right tabular-nums">{p.open_now}</td></tr>)}</tbody>
          </table>
        </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
        <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800 px-3 py-2">
          <p className="mr-2 text-sm font-semibold text-slate-100">Tickets</p>
          {[['range', 'In this period'], ['resolved', 'Resolved'], ['open', 'Open now']].map(([k, label]) => <button key={k} type="button" className={chip(show === k)} onClick={() => setShow(k)}>{label}</button>)}
          <label className="relative ml-auto"><Search className="pointer-events-none absolute left-2 top-2 h-4 w-4 text-slate-500" /><input className={`${input} w-56 pl-7`} placeholder="Search tickets" value={q} onChange={e => setQ(e.target.value)} /></label>
          <button type="button" className={btn} onClick={() => downloadBlob(new Blob([csv(tickets)], { type: 'text/csv' }), `tickets-${data.start}-to-${data.end}.csv`)}><Download className="h-3 w-3" />CSV</button>
        </div>
        <div className="max-h-[32rem] overflow-auto"><table className="w-full text-sm">
          <thead className="sticky top-0 bg-slate-900 text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2">Ticket</th>{!customer && <th className="px-3 py-2">Customer</th>}<th className="px-3 py-2">Type</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Priority</th><th className="px-3 py-2">Opened</th><th className="px-3 py-2">Resolved</th><th className="px-4 py-2 text-right">Took / age</th></tr></thead>
          <tbody>{tickets.slice(0, 500).map(x => <tr key={`${x.customer_id}-${x.id}`} className="border-t border-slate-800 hover:bg-slate-800/50">
            <td className="max-w-[28rem] px-4 py-2"><button type="button" className="block truncate text-left font-medium text-slate-100 hover:text-[#c2410c]" onClick={() => setOpen(x)} title={x.subject}>#{x.id} {x.subject}</button><span className="flex flex-wrap items-center gap-1 text-[11px] text-slate-500">
              {x.requester && <button type="button" className="hover:text-[#c2410c]" onClick={() => setRequester(x.requester)} title="Show this requester's tickets">{x.requester}</button>}
              {x.agent && <><span>→</span><button type="button" className="hover:text-[#c2410c]" onClick={() => setAgent(x.agent)} title="Show tickets assigned to this agent">{x.agent}</button></>}
              {(x.tags || []).map(g => <button key={g} type="button" onClick={() => setTag(g)} className="rounded-full bg-violet-500/10 px-1.5 text-[10px] font-medium text-violet-600 hover:bg-violet-500/20">#{g}</button>)}
            </span></td>
            {!customer && <td className="px-3 py-2 text-slate-300">{x.customer}</td>}
            <td className="px-3 py-2">{x.type && x.type !== 'No type' ? <button type="button" onClick={() => setType(x.type)} className="whitespace-nowrap rounded-full bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-600 hover:bg-sky-500/20">{x.type}</button> : <span className="text-[11px] text-slate-500">—</span>}
              {x.suggested && x.suggested !== 'Other' && x.suggested !== x.type && <button type="button" onClick={() => setSuggested(x.suggested)} title="Suggested from the subject and tags; Freshdesk is not changed"
                className="mt-1 block whitespace-nowrap rounded-full border border-dashed border-amber-400 px-2 py-0.5 text-[10px] font-medium text-amber-700 hover:bg-amber-50">looks like {x.suggested}</button>}</td>
            <td className="px-3 py-2"><span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${DONE_CODES.includes(x.status_code) ? 'bg-emerald-500/10 text-emerald-600' : 'bg-amber-500/10 text-amber-600'}`}>{x.status}</span></td>
            <td className="px-3 py-2 text-slate-400">{x.priority}</td>
            <td className="whitespace-nowrap px-3 py-2 text-slate-400">{day(x.opened_at)}</td>
            <td className="whitespace-nowrap px-3 py-2 text-slate-400">{x.resolved_at ? day(x.resolved_at) : '—'}</td>
            <td className="whitespace-nowrap px-4 py-2 text-right text-slate-400">{x.resolution_hours != null ? hours(x.resolution_hours) : x.open_days != null ? `open ${x.open_days} d` : '—'}</td></tr>)}
            {!tickets.length && <tr><td colSpan={8} className="px-4 py-6 text-center text-slate-500">No tickets match.</td></tr>}</tbody>
        </table></div>
        {tickets.length > 500 && <p className="border-t border-slate-800 px-4 py-2 text-xs text-slate-500">Showing 500 of {tickets.length}. Download the CSV for all, or narrow the period.</p>}
      </div>
    </>}

    {open && <TicketDialog customerId={open.customer_id} ticketId={open.id} canEdit={canEdit} onClose={() => setOpen(null)} onChanged={load} />}
  </div>;
}

/** A filter dropdown with ticket counts; keeps the chosen value listed even when the period has none. */
function FilterSelect({ label, all, value, onChange, options = [] }) {
  const list = value && !options.some(o => o.value === value) ? [{ value, count: 0 }, ...options] : options;
  return (
    <label className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
      {label}
      <select aria-label={label} value={value} onChange={e => onChange(e.target.value)}
        className={`max-w-[14rem] rounded-lg border px-2 py-1 text-xs font-normal normal-case tracking-normal ${value ? 'border-[#ea580c] bg-orange-50 text-[#c2410c]' : 'border-slate-700 bg-slate-950 text-slate-100'}`}>
        <option value="">{all}</option>
        {list.map(o => <option key={o.value} value={o.value}>{o.value} ({o.count})</option>)}
      </select>
    </label>
  );
}
