import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Archive, FileSpreadsheet, History, Info, Layers, Loader2, Pencil, Plus, RotateCcw, Search, StickyNote } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { billingMonth, billingMoney, usefulBillingMonth } from '../../utils/billingPresentation';
import { BillingNotice } from '../billing-ui/workspace';
import Modal from './Modal';

/*
 * Customer profile → Monthly billing.
 *   month strip (every month with its billed total) → that month's KPIs →
 *   one table with every bill, extra charge and credit note for the month →
 *   subscriptions list → year at a glance.
 * Editing opens a dialog instead of expanding the page.
 */

const input = 'mt-1 h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const primary = 'inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white shadow-sm hover:bg-[#c2410c] disabled:opacity-50';
const ghost = 'inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:bg-slate-800 disabled:opacity-50';
const card = 'rounded-xl border border-slate-800 bg-slate-900 shadow-sm';
const short = (v, c = 'INR') => {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (c === 'INR' && Math.abs(n) >= 1e5) return `₹${(n / 1e5).toFixed(2)}L`;
  if (Math.abs(n) >= 1e3) return `${c === 'INR' ? '₹' : ''}${(n / 1e3).toFixed(1)}K`;
  return `${c === 'INR' ? '₹' : ''}${n.toFixed(0)}`;
};
const fields = {
  workload: [['name', 'Subscription / service'], ['po_id', 'PO ID'], ['po_date', 'PO date / source note'], ['period_start', 'Period start'], ['period_end', 'Period end'], ['frequency', 'Frequency'], ['plan_name', 'Plan'], ['requirement_id', 'Requirement ID'], ['distributor', 'Distributor'], ['owner', 'Owner'], ['notes', 'Notes']],
  entry: [['period', 'Billing month', 'month'], ['currency', 'Currency'], ['invoice_number', 'Invoice / reference'], ['customer_amount', 'Customer amount', 'number'], ['distributor_amount', 'Distributor amount', 'number'], ['usage_amount', 'Azure usage amount', 'number'], ['distributor', 'Distributor'], ['distributor_invoice', 'Distributor invoice'], ['received_amount', 'Amount received', 'number'], ['received_on', 'Received on', 'date'], ['payment_status', 'Payment remark'], ['notes', 'Notes']],
};

export function LedgerImport({ onImported }) {
  const [file, setFile] = useState(null);
  const [year, setYear] = useState(new Date().getFullYear());
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState('');
  const run = async confirm => {
    setBusy(true); setError('');
    try {
      const form = new FormData(); form.append('file', file); form.append('year', year); form.append('currency', 'INR'); form.append('confirm', String(confirm));
      const data = await api.importBillingLedger(form);
      if (!confirm) setPreview(data);
      else { setDone(`${data.duplicate ? 'Already imported' : 'Imported'}: ${data.company_count} companies, ${data.workload_count} workloads, ${data.entry_count} monthly entries.`); setPreview(null); onImported(); }
    } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); }
  };
  return (
    <section className={`${card} p-5`}>
      <div className="flex items-start gap-3"><span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#9a3412]"><FileSpreadsheet className="h-4 w-4" /></span>
        <div><h2 className="font-semibold text-slate-100">Import company billing spreadsheet</h2><p className="mt-1 text-sm leading-6 text-slate-400">Pick the billing year. The original is saved privately in Azure. Blank company names inherit the row above; unreadable amounts are held for review, never guessed.</p></div></div>
      <div className="mt-4 flex flex-wrap items-end gap-4"><label className="text-xs text-slate-400">Billing year<input type="number" min="2000" max="2100" className={`${input} w-28`} value={year} onChange={e => { setYear(e.target.value); setPreview(null); setDone(''); }} /></label><label className="text-xs text-slate-400">CSV file<input type="file" accept=".csv" className="mt-1 block text-sm text-slate-300" onChange={e => { setFile(e.target.files[0]); setPreview(null); setDone(''); }} /></label><button type="button" className={primary} disabled={busy || !file} onClick={() => run(false)}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Preview import</button></div>
      {error && <p role="alert" className="mt-3 text-sm text-rose-400">{error}</p>}{done && <p role="status" className="mt-3 text-sm text-emerald-500">{done}</p>}
      {preview && <div className="mt-4 space-y-3 text-sm"><p className="text-slate-200">{preview.company_count} companies · {preview.workload_count} workloads · {preview.entry_count} monthly entries · {preview.year} · INR</p>{preview.warnings.length > 0 && <p className="text-amber-500">{preview.warnings.length} month blocks need review and are left out of totals.</p>}<div className="max-h-56 overflow-auto rounded-lg border border-slate-800 p-3 text-slate-300">{preview.companies.map(c => <p key={c.name}>{c.name} — {c.workloads.length} workload(s){c.warnings.length > 0 ? ' · check company name' : ''}</p>)}</div><button type="button" className={primary} disabled={busy} onClick={() => run(true)}>{busy ? 'Importing…' : `Confirm import for ${preview.year}`}</button></div>}
    </section>
  );
}

function Editor({ editing, onSave, onCancel, busy }) {
  const [value, setValue] = useState({ period: new Date().toISOString().slice(0, 7), currency: 'INR', amount_basis: 'unspecified', status: 'recorded', ...editing.row });
  const kind = editing.kind;
  const submit = e => {
    e.preventDefault();
    const result = {};
    for (const [field] of fields[kind]) result[field] = field.endsWith('_amount') ? (value[field] === '' || value[field] == null ? null : value[field]) : value[field] || '';
    if (kind === 'entry') { result.amount_basis = value.amount_basis; result.status = value.status; result.billing_type = value.billing_type || 'Azure usage'; }
    result.revision = value.revision || 1;
    onSave(result);
  };
  const title = `${editing.row?.id ? 'Edit' : 'Add'} ${kind === 'entry' ? 'bill' : 'subscription / service'}`;
  return (
    <Modal title={title} subtitle={kind === 'entry' ? editing.subName : undefined} icon={kind === 'entry' ? Pencil : Layers} onClose={onCancel} busy={busy}
      footer={<div className="flex justify-end gap-2"><button type="button" onClick={onCancel} disabled={busy} className={ghost}>Cancel</button><button form="ledger-editor" className={primary} disabled={busy}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Save</button></div>}>
      <form id="ledger-editor" className="space-y-4" onSubmit={submit}>
        <div className="grid gap-3 sm:grid-cols-2">{fields[kind].map(([field, label, type]) => field === 'notes' || field === 'payment_status'
          ? <label key={field} className="text-xs text-slate-400 sm:col-span-2">{label}<textarea rows={2} className={`${input} h-auto py-2`} value={value[field] ?? ''} onChange={e => setValue({ ...value, [field]: e.target.value })} /></label>
          : <label key={field} className="text-xs text-slate-400">{label}<input className={input} type={type || 'text'} step={type === 'number' ? '.0001' : undefined} required={['name', 'period', 'currency'].includes(field)} value={value[field] ?? ''} onChange={e => setValue({ ...value, [field]: field === 'currency' ? e.target.value.toUpperCase() : e.target.value })} /></label>)}</div>
        {kind === 'entry' && <div className="grid gap-3 sm:grid-cols-2"><label className="text-xs text-slate-400">Amounts are<select className={input} value={value.amount_basis} onChange={e => setValue({ ...value, amount_basis: e.target.value })}><option value="unspecified">Not confirmed from source</option><option value="net">Before tax</option><option value="gross">Including tax</option></select></label><label className="text-xs text-slate-400">Status<select className={input} value={value.status} onChange={e => setValue({ ...value, status: e.target.value })}><option value="recorded">Recorded — counted in totals</option><option value="needs_review">Needs review — left out of totals</option></select></label></div>}
      </form>
    </Modal>
  );
}

function Kpi({ label, value, hint, tone = 'text-slate-100' }) {
  return <div className="bg-slate-900 p-4"><p className="text-xs font-medium text-slate-500">{label}</p><p className={`mt-1 text-lg font-semibold tabular-nums ${tone}`}>{value}</p>{hint && <p className="mt-0.5 text-[11px] text-slate-500">{hint}</p>}</div>;
}

export default function BillingLedger({ customerId, canEdit, initialReview = false, initialMonth = '' }) {
  const [data, setData] = useState(null);
  const [revision, setRevision] = useState(0);
  const [year, setYear] = useState('');
  const [deleted, setDeleted] = useState(false);
  const [editing, setEditing] = useState(null);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [selectedMonth, setSelectedMonth] = useState(initialMonth);
  const [reviewOnly, setReviewOnly] = useState(initialReview);
  const [search, setSearch] = useState('');
  const [extras, setExtras] = useState([]);
  const [credits, setCredits] = useState([]);
  const [detail, setDetail] = useState(null);
  useEffect(() => {
    let live = true;
    api.listBillingExtraCharges(customerId).then(d => { if (live) setExtras(d.items || []); }).catch(() => {});
    api.listBillingCreditNotes(customerId).then(d => { if (live) setCredits(d.items || []); }).catch(() => {});
    api.getBillingLedger(customerId).then(result => { if (live) setData(result); }).catch(err => { if (live) setError(errorMessage(err)); });
    return () => { live = false; };
  }, [customerId, revision]);
  const run = async fn => { setBusy(true); setError(''); try { await fn(); setRevision(v => v + 1); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } };
  const archive = (kind, row) => { if (row.archived || window.confirm(`Archive this ${kind === 'entry' ? 'bill' : 'subscription'}? It leaves the totals but is kept and can be restored under "Show archived".`)) run(() => api.archiveBillingItem(kind, row.id, !!row.archived)); };

  if (error && !data) return <BillingNotice error>{error}</BillingNotice>;
  if (!data) return <p role="status" className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading monthly billing…</p>;

  const years = [...new Set(data.entries.map(row => row.period.slice(0, 4)))].sort().reverse();
  const availableMonths = (data.months || []).filter(row => !year || row.period.startsWith(year));
  const month = usefulBillingMonth(availableMonths, selectedMonth, reviewOnly);
  const strip = [...new Map(availableMonths.map(m => [m.period, m])).values()].sort((a, b) => b.period.localeCompare(a.period));
  const q = search.toLowerCase();
  const entryRows = data.entries.filter(row => (!month || row.period === month) && (deleted || (!row.archived && !row.workload_archived)) && (!reviewOnly || row.status === 'needs_review') && `${row.workload} ${row.invoice_number} ${row.payment_status} ${row.distributor || ''} ${row.distributor_invoice || ''} ${row.billing_type || ''} ${row.notes || ''}`.toLowerCase().includes(q));
  const monthExtras = reviewOnly ? [] : extras.filter(x => x.period === month && `${x.charge_type} ${x.description} ${x.invoice_number} ${x.notes || ''}`.toLowerCase().includes(q));
  const monthCredits = reviewOnly ? [] : credits.filter(c => c.period === month && `${c.cn_number} ${c.reason} ${c.distributor} ${c.notes}`.toLowerCase().includes(q));
  const summary = availableMonths.find(row => row.period === month);
  const cur = summary?.currency || 'INR';
  const extraTotal = monthExtras.reduce((t, x) => t + Number(x.amount || 0), 0);
  const creditTotal = credits.filter(c => c.period === month).reduce((t, c) => t + Number(c.amount || 0), 0);
  const received = data.entries.filter(r => r.period === month && !r.archived && r.received_amount != null).reduce((t, r) => t + Number(r.received_amount), 0);
  const reviewCount = data.entries.filter(row => !row.archived && !row.workload_archived && row.status === 'needs_review').length;
  const workloads = (data.workloads || []).filter(w => deleted || !w.archived);
  const subNameOf = id => (data.workloads || []).find(w => w.id === id)?.name || '';
  const billsBySub = entryRows.reduce((m, r) => ({ ...m, [r.workload_id]: (m[r.workload_id] || 0) + 1 }), {});
  const maxBilled = Math.max(1, ...strip.map(m => Number(m.customer_amount) || 0));

  return (
    <section className="space-y-5">
      {error && <BillingNotice error>{error}</BillingNotice>}
      {reviewCount > 0 && <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/5 px-4 py-3 text-sm"><span className="flex items-center gap-2 text-amber-600"><AlertTriangle className="h-4 w-4" />{reviewCount === 1 ? '1 bill needs checking and is' : `${reviewCount} bills need checking and are`} left out of totals.</span><button type="button" className="font-semibold text-amber-600 underline" onClick={() => { const target = data.entries.find(row => row.status === 'needs_review' && !row.archived && !row.workload_archived); setYear(''); setSelectedMonth(target?.period || ''); setReviewOnly(true); }}>Show them</button></div>}

      {/* Month strip */}
      <div className={card}>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
          <h3 className="text-sm font-semibold text-slate-100">Billing months</h3>
          <div className="flex items-center gap-2">
            <select aria-label="Year" className="h-8 rounded-md border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200" value={year} onChange={e => { setYear(e.target.value); setSelectedMonth(''); }}><option value="">All years</option>{years.map(y => <option key={y}>{y}</option>)}</select>
            {canEdit && <Link to={`/azure-billing/entries?customer=${encodeURIComponent(customerId)}`} className={`${primary} h-8 text-xs`}><Plus className="h-3.5 w-3.5" />Add bill</Link>}
          </div>
        </div>
        {!strip.length ? <p className="px-4 py-8 text-center text-sm text-slate-400">No billing months yet. Add the first bill from Entries.</p> : (
          <div className="flex gap-2 overflow-x-auto p-3" role="listbox" aria-label="Billing month">
            {strip.map(m => {
              const active = m.period === month;
              const h = Math.max(6, Math.round(((Number(m.customer_amount) || 0) / maxBilled) * 28));
              return (
                <button key={`${m.period}:${m.currency}`} type="button" role="option" aria-selected={active} onClick={() => { setSelectedMonth(m.period); setReviewOnly(false); }}
                  className={`flex w-24 shrink-0 flex-col items-start rounded-lg border px-3 py-2 text-left transition ${active ? 'border-[#fdba74] bg-[#ffedd5] text-[#9a3412]' : 'border-slate-800 hover:border-slate-600 hover:bg-slate-800/40'}`}>
                  <span className={`text-xs font-semibold ${active ? '' : 'text-slate-200'}`}>{billingMonth(m.period)}</span>
                  <span className="mt-2 flex h-7 w-full items-end"><span className={`w-full rounded-sm ${active ? 'bg-[#ea580c]' : 'bg-slate-700'}`} style={{ height: h }} /></span>
                  <span className={`mt-1 text-[11px] tabular-nums ${active ? '' : 'text-slate-400'}`}>{short(m.customer_amount, m.currency)}</span>
                  {m.review_count > 0 && <span className="mt-0.5 text-[10px] text-amber-500">{m.review_count} to check</span>}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {month && <>
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 sm:grid-cols-3 lg:grid-cols-6">
          <Kpi label="Billed" value={billingMoney(summary?.customer_amount, cur)} hint={extraTotal ? `incl. ${short(extraTotal, cur)} extras` : billingMonth(month)} />
          <Kpi label="Distributor cost" value={billingMoney(summary?.distributor_amount, cur)} />
          <Kpi label="Credit notes" value={creditTotal ? `− ${billingMoney(creditTotal, cur)}` : '—'} tone="text-violet-500" />
          <Kpi label="Profit" value={summary?.profit == null ? 'Not ready' : billingMoney(Number(summary.profit) + creditTotal, cur)} tone={summary?.profit == null ? 'text-slate-500' : Number(summary.profit) + creditTotal >= 0 ? 'text-emerald-500' : 'text-rose-500'} hint={summary?.profit == null ? 'Missing cost or tax basis' : creditTotal ? 'after credit notes' : undefined} />
          <Kpi label="Received" value={received ? billingMoney(received, cur) : '—'} />
          <Kpi label="Azure usage" value={billingMoney(summary?.usage_amount, cur)} hint="Reference only" />
        </div>

        <div className={`${card} overflow-hidden`}>
          <div className="flex flex-wrap items-center gap-3 border-b border-slate-800 px-4 py-3">
            <h3 className="text-sm font-semibold text-slate-100">{billingMonth(month)} <span className="font-normal text-slate-500">· {entryRows.length + monthExtras.length + monthCredits.length} records</span></h3>
            <label className="relative ml-auto w-full max-w-xs"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" /><input className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" aria-label="Search this month" placeholder="Search invoice, subscription, notes…" value={search} onChange={e => setSearch(e.target.value)} /></label>
            <label className="flex items-center gap-1.5 text-xs text-slate-400"><input type="checkbox" checked={reviewOnly} onChange={e => setReviewOnly(e.target.checked)} />To check only</label>
            <label className="flex items-center gap-1.5 text-xs text-slate-400"><input type="checkbox" checked={deleted} onChange={e => setDeleted(e.target.checked)} />Show archived</label>
          </div>
          {!entryRows.length && !monthExtras.length && !monthCredits.length ? <p className="px-4 py-10 text-center text-sm text-slate-400">{reviewOnly ? 'Nothing to check this month.' : 'No records match. Pick another month or clear the search.'}</p> : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[56rem] text-sm">
                <thead className="bg-slate-950/40 text-left text-[11px] font-medium uppercase tracking-wide text-slate-500"><tr>{['Subscription / item', 'Invoice', 'Billed', 'Distributor', 'Cost', 'Profit', 'Received', 'Status', ''].map(h => <th key={h} className={`px-3 py-2 font-medium ${['Billed', 'Cost', 'Profit', 'Received'].includes(h) ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
                <tbody>
                  {entryRows.map(row => {
                    const p = row.customer_amount != null && row.distributor_amount != null ? Number(row.customer_amount) - Number(row.distributor_amount) : null;
                    const due = row.customer_amount != null && row.received_amount != null ? Number(row.customer_amount) - Number(row.received_amount) : null;
                    return (
                      <tr key={row.id} onClick={() => setDetail(row)} className={`cursor-pointer border-b border-slate-800/60 hover:bg-slate-800/40 ${row.archived ? 'opacity-50' : ''}`}>
                        <td className="max-w-[16rem] px-3 py-2.5"><p className="truncate font-medium text-slate-100">{row.workload}{billsBySub[row.workload_id] > 1 && <span className="ml-1.5 rounded bg-slate-800 px-1.5 text-[10px] font-medium text-slate-400">{billsBySub[row.workload_id]} bills</span>}</p><p className="truncate text-[11px] text-slate-500">{row.billing_type || 'Azure usage'}{row.notes ? ' · ' : ''}{row.notes && <StickyNote className="inline h-3 w-3 text-amber-500" />}</p></td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-slate-400">{row.invoice_number || '—'}</td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-slate-100">{billingMoney(row.customer_amount, row.currency)}</td>
                        <td className="max-w-[9rem] truncate px-3 py-2.5 text-slate-300">{row.distributor || '—'}</td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-slate-100">{billingMoney(row.distributor_amount, row.currency)}</td>
                        <td className={`whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums ${p == null ? 'text-slate-500' : p >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{p == null ? '—' : billingMoney(p, row.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{row.received_amount != null ? <><span className="text-slate-100">{billingMoney(row.received_amount, row.currency)}</span>{due > 0.005 && <span className="block text-[11px] text-amber-500">due {billingMoney(due, row.currency)}</span>}</> : <span className="text-slate-600">—</span>}</td>
                        <td className="px-3 py-2.5">{row.archived ? <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">Archived</span> : row.status === 'needs_review' ? <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-600">To check</span> : <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600">Recorded</span>}</td>
                        <td className="whitespace-nowrap px-2 py-2.5 text-right">{canEdit && !row.archived && !row.workload_archived && <button type="button" aria-label="Edit bill" title="Edit" onClick={ev => { ev.stopPropagation(); setEditing({ kind: 'entry', workload: row.workload_id, row, subName: row.workload }); }} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"><Pencil className="h-3.5 w-3.5" /></button>}</td>
                      </tr>
                    );
                  })}
                  {monthExtras.map(x => (
                    <tr key={`x-${x.id}`} className="border-b border-slate-800/60">
                      <td className="max-w-[16rem] px-3 py-2.5"><p className="truncate"><span className="mr-1.5 rounded-full bg-[#ffedd5] px-2 py-0.5 text-[10px] font-semibold text-[#9a3412]">Extra · {x.charge_type}</span><span className="text-slate-300">{x.description}</span></p></td>
                      <td className="px-3 py-2.5 text-slate-400">{x.invoice_number || '—'}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-slate-100">{billingMoney(x.amount, x.currency)}</td>
                      <td className="px-3 py-2.5 text-slate-300">{x.distributor || '—'}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-slate-100">{x.distributor_amount != null ? billingMoney(x.distributor_amount, x.currency) : '—'}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums text-emerald-500">{billingMoney(Number(x.amount) - Number(x.distributor_amount || 0), x.currency)}</td>
                      <td className="px-3 py-2.5 text-right text-slate-600">—</td><td className="px-3 py-2.5"><span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600">Recorded</span></td><td />
                    </tr>
                  ))}
                  {monthCredits.map(c => (
                    <tr key={`cn-${c.id}`} className="border-b border-slate-800/60 bg-violet-500/5">
                      <td className="max-w-[16rem] px-3 py-2.5"><p className="truncate"><span className="mr-1.5 rounded-full bg-violet-600 px-2 py-0.5 text-[10px] font-semibold text-white">CN</span><span className="text-slate-300">{c.reason}{c.workload_id ? ` · ${subNameOf(c.workload_id)}` : ''}</span></p></td>
                      <td className="px-3 py-2.5 text-slate-400">{c.cn_number || '—'}</td>
                      <td className="px-3 py-2.5 text-right text-slate-600">—</td>
                      <td className="px-3 py-2.5 text-slate-300">{c.distributor || '—'}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-violet-500">− {billingMoney(c.amount, c.currency)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums text-emerald-500">+ {billingMoney(c.amount, c.currency)}</td>
                      <td className="px-3 py-2.5 text-right text-slate-600">—</td><td className="px-3 py-2.5"><span className="rounded-full bg-violet-500/10 px-2 py-0.5 text-[11px] font-medium text-violet-500">Credit</span></td><td />
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </>}

      {/* Subscriptions */}
      <div className={`${card} overflow-hidden`}>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
          <div><h3 className="text-sm font-semibold text-slate-100">Subscriptions & services <span className="font-normal text-slate-500">· {workloads.length}</span></h3><p className="text-xs text-slate-500">Billing records for this customer — not a count of Azure subscription IDs.</p></div>
          {canEdit && <button type="button" className={ghost} onClick={() => setEditing({ kind: 'workload', row: {} })}><Plus className="h-4 w-4" />Add subscription</button>}
        </div>
        {!workloads.length ? <p className="px-4 py-8 text-center text-sm text-slate-400">No subscriptions yet. Add one, or import your billing spreadsheet.</p> : (
          <ul className="divide-y divide-slate-800">
            {workloads.map(w => {
              const bills = data.entries.filter(e => e.workload_id === w.id && !e.archived);
              const last = bills.map(b => b.period).sort().pop();
              return (
                <li key={w.id} className={`flex flex-wrap items-center gap-3 px-4 py-3 ${w.archived ? 'opacity-50' : ''}`}>
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-800 text-slate-400"><Layers className="h-4 w-4" /></span>
                  <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium text-slate-100">{w.name}{w.archived ? ' · Archived' : ''}</p><p className="truncate text-xs text-slate-500">{[w.plan_name, w.frequency, w.distributor, w.owner && `Owner: ${w.owner}`, w.po_id && `PO ${w.po_id}`].filter(Boolean).join(' · ') || 'No details yet'}</p></div>
                  <div className="text-right text-xs text-slate-400"><p className="tabular-nums">{bills.length} bill{bills.length === 1 ? '' : 's'}</p><p>{last ? `last ${billingMonth(last)}` : 'never billed'}</p></div>
                  {canEdit && <div className="flex gap-0.5">
                    <button type="button" title="Edit subscription" aria-label={`Edit ${w.name}`} disabled={busy || !!w.archived} onClick={() => setEditing({ kind: 'workload', row: w })} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40"><Pencil className="h-3.5 w-3.5" /></button>
                    <button type="button" title={w.archived ? 'Restore' : 'Archive'} aria-label={`${w.archived ? 'Restore' : 'Archive'} ${w.name}`} disabled={busy} onClick={() => archive('workload', w)} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100">{w.archived ? <RotateCcw className="h-3.5 w-3.5" /> : <Archive className="h-3.5 w-3.5" />}</button>
                  </div>}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* Year at a glance */}
      {availableMonths.length > 0 && <details className={`${card} group overflow-hidden`}>
        <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-semibold text-slate-100">All months at a glance<span className="text-xs font-normal text-slate-500 group-open:hidden">Show</span></summary>
        <div className="overflow-x-auto border-t border-slate-800"><table className="w-full text-sm"><thead className="bg-slate-950/40 text-left text-[11px] uppercase tracking-wide text-slate-500"><tr>{['Month', 'Billed', 'Distributor', 'Azure usage', 'Profit'].map(label => <th key={label} className={`px-3 py-2 font-medium ${label !== 'Month' ? 'text-right' : ''}`}>{label}</th>)}</tr></thead>
          <tbody>{[...availableMonths].sort((a, b) => b.period.localeCompare(a.period)).map(row => <tr key={`${row.period}:${row.currency}`} className="border-t border-slate-800/60"><td className="whitespace-nowrap px-3 py-2"><button type="button" className="font-medium text-[#c2410c] hover:underline" onClick={() => { setSelectedMonth(row.period); window.scrollTo({ top: 0, behavior: 'smooth' }); }}>{billingMonth(row.period)}</button></td>{['customer_amount', 'distributor_amount', 'usage_amount', 'profit'].map(field => <td key={field} className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${field === 'profit' && row.profit != null ? (Number(row.profit) >= 0 ? 'text-emerald-500' : 'text-rose-500') : 'text-slate-200'}`}>{field === 'profit' && row[field] === null ? 'Not ready' : billingMoney(row[field], row.currency)}</td>)}</tr>)}</tbody></table></div>
        <p className="flex items-start gap-1.5 border-t border-slate-800 px-4 py-2.5 text-xs text-slate-500"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />“Not entered” is not zero. Bills needing review are left out. Profit shows only when distributor costs are complete and amounts are marked before tax.</p>
      </details>}

      {detail && <Modal title={detail.workload} subtitle={`${billingMonth(detail.period)} · ${detail.invoice_number || 'No invoice number'}`} icon={FileSpreadsheet} onClose={() => setDetail(null)}
        footer={<div className="flex flex-wrap justify-between gap-2">
          <div className="flex gap-2"><button type="button" className={ghost} disabled={busy} onClick={() => run(async () => setHistory(await api.billingItemHistory('entry', detail.id)))}><History className="h-4 w-4" />History</button>{canEdit && <button type="button" className={ghost} disabled={busy} onClick={() => { archive('entry', detail); setDetail(null); }}>{detail.archived ? <RotateCcw className="h-4 w-4" /> : <Archive className="h-4 w-4" />}{detail.archived ? 'Restore' : 'Archive'}</button>}</div>
          {canEdit && !detail.archived && !detail.workload_archived && <button type="button" className={primary} onClick={() => { setEditing({ kind: 'entry', workload: detail.workload_id, row: detail, subName: detail.workload }); setDetail(null); }}><Pencil className="h-4 w-4" />Edit bill</button>}
        </div>}>
        <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-3">
          {[['Customer billed', billingMoney(detail.customer_amount, detail.currency)], ['Distributor cost', billingMoney(detail.distributor_amount, detail.currency)], ['Azure usage', billingMoney(detail.usage_amount, detail.currency)], ['Received', billingMoney(detail.received_amount, detail.currency)], ['Received on', detail.received_on || '—'], ['Bill type', detail.billing_type || 'Azure usage'], ['Distributor', detail.distributor || '—'], ['Distributor invoice', detail.distributor_invoice || '—'], ['Amounts', { net: 'Before tax', gross: 'Including tax' }[detail.amount_basis] || 'Not confirmed']].map(([k, v]) => <div key={k}><dt className="text-xs text-slate-500">{k}</dt><dd className="mt-0.5 font-medium tabular-nums text-slate-200">{v}</dd></div>)}
        </dl>
        {detail.payment_status && <p className="mt-4 rounded-lg bg-slate-800/40 px-3 py-2 text-sm text-slate-300"><span className="text-xs text-slate-500">Payment remark · </span>{detail.payment_status}</p>}
        {detail.notes && <div className="mt-3 rounded-lg border-l-2 border-amber-500 bg-amber-500/5 px-3 py-2"><p className="text-xs font-medium text-amber-600">Notes</p><p className="mt-1 whitespace-pre-wrap text-sm text-slate-200">{detail.notes}</p></div>}
        {detail.source_row && <details className="mt-4 text-xs text-slate-500"><summary className="cursor-pointer">Imported from spreadsheet row {detail.source_row}</summary><div className="mt-2 space-y-1">{Object.entries(detail.raw_cells?.month || {}).map(([key, value]) => <p key={key}><strong>{key.replaceAll('_', ' ')}:</strong> {value || 'Blank in source'}</p>)}</div></details>}
      </Modal>}

      {editing && <Editor key={`${editing.kind}:${editing.row?.id || 'new'}`} editing={editing} busy={busy} onCancel={() => setEditing(null)} onSave={body => run(async () => { if (editing.kind === 'workload') await api.saveBillingWorkload(customerId, editing.row.id, body); else { await api.saveBillingEntry(editing.workload, editing.row.id, body); setYear(''); setSelectedMonth(body.period); } setEditing(null); })} />}

      {history && <Modal title="Change history" icon={History} onClose={() => setHistory(null)}>
        {!history.items.length ? <p className="text-sm text-slate-400">No edits yet. These values are as first recorded.</p> : <ol className="space-y-2">{history.items.map(item => <li key={item.id}><details className="rounded-lg border border-slate-800 px-3 py-2 text-xs text-slate-400"><summary className="cursor-pointer"><span className="font-medium capitalize text-slate-200">{item.action}</span> · {item.created_at}</summary><pre className="mt-2 whitespace-pre-wrap break-all">{item.before_json}{'\n→\n'}{item.after_json}</pre></details></li>)}</ol>}
      </Modal>}
    </section>
  );
}
