import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Archive, ChevronDown, FileSpreadsheet, Filter, History, Info, Layers, Loader2, Paperclip, Pencil, Plus, RotateCcw, Search, StickyNote, Trash2, X } from 'lucide-react';
import { Bar, CartesianGrid, Cell, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { trailColor, trailDay } from '../../utils/approvalTrail';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { billingMonth, billingMoney } from '../../utils/billingPresentation';
import { BillingNotice } from '../billing-ui/workspace';
import Modal from './Modal';
import { FilePreview } from './FilePreview';
import ExtraChargeInvoice from './ExtraChargeInvoice';
import { PAYMENT_STATE_STYLE } from '../../utils/extraCharge';

/*
 * Customer profile → Monthly billing.
 *   compact filter row (period, month, "Filters" for subscription /
 *   distributor / payment, search) → 4 KPIs for the filtered view → trend
 *   chart (click a month) → every matching bill / extra / credit note grouped
 *   by month ("All months" by default) → collapsed subscriptions list.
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
    if (kind === 'entry') { result.amount_basis = value.amount_basis; result.status = value.status; result.billing_type = value.billing_type || 'Azure usage'; result.cost_scope = value.cost_scope === 'tenant' ? 'tenant' : 'subscription'; }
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
        {kind === 'entry' && <label className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/40 p-3 text-xs text-slate-300"><input type="checkbox" className="mt-0.5" checked={value.cost_scope === 'tenant'} onChange={e => setValue({ ...value, cost_scope: e.target.checked ? 'tenant' : 'subscription' })} /><span><span className="font-medium text-slate-100">Distributor amount covers the whole tenant</span><span className="block text-slate-500">One distributor invoice for all subscriptions. It is shared across this month’s bills by what each was billed, so each subscription shows its fair cost and profit.</span></span></label>}
      </form>
    </Modal>
  );
}


function Kpi({ label, value, hint, tone = 'text-slate-100' }) {
  return <div className="bg-slate-900 p-4"><p className="text-xs font-medium text-slate-500">{label}</p><p className={`mt-1 text-lg font-semibold tabular-nums ${tone}`}>{value}</p>{hint && <p className="mt-0.5 text-[11px] text-slate-500">{hint}</p>}</div>;
}

const fyOf = period => { const [y, m] = period.split('-').map(Number); return m >= 4 ? y : y - 1; };
const fyLabel = y => `FY ${String(y).slice(2)}-${String(y + 1).slice(2)}`;
const PAY = { paid: ['Paid', 'bg-emerald-500/10 text-emerald-600'], partial: ['Part paid', 'bg-amber-500/10 text-amber-600'], unpaid: ['Unpaid', 'bg-rose-500/10 text-rose-500'] };
const TYPES = [['all', 'All'], ['entry', 'Bills'], ['extra', 'Extras'], ['cn', 'Credit notes']];
const select = 'h-8 min-w-0 rounded-md border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';

function payStatus(row) {
  if (row.customer_amount == null || Number(row.customer_amount) <= 0) return '';
  const got = Number(row.received_amount || 0);
  if (got >= Number(row.customer_amount) - 0.005) return 'paid';
  return got > 0 ? 'partial' : 'unpaid';
}

/* One shape for bills, extra charges and credit notes so filters, totals,
   the chart and the table all work from the same list. */
function unify(data, extras, credits) {
  const rows = [];
  for (const r of data.entries) {
    const countable = !r.archived && !r.workload_archived && r.status !== 'needs_review';
    rows.push({ kind: 'entry', id: r.id, period: r.period, currency: r.currency || 'INR', sub: r.workload_id, distributor: r.distributor || '', countable, archived: !!(r.archived || r.workload_archived), review: r.status === 'needs_review', pay: payStatus(r),
      billed: r.customer_amount == null ? null : Number(r.customer_amount), cost: (r.allocated_cost ?? r.distributor_amount) == null ? null : Number(r.allocated_cost ?? r.distributor_amount), credit: 0,
      received: r.received_amount == null ? null : Number(r.received_amount), text: `${r.workload} ${r.invoice_number} ${r.payment_status} ${r.distributor || ''} ${r.distributor_invoice || ''} ${r.billing_type || ''} ${r.notes || ''}`, raw: r });
  }
  // Whole-tenant distributor cost for a month with no bill to share it with.
  for (const t of data.tenant_costs || []) if (Number(t.unallocated) > 0) rows.push({ kind: 'tenant', id: `tenant-${t.period}-${t.currency}`, period: t.period, currency: t.currency || 'INR', sub: '', distributor: '', countable: true, pay: '', billed: 0, cost: Number(t.unallocated), credit: 0, received: null, text: 'whole tenant distributor cost', raw: t });
  for (const x of extras) rows.push({ kind: 'extra', id: x.id, period: x.period, currency: x.currency || 'INR', sub: '', distributor: x.distributor || '', countable: true, pay: x.payment_state === 'paid' ? 'paid' : x.payment_state === 'partly_paid' ? 'partial' : 'unpaid', billed: Number(x.amount || 0), cost: x.distributor_amount == null ? 0 : Number(x.distributor_amount), credit: 0, received: x.received_amount == null ? null : Number(x.received_amount), text: `${x.charge_type} ${x.description} ${x.invoice_number} ${x.notes || ''} ${x.distributor || ''}`, raw: x });
  for (const c of credits) rows.push({ kind: 'cn', id: c.id, period: c.period, currency: c.currency || 'INR', sub: c.workload_id || '', distributor: c.distributor || '', countable: true, pay: '', billed: 0, cost: 0, credit: Number(c.amount || 0), received: null, text: `${c.cn_number} ${c.reason} ${c.distributor} ${c.notes || ''}`, raw: c });
  return rows;
}

function sum(rows) {
  const t = { billed: 0, cost: 0, credit: 0, received: 0, due: 0, bills: 0, missingCost: 0 };
  for (const r of rows) {
    if (!r.countable) continue;
    t.billed += r.billed || 0; t.cost += r.cost || 0; t.credit += r.credit || 0;
    if (r.kind === 'entry') {
      t.bills += 1;
      t.received += r.received || 0;
      if (r.billed != null) t.due += Math.max(r.billed - (r.received || 0), 0);
      if (r.billed != null && r.cost == null) t.missingCost += 1;
    }
  }
  t.profit = t.billed - t.cost + t.credit;
  return t;
}

function ChartTip({ active, payload, label, steps = [] }) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  const here = steps.filter(s => s.period === label);
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs shadow-lg">
      <p className="mb-1 font-semibold text-slate-100">{billingMonth(label)}</p>
      {[['Billed', p.billed, '#ea580c'], ['Net cost', p.cost, '#94a3b8'], ['Profit', p.profit, '#10b981'], ['Received', p.received, '#6366f1']].map(([k, v, c]) => <p key={k} className="flex items-center justify-between gap-4 tabular-nums text-slate-300"><span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: c }} />{k}</span>{billingMoney(v, 'INR')}</p>)}
      {here.length > 0 && <div className="mt-1.5 border-t border-slate-700 pt-1.5"><p className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">Approvals this month</p>{here.map(s => <p key={s.n} className="flex items-center gap-1.5 text-slate-300"><span className="grid h-4 w-4 place-items-center rounded-full text-[9px] font-bold text-white" style={{ background: trailColor(s.n) }}>{s.n}</span>{s.title}{s.warn.length ? <span className="text-rose-400">⚠</span> : null}</p>)}</div>}
      <p className="mt-1 text-[10px] text-slate-500">Click to show only this month</p>
    </div>
  );
}

/* Remark on one monthly entry, edited in place (Enter saves, Esc cancels). */
function RemarkCell({ row, canEdit, onSave }) {
  const [edit, setEdit] = useState(false);
  const [text, setText] = useState(row.notes || '');
  const save = async () => { setEdit(false); if (text.trim() !== (row.notes || '').trim()) await onSave(text); };
  if (edit) return <td className="px-2 py-1.5" onClick={e => e.stopPropagation()}>
    <input autoFocus aria-label="Remark" value={text} maxLength={4000} placeholder="Add a remark" onChange={e => setText(e.target.value)} onBlur={save}
      onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { setText(row.notes || ''); setEdit(false); } }}
      className="h-7 w-full min-w-[10rem] rounded-md border border-[#ea580c] bg-slate-950 px-2 text-xs text-slate-100 outline-none" />
  </td>;
  return <td className="max-w-[14rem] px-3 py-2" onClick={e => { if (canEdit && !row.archived) { e.stopPropagation(); setText(row.notes || ''); setEdit(true); } }} title={canEdit ? 'Click to edit the remark' : undefined}>
    {row.notes ? <span className="line-clamp-2 text-xs leading-4 text-slate-300">{row.notes}</span> : canEdit && !row.archived ? <span className="text-xs text-slate-600 hover:text-[#c2410c]">+ Remark</span> : <span className="text-slate-600">—</span>}
  </td>;
}

const DOC_KIND = { customer: 'Customer invoice', distributor: 'Distributor invoice', azure_usage: 'Azure usage bill' };
/* Bills from Bills & uploads that match an entry: linked ones, else same month and invoice number. */
function proofFor(row, documents) {
  const linked = (row.proof_documents || []).map(id => documents.find(d => d.id === id)).filter(Boolean);
  if (linked.length) return { docs: linked, linked: true };
  const nums = [row.invoice_number, row.distributor_invoice].filter(Boolean);
  return { docs: documents.filter(d => d.period === row.period && d.invoice_number && nums.includes(d.invoice_number)), linked: false };
}

/* Proof for one monthly entry: pick the bills that prove it and view the PDF. */
function ProofDialog({ row, documents, canEdit, onSave, onClose }) {
  const [linked, setLinked] = useState(row.proof_documents || []);
  const [remark, setRemark] = useState(row.notes || '');
  const [busy, setBusy] = useState(false);
  const [others, setOthers] = useState(false);
  const month = documents.filter(d => d.period === row.period || linked.includes(d.id));
  const rest = documents.filter(d => !month.includes(d));
  const auto = proofFor({ ...row, proof_documents: [] }, documents).docs.map(d => d.id);
  const [open, setOpen] = useState(linked[0] || auto[0] || month[0]?.id || '');
  const doc = documents.find(d => d.id === open);
  const [err, setErr] = useState('');
  const save = async (body, done) => { setBusy(true); setErr(''); try { await onSave(body); done?.(); } catch (e) { setErr(errorMessage(e)); } finally { setBusy(false); } };
  const toggle = id => { const next = linked.includes(id) ? linked.filter(x => x !== id) : [...linked, id]; save({ proof_documents: next }, () => setLinked(next)); };
  const item = d => <li key={d.id}>
    <div className={`flex items-center gap-2 rounded-lg px-2 py-1.5 ${open === d.id ? 'bg-[#ffedd5]' : 'hover:bg-slate-800/60'}`}>
      {canEdit && <input type="checkbox" aria-label={`Use ${d.filename} as proof`} className="accent-[#ea580c]" checked={linked.includes(d.id)} disabled={busy} onChange={() => toggle(d.id)} />}
      <button type="button" onClick={() => setOpen(d.id)} className="min-w-0 flex-1 text-left">
        <span className={`block truncate text-xs font-medium ${open === d.id ? 'text-[#9a3412]' : 'text-slate-100'}`}>{d.filename}</span>
        <span className="block truncate text-[11px] text-slate-500">{DOC_KIND[d.kind] || d.kind} · {billingMonth(d.period)}{d.invoice_number ? ` · ${d.invoice_number}` : ''}{auto.includes(d.id) && !linked.includes(d.id) ? ' · matches invoice no.' : ''}</span>
      </button>
    </div>
  </li>;
  return <Modal size="2xl" title={`Proof · ${row.workload}`} subtitle={`${billingMonth(row.period)} · ${row.invoice_number || 'No invoice number'}`} icon={Paperclip} onClose={onClose} busy={busy}>
    {err && <p role="alert" className="mb-3 rounded-lg bg-rose-500/10 px-3 py-2 text-xs text-rose-600">{err}</p>}
        <div className="grid gap-4 md:grid-cols-[16rem_minmax(0,1fr)]">
      <div className="space-y-3">
        <div>
          <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Bills for {billingMonth(row.period)}</p>
          {month.length ? <ul className="space-y-0.5">{month.map(item)}</ul> : <p className="text-xs text-slate-500">No bill uploaded for this month. Upload it under Bills &amp; uploads.</p>}
          {rest.length > 0 && <button type="button" onClick={() => setOthers(v => !v)} className="mt-1 text-[11px] font-medium text-[#c2410c] hover:underline">{others ? 'Hide other months' : `Other months (${rest.length})`}</button>}
          {others && <ul className="mt-1 max-h-48 space-y-0.5 overflow-y-auto">{rest.map(item)}</ul>}
          {canEdit && <p className="mt-2 text-[11px] text-slate-500">Tick the bills that prove this entry. Amounts are not changed.</p>}
        </div>
        <label className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">Remark
          <textarea value={remark} disabled={!canEdit || busy} onChange={e => setRemark(e.target.value)} rows={3} maxLength={4000} placeholder="e.g. paid by NEFT on 5 Dec, waiting for credit note…" className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs font-normal normal-case tracking-normal text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" />
        </label>
        {canEdit && remark.trim() !== (row.notes || '').trim() && <button type="button" disabled={busy} onClick={() => save({ notes: remark })} className={`${primary} h-8 text-xs`}>Save remark</button>}
      </div>
      <div className="min-w-0">{doc ? <FilePreview name={doc.filename} fileKey={doc.id} height="62vh" load={inline => api.downloadBillingDocument(doc.id, inline)} /> : <div className="grid h-full min-h-[16rem] place-items-center rounded-lg border border-dashed border-slate-700 text-sm text-slate-500">Pick a bill to see it here</div>}</div>
    </div>
  </Modal>;
}

/** Stored Azure cost for a bill's subscription and month (one figure per subscription-month). */
function azureFor(azure, row) {
  return azure.items?.[`${row.workload_id}:${row.period}`] || null;
}

/** INR Azure cost of a set of rows, each subscription-month counted once. */
function azureTotal(azure, rows) {
  return azureCompare(azure, rows).azure;
}

/** Azure cost and what was billed for the same subscription-months (INR only). */
function azureCompare(azure, rows) {
  const seen = new Set();
  let total = 0;
  let billed = 0;
  let any = false;
  for (const r of rows) {
    if (r.kind !== 'entry' || r.archived) continue;
    const key = `${r.raw.workload_id}:${r.period}`;
    const inr = azure.items?.[key]?.amounts.find(a => a.currency === 'INR' || !a.currency);
    if (!inr) continue;
    if (r.currency === 'INR' && r.billed != null) billed += r.billed;
    if (seen.has(key)) continue;
    seen.add(key);
    total += inr.amount;
    any = true;
  }
  return { azure: any ? total : null, billed };
}

function AzureCell({ hit, billed, currency }) {
  if (!hit) return <td className="whitespace-nowrap px-3 py-2 text-right text-slate-600" title="No Azure cost stored for this subscription and month. Map the Azure subscription in Settings → Azure mapping.">—</td>;
  const same = hit.amounts.find(a => (a.currency || currency) === currency) || hit.amounts[0];
  const diff = billed != null && same && same.amount > 0 && (same.currency || currency) === currency ? ((Number(billed) - same.amount) / same.amount) * 100 : null;
  const tip = `Azure: ${hit.subscriptions.join(', ')}${hit.synced_at ? ` · read ${new Date(hit.synced_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}` : ''}`;
  return (
    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-sky-700" title={tip}>
      {hit.amounts.map(a => <span key={a.currency} className="block">{billingMoney(a.amount, a.currency || currency)}</span>)}
      {diff != null && Math.abs(diff) >= 0.5 && <span className={`block text-[11px] ${diff >= 0 ? 'text-emerald-600' : 'text-rose-500'}`}>billed {diff >= 0 ? '+' : ''}{diff.toFixed(1)}%</span>}
    </td>
  );
}

export default function BillingLedger({ customerId, canEdit, initialReview = false, initialMonth = '', onOpenTrail }) {
  const [trail, setTrail] = useState([]);
  const [azure, setAzure] = useState({ items: {}, linked: 0 });
  const [data, setData] = useState(null);
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState(null);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [extras, setExtras] = useState([]);
  const [invoiceFor, setInvoiceFor] = useState('');
  const [credits, setCredits] = useState([]);
  const [detail, setDetail] = useState(null);
  const [proof, setProof] = useState(null);
  // Filters
  const [range, setRange] = useState('all'); // all | fy:<year> | y:<year> | custom
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [month, setMonth] = useState(initialMonth);
  const [sub, setSub] = useState('');
  const [distributor, setDistributor] = useState('');
  const [type, setType] = useState('all');
  const [pay, setPay] = useState('');
  const [reviewOnly, setReviewOnly] = useState(initialReview);
  const [archived, setArchived] = useState(false);
  const [search, setSearch] = useState('');
  const [moreOpen, setMoreOpen] = useState(false);
  useEffect(() => {
    let live = true;
    api.listBillingExtraCharges(customerId).then(d => { if (live) setExtras(d.items || []); }).catch(() => {});
    api.listBillingCreditNotes(customerId).then(d => { if (live) setCredits(d.items || []); }).catch(() => {});
    api.getApprovalTrail(customerId).then(d => { if (live) setTrail(d.steps || []); }).catch(() => {});
    api.getAzureBilled(customerId).then(d => { if (live) setAzure(d); }).catch(() => {});
    api.getBillingLedger(customerId).then(result => { if (live) setData(result); }).catch(err => { if (live) setError(errorMessage(err)); });
    return () => { live = false; };
  }, [customerId, revision]);
  const run = async fn => { setBusy(true); setError(''); try { await fn(); setRevision(v => v + 1); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } };
  const archive = (kind, row) => { if (row.archived || window.confirm(`Archive this ${kind === 'entry' ? 'bill' : 'subscription'}? It leaves the totals but is kept and can be restored under "Show archived".`)) run(() => api.archiveBillingItem(kind, row.id, !!row.archived)); };

  if (error && !data) return <BillingNotice error>{error}</BillingNotice>;
  if (!data) return <p role="status" className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading monthly billing…</p>;

  const all = unify(data, extras, credits);
  const subNameOf = id => (data.workloads || []).find(w => w.id === id)?.name || '';
  const periods = [...new Set(all.map(r => r.period))].sort();
  const years = [...new Set(periods.map(p => p.slice(0, 4)))].sort().reverse();
  const fys = [...new Set(periods.map(fyOf))].sort().reverse();
  const distributors = [...new Set(all.map(r => r.distributor).filter(Boolean))].sort();
  const inRange = p => range === 'all' ? true : range.startsWith('fy:') ? fyOf(p) === Number(range.slice(3)) : range.startsWith('y:') ? p.startsWith(range.slice(2)) : (!from || p >= from) && (!to || p <= to);
  const q = search.trim().toLowerCase();
  // Everything except the month pick and the type tab: the chart uses this.
  const base = all.filter(r => inRange(r.period)
    && (archived || !r.archived)
    && (!sub || r.sub === sub)
    && (!distributor || r.distributor === distributor)
    && (!pay || r.pay === pay)
    && (!reviewOnly || r.review)
    && (!q || r.text.toLowerCase().includes(q) || subNameOf(r.sub).toLowerCase().includes(q)));
  const scoped = base.filter(r => !month || r.period === month);
  const shown = scoped.filter(r => type === 'all' || r.kind === type);
  const totals = sum(shown);
  const byMonth = [...new Set(base.map(r => r.period))].sort().map(period => ({ period, ...sum(base.filter(r => r.period === period && (type === 'all' || r.kind === type))) })).map(m => ({ ...m, cost: m.cost - m.credit }));
  // Chart: every month from the first bill or approval to the last, so a go-ahead
  // before the first bill still shows where it happened.
  const steps = trail.filter(st => inRange(st.period));
  const chartMonths = (() => {
    const known = [...new Set([...byMonth.map(m => m.period), ...steps.map(st => st.period)])].sort();
    if (!known.length) return [];
    const out = [];
    for (let [y, m] = known[0].split('-').map(Number); `${y}-${String(m).padStart(2, '0')}` <= known[known.length - 1]; m === 12 ? (y += 1, m = 1) : (m += 1)) out.push(`${y}-${String(m).padStart(2, '0')}`);
    return out;
  })();
  const chartData = chartMonths.map(period => byMonth.find(m => m.period === period) || { period, billed: 0, cost: 0, profit: 0, received: 0, credit: 0 });
  const groups = [...new Set(shown.map(r => r.period))].sort().reverse().map(period => ({ period, rows: shown.filter(r => r.period === period), t: sum(shown.filter(r => r.period === period)) }));
  const billsBySubMonth = shown.reduce((m, r) => (r.kind === 'entry' ? { ...m, [`${r.period}:${r.sub}`]: (m[`${r.period}:${r.sub}`] || 0) + 1 } : m), {});
  const reviewCount = all.filter(r => r.kind === 'entry' && r.review && !r.archived).length;
  const otherCurrency = shown.some(r => r.currency !== 'INR');
  const workloads = (data.workloads || []).filter(w => archived || !w.archived);
  const rangeLabel = range === 'all' ? 'All time' : range.startsWith('fy:') ? fyLabel(Number(range.slice(3))) : range.startsWith('y:') ? range.slice(2) : `${from ? billingMonth(from) : 'Start'} – ${to ? billingMonth(to) : 'now'}`;
  const chips = [
    month && [`Month: ${billingMonth(month)}`, () => setMonth('')],
    range !== 'all' && [`Period: ${rangeLabel}`, () => { setRange('all'); setFrom(''); setTo(''); }],
    sub && [`Subscription: ${subNameOf(sub)}`, () => setSub('')],
    distributor && [`Distributor: ${distributor}`, () => setDistributor('')],
    pay && [`Payment: ${PAY[pay][0]}`, () => setPay('')],
    type !== 'all' && [`Type: ${TYPES.find(t => t[0] === type)[1]}`, () => setType('all')],
    reviewOnly && ['To check only', () => setReviewOnly(false)],
    archived && ['Including archived', () => setArchived(false)],
    q && [`Search: “${search.trim()}”`, () => setSearch('')],
  ].filter(Boolean);
  const extraCount = [sub, distributor, pay, reviewOnly, archived].filter(Boolean).length;
  const clearAll = () => { setMonth(''); setRange('all'); setFrom(''); setTo(''); setSub(''); setDistributor(''); setPay(''); setType('all'); setReviewOnly(false); setArchived(false); setSearch(''); };
  const pickMonth = p => { setMonth(cur => (cur === p ? '' : p)); setReviewOnly(false); };
  const scopeTitle = month ? billingMonth(month) : rangeLabel === 'All time' ? 'All months' : rangeLabel;

  return (
    <section className="space-y-4">
      {error && <BillingNotice error>{error}</BillingNotice>}
      {reviewCount > 0 && !reviewOnly && <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs"><span className="flex items-center gap-2 text-amber-600"><AlertTriangle className="h-3.5 w-3.5" />{reviewCount === 1 ? '1 bill needs checking and is' : `${reviewCount} bills need checking and are`} left out of totals.</span><button type="button" className="font-semibold text-amber-600 underline" onClick={() => { setMonth(''); setRange('all'); setReviewOnly(true); }}>Show them</button></div>}

      {/* Filter bar: the common filters inline, the rest under "Filters" */}
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Period" className={select} value={range} onChange={e => { setRange(e.target.value); setMonth(''); }}>
          <option value="all">All time</option>
          {fys.map(y => <option key={`fy${y}`} value={`fy:${y}`}>{fyLabel(y)}</option>)}
          {years.map(y => <option key={`y${y}`} value={`y:${y}`}>Year {y}</option>)}
          <option value="custom">Custom range…</option>
        </select>
        {range === 'custom' && <><input type="month" aria-label="From month" className={select} value={from} onChange={e => { setFrom(e.target.value); setMonth(''); }} /><span className="text-xs text-slate-500">to</span><input type="month" aria-label="To month" className={select} value={to} onChange={e => { setTo(e.target.value); setMonth(''); }} /></>}
        <select aria-label="Month" className={select} value={month} onChange={e => setMonth(e.target.value)}><option value="">All months</option>{[...periods].reverse().filter(inRange).map(p => <option key={p} value={p}>{billingMonth(p)}</option>)}</select>
        <div className="relative" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setMoreOpen(false); }}>
          <button type="button" aria-expanded={moreOpen} onClick={() => setMoreOpen(v => !v)} className={`${select} inline-flex items-center gap-1.5 font-medium ${extraCount ? 'border-[#fdba74] text-[#c2410c]' : ''}`}><Filter className="h-3.5 w-3.5" />Filters{extraCount > 0 && <span className="rounded-full bg-[#ea580c] px-1.5 text-[10px] font-semibold text-white">{extraCount}</span>}</button>
          {moreOpen && <div className="absolute left-0 z-30 mt-1.5 w-64 space-y-2.5 rounded-xl border border-slate-700 bg-slate-900 p-3 shadow-xl">
            <label className="block text-[11px] font-medium text-slate-500">Subscription<select className={`${select} mt-1 w-full`} value={sub} onChange={e => setSub(e.target.value)}><option value="">All subscriptions</option>{(data.workloads || []).filter(w => archived || !w.archived).map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>
            {distributors.length > 0 && <label className="block text-[11px] font-medium text-slate-500">Distributor<select className={`${select} mt-1 w-full`} value={distributor} onChange={e => setDistributor(e.target.value)}><option value="">All distributors</option>{distributors.map(d => <option key={d}>{d}</option>)}</select></label>}
            <label className="block text-[11px] font-medium text-slate-500">Payment<select className={`${select} mt-1 w-full`} value={pay} onChange={e => setPay(e.target.value)}><option value="">Any payment</option>{Object.entries(PAY).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</select></label>
            <label className="flex items-center gap-2 text-xs text-slate-300"><input type="checkbox" checked={reviewOnly} onChange={e => setReviewOnly(e.target.checked)} />Only bills to check</label>
            <label className="flex items-center gap-2 text-xs text-slate-300"><input type="checkbox" checked={archived} onChange={e => setArchived(e.target.checked)} />Include archived</label>
          </div>}
        </div>
        <label className="relative min-w-[10rem] flex-1 sm:max-w-xs"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" /><input className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" aria-label="Search records" placeholder="Search invoice, subscription, notes…" value={search} onChange={e => setSearch(e.target.value)} /></label>
        {chips.length > 0 && <button type="button" onClick={clearAll} className="text-xs font-semibold text-[#c2410c] hover:underline">Clear all</button>}
      </div>
      {chips.length > 0 && <div className="-mt-3 flex flex-wrap gap-1.5">{chips.map(([label, clear]) => <span key={label} className="inline-flex items-center gap-1 rounded-full bg-slate-800 py-0.5 pl-2.5 pr-1 text-[11px] text-slate-300">{label}<button type="button" aria-label={`Remove filter ${label}`} onClick={clear} className="rounded-full p-0.5 hover:bg-slate-700"><X className="h-3 w-3" /></button></span>)}</div>}

      {/* KPIs for whatever is filtered */}
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 lg:grid-cols-5">
        {(() => {
          const { azure: a, billed: b } = azureCompare(azure, shown);
          const hint = !azure.linked ? 'Map Azure subscriptions in Settings' : a == null ? 'Not read yet for these months' : b > 0 && a > 0 ? `billed ${b >= a ? '+' : ''}${(((b - a) / a) * 100).toFixed(1)}% vs Azure (same subscriptions)` : 'What Azure charged';
          return <Kpi label="Azure billed" value={a == null ? '—' : billingMoney(a, 'INR')} hint={hint} tone="text-sky-700" />;
        })()}
        <Kpi label="Billed" value={billingMoney(totals.billed, 'INR')} hint={`${totals.bills} bill${totals.bills === 1 ? '' : 's'} · ${scopeTitle}`} />
        <Kpi label="Net cost" value={billingMoney(totals.cost - totals.credit, 'INR')} hint={totals.missingCost ? `${totals.missingCost} bill${totals.missingCost === 1 ? '' : 's'} without cost` : totals.credit ? `after ${short(totals.credit)} credit notes` : 'Distributor cost'} tone={totals.missingCost ? 'text-amber-500' : undefined} />
        <Kpi label="Profit" value={billingMoney(totals.profit, 'INR')} tone={totals.profit >= 0 ? 'text-emerald-500' : 'text-rose-500'} hint={totals.billed > 0 ? `${((totals.profit / totals.billed) * 100).toFixed(1)}% margin` : '—'} />
        <Kpi label="Due" value={billingMoney(totals.due, 'INR')} tone={totals.due > 0.005 ? 'text-amber-500' : 'text-emerald-500'} hint={`${short(totals.received)} received`} />
      </div>

      {/* Trend chart: click a month to filter to it */}
      {chartData.length > 1 && <div className={`${card} px-4 pb-2 pt-3`}>
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold text-slate-100">Monthly trend</h3><div className="flex flex-wrap gap-3 text-[11px] text-slate-400">{[['Billed', '#ea580c'], ['Net cost', '#94a3b8'], ['Profit', '#10b981'], ['Received', '#6366f1']].map(([k, c]) => <span key={k} className="flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: c }} />{k}</span>)}</div></div>
        <div className="h-48">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={chartData} margin={{ top: steps.length ? 22 : 4, right: 4, bottom: 0, left: 0 }} onClick={s => { const p = s?.activeLabel ?? chartData[Number(s?.activeTooltipIndex ?? s?.activeIndex)]?.period; if (p) pickMonth(p); }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
              <XAxis dataKey="period" tickFormatter={billingMonth} tick={{ fontSize: 11, fill: '#64748b' }} axisLine={false} tickLine={false} minTickGap={8} />
              <YAxis tickFormatter={v => short(v)} tick={{ fontSize: 11, fill: '#64748b' }} axisLine={false} tickLine={false} width={52} />
              <Tooltip content={<ChartTip steps={steps} />} cursor={{ fill: 'rgba(234,88,12,0.06)' }} />
              {steps.map(st => {
                const same = steps.filter(o => o.period === st.period);
                const slot = same.indexOf(st);
                return <ReferenceLine key={`${st.kind}-${st.n}`} x={st.period} stroke={trailColor(st.n)} strokeDasharray="4 3" strokeWidth={1.5} ifOverflow="extendDomain"
                  label={({ viewBox }) => <g transform={`translate(${viewBox.x + (slot - (same.length - 1) / 2) * 18},${viewBox.y - 11})`} style={{ cursor: onOpenTrail ? 'pointer' : 'default' }} onClick={e => { e.stopPropagation(); onOpenTrail?.(st.n); }}>
                    <title>{`${st.n}. ${st.title} — ${st.approval}`}</title>
                    <circle r={9} fill={trailColor(st.n)} /><text textAnchor="middle" dy={4} fontSize={10} fontWeight={700} fill="#fff">{st.n}</text>
                  </g>} />;
              })}
              <Bar dataKey="billed" fill="#ea580c" radius={[3, 3, 0, 0]} maxBarSize={22} className="cursor-pointer">{chartData.map(m => <Cell key={m.period} fillOpacity={!month || m.period === month ? 1 : 0.3} />)}</Bar>
              <Bar dataKey="cost" fill="#94a3b8" radius={[3, 3, 0, 0]} maxBarSize={22} className="cursor-pointer">{chartData.map(m => <Cell key={m.period} fillOpacity={!month || m.period === month ? 1 : 0.3} />)}</Bar>
              <Line type="monotone" dataKey="profit" stroke="#10b981" strokeWidth={2} dot={{ r: 2 }} />
              <Line type="monotone" dataKey="received" stroke="#6366f1" strokeWidth={1.5} strokeDasharray="4 3" dot={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
        {steps.length > 0 && <div className="mt-2 border-t border-slate-800 pt-2">
          <p className="mb-1 text-[11px] text-slate-500">Approval trail — dashed lines mark the go-ahead month{onOpenTrail ? '. Click one to see the quote, approval and documents.' : '.'}</p>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">{steps.map(st => <li key={`${st.kind}-${st.n}`}>
            <button type="button" disabled={!onOpenTrail} onClick={() => onOpenTrail?.(st.n)} title={`${st.approval} · ${st.deployed}`} className="flex items-center gap-1.5 text-xs text-slate-300 enabled:hover:text-[#c2410c]">
              <span className="grid h-4 w-4 place-items-center rounded-full text-[9px] font-bold text-white" style={{ background: trailColor(st.n) }}>{st.n}</span>
              <span className="tabular-nums text-slate-500">{trailDay(st.date)}</span>{st.title}{st.warn.length > 0 && <AlertTriangle className="h-3 w-3 text-rose-500" aria-label={st.warn.join('; ')} />}
            </button>
          </li>)}</ul>
        </div>}
      </div>}

      {/* Records */}
      <div className={`${card} overflow-hidden`}>
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-2.5">
          <h3 className="text-sm font-semibold text-slate-100">{scopeTitle} <span className="font-normal text-slate-500">· {shown.length} record{shown.length === 1 ? '' : 's'}</span></h3>
          {otherCurrency && <span className="text-[11px] text-amber-600">Some records are not in INR.</span>}
          <div className="ml-auto inline-flex rounded-md border border-slate-700 p-0.5" role="tablist" aria-label="Record type">{TYPES.map(([k, l]) => <button key={k} type="button" role="tab" aria-selected={type === k} onClick={() => setType(k)} className={`rounded px-2.5 py-1 text-xs font-medium ${type === k ? 'bg-[#ffedd5] text-[#9a3412]' : 'text-slate-400 hover:text-slate-200'}`}>{l}</button>)}</div>
        </div>
        {!shown.length ? <p className="px-4 py-10 text-center text-sm text-slate-400">{reviewOnly ? 'Nothing to check.' : 'No records match these filters.'}{chips.length > 0 && <> <button type="button" onClick={clearAll} className="font-semibold text-[#c2410c] hover:underline">Clear filters</button></>}</p> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[56rem] text-sm">
              <thead className="bg-slate-950/40 text-left text-[11px] font-medium uppercase tracking-wide text-slate-500"><tr>{['Subscription / item', 'Invoice', 'Azure billed', 'Billed', 'Cost', 'Profit', 'Received', 'Status', 'Remark', ''].map(h => <th key={h} title={h === 'Azure billed' ? 'What Azure itself charged this subscription that month (stored, refreshed daily)' : undefined} className={`px-3 py-2 font-medium ${['Azure billed', 'Billed', 'Cost', 'Profit', 'Received'].includes(h) ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
              {groups.map(g => (
                <tbody key={g.period}>
                  {(!month || groups.length > 1) && <tr className="border-y border-slate-800 bg-slate-950/50">
                    <td className="px-3 py-2"><button type="button" onClick={() => pickMonth(g.period)} className="text-xs font-semibold text-slate-100 hover:text-[#c2410c]">{billingMonth(g.period)}</button><span className="ml-2 text-[11px] text-slate-500">{g.rows.length} record{g.rows.length === 1 ? '' : 's'}</span></td>
                    <td />
                    <td className="px-3 py-2 text-right text-xs font-semibold tabular-nums text-sky-700">{(() => { const a = azureTotal(azure, g.rows); return a == null ? '' : billingMoney(a, 'INR'); })()}</td>
                    <td className="px-3 py-2 text-right text-xs font-semibold tabular-nums text-slate-200">{billingMoney(g.t.billed, 'INR')}</td>
                    <td className="px-3 py-2 text-right text-xs font-semibold tabular-nums text-slate-200">{billingMoney(g.t.cost - g.t.credit, 'INR')}</td>
                    <td className={`px-3 py-2 text-right text-xs font-semibold tabular-nums ${g.t.profit >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{billingMoney(g.t.profit, 'INR')}</td>
                    <td className="px-3 py-2 text-right text-xs tabular-nums text-slate-400">{g.t.received ? billingMoney(g.t.received, 'INR') : '—'}</td><td colSpan={3} />
                  </tr>}
                  {g.rows.map(r => {
                    if (r.kind === 'extra') {
                      const x = r.raw;
                      return <tr key={`x-${x.id}`} className="cursor-pointer border-b border-slate-800/60 hover:bg-slate-800/40" onClick={() => setInvoiceFor(x.id)} title="Open invoice & payments">
                        <td className="max-w-[16rem] px-3 py-2"><p className="truncate"><span className="mr-1.5 rounded-full bg-[#ffedd5] px-2 py-0.5 text-[10px] font-semibold text-[#9a3412]">Extra · {x.charge_type}</span><span className="text-slate-300">{x.description}</span></p>{x.distributor && <p className="truncate text-[11px] text-slate-500">{x.distributor}</p>}</td>
                        <td className="px-3 py-2 text-slate-400">{x.invoice_number || '—'}</td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-100">{billingMoney(x.amount, x.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-100">{x.distributor_amount != null ? billingMoney(x.distributor_amount, x.currency) : '—'}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums text-emerald-500">{billingMoney(Number(x.amount) - Number(x.distributor_amount || 0), x.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{x.received_amount != null ? <span className="text-slate-100">{billingMoney(x.received_amount, x.currency)}</span> : <span className="text-slate-600">—</span>}{Number(x.balance) > 0.005 && <span className="block text-[11px] text-amber-500">due {billingMoney(x.balance, x.currency)}</span>}</td>
                        <td className="px-3 py-2"><span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${PAYMENT_STATE_STYLE[x.payment_state] || 'bg-slate-800 text-slate-400'}`}>{x.payment_status || 'Recorded'}</span></td><td /><td />
                      </tr>;
                    }
                    if (r.kind === 'cn') {
                      const c = r.raw;
                      return <tr key={`cn-${c.id}`} className="border-b border-slate-800/60 bg-violet-500/5">
                        <td className="max-w-[16rem] px-3 py-2"><p className="truncate"><span className="mr-1.5 rounded-full bg-violet-600 px-2 py-0.5 text-[10px] font-semibold text-white">CN</span><span className="text-slate-300">{c.reason}{c.workload_id ? ` · ${subNameOf(c.workload_id)}` : ''}</span></p>{c.distributor && <p className="truncate text-[11px] text-slate-500">{c.distributor}</p>}</td>
                        <td className="px-3 py-2 text-slate-400">{c.cn_number || '—'}</td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-violet-500">− {billingMoney(c.amount, c.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums text-emerald-500">+ {billingMoney(c.amount, c.currency)}</td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td><td className="px-3 py-2"><span className="rounded-full bg-violet-500/10 px-2 py-0.5 text-[11px] font-medium text-violet-500">Credit</span></td><td /><td />
                      </tr>;
                    }
                    if (r.kind === 'tenant') {
                      const t = r.raw;
                      return <tr key={r.id} className="border-b border-slate-800/60 bg-sky-500/5">
                        <td className="px-3 py-2" colSpan={3}><p className="font-medium text-slate-100">Whole tenant · distributor</p><p className="text-[11px] text-slate-500">No bill this month to share it with — counted in the month’s cost</p></td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-100">{billingMoney(t.unallocated, t.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums text-rose-500">{billingMoney(-Number(t.unallocated), t.currency)}</td>
                        <td className="px-3 py-2 text-right text-slate-600">—</td><td className="px-3 py-2"><span className="rounded-full bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-600">Tenant cost</span></td><td /><td />
                      </tr>;
                    }
                    const row = r.raw;
                    const cost = row.allocated_cost ?? row.distributor_amount;
                    const p = row.customer_amount != null && cost != null ? Number(row.customer_amount) - Number(cost) : null;
                    const due = row.customer_amount != null && row.received_amount != null ? Number(row.customer_amount) - Number(row.received_amount) : null;
                    const many = billsBySubMonth[`${row.period}:${row.workload_id}`];
                    return (
                      <tr key={row.id} onClick={() => setDetail(row)} className={`cursor-pointer border-b border-slate-800/60 hover:bg-slate-800/40 ${r.archived ? 'opacity-50' : ''}`}>
                        <td className="max-w-[16rem] px-3 py-2"><p className="truncate font-medium text-slate-100">{row.workload}{many > 1 && <span className="ml-1.5 rounded bg-slate-800 px-1.5 text-[10px] font-medium text-slate-400">{many} bills</span>}</p><p className="truncate text-[11px] text-slate-500">{row.billing_type || 'Azure usage'}{row.distributor ? ` · ${row.distributor}` : ''}</p></td>
                        <td className="whitespace-nowrap px-3 py-2 text-slate-400">{row.invoice_number || '—'}</td>
                        <AzureCell hit={azureFor(azure, row)} billed={row.customer_amount} currency={row.currency} />
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-100">{billingMoney(row.customer_amount, row.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-100" title={row.shared_cost ? 'Includes a share of the whole-tenant distributor cost' : undefined}>{billingMoney(cost, row.currency)}{row.shared_cost && <span className="block text-[11px] text-sky-600">{row.cost_scope === 'tenant' || Number(row.shared_cost) === Number(cost) ? 'share of tenant cost' : `incl. ${billingMoney(row.shared_cost, row.currency)} tenant share`}</span>}</td>
                        <td className={`whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums ${p == null ? 'text-slate-500' : p >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{p == null ? '—' : billingMoney(p, row.currency)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{row.received_amount != null ? <><span className="text-slate-100">{billingMoney(row.received_amount, row.currency)}</span>{due > 0.005 && <span className="block text-[11px] text-amber-500">due {billingMoney(due, row.currency)}</span>}</> : <span className="text-slate-600">—</span>}</td>
                        <td className="px-3 py-2"><span className="flex flex-wrap gap-1">{r.archived ? <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">Archived</span> : r.review ? <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-600">To check</span> : r.pay ? <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${PAY[r.pay][1]}`}>{PAY[r.pay][0]}</span> : <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600">Recorded</span>}</span></td>
                        <RemarkCell row={row} canEdit={canEdit} onSave={notes => run(() => api.updateBillingEntryMeta(row.id, { notes }))} />
                        <td className="whitespace-nowrap px-2 py-2.5 text-right">{(() => { const pf = proofFor(row, data.documents || []); return <button type="button" aria-label="Bill proof" title={pf.docs.length ? `${pf.docs.length} bill${pf.docs.length === 1 ? '' : 's'} as proof${pf.linked ? '' : ' (matched by invoice number)'} · view` : 'No bill linked · add proof'} onClick={ev => { ev.stopPropagation(); setProof(row); }} className={`relative rounded p-1.5 hover:bg-slate-800 ${pf.docs.length ? (pf.linked ? 'text-[#ea580c]' : 'text-sky-500') : 'text-slate-600 hover:text-slate-300'}`}><Paperclip className="h-3.5 w-3.5" />{pf.docs.length > 0 && <span className="absolute -right-0.5 -top-0.5 grid h-3.5 min-w-[0.875rem] place-items-center rounded-full bg-[#ea580c] px-0.5 text-[9px] font-bold text-white">{pf.docs.length}</span>}</button>; })()}{canEdit && !r.archived && <button type="button" aria-label="Edit bill" title="Edit" onClick={ev => { ev.stopPropagation(); setEditing({ kind: 'entry', workload: row.workload_id, row, subName: row.workload }); }} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"><Pencil className="h-3.5 w-3.5" /></button>}{canEdit && <button type="button" aria-label="Delete bill" title="Delete bill" disabled={busy} onClick={ev => { ev.stopPropagation(); if (window.confirm(`Delete this bill for ${row.workload} (${billingMonth(row.period)}${row.invoice_number ? `, ${row.invoice_number}` : ''})? This cannot be undone. Use Archive instead to keep it.`)) run(() => api.deleteBillingItem('entry', row.id)); }} className="rounded p-1.5 text-slate-400 hover:bg-rose-500/10 hover:text-rose-500"><Trash2 className="h-3.5 w-3.5" /></button>}</td>
                      </tr>
                    );
                  })}
                </tbody>
              ))}
              {groups.length > 1 && <tfoot><tr className="border-t-2 border-slate-700 bg-slate-950/60 text-xs font-semibold"><td className="px-3 py-2 text-slate-100">Total · {scopeTitle}</td><td /><td className="px-3 py-2 text-right tabular-nums text-sky-700">{(() => { const a = azureTotal(azure, shown); return a == null ? '' : billingMoney(a, 'INR'); })()}</td><td className="px-3 py-2 text-right tabular-nums text-slate-100">{billingMoney(totals.billed, 'INR')}</td><td className="px-3 py-2 text-right tabular-nums text-slate-100">{billingMoney(totals.cost - totals.credit, 'INR')}</td><td className={`px-3 py-2 text-right tabular-nums ${totals.profit >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{billingMoney(totals.profit, 'INR')}</td><td className="px-3 py-2 text-right tabular-nums text-slate-300">{billingMoney(totals.received, 'INR')}</td><td colSpan={3} /></tr></tfoot>}
            </table>
          </div>
        )}
        <p className="flex items-center gap-1.5 border-t border-slate-800 px-4 py-2 text-[11px] text-slate-500"><Info className="h-3 w-3 shrink-0" />Totals skip archived bills and bills marked “To check”.</p>
      </div>

      {/* Subscriptions */}
      <details className={`${card} group overflow-hidden`}>
        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3">
          <span className="flex items-center gap-2 text-sm font-semibold text-slate-100"><Layers className="h-4 w-4 text-slate-500" />Subscriptions <span className="font-normal text-slate-500">· {workloads.length}</span></span>
          <span className="flex items-center gap-2">{canEdit && <button type="button" className={`${ghost} h-8 text-xs`} onClick={e => { e.preventDefault(); setEditing({ kind: 'workload', row: {} }); }}><Plus className="h-3.5 w-3.5" />Add</button>}<ChevronDown className="h-4 w-4 text-slate-500 transition group-open:rotate-180" /></span>
        </summary>
        {!workloads.length ? <p className="border-t border-slate-800 px-4 py-8 text-center text-sm text-slate-400">No subscriptions yet. Add one, or import your billing spreadsheet.</p> : (
          <ul className="divide-y divide-slate-800 border-t border-slate-800">
            {workloads.map(w => {
              const bills = data.entries.filter(e => e.workload_id === w.id && !e.archived);
              const last = bills.map(b => b.period).sort().pop();
              return (
                <li key={w.id} className={`flex flex-wrap items-center gap-3 px-4 py-3 ${w.archived ? 'opacity-50' : ''}`}>
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-800 text-slate-400"><Layers className="h-4 w-4" /></span>
                  <div className="min-w-0 flex-1"><button type="button" onClick={() => { setSub(w.id); window.scrollTo({ top: 0, behavior: 'smooth' }); }} className="block max-w-full truncate text-left text-sm font-medium text-slate-100 hover:text-[#c2410c]">{w.name}{w.archived ? ' · Archived' : ''}</button><p className="truncate text-xs text-slate-500">{[w.plan_name, w.frequency, w.distributor, w.owner && `Owner: ${w.owner}`, w.po_id && `PO ${w.po_id}`].filter(Boolean).join(' · ') || 'No details yet'}</p></div>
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
      </details>

      {detail && <Modal title={detail.workload} subtitle={`${billingMonth(detail.period)} · ${detail.invoice_number || 'No invoice number'}`} icon={FileSpreadsheet} onClose={() => setDetail(null)}
        footer={<div className="flex flex-wrap justify-between gap-2">
          <div className="flex gap-2"><button type="button" className={ghost} disabled={busy} onClick={() => run(async () => setHistory(await api.billingItemHistory('entry', detail.id)))}><History className="h-4 w-4" />History</button>{canEdit && <button type="button" className={ghost} disabled={busy} onClick={() => { archive('entry', detail); setDetail(null); }}>{detail.archived ? <RotateCcw className="h-4 w-4" /> : <Archive className="h-4 w-4" />}{detail.archived ? 'Restore' : 'Archive'}</button>}</div>
          {canEdit && !detail.archived && !detail.workload_archived && <button type="button" className={primary} onClick={() => { setEditing({ kind: 'entry', workload: detail.workload_id, row: detail, subName: detail.workload }); setDetail(null); }}><Pencil className="h-4 w-4" />Edit bill</button>}
        </div>}>
        <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-3">
          {[['Customer billed', billingMoney(detail.customer_amount, detail.currency)], ['Distributor cost', billingMoney(detail.distributor_amount, detail.currency)], ['Azure usage', billingMoney(detail.usage_amount, detail.currency)], ['Received', billingMoney(detail.received_amount, detail.currency)], ['Received on', detail.received_on || '—'], ['Bill type', detail.billing_type || 'Azure usage'], ['Distributor', detail.distributor || '—'], ['Distributor invoice', detail.distributor_invoice || '—'], ['Amounts', { net: 'Before tax', gross: 'Including tax' }[detail.amount_basis] || 'Not confirmed']].map(([k, v]) => <div key={k}><dt className="text-xs text-slate-500">{k}</dt><dd className="mt-0.5 font-medium tabular-nums text-slate-200">{v}</dd></div>)}
        </dl>
        {detail.payment_status && <p className="mt-4 rounded-lg bg-slate-800/40 px-3 py-2 text-sm text-slate-300"><span className="text-xs text-slate-500">Payment remark · </span>{detail.payment_status}</p>}
        {detail.notes && <div className="mt-3 rounded-lg border-l-2 border-amber-500 bg-amber-500/5 px-3 py-2"><p className="text-xs font-medium text-amber-600">Remark</p><p className="mt-1 whitespace-pre-wrap text-sm text-slate-200">{detail.notes}</p></div>}
        <button type="button" onClick={() => { setProof(detail); setDetail(null); }} className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-[#ea580c] hover:text-[#c2410c]"><Paperclip className="h-3.5 w-3.5" />{proofFor(detail, data.documents || []).docs.length ? 'View bill proof' : 'Add bill proof'}</button>
        {detail.source_row && <details className="mt-4 text-xs text-slate-500"><summary className="cursor-pointer">Imported from spreadsheet row {detail.source_row}</summary><div className="mt-2 space-y-1">{Object.entries(detail.raw_cells?.month || {}).map(([key, value]) => <p key={key}><strong>{key.replaceAll('_', ' ')}:</strong> {value || 'Blank in source'}</p>)}</div></details>}
      </Modal>}

      {proof && <ProofDialog key={proof.id} row={(data.entries || []).find(e => e.id === proof.id) || proof} documents={data.documents || []} canEdit={canEdit && !proof.archived} onClose={() => setProof(null)}
        onSave={async body => { await api.updateBillingEntryMeta(proof.id, body); setRevision(v => v + 1); }} />}
      {editing && <Editor key={`${editing.kind}:${editing.row?.id || 'new'}`} editing={editing} busy={busy} onCancel={() => setEditing(null)} onSave={body => run(async () => { if (editing.kind === 'workload') await api.saveBillingWorkload(customerId, editing.row.id, body); else await api.saveBillingEntry(editing.workload, editing.row.id, body); setEditing(null); })} />}

      {history && <Modal title="Change history" icon={History} onClose={() => setHistory(null)}>
        {!history.items.length ? <p className="text-sm text-slate-400">No edits yet. These values are as first recorded.</p> : <ol className="space-y-2">{history.items.map(item => <li key={item.id}><details className="rounded-lg border border-slate-800 px-3 py-2 text-xs text-slate-400"><summary className="cursor-pointer"><span className="font-medium capitalize text-slate-200">{item.action}</span> · {item.created_at}</summary><pre className="mt-2 whitespace-pre-wrap break-all">{item.before_json}{'\n→\n'}{item.after_json}</pre></details></li>)}</ol>}
      </Modal>}
      {invoiceFor && <ExtraChargeInvoice chargeId={invoiceFor} canEdit={canEdit} onClose={() => setInvoiceFor('')} onChanged={d => setExtras(list => list.map(x => (x.id === d.id ? { ...x, ...d } : x)))} />}
    </section>
  );
}
