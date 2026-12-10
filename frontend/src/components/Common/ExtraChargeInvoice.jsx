import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { CheckCircle2, Loader2, Pencil, Plus, Printer, ReceiptText, Trash2, X } from 'lucide-react';
import Modal from './Modal';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { PAYMENT_STATE_STYLE } from '../../utils/extraCharge';

/*
 * An extra charge opened like an invoice: who it is billed to, what for, the
 * amount, the due date, every payment received against it and the balance.
 * Payments can be recorded in parts; the charge itself can be edited; Print
 * gives a clean invoice-style page.
 */

const field = 'mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50';
const today = () => new Date().toLocaleDateString('en-CA');
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const month = p => (p ? new Date(`${p}-01T00:00:00`).toLocaleString('en', { month: 'long', year: 'numeric' }) : '');
const money = (v, cur = 'INR') => `${cur} ${Number(v || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function printInvoice(x) {
  const c = x.customer || {};
  const rows = x.payments.map(p => `<tr><td>${esc(day(p.received_on))}</td><td>${esc(p.mode)}</td><td>${esc(p.reference)}</td><td class="r">${esc(money(p.amount, x.currency))}</td></tr>`).join('');
  const html = `<!doctype html><html><head><meta charset="utf-8"><title>${esc(x.invoice_number || 'Extra charge')}</title><style>
    body{font-family:Arial,sans-serif;color:#0f172a;margin:40px;font-size:13px} h1{font-size:22px;margin:0 0 4px} .muted{color:#64748b}
    .grid{display:flex;justify-content:space-between;gap:24px;margin:24px 0} table{width:100%;border-collapse:collapse;margin-top:12px}
    th,td{border-bottom:1px solid #e2e8f0;padding:8px;text-align:left} th{background:#fff7ed;font-size:12px} .r{text-align:right}
    .tot td{border:none;padding:4px 8px} .badge{display:inline-block;padding:2px 10px;border-radius:999px;background:#ffedd5;color:#9a3412;font-weight:bold}</style></head><body>
    <h1>Invoice ${esc(x.invoice_number || '')}</h1><div class="muted">${esc(x.charge_type)} · ${esc(month(x.period))} · <span class="badge">${esc(x.payment_status)}</span></div>
    <div class="grid"><div><div class="muted">Bill to</div><b>${esc(c.company || c.name)}</b><br>${esc(c.billing_address).replace(/\n/g, '<br>')}${c.gstin ? `<br>GSTIN ${esc(c.gstin)}` : ''}${c.contact_email ? `<br>${esc(c.contact_email)}` : ''}</div>
    <div class="r"><div>Invoice date: <b>${esc(day(x.invoice_date))}</b></div><div>Due date: <b>${esc(day(x.due_date))}</b></div>${c.payment_terms ? `<div>Terms: ${esc(c.payment_terms)}</div>` : ''}</div></div>
    <table><tr><th>Description</th><th class="r">Amount</th></tr><tr><td>${esc(x.charge_type)}${x.description ? ` — ${esc(x.description)}` : ''}<div class="muted">${x.amount_basis === 'net' ? 'Before tax' : 'Tax included'}</div></td><td class="r">${esc(money(x.amount, x.currency))}</td></tr></table>
    <table class="tot"><tr><td class="r">Total</td><td class="r" style="width:160px"><b>${esc(money(x.amount, x.currency))}</b></td></tr><tr><td class="r">Received</td><td class="r">${esc(money(x.received_amount || 0, x.currency))}</td></tr><tr><td class="r"><b>Balance due</b></td><td class="r"><b>${esc(money(x.balance, x.currency))}</b></td></tr></table>
    ${rows ? `<h3 style="margin-top:28px">Payments received</h3><table><tr><th>Date</th><th>Mode</th><th>Reference</th><th class="r">Amount</th></tr>${rows}</table>` : ''}
    </body></html>`;
  const w = window.open('', '_blank', 'noopener=no,width=820,height=900');
  if (!w) { toast.error('Allow pop-ups for this site to print.'); return; }
  w.document.write(html);
  w.document.close();
  w.focus();
  w.print();
}

function EditForm({ x, onCancel, onSaved }) {
  const [f, setF] = useState({ period: x.period, charge_type: x.charge_type, description: x.description || '', invoice_number: x.invoice_number || '', amount: x.amount, currency: x.currency,
    amount_basis: x.amount_basis, distributor: x.distributor || '', distributor_amount: x.distributor_amount ?? '', distributor_invoice: x.distributor_invoice || '', notes: x.notes || '',
    invoice_date: x.invoice_date || '', due_date: x.due_date || '' });
  const [busy, setBusy] = useState(false);
  const set = v => setF(p => ({ ...p, ...v }));
  const save = async () => {
    setBusy(true);
    try {
      onSaved(await api.updateBillingExtraCharge(x.id, { ...f, distributor_amount: f.distributor_amount === '' ? null : f.distributor_amount, invoice_date: f.invoice_date || null, due_date: f.due_date || null }));
      toast.success('Extra charge updated');
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return <div className="space-y-3 rounded-xl border border-slate-800 p-4">
    <div className="grid gap-3 sm:grid-cols-3">
      <label className="text-xs font-medium text-slate-300">Type<select className={field} value={f.charge_type} onChange={e => set({ charge_type: e.target.value })}>{(x.types || [x.charge_type]).map(t => <option key={t}>{t}</option>)}</select></label>
      <label className="text-xs font-medium text-slate-300">Month<input className={field} type="month" value={f.period} onChange={e => set({ period: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Invoice number<input className={field} value={f.invoice_number} onChange={e => set({ invoice_number: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300 sm:col-span-3">Description<input className={field} value={f.description} onChange={e => set({ description: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Amount<input className={field} type="number" step="0.01" value={f.amount} onChange={e => set({ amount: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Invoice date<input className={field} type="date" value={f.invoice_date} onChange={e => set({ invoice_date: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Due date<input className={field} type="date" value={f.due_date} onChange={e => set({ due_date: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Distributor<input className={field} value={f.distributor} onChange={e => set({ distributor: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Distributor amount<input className={field} type="number" step="0.01" value={f.distributor_amount} onChange={e => set({ distributor_amount: e.target.value })} /></label>
      <label className="text-xs font-medium text-slate-300">Amounts are<select className={field} value={f.amount_basis} onChange={e => set({ amount_basis: e.target.value })}><option value="net">before tax</option><option value="gross">including tax</option></select></label>
    </div>
    <div className="flex gap-2"><button type="button" className={primary} disabled={busy || !(Number(f.amount) > 0)} onClick={save}>{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}Save changes</button><button type="button" className={btn} onClick={onCancel}><X className="h-3 w-3" />Cancel</button></div>
  </div>;
}

export default function ExtraChargeInvoice({ chargeId, canEdit, onClose, onChanged }) {
  const [x, setX] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [pay, setPay] = useState(null);
  const [busy, setBusy] = useState('');

  useEffect(() => { let live = true; api.getBillingExtraCharge(chargeId).then(d => live && setX(d)).catch(e => live && setError(errorMessage(e))); return () => { live = false; }; }, [chargeId]);
  const changed = d => { setX(d); onChanged?.(d); };
  const openPay = () => setPay({ amount: x.balance, received_on: today(), mode: 'Bank transfer', reference: '', note: '' });
  const editPay = p => setPay({ id: p.id, amount: p.amount, received_on: p.received_on, mode: p.mode || 'Bank transfer', reference: p.reference || '', note: p.note || '' });
  const markPaid = async () => {
    setBusy('pay');
    try { changed(await api.addExtraChargePayment(x.id, { amount: x.balance, received_on: today(), mode: 'Bank transfer', reference: '', note: '' })); toast.success('Marked as fully received'); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); }
  };
  const savePay = async () => {
    setBusy('pay');
    const { id, ...body } = pay;
    try { changed(await (id ? api.updateExtraChargePayment(x.id, id, body) : api.addExtraChargePayment(x.id, body))); setPay(null); toast.success(id ? 'Payment updated' : 'Payment recorded'); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); }
  };
  const removePay = async p => {
    if (!window.confirm(`Remove the payment of ${money(p.amount, x.currency)} received ${day(p.received_on)}?`)) return;
    setBusy(p.id);
    try { changed(await api.deleteExtraChargePayment(x.id, p.id)); toast.success('Payment removed'); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); }
  };

  const c = x?.customer || {};
  return <Modal size="xl" icon={ReceiptText} onClose={onClose} busy={!!busy}
    title={x ? `Extra charge ${x.invoice_number || ''}`.trim() : 'Extra charge'}
    subtitle={x ? `${x.charge_type} · ${month(x.period)}` : ''}
    footer={x && <div className="flex flex-wrap items-center gap-2">
      <button type="button" className={btn} onClick={() => printInvoice(x)}><Printer className="h-3 w-3" />Print</button>
      {canEdit && !editing && <button type="button" className={btn} onClick={() => setEditing(true)}><Pencil className="h-3 w-3" />Edit</button>}
      {canEdit && Number(x.balance) > 0 && !pay && <span className="ml-auto flex gap-2"><button type="button" className={btn} disabled={!!busy} onClick={markPaid}><CheckCircle2 className="h-3 w-3" />Mark fully received</button><button type="button" className={primary} onClick={openPay}><Plus className="h-4 w-4" />Record payment</button></span>}
    </div>}>
    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {!x && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
    {x && <div className="space-y-5">
      <div className="grid grid-cols-3 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 text-center">
        <div className="bg-slate-900 p-3"><p className="text-[11px] text-slate-500">Billed</p><p className="font-semibold tabular-nums text-slate-100">{money(x.amount, x.currency)}</p></div>
        <div className="bg-slate-900 p-3"><p className="text-[11px] text-slate-500">Received</p><p className="font-semibold tabular-nums text-emerald-600">{money(x.received_amount || 0, x.currency)}</p></div>
        <div className="bg-slate-900 p-3"><p className="text-[11px] text-slate-500">Still due</p><p className={`font-semibold tabular-nums ${Number(x.balance) > 0 ? 'text-amber-600' : 'text-emerald-600'}`}>{money(x.balance, x.currency)}</p><span className={`mt-1 inline-block rounded-full px-2 py-px text-[10px] font-semibold ${PAYMENT_STATE_STYLE[x.payment_state]}`}>{x.payment_status}</span></div>
      </div>
      {editing ? <EditForm x={x} onCancel={() => setEditing(false)} onSaved={d => { changed(d); setEditing(false); }} /> : <>
        <div className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-800 bg-slate-950/40 p-4">
          <div className="min-w-0">
            <p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Bill to</p>
            <p className="mt-1 font-semibold text-slate-100">{c.company || c.name}</p>
            {c.billing_address && <p className="whitespace-pre-line text-xs text-slate-400">{c.billing_address}</p>}
            <p className="text-xs text-slate-400">{[c.gstin && `GSTIN ${c.gstin}`, c.contact_email].filter(Boolean).join(' · ')}</p>
          </div>
          <div className="text-right text-xs text-slate-400">
            <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold ${PAYMENT_STATE_STYLE[x.payment_state]}`}>{x.payment_status}</span>
            <p className="mt-2">Invoice no. <span className="font-medium text-slate-200">{x.invoice_number || '—'}</span></p>
            <p>Invoice date <span className="font-medium text-slate-200">{day(x.invoice_date)}</span></p>
            <p>Due date <span className={`font-medium ${x.payment_state === 'overdue' ? 'text-rose-600' : 'text-slate-200'}`}>{day(x.due_date)}</span></p>
          </div>
        </div>
        <table className="w-full text-sm">
          <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="py-2">Description</th><th className="py-2 text-right">Amount</th></tr></thead>
          <tbody><tr className="border-t border-slate-800"><td className="py-3"><p className="font-medium text-slate-100">{x.charge_type}{x.description && ` — ${x.description}`}</p><p className="text-xs text-slate-500">{x.amount_basis === 'net' ? 'Before tax' : 'Tax included'}{x.distributor && ` · distributor ${x.distributor}${x.distributor_amount != null ? ` (${money(x.distributor_amount, x.currency)})` : ''}`}</p></td><td className="py-3 text-right font-semibold tabular-nums text-slate-100">{money(x.amount, x.currency)}</td></tr></tbody>
        </table>
        <div className="ml-auto w-full max-w-xs space-y-1 text-sm">
          <p className="flex justify-between text-slate-400"><span>Total</span><span className="tabular-nums text-slate-100">{money(x.amount, x.currency)}</span></p>
          <p className="flex justify-between text-slate-400"><span>Received</span><span className="tabular-nums text-emerald-600">{money(x.received_amount || 0, x.currency)}</span></p>
          <p className="flex justify-between border-t border-slate-800 pt-1 font-semibold"><span className="text-slate-200">Balance due</span><span className={`tabular-nums ${Number(x.balance) > 0 ? 'text-amber-600' : 'text-emerald-600'}`}>{money(x.balance, x.currency)}</span></p>
        </div>
      </>}

      {pay && <div className="space-y-3 rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
        <p className="text-sm font-semibold text-slate-100">{pay.id ? 'Edit payment' : 'Record payment received'}</p>
        <div className="grid gap-3 sm:grid-cols-4">
          <label className="text-xs font-medium text-slate-300">Amount<input className={field} type="number" step="0.01" value={pay.amount} onChange={e => setPay(p => ({ ...p, amount: e.target.value }))} /></label>
          <label className="text-xs font-medium text-slate-300">Received on<input className={field} type="date" value={pay.received_on} onChange={e => setPay(p => ({ ...p, received_on: e.target.value }))} /></label>
          <label className="text-xs font-medium text-slate-300">Mode<select className={field} value={pay.mode} onChange={e => setPay(p => ({ ...p, mode: e.target.value }))}>{(x.modes || ['Bank transfer']).map(m => <option key={m}>{m}</option>)}</select></label>
          <label className="text-xs font-medium text-slate-300">Reference / UTR<input className={field} value={pay.reference} onChange={e => setPay(p => ({ ...p, reference: e.target.value }))} placeholder="UTR, cheque no." /></label>
          <label className="text-xs font-medium text-slate-300 sm:col-span-4">Note<input className={field} value={pay.note} onChange={e => setPay(p => ({ ...p, note: e.target.value }))} placeholder="e.g. TDS 2% deducted" /></label>
        </div>
        <div className="flex gap-2"><button type="button" className={primary} disabled={busy === 'pay' || !(Number(pay.amount) > 0) || !pay.received_on} onClick={savePay}>{busy === 'pay' ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}{pay.id ? 'Update payment' : 'Save payment'}</button><button type="button" className={btn} onClick={() => setPay(null)}><X className="h-3 w-3" />Cancel</button></div>
      </div>}

      <div>
        <p className="mb-2 text-sm font-semibold text-slate-100">Payments received</p>
        {x.payments.length ? <table className="w-full text-sm">
          <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="py-1.5">Date</th><th className="py-1.5">Mode</th><th className="py-1.5">Reference</th><th className="py-1.5 text-right">Amount</th><th /></tr></thead>
          <tbody>{x.payments.map(p => <tr key={p.id} className="border-t border-slate-800">
            <td className="py-2 text-slate-300">{day(p.received_on)}</td><td className="py-2 text-slate-400">{p.mode}</td>
            <td className="py-2 text-slate-400">{p.reference || '—'}{p.note && <span className="block text-[11px] text-slate-500">{p.note}</span>}</td>
            <td className="py-2 text-right tabular-nums text-emerald-600">{money(p.amount, x.currency)}</td>
            <td className="whitespace-nowrap py-2 text-right">{canEdit && <button type="button" aria-label="Edit payment" className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-slate-100" disabled={!!busy} onClick={() => editPay(p)}><Pencil className="h-3.5 w-3.5" /></button>}{canEdit && <button type="button" aria-label="Remove payment" className="rounded p-1 text-slate-500 hover:bg-rose-500/10 hover:text-rose-500" disabled={!!busy} onClick={() => removePay(p)}>{busy === p.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}</button>}</td>
          </tr>)}</tbody>
        </table> : <p className="text-sm text-slate-500">No payment received yet.</p>}
      </div>
      {x.notes && <p className="whitespace-pre-line rounded-lg bg-amber-500/5 px-3 py-2 text-xs text-slate-400"><span className="font-medium text-slate-300">Notes: </span>{x.notes}</p>}
    </div>}
  </Modal>;
}
