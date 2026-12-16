import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { ArrowRightLeft, CheckCircle2, ClipboardList, Download, Eye, FileText, Undo2, Loader2, Paperclip, Pencil, Plus, Trash2 } from 'lucide-react';
import Modal from './Modal';
import FilePreviewDialog from './FilePreview';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';

/*
 * Quotations for one customer: what was offered, when, valid until, amount and
 * status; the quotation file; and "Make PO" once the customer accepts.
 * Quotations sent or received by mail appear here on their own.
 */

const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50';
const field = 'mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const STYLE = { draft: 'bg-slate-800 text-slate-400', sent: 'bg-sky-500/10 text-sky-600', received: 'bg-indigo-500/10 text-indigo-500', accepted: 'bg-emerald-500/10 text-emerald-600', rejected: 'bg-rose-500/10 text-rose-500', expired: 'bg-amber-500/10 text-amber-600' };
const LABEL = { draft: 'Draft', sent: 'Sent', received: 'Received', accepted: 'Accepted', rejected: 'Rejected', expired: 'Expired' };
const money = (v, c = 'INR') => (v == null || v === '' ? '—' : `${c} ${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const EMPTY = { number: '', title: '', quote_date: new Date().toLocaleDateString('en-CA'), valid_until: '', amount: '', currency: 'INR', amount_basis: 'net', status: 'sent', notes: '' };

const KIND = { quotation: { one: 'quotation', One: 'Quotation' }, boq: { one: 'BOQ', One: 'BOQ' } };

function QuoteForm({ customerId, quote, kind: newKind = 'quotation', onClose, onSaved }) {
  const [f, setF] = useState(quote ? { ...EMPTY, ...quote, amount: quote.amount ?? '', status: quote.status === 'expired' ? 'sent' : quote.status } : { ...EMPTY, kind: newKind });
  const k = KIND[f.kind] || KIND.quotation;
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = v => setF(p => ({ ...p, ...v }));
  const save = async () => {
    setBusy(true);
    try {
      const body = { number: f.number, title: f.title, quote_date: f.quote_date || null, valid_until: f.valid_until || null, amount: f.amount === '' ? null : f.amount, currency: f.currency, amount_basis: f.amount_basis, status: f.status, notes: f.notes, kind: f.kind || 'quotation' };
      let saved = quote ? await api.updateQuote(quote.id, body) : await api.createQuote(customerId, body);
      if (file) saved = await api.uploadQuoteFile(saved.id, file);
      toast.success(quote ? `${k.One} updated` : `${k.One} added`);
      onSaved(saved);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return <Modal title={quote ? `Edit ${k.one}` : `New ${k.one}`} icon={FileText} onClose={onClose} busy={busy} size="xl"
    footer={<div className="flex justify-end gap-2"><button type="button" className={btn} onClick={onClose}>Cancel</button><button type="button" className={primary} disabled={busy || !f.title.trim()} onClick={save}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Save</button></div>}>
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="text-xs font-medium text-slate-300 sm:col-span-2">What is quoted<input className={field} value={f.title} onChange={e => set({ title: e.target.value })} placeholder="e.g. Azure migration – 40 VMs" /></label>
      <label className="text-xs font-medium text-slate-300">Type<select className={field} value={f.kind || 'quotation'} onChange={e => set({ kind: e.target.value })}><option value="quotation">Quotation</option><option value="boq">BOQ (bill of quantities)</option></select></label>
      <label className="text-xs font-medium text-slate-300">{k.One} number<input className={field} value={f.number} onChange={e => set({ number: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Status<select className={field} value={f.status} onChange={e => set({ status: e.target.value })}>{['draft', 'sent', 'received', 'accepted', 'rejected'].map(s => <option key={s} value={s}>{LABEL[s]}</option>)}</select></label>
      <label className="text-xs font-medium text-slate-300">Date<input className={field} type="date" value={f.quote_date} onChange={e => set({ quote_date: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Valid until<input className={field} type="date" value={f.valid_until} onChange={e => set({ valid_until: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Amount<input className={field} type="number" step="0.01" value={f.amount} onChange={e => set({ amount: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Amounts are<select className={field} value={f.amount_basis} onChange={e => set({ amount_basis: e.target.value })}><option value="net">before tax</option><option value="gross">including tax</option></select></label>
      <label className="text-xs font-medium text-slate-300 sm:col-span-2">Notes<textarea rows={3} className={field} value={f.notes} onChange={e => set({ notes: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300 sm:col-span-2">{k.One} file{f.kind === 'boq' && <span className="font-normal text-slate-500"> (a Pricing Calculator CSV/Excel compares line by line in BOQ vs Actual)</span>} {quote?.file_name && <span className="font-normal text-slate-500">(now: {quote.file_name})</span>}<input className={field} type="file" onChange={e => setFile(e.target.files?.[0] || null)} /></label>
    </div>
  </Modal>;
}

function ConvertForm({ quote, customerId, onClose, onDone }) {
  const [subs, setSubs] = useState(null);
  const [f, setF] = useState({ workload_id: '', po_number: '', po_date: new Date().toLocaleDateString('en-CA'), monthly_cost: '' });
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.getBillingLedger(customerId).then(d => { const w = (d.workloads || []).filter(x => !x.archived); setSubs(w); if (w[0]) setF(p => ({ ...p, workload_id: w[0].id })); }).catch(() => setSubs([])); }, [customerId]);
  const save = async () => {
    setBusy(true);
    try { const r = await api.convertQuote(quote.id, { ...f, po_date: f.po_date || null, monthly_cost: f.monthly_cost === '' ? null : f.monthly_cost }); toast.success('PO created from the quotation'); onDone(r.quote); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return <Modal title="Make PO from quotation" subtitle={quote.title} icon={ArrowRightLeft} onClose={onClose} busy={busy}
    footer={<div className="flex justify-end gap-2"><button type="button" className={btn} onClick={onClose}>Cancel</button><button type="button" className={primary} disabled={busy || !f.workload_id} onClick={save}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Create PO</button></div>}>
    {subs && !subs.length ? <p className="text-sm text-slate-400">Add a subscription for this customer first (Monthly billing → Subscriptions).</p> : <div className="space-y-3">
      <label className="block text-xs font-medium text-slate-300">Subscription<select className={field} value={f.workload_id} onChange={e => setF({ ...f, workload_id: e.target.value })}>{(subs || []).map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>
      <label className="block text-xs font-medium text-slate-300">PO number<input className={field} value={f.po_number} onChange={e => setF({ ...f, po_number: e.target.value })} /></label>
      <label className="block text-xs font-medium text-slate-300">PO date<input className={field} type="date" value={f.po_date} onChange={e => setF({ ...f, po_date: e.target.value })} /></label>
      <label className="block text-xs font-medium text-slate-300">Monthly cost (optional)<input className={field} type="number" step="0.01" value={f.monthly_cost} onChange={e => setF({ ...f, monthly_cost: e.target.value })} /></label>
    </div>}
  </Modal>;
}

export default function CustomerQuotes({ customer, canEdit }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(null);
  const [converting, setConverting] = useState(null);
  const [previewQuote, setPreviewQuote] = useState(null);
  const setStatus = (q, status) => api.updateQuote(q.id, { number: q.number || '', quote_date: q.quote_date || null, valid_until: q.valid_until || null, title: q.title, amount: q.amount ?? null, currency: q.currency || 'INR', amount_basis: q.amount_basis || 'net', status, notes: q.notes || '' })
    .then(() => { toast.success(status === 'accepted' ? 'Quotation accepted — use Make PO when the PO comes' : 'Quotation rejected'); setPreviewQuote(null); load(); }).catch(e => toast.error(errorMessage(e)));
  const load = useCallback(() => api.listQuotes(customer.id).then(d => { setError(''); setData(d); }).catch(e => setError(errorMessage(e))), [customer.id]);
  useEffect(() => { load(); }, [load]);
  const remove = async q => {
    if (!window.confirm(`Delete ${q.kind === 'boq' ? 'BOQ' : 'quotation'} ${q.number || q.title}?`)) return;
    try { await api.deleteQuote(q.id); toast.success(q.kind === 'boq' ? 'BOQ deleted' : 'Quotation deleted'); load(); } catch (e) { toast.error(errorMessage(e)); }
  };
  const items = data?.items || [];
  const quotations = items.filter(q => q.kind !== 'boq');
  const boqs = items.filter(q => q.kind === 'boq');
  const totals = data?.totals || {};
  return <section className="space-y-4">
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 sm:grid-cols-4">
      {[['Open', ['sent', 'received', 'draft'], 'text-sky-600'], ['Accepted', ['accepted'], 'text-emerald-600'], ['Rejected', ['rejected'], 'text-rose-500'], ['Expired', ['expired'], 'text-amber-600']].map(([label, keys, tone]) => <div key={label} className="bg-slate-900 p-4">
        <p className="text-xs font-medium text-slate-500">{label} · {quotations.filter(q => keys.includes(q.status)).length}</p>
        <p className={`mt-1 text-lg font-semibold tabular-nums ${tone}`}>{money(keys.reduce((t, k) => t + Number(totals[k] || 0), 0))}</p>
      </div>)}
    </div>
    {[['quotation', 'Quotations', '· quotations in your mail are added here on their own', quotations], ['boq', 'BOQ', '· bills of quantities; a Pricing Calculator file compares line by line in BOQ vs Actual', boqs]].map(([kind, heading, hint, list]) => <div key={kind} className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-3">{kind === 'boq' ? <ClipboardList className="h-4 w-4 text-[#ea580c]" /> : <FileText className="h-4 w-4 text-[#ea580c]" />}<h2 className="text-sm font-semibold text-slate-100">{heading} <span className="font-normal text-slate-500">({list.length})</span></h2><span className="text-xs text-slate-500">{hint}</span>
        {canEdit && <button type="button" className={`${primary} ml-auto h-8 text-xs`} onClick={() => setEditing({ kind })}><Plus className="h-3.5 w-3.5" />New {KIND[kind].one}</button>}</header>
      {error && <p className="px-4 py-3 text-sm text-rose-600">{error}</p>}
      {!data && !error ? <p className="flex items-center gap-2 px-4 py-6 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p> : !list.length ? <p className="px-4 py-8 text-center text-sm text-slate-500">No {kind === 'boq' ? 'BOQs' : 'quotations'} yet.</p> : <div className="overflow-x-auto"><table className="w-full min-w-[48rem] text-sm">
        <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">{KIND[kind].One}</th><th className="px-2 py-2 font-medium">Date</th><th className="px-2 py-2 font-medium">Valid until</th><th className="px-2 py-2 text-right font-medium">Amount</th><th className="px-2 py-2 font-medium">Status</th><th className="px-4 py-2" /></tr></thead>
        <tbody className="divide-y divide-slate-800">{list.map(q => <tr key={q.id} className="hover:bg-slate-800/30">
          <td className="max-w-[22rem] px-4 py-2.5"><p className="truncate font-medium text-slate-100">{q.title}</p><p className="truncate text-[11px] text-slate-500">{q.number || 'no number'}{q.source === 'mail' && ' · from mail'}{q.service_id && ' · PO created'}</p></td>
          <td className="whitespace-nowrap px-2 py-2.5 text-slate-400">{day(q.quote_date)}</td>
          <td className={`whitespace-nowrap px-2 py-2.5 ${q.status === 'expired' ? 'text-amber-600' : 'text-slate-400'}`}>{day(q.valid_until)}</td>
          <td className="whitespace-nowrap px-2 py-2.5 text-right tabular-nums text-slate-100">{money(q.amount, q.currency)}</td>
          <td className="px-2 py-2.5"><span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STYLE[q.status]}`}>{LABEL[q.status]}</span></td>
          <td className="whitespace-nowrap px-4 py-2.5 text-right"><span className="inline-flex gap-1">
            {q.has_file && <button type="button" className={btn} title={q.file_name} onClick={() => setPreviewQuote(q)}><Eye className="h-3 w-3" />Preview</button>}
            {canEdit && !q.service_id && !['rejected'].includes(q.status) && <button type="button" className={btn} onClick={() => setConverting(q)}><ArrowRightLeft className="h-3 w-3" />Make PO</button>}
            {canEdit && <button type="button" aria-label="Edit" className={btn} onClick={() => setEditing(q)}><Pencil className="h-3 w-3" /></button>}
            {canEdit && <button type="button" aria-label="Delete" className={btn} onClick={() => remove(q)}><Trash2 className="h-3 w-3" /></button>}
            {!q.has_file && !canEdit && <Paperclip className="h-3 w-3 text-slate-600" />}
          </span></td>
        </tr>)}</tbody>
      </table></div>}
    </div>)}
    {editing && <QuoteForm customerId={customer.id} quote={editing.id ? editing : null} kind={editing.kind} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} />}
    {previewQuote && <FilePreviewDialog name={previewQuote.file_name || 'quotation'} fileKey={previewQuote.id} subtitle={`${previewQuote.number || 'Quotation'} · ${previewQuote.title} · ${LABEL[previewQuote.status]}`}
      load={inline => api.downloadQuoteFile(previewQuote.id, inline)} onClose={() => setPreviewQuote(null)}
      actions={canEdit && ['draft', 'sent', 'received', 'expired'].includes(previewQuote.status) && <>
        <button type="button" className={btn} onClick={() => setStatus(previewQuote, 'rejected')}><Undo2 className="h-3 w-3" />Reject</button>
        <button type="button" className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-xs font-semibold text-white hover:bg-[#c2410c]" onClick={() => setStatus(previewQuote, 'accepted')}><CheckCircle2 className="h-3 w-3" />Accept</button>
      </>} />}
    {converting && <ConvertForm quote={converting} customerId={customer.id} onClose={() => setConverting(null)} onDone={() => { setConverting(null); load(); }} />}
  </section>;
}
