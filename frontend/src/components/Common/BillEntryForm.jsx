import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { billingMoney } from '../../utils/billingPresentation';
import { BLANK_ENTRY, draftFrom, entryPayload } from '../../utils/billEntry';

/*
 * Bill window → Monthly entry: every column of the entry this bill becomes,
 * filled from the bill and from the entry already saved for that month, all
 * editable in place. Nothing is saved until the button is clicked.
 */

const input = 'mt-1 h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const COLUMNS = [
  ['invoice_number', 'Invoice / reference'], ['customer_amount', 'Customer amount', 'number'],
  ['distributor', 'Distributor'], ['distributor_invoice', 'Distributor invoice'], ['distributor_amount', 'Distributor amount', 'number'],
  ['usage_amount', 'Azure usage amount', 'number'], ['received_amount', 'Amount received', 'number'], ['received_on', 'Received on', 'date'],
];

export default function BillEntryForm({ document, bill, disabled, onSaved }) {
  const [targets, setTargets] = useState(null);
  const [workloadId, setWorkloadId] = useState('');
  const [saved, setSaved] = useState({ key: '', entry: null });
  const [edits, setEdits] = useState({});
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [made, setMade] = useState('');
  const { period } = bill;
  const key = `${workloadId}|${period}|${version}`;

  useEffect(() => {
    let live = true;
    api.billingEntryTargets(document.id).then(t => {
      if (!live) return;
      setTargets(t);
      setWorkloadId(t.workload_id || (t.workloads.length === 1 ? t.workloads[0].id : ''));
    }).catch(e => live && setError(errorMessage(e)));
    return () => { live = false; };
  }, [document.id]);

  useEffect(() => {
    if (!workloadId || !period) return undefined;
    let live = true;
    api.billingEntryDraft(document.id, workloadId, period)
      .then(r => { if (live) { setSaved({ key, entry: r.entry }); setError(''); } })
      .catch(e => live && setError(errorMessage(e)));
    return () => { live = false; };
  }, [document.id, workloadId, period, key]);

  if (!targets) return error ? <p role="alert" className="text-xs text-rose-600">{error}</p> : null;
  if (!targets.workloads.length) return <p className="rounded-lg border border-slate-800 px-3 py-2.5 text-xs text-slate-400">Add a subscription for this customer first (Monthly billing → Subscriptions), then this bill can be made into an entry.</p>;

  const ready = saved.key === key;
  const entry = ready ? saved.entry : null;
  const work = targets.workloads.find(w => w.id === workloadId);
  // What the person typed always wins over what the bill or the saved entry says.
  const value = { ...BLANK_ENTRY, ...draftFrom({ entry, bill, column: targets.column, work }), ...edits };
  const set = (field, v) => { setEdits(e => ({ ...e, [field]: v })); setMade(''); };
  const can = !disabled && !busy && ready && bill.net_amount !== '' && /^[A-Z]{3}$/.test(bill.currency || '');

  const save = async () => {
    setBusy(true); setError(''); setMade('');
    try {
      const r = await api.billingDocumentToEntry(document.id, { ...bill, tax_amount: bill.tax_amount === '' ? '0' : bill.tax_amount, workload_id: workloadId, entry: entryPayload(value, entry) });
      setTargets(t => ({ ...t, entry_id: r.entry_id }));
      setEdits({});
      setVersion(v => v + 1);
      setMade(`${r.created ? 'Entry made' : 'Entry updated'} for ${period}: ${billingMoney(r.amount, bill.currency)}.`);
      onSaved();
    } catch (e) { setError(errorMessage(e)); if (e.response?.status === 409) setVersion(v => v + 1); } finally { setBusy(false); }
  };

  // This sits inside the bill's own form: Enter in a column must not approve the bill.
  const keepEnter = e => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') e.preventDefault(); };
  return <section aria-label="Monthly entry" onKeyDown={keepEnter} className="rounded-lg border border-slate-800 p-4">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <h3 className="text-sm font-semibold text-slate-100">Monthly entry</h3>
      <span className="text-xs text-slate-500">{!workloadId ? 'Choose the subscription this bill is for.' : !ready ? 'Opening the entry…' : entry ? `Updates the ${period} entry already saved.` : `Makes a new entry for ${period}.`}</span>
    </div>
    <div className="mt-3 grid gap-3 sm:grid-cols-2">
      <label className="text-xs text-slate-400">Subscription<select className={input} value={workloadId} onChange={e => { setWorkloadId(e.target.value); setEdits({}); setMade(''); }}><option value="">Choose…</option>{targets.workloads.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>
      <label className="text-xs text-slate-400">Billing type<select className={input} value={value.billing_type} onChange={e => set('billing_type', e.target.value)}>{targets.billing_types.map(t => <option key={t} value={t}>{t}</option>)}</select></label>
      {COLUMNS.map(([field, label, type]) => <label key={field} className="text-xs text-slate-400">{label}{field === targets.column && <span className="ml-1 text-[#c2410c]">from this bill, including tax</span>}
        <input className={`${input} ${type === 'number' ? 'tabular-nums' : ''}`} type={type || 'text'} step={type === 'number' ? '.0001' : undefined} value={value[field] ?? ''} onChange={e => set(field, e.target.value)} /></label>)}
      <label className="text-xs text-slate-400">Amounts are<select className={input} value={value.amount_basis} onChange={e => set('amount_basis', e.target.value)}><option value="gross">Including tax</option><option value="net">Before tax</option><option value="unspecified">Not confirmed from source</option></select></label>
      <label className="text-xs text-slate-400">Status<select className={input} value={value.status} onChange={e => set('status', e.target.value)}><option value="recorded">Recorded — counted in totals</option><option value="needs_review">Needs review — left out of totals</option></select></label>
      <label className="text-xs text-slate-400 sm:col-span-2">Payment remark<input className={input} maxLength={1000} value={value.payment_status} onChange={e => set('payment_status', e.target.value)} /></label>
      <label className="text-xs text-slate-400 sm:col-span-2">Notes<textarea rows={2} maxLength={4000} className={`${input} h-auto py-2`} value={value.notes} onChange={e => set('notes', e.target.value)} /></label>
      <label className="flex items-center gap-2 text-xs text-slate-300 sm:col-span-2"><input type="checkbox" checked={value.cost_scope === 'tenant'} onChange={e => set('cost_scope', e.target.checked ? 'tenant' : 'subscription')} />Distributor amount covers the whole tenant (shared across this month’s bills)</label>
    </div>
    <div className="mt-4 flex flex-wrap items-center gap-3">
      <button type="button" onClick={save} disabled={!can} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50">{busy && <Loader2 className="h-4 w-4 animate-spin" />}{entry ? 'Approve bill and update entry' : 'Approve bill and make entry'}</button>
      {made && <span role="status" className="text-xs font-medium text-emerald-600">{made}</span>}
      {error && <span role="alert" className="text-xs text-rose-600">{error}</span>}
    </div>
  </section>;
}
