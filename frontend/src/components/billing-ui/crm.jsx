import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  AlertCircle, ArrowDownUp, Building2, ChevronRight, Download, FileUp, IndianRupee, LayoutGrid, List, Mail, MoreHorizontal,
  Phone, Plus, ReceiptText, Search, Trash2, TrendingDown, TrendingUp, Undo2, UserRound, Users, Wallet,
} from 'lucide-react';
import { billingMonth } from '../../utils/billingPresentation';
import { CUSTOMER_STATUS, compactMoney, fullMoney, initials, num, relativeTime } from '../../utils/crmFormat';

/*
 * CRM building blocks for the Azure Billing customer workspace: the customer
 * directory (KPIs, segments, sortable table / cards) and the customer profile
 * header. Figures come from GET /billing/customers-summary.
 */

const AVATAR_TONES = ['bg-orange-500/15 text-orange-600', 'bg-sky-500/15 text-sky-600', 'bg-violet-500/15 text-violet-600', 'bg-emerald-500/15 text-emerald-600', 'bg-rose-500/15 text-rose-600', 'bg-amber-500/15 text-amber-700', 'bg-teal-500/15 text-teal-600'];

export function Avatar({ name, size = 'md' }) {
  const tone = AVATAR_TONES[[...name].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7) % AVATAR_TONES.length];
  const dims = size === 'lg' ? 'h-14 w-14 text-lg rounded-2xl' : size === 'sm' ? 'h-8 w-8 text-xs rounded-lg' : 'h-10 w-10 text-sm rounded-xl';
  return <span aria-hidden="true" className={`grid shrink-0 place-items-center font-semibold ${dims} ${tone}`}>{initials(name)}</span>;
}

export function StatusBadge({ status, archived }) {
  if (archived) return <span className="inline-flex items-center rounded-full bg-slate-500/10 px-2 py-0.5 text-[11px] font-medium text-slate-500 ring-1 ring-inset ring-slate-500/30">Archived</span>;
  const s = CUSTOMER_STATUS[status] || CUSTOMER_STATUS.active;
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${s.className}`}>{s.label}</span>;
}

export function Sparkline({ points, className = '' }) {
  const values = (points || []).map(p => Number(p.billed) || 0);
  if (values.length < 2) return <span className={`inline-block h-6 w-20 ${className}`} aria-hidden="true" />;
  const max = Math.max(...values), min = Math.min(...values), span = max - min || 1;
  const w = 80, h = 24;
  const d = values.map((v, i) => `${i ? 'L' : 'M'}${((i / (values.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - min) / span) * (h - 4)).toFixed(1)}`).join(' ');
  const up = values[values.length - 1] >= values[values.length - 2];
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className={`h-6 w-20 ${className}`} role="img" aria-label={`Billing trend over ${values.length} months, ${up ? 'rising' : 'falling'}`}>
      <path d={d} fill="none" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" className={up ? 'stroke-emerald-500' : 'stroke-rose-500'} />
    </svg>
  );
}

function Kpi({ icon: Icon, label, value, hint, tone = 'text-slate-100', title }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 shadow-sm">
      <div className="flex items-center justify-between gap-2"><p className="text-xs font-medium text-slate-400">{label}</p><Icon className="h-4 w-4 text-slate-500" aria-hidden="true" /></div>
      <p className={`mt-2 text-2xl font-semibold tabular-nums tracking-tight ${tone}`} title={title}>{value}</p>
      {hint && <p className="mt-1 truncate text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

const SEGMENTS = [
  ['all', 'All'], ['active', 'Active'], ['prospect', 'Prospects'], ['on_hold', 'On hold'], ['dues', 'With dues'], ['loss', 'Loss-making'], ['churned', 'Churned'], ['archived', 'Archived'],
];
const SORTS = [['name', 'Name (A–Z)'], ['billed', 'Billed (high → low)'], ['due', 'Outstanding (high → low)'], ['profit', 'Profit (high → low)'], ['margin', 'Margin % (low → high)'], ['activity', 'Recent activity']];

function inSegment(c, s, segment) {
  if (segment === 'archived') return !!c.archived;
  if (c.archived) return false;
  const status = c.status || 'active';
  if (segment === 'all') return true;
  if (segment === 'dues') return num(s?.due) > 0.005;
  if (segment === 'loss') return num(s?.profit) < 0;
  return status === segment;
}

/** The CRM customer list. `customers` is the raw list, `summary` maps id → summary row. */
export function CustomerDirectory({ customers, summary, canEdit, onAdd, onImport, onExport, onDelete, busy }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [segment, setSegment] = useState('all');
  const [sort, setSort] = useState('name');
  const [view, setView] = useState(() => { try { return localStorage.getItem('billing.customers.view') || 'table'; } catch { return 'table'; } });
  const [menu, setMenu] = useState('');
  const chooseView = v => { setView(v); try { localStorage.setItem('billing.customers.view', v); } catch { /* private mode */ } };

  const live = customers.filter(c => !c.archived);
  const kpi = useMemo(() => {
    const t = { billed: 0, due: 0, profit: 0, credits: 0, dueCount: 0, profitKnown: 0 };
    for (const c of live) {
      const s = summary[c.id];
      if (!s || s.currency !== 'INR') continue;
      t.billed += num(s.billed) || 0;
      t.credits += num(s.credits) || 0;
      if (num(s.due) > 0.005) { t.due += num(s.due); t.dueCount += 1; }
      if (s.profit != null) { t.profit += num(s.profit); t.profitKnown += 1; }
    }
    return t;
  }, [live, summary]);

  const counts = useMemo(() => Object.fromEntries(SEGMENTS.map(([key]) => [key, customers.filter(c => inSegment(c, summary[c.id], key)).length])), [customers, summary]);
  const q = query.trim().toLowerCase();
  const rows = customers
    .filter(c => inSegment(c, summary[c.id], segment))
    .filter(c => !q || [c.name, c.company, c.contact_email, c.account_manager, c.gstin, c.phone].some(v => (v || '').toLowerCase().includes(q)))
    .sort((a, b) => {
      const sa = summary[a.id] || {}, sb = summary[b.id] || {};
      const margin = s => (num(s.billed) > 0 && s.profit != null ? num(s.profit) / num(s.billed) : Infinity);
      switch (sort) {
        case 'billed': return (num(sb.billed) || 0) - (num(sa.billed) || 0);
        case 'due': return (num(sb.due) || 0) - (num(sa.due) || 0);
        case 'profit': return (num(sb.profit) ?? -Infinity) - (num(sa.profit) ?? -Infinity);
        case 'margin': return margin(sa) - margin(sb);
        case 'activity': return String(sb.last_activity || '').localeCompare(String(sa.last_activity || ''));
        default: return a.name.localeCompare(b.name);
      }
    });
  const open = c => navigate(`/azure-billing?customer=${encodeURIComponent(c.id)}`);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Kpi icon={Users} label="Active customers" value={live.length} hint={`${counts.prospect} prospect${counts.prospect === 1 ? '' : 's'} · ${counts.archived} archived`} />
        <Kpi icon={IndianRupee} label="Total billed" value={compactMoney(kpi.billed)} title={fullMoney(kpi.billed)} hint="All recorded months, INR" />
        <Kpi icon={kpi.profit >= 0 ? TrendingUp : TrendingDown} label="Net profit" value={compactMoney(kpi.profit)} title={fullMoney(kpi.profit)} tone={kpi.profit >= 0 ? 'text-emerald-500' : 'text-rose-500'} hint={kpi.billed ? `${((kpi.profit / kpi.billed) * 100).toFixed(1)}% margin · after credit notes` : 'After credit notes'} />
        <Kpi icon={Wallet} label="Outstanding" value={compactMoney(kpi.due)} title={fullMoney(kpi.due)} tone={kpi.due > 0 ? 'text-amber-500' : 'text-slate-100'} hint={`${kpi.dueCount} customer${kpi.dueCount === 1 ? '' : 's'} with dues`} />
        <Kpi icon={Undo2} label="Credit notes" value={compactMoney(kpi.credits)} title={fullMoney(kpi.credits)} tone="text-violet-500" hint="Received from distributors" />
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-slate-800 px-3 pt-2" role="tablist" aria-label="Customer segments">
          {SEGMENTS.map(([key, label]) => (
            <button key={key} role="tab" aria-selected={segment === key} onClick={() => setSegment(key)}
              className={`-mb-px inline-flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2.5 text-sm font-medium transition ${segment === key ? 'border-[#ea580c] text-slate-100' : 'border-transparent text-slate-400 hover:text-slate-200'}`}>
              {label}<span className={`rounded-full px-1.5 text-[11px] tabular-nums ${segment === key ? 'bg-[#ffedd5] text-[#9a3412]' : 'bg-slate-800 text-slate-400'}`}>{counts[key]}</span>
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 p-3">
          <label className="relative min-w-[14rem] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search name, company, email, GSTIN, manager…" aria-label="Search customers"
              className="h-9 w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" />
          </label>
          <label className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-400">
            <ArrowDownUp className="h-3.5 w-3.5" aria-hidden="true" /><span className="sr-only">Sort by</span>
            <select value={sort} onChange={e => setSort(e.target.value)} className="bg-transparent text-sm text-slate-200 outline-none">{SORTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          </label>
          <div className="inline-flex h-9 rounded-lg border border-slate-700 p-0.5" role="group" aria-label="Layout">
            {[['table', List, 'Table view'], ['cards', LayoutGrid, 'Card view']].map(([k, Icon, l]) => (
              <button key={k} type="button" aria-pressed={view === k} aria-label={l} title={l} onClick={() => chooseView(k)} className={`grid w-8 place-items-center rounded-md ${view === k ? 'bg-slate-800 text-slate-100' : 'text-slate-500 hover:text-slate-200'}`}><Icon className="h-4 w-4" /></button>
            ))}
          </div>
          <div className="ml-auto flex flex-wrap gap-2">
            <button type="button" onClick={onExport} disabled={busy} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-50"><Download className="h-4 w-4" />Export</button>
            {canEdit && <button type="button" onClick={onImport} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:bg-slate-800"><FileUp className="h-4 w-4" />Import</button>}
            {canEdit && <button type="button" onClick={onAdd} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white shadow-sm hover:bg-[#c2410c]"><Plus className="h-4 w-4" />New customer</button>}
          </div>
        </div>

        {!rows.length ? (
          <div className="border-t border-slate-800 px-6 py-14 text-center">
            <Building2 className="mx-auto h-8 w-8 text-slate-500" aria-hidden="true" />
            <p className="mt-3 font-semibold text-slate-200">{q ? 'No customers match your search' : 'No customers in this segment'}</p>
            <p className="mt-1 text-sm text-slate-400">{q ? 'Try a different name, email or GSTIN.' : 'Switch segment, or add a new customer.'}</p>
            {q && <button type="button" onClick={() => setQuery('')} className="mt-4 text-sm font-medium text-[#ea580c] hover:underline">Clear search</button>}
          </div>
        ) : view === 'table' ? (
          <div className="overflow-x-auto border-t border-slate-800">
            <table className="w-full min-w-[64rem] text-sm">
              <thead className="bg-slate-950/40 text-left text-xs font-medium text-slate-500">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Customer</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 font-medium">Account manager</th>
                  <th className="px-3 py-2.5 text-right font-medium">Subs</th>
                  <th className="px-3 py-2.5 text-right font-medium">Billed</th>
                  <th className="px-3 py-2.5 font-medium"><span className="sr-only">Trend</span></th>
                  <th className="px-3 py-2.5 text-right font-medium">Profit</th>
                  <th className="px-3 py-2.5 text-right font-medium">Outstanding</th>
                  <th className="px-3 py-2.5 font-medium">Last billed</th>
                  <th className="px-3 py-2.5 font-medium">Activity</th>
                  <th className="px-3 py-2.5"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.map(c => {
                  const s = summary[c.id] || {};
                  const cur = s.currency || 'INR';
                  const margin = num(s.billed) > 0 && s.profit != null ? (num(s.profit) / num(s.billed)) * 100 : null;
                  return (
                    <tr key={c.id} onClick={() => open(c)} className="group cursor-pointer border-t border-slate-800/70 transition hover:bg-slate-800/40">
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-3">
                          <Avatar name={c.name} />
                          <div className="min-w-0">
                            <Link to={`/azure-billing?customer=${encodeURIComponent(c.id)}`} onClick={e => e.stopPropagation()} className="block truncate font-semibold text-slate-100 hover:text-[#ea580c] focus-visible:underline focus-visible:outline-none">{c.name}</Link>
                            <p className="truncate text-xs text-slate-500">{c.contact_email || (c.company && c.company !== c.name ? c.company : '') || 'No contact yet'}</p>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-3"><StatusBadge status={c.status} archived={c.archived} /></td>
                      <td className="px-3 py-3 text-slate-300">{c.account_manager || <span className="text-slate-600">—</span>}</td>
                      <td className="px-3 py-3 text-right tabular-nums text-slate-300">{s.subscriptions ?? '—'}</td>
                      <td className="px-3 py-3 text-right font-medium tabular-nums text-slate-100" title={fullMoney(s.billed, cur)}>{compactMoney(s.billed, cur)}</td>
                      <td className="px-3 py-3"><Sparkline points={s.trend} /></td>
                      <td className="px-3 py-3 text-right tabular-nums" title={fullMoney(s.profit, cur)}>
                        <span className={s.profit == null ? 'text-slate-600' : num(s.profit) >= 0 ? 'text-emerald-500' : 'text-rose-500'}>{compactMoney(s.profit, cur)}</span>
                        {margin != null && <span className="block text-[11px] text-slate-500">{margin.toFixed(1)}%</span>}
                      </td>
                      <td className="px-3 py-3 text-right tabular-nums" title={fullMoney(s.due, cur)}>{num(s.due) > 0.005 ? <span className="inline-flex items-center rounded-full bg-amber-500/10 px-2 py-0.5 text-xs font-semibold text-amber-600 ring-1 ring-inset ring-amber-500/30">{compactMoney(s.due, cur)}</span> : <span className="text-xs text-slate-600">{s.billed == null ? '—' : 'Clear'}</span>}</td>
                      <td className="whitespace-nowrap px-3 py-3 text-slate-300">{s.last_period ? billingMonth(s.last_period) : <span className="text-slate-600">No entries</span>}</td>
                      <td className="whitespace-nowrap px-3 py-3 text-xs text-slate-500" title={s.last_activity || ''}>{relativeTime(s.last_activity)}</td>
                      <td className="relative px-3 py-3 text-right" onClick={e => e.stopPropagation()}>
                        <RowMenu open={menu === c.id} onToggle={() => setMenu(m => (m === c.id ? '' : c.id))} onClose={() => setMenu('')} customer={c} canEdit={canEdit} onDelete={onDelete} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="grid gap-3 border-t border-slate-800 p-3 sm:grid-cols-2 xl:grid-cols-3">
            {rows.map(c => {
              const s = summary[c.id] || {};
              const cur = s.currency || 'INR';
              return (
                <Link key={c.id} to={`/azure-billing?customer=${encodeURIComponent(c.id)}`} className="group rounded-xl border border-slate-800 bg-slate-950/30 p-4 transition hover:border-[#fdba74] hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]">
                  <div className="flex items-start gap-3">
                    <Avatar name={c.name} />
                    <div className="min-w-0 flex-1"><p className="truncate font-semibold text-slate-100">{c.name}</p><p className="truncate text-xs text-slate-500">{c.contact_email || c.company || 'No contact yet'}</p></div>
                    <StatusBadge status={c.status} archived={c.archived} />
                  </div>
                  <dl className="mt-4 grid grid-cols-3 gap-2 text-xs">
                    <div><dt className="text-slate-500">Billed</dt><dd className="mt-0.5 font-semibold tabular-nums text-slate-100">{compactMoney(s.billed, cur)}</dd></div>
                    <div><dt className="text-slate-500">Profit</dt><dd className={`mt-0.5 font-semibold tabular-nums ${s.profit == null ? 'text-slate-500' : num(s.profit) >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{compactMoney(s.profit, cur)}</dd></div>
                    <div><dt className="text-slate-500">Due</dt><dd className={`mt-0.5 font-semibold tabular-nums ${num(s.due) > 0.005 ? 'text-amber-500' : 'text-slate-500'}`}>{num(s.due) > 0.005 ? compactMoney(s.due, cur) : s.billed == null ? '—' : 'Clear'}</dd></div>
                  </dl>
                  <div className="mt-3 flex items-center justify-between border-t border-slate-800 pt-3 text-xs text-slate-500">
                    <span>{s.subscriptions ?? 0} subs · {s.last_period ? `last ${billingMonth(s.last_period)}` : 'no entries'}</span>
                    <Sparkline points={s.trend} />
                  </div>
                </Link>
              );
            })}
          </div>
        )}
        <p className="border-t border-slate-800 px-4 py-2.5 text-xs text-slate-500">Showing {rows.length} of {customers.length} customers · amounts in each customer's main currency · profit is billed minus distributor cost after credit notes</p>
      </div>
    </div>
  );
}

function RowMenu({ open, onToggle, onClose, customer, canEdit, onDelete }) {
  const id = encodeURIComponent(customer.id);
  const item = 'flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm text-slate-200 hover:bg-slate-800';
  return (
    <>
      <button type="button" aria-haspopup="menu" aria-expanded={open} aria-label={`Actions for ${customer.name}`} onClick={onToggle} className="rounded-md p-1.5 text-slate-500 hover:bg-slate-800 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]"><MoreHorizontal className="h-4 w-4" /></button>
      {open && <>
        <div className="fixed inset-0 z-10" onClick={onClose} aria-hidden="true" />
        <div role="menu" onKeyDown={e => e.key === 'Escape' && onClose()} className="absolute right-3 top-11 z-20 w-52 rounded-lg border border-slate-700 bg-slate-900 p-1 text-left shadow-xl">
          <Link role="menuitem" to={`/azure-billing?customer=${id}`} className={item}><ChevronRight className="h-4 w-4" />Open profile</Link>
          {canEdit && !customer.archived && <Link role="menuitem" to={`/azure-billing/entries?customer=${id}`} className={item}><ReceiptText className="h-4 w-4" />Add billing entry</Link>}
          {canEdit && !customer.archived && <Link role="menuitem" to={`/azure-billing/entries?customer=${id}&mode=cn`} className={item}><Undo2 className="h-4 w-4" />Record credit note</Link>}
          {customer.contact_email && <a role="menuitem" href={`mailto:${customer.contact_email}`} className={item}><Mail className="h-4 w-4" />Email contact</a>}
          {canEdit && <button role="menuitem" type="button" onClick={() => { onClose(); onDelete(customer); }} className={`${item} text-rose-400 hover:bg-rose-500/10`}><Trash2 className="h-4 w-4" />Delete permanently…</button>}
        </div>
      </>}
    </>
  );
}

/** Header card for one customer: identity, contact, account facts and KPI tiles. */
function MoreMenu({ items }) {
  const [open, setOpen] = useState(false);
  if (!items.length) return null;
  return (
    <div className="relative" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <button type="button" aria-haspopup="menu" aria-expanded={open} aria-label="More actions" onClick={() => setOpen(v => !v)} className="inline-flex h-9 items-center gap-1 rounded-lg border border-slate-700 px-2.5 text-sm text-slate-300 hover:bg-slate-800"><MoreHorizontal className="h-4 w-4" /><span className="hidden sm:inline">More</span></button>
      {open && <div role="menu" className="absolute right-0 z-30 mt-1.5 w-48 overflow-hidden rounded-lg border border-slate-700 bg-slate-900 py-1 shadow-xl">
        {items.map(([label, Icon, action, tone]) => typeof action === 'string'
          ? <Link key={label} role="menuitem" to={action} className={`flex items-center gap-2 px-3 py-2 text-sm hover:bg-slate-800 ${tone || 'text-slate-200'}`}><Icon className="h-4 w-4" />{label}</Link>
          : <button key={label} type="button" role="menuitem" onClick={() => { setOpen(false); action(); }} className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-slate-800 ${tone || 'text-slate-200'}`}><Icon className="h-4 w-4" />{label}</button>)}
      </div>}
    </div>
  );
}

/* Compact profile band: identity on the left, three lifetime figures and the
   main action on the right. Everything else lives in the tabs or "More". */
export function CustomerHeader({ customer, summary, canEdit, menu = [], extra = null }) {
  const s = summary || {};
  const cur = s.currency || 'INR';
  const margin = num(s.billed) > 0 && s.profit != null ? (num(s.profit) / num(s.billed)) * 100 : null;
  const id = encodeURIComponent(customer.id);
  const due = num(s.due) > 0.005;
  const meta = [
    customer.contact_email && <a key="m" href={`mailto:${customer.contact_email}`} className="inline-flex items-center gap-1 hover:text-[#ea580c]"><Mail className="h-3.5 w-3.5" />{customer.contact_email}</a>,
    customer.phone && <a key="p" href={`tel:${customer.phone.replace(/\s/g, '')}`} className="inline-flex items-center gap-1 hover:text-[#ea580c]"><Phone className="h-3.5 w-3.5" />{customer.phone}</a>,
    customer.account_manager && <span key="a" className="inline-flex items-center gap-1"><UserRound className="h-3.5 w-3.5" />{customer.account_manager}</span>,
    customer.gstin && <span key="g">GSTIN {customer.gstin}</span>,
    s.first_period && <span key="s">Since {billingMonth(s.first_period)}</span>,
  ].filter(Boolean);
  const stats = [
    ['Lifetime billed', compactMoney(s.billed, cur), fullMoney(s.billed, cur), 'text-slate-100'],
    ['Profit', compactMoney(s.profit, cur), margin != null ? `${fullMoney(s.profit, cur)} · ${margin.toFixed(1)}% margin` : 'Needs both amounts', s.profit == null ? 'text-slate-500' : num(s.profit) >= 0 ? 'text-emerald-500' : 'text-rose-500', margin != null ? `${margin.toFixed(0)}%` : ''],
    ['Outstanding', due ? compactMoney(s.due, cur) : 'Clear', fullMoney(s.due, cur), due ? 'text-amber-500' : 'text-emerald-500'],
  ];
  const more = [
    ...(canEdit && !customer.archived ? [['Credit note', Undo2, `/azure-billing/entries?customer=${id}&mode=cn`, 'text-violet-500']] : []),
    ...menu,
  ];
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 px-4 py-3.5 shadow-sm sm:px-5">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <Avatar name={customer.name} />
          <div className="min-w-0">
            <div className="flex min-w-0 items-center gap-2"><h1 className="truncate text-lg font-semibold tracking-tight text-slate-100">{customer.name}</h1><StatusBadge status={customer.status} archived={customer.archived} /></div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-500">{meta.length ? meta : <span>No contact details yet</span>}{extra}</div>
          </div>
        </div>
        <dl className="flex items-center divide-x divide-slate-800">
          {stats.map(([label, value, title, tone, sub]) => (
            <div key={label} className="px-4 first:pl-0" title={title}>
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
              <dd className={`text-base font-semibold tabular-nums ${tone}`}>{value}{sub && <span className="ml-1 text-[11px] font-medium text-slate-500">{sub}</span>}</dd>
            </div>
          ))}
        </dl>
        <div className="flex items-center gap-2">
          {canEdit && !customer.archived && <Link to={`/azure-billing/entries?customer=${id}`} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white shadow-sm hover:bg-[#c2410c]"><ReceiptText className="h-4 w-4" />Add bill</Link>}
          <MoreMenu items={more} />
        </div>
      </div>
      {(s.other_currency_rows || 0) > 0 && <p className="mt-2 flex items-center gap-1.5 text-xs text-amber-600"><AlertCircle className="h-3.5 w-3.5" />{s.other_currency_rows} record{s.other_currency_rows === 1 ? '' : 's'} in another currency are not included in these totals.</p>}
    </section>
  );
}

export function ProfileTabs({ items, value, onChange }) {
  return (
    <nav aria-label="Customer sections" className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-slate-800">
      {items.map(([key, label, Icon, badge]) => (
        <button key={key} type="button" aria-current={value === key ? 'page' : undefined} onClick={() => onChange(key)}
          className={`-mb-px inline-flex shrink-0 items-center gap-2 border-b-2 px-3.5 py-2.5 text-sm font-medium transition ${value === key ? 'border-[#ea580c] text-slate-100' : 'border-transparent text-slate-400 hover:text-slate-200'}`}>
          {Icon && <Icon className="h-4 w-4" aria-hidden="true" />}{label}{badge ? <span className="rounded-full bg-amber-500/15 px-1.5 text-[11px] font-semibold text-amber-600">{badge}</span> : null}
        </button>
      ))}
    </nav>
  );
}
