import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import {
  AlertCircle, Building2, Check, ChevronDown, Download, FileUp, Info, Layers, Loader2, MoreHorizontal, Pencil, Plus, ReceiptText,
  RotateCcw, Search, Sparkles, StickyNote, Trash2, Undo2, Wallet, X,
} from 'lucide-react';
import {
  bulkImportBillingCustomers, createBillingCustomer, exportBillingEntriesCsv, deleteBillingItem, getBillingLedger, listBillingCustomers, listBillingDistributors,
  saveBillingEntry, saveBillingWorkload, updateBillingCustomer, listBillingExtraCharges, createBillingExtraCharge, listCombinedBills, deleteCombinedBill, deleteBillingExtraCharge,
  updateBillingExtraChargeNotes, listBillingCreditNotes, createBillingCreditNote, updateBillingCreditNote, deleteBillingCreditNote,
} from '../api/client';
import Modal from '../components/Common/Modal';
import { errorMessage } from '../utils/apiError';
import CombinedBillForm from '../components/Common/CombinedBillForm';
import ExtraChargeInvoice from '../components/Common/ExtraChargeInvoice';
import { PAYMENT_STATE_STYLE } from '../utils/extraCharge';
import { useCanAdminister } from '../hooks/useCanAdminister';
import { BillingPage } from '../components/billing-ui/workspace';
import { Avatar } from '../components/billing-ui/crm';
import { Button, Input, Label, NativeSelect } from '../components/shadcn';

/*
 * The billing ledger editor: pick a customer and subscription, then record a
 * bill (monthly entry), an extra charge, or a distributor credit note.
 *
 * A subscription may have several bills in the same month (usage + RI, split
 * invoices). Saving always ADDS a bill unless a row was explicitly opened for
 * editing; the form shows how many bills that subscription already has for
 * the chosen month so nothing is overwritten by accident.
 */

const thisMonth = () => new Date().toISOString().slice(0, 7);
const money = (value, currency = 'INR') => (value == null || value === '' ? '—'
  : `${currency === 'INR' ? '₹' : `${currency} `}${Number(value).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const monthName = key => {
  const [y, m] = String(key).split('-').map(Number);
  return y && m ? new Date(y, m - 1, 1).toLocaleString('en', { month: 'short', year: 'numeric' }) : key;
};
const fieldBox = 'w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm leading-6 text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';

function AddInline({ placeholder, onAdd, busy, onCancel, initial = '', label = 'Add' }) {
  const [value, setValue] = useState(initial);
  const submit = () => { if (value.trim()) onAdd(value.trim()); };
  // A div, not a form: it sits inside the entry form, and nested forms are invalid.
  return (
    <div className="mt-2 flex gap-2">
      <Input autoFocus value={value} onChange={e => setValue(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); submit(); } if (e.key === 'Escape') onCancel(); }} placeholder={placeholder} aria-label={placeholder} />
      <Button type="button" size="sm" className="h-9" onClick={submit} disabled={busy || !value.trim()}>{busy ? <Loader2 className="animate-spin" /> : <Check />}{label}</Button>
      <Button type="button" size="sm" variant="ghost" className="h-9" onClick={onCancel} aria-label="Cancel"><X /></Button>
    </div>
  );
}

/** View and edit the free-text notes on one row of the ledger table. */
function NotesDialog({ title, subtitle, initial, canEdit, onSave, onClose }) {
  const [value, setValue] = useState(initial || '');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await onSave(value.trim()); onClose(); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title={title} subtitle={subtitle} icon={StickyNote} size="md" onClose={onClose} busy={busy}
      footer={canEdit ? <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button><Button onClick={save} disabled={busy || value.trim() === (initial || '').trim()}>{busy ? <Loader2 className="animate-spin" /> : <Check />}Save notes</Button></div> : null}>
      {canEdit
        ? <textarea autoFocus rows={8} maxLength={4000} value={value} onChange={e => setValue(e.target.value)} aria-label="Notes" placeholder="PO reference, approvals, follow-ups, why an amount changed…" className={fieldBox} />
        : <p className="whitespace-pre-wrap text-sm leading-6 text-slate-200">{initial || 'No notes yet.'}</p>}
      {canEdit && <p className="mt-2 text-right text-xs text-slate-500">{value.length} / 4000</p>}
    </Modal>
  );
}

function NotesCell({ notes, onOpen }) {
  return (
    <button type="button" onClick={ev => { ev.stopPropagation(); onOpen(); }} title={notes || 'Add notes'} aria-label={notes ? 'View notes' : 'Add notes'}
      className={`inline-flex max-w-[8rem] items-center gap-1.5 rounded-md px-1.5 py-1 text-left text-xs ${notes ? 'text-slate-300 hover:bg-slate-800' : 'text-slate-600 hover:bg-slate-800 hover:text-slate-300'}`}>
      <StickyNote className={`h-3.5 w-3.5 shrink-0 ${notes ? 'text-amber-500' : ''}`} /><span className="truncate">{notes || 'Add'}</span>
    </button>
  );
}

function Section({ step, title, hint, children, aside }) {
  return (
    <section className="space-y-3 border-t border-slate-800 px-5 py-4 first:border-t-0">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5">
          {step && <span className="grid h-5 w-5 place-items-center rounded-full bg-slate-800 text-[11px] font-semibold text-slate-300">{step}</span>}
          <div><h3 className="text-sm font-semibold text-slate-100">{title}</h3>{hint && <p className="text-xs text-slate-500">{hint}</p>}</div>
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Stat({ label, value, tone = 'text-slate-100' }) {
  return <div className="min-w-0"><p className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</p><p className={`mt-0.5 truncate text-base font-semibold tabular-nums ${tone}`}>{value}</p></div>;
}

const TYPE_BADGE = {
  entry: 'bg-slate-800 text-slate-300', extra: 'bg-[#ffedd5] text-[#9a3412]', cn: 'bg-violet-600 text-white', bill: 'bg-[#ea580c] text-white',
};

const TENANT = '__tenant__';
const BILLING_TYPES = ['Azure usage', 'Monthly RI', 'One-time RI', 'Savings plan', 'Licence / subscription', 'Marketplace', 'Other'];
const EXTRA_KINDS = ['Implementation', 'Migration', 'Consulting', 'Support', 'Licence', 'Training', 'Bandwidth', 'Other'];
const CN_REASONS = ['Rate correction', 'RI / savings plan refund', 'Promotion / incentive', 'Over-billing', 'Cancellation', 'Other'];
const EMPTY = { notes: '', is_cn: false, cn_number: '', cn_date: '', reason: 'Rate correction', is_extra: false, billing_type: 'Azure usage', charge_type: 'Implementation', description: '', period: thisMonth(), invoice_number: '', customer_amount: '', distributor: '', distributor_invoice: '', distributor_amount: '', received_amount: '', received_on: '', payment_status: '', currency: 'INR', amount_basis: 'net', invoice_date: '', due_date: '' };

export default function BillingEntries() {
  const canEdit = useCanAdminister();
  const [params, setParams] = useSearchParams();
  const [customers, setCustomers] = useState(null);
  const [customerId, setCustomerId] = useState(params.get('customer') || '');
  const [ledger, setLedger] = useState(null);
  const [workloadId, setWorkloadId] = useState('');
  const [form, setForm] = useState(() => (params.get('mode') === 'cn' ? { ...EMPTY, is_cn: true } : EMPTY));
  const [distributors, setDistributors] = useState(['Savex', 'Redington', 'Tata', 'Ingram', 'Tech Data']);
  const [adding, setAdding] = useState(params.get('new') === 'customer' ? 'customer' : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [toolsOpen, setToolsOpen] = useState(false);
  const [subMenu, setSubMenu] = useState(false);
  const [showPayment, setShowPayment] = useState(false);
  // True while 'Amount received' still holds the billed amount we filled in;
  // it then follows the billed amount until the user types their own figure.
  const [recvAuto, setRecvAuto] = useState(false);
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState('all');
  const fileRef = useRef(null);
  const formRef = useRef(null);

  const download = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const a = Object.assign(document.createElement('a'), { href: url, download: name });
    a.click();
    URL.revokeObjectURL(url);
  };
  const exportCsv = async () => {
    try { download(await exportBillingEntriesCsv(customerId), 'billing-entries.csv'); } catch (e) { toast.error(errorMessage(e)); }
  };
  const template = () => download(new Blob(['Customer,Subscription,Owner\nAcme Ltd,Acme Production,Ravi Kumar\nAcme Ltd,Acme Dev,Ravi Kumar\nBeta Corp,Beta Main,Meera Shah\n'], { type: 'text/csv' }), 'customers-template.csv');
  const importCsv = async file => {
    if (!file) return;
    setBusy(true);
    try {
      const r = await bulkImportBillingCustomers(file);
      toast.success(`${r.rows} rows · ${r.customers_created} new customers · ${r.subscriptions_created} new subscriptions · ${r.owners_updated} owners updated`);
      const d = await listBillingCustomers();
      setCustomers((d.items || []).filter(c => !c.archived));
      if (customerId) setLedger(await getBillingLedger(customerId));
    } catch (e) { toast.error(errorMessage(e)); } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  useEffect(() => {
    listBillingCustomers().then(d => setCustomers((d.items || []).filter(c => !c.archived))).catch(e => setError(errorMessage(e)));
    listBillingDistributors().then(d => setDistributors(d.distributors)).catch(() => {});
  }, []);

  useEffect(() => {
    if (!customerId) return undefined;
    let live = true;
    getBillingLedger(customerId).then(d => {
      if (!live) return;
      setLedger(d);
      const subs = (d.workloads || []).filter(w => !w.archived);
      setWorkloadId(current => (subs.some(w => w.id === current) ? current : subs[0]?.id || ''));
    }).catch(e => live && setError(errorMessage(e)));
    return () => { live = false; };
  }, [customerId]);

  const subscriptions = useMemo(() => (ledger?.workloads || []).filter(w => !w.archived), [ledger]);
  const [extras, setExtras] = useState(null);
  const [invoiceFor, setInvoiceFor] = useState('');
  const [bills, setBills] = useState(null);
  const [credits, setCredits] = useState(null);
  const [editingBill, setEditingBill] = useState(null);
  const [editingEntry, setEditingEntry] = useState(null);
  const [editingCn, setEditingCn] = useState(null);
  const [showNotes, setShowNotes] = useState(false);
  const [notesFor, setNotesFor] = useState(null);
  useEffect(() => {
    if (!customerId) return undefined;
    let live = true;
    listCombinedBills(customerId).then(d => { if (live) setBills(d.items || []); }).catch(() => { if (live) setBills([]); });
    listBillingExtraCharges(customerId).then(d => { if (live) setExtras(d.items || []); }).catch(e => { if (live) { setExtras([]); toast.error(errorMessage(e)); } });
    listBillingCreditNotes(customerId).then(d => { if (live) setCredits(d.items || []); }).catch(() => { if (live) setCredits([]); });
    return () => { live = false; };
  }, [customerId]);

  const mode = form.is_cn ? 'cn' : form.is_extra ? 'extra' : 'entry';
  const resetForm = (next = mode) => {
    setEditingCn(null);
    setEditingEntry(null);
    setForm(prev => ({ ...EMPTY, period: prev.period, currency: prev.currency, distributor: prev.distributor, amount_basis: prev.amount_basis === 'unspecified' ? 'net' : prev.amount_basis, is_extra: next === 'extra', is_cn: next === 'cn', charge_type: prev.charge_type, billing_type: prev.billing_type, reason: prev.reason }));
    setShowNotes(false);
    setShowPayment(false);
    setRecvAuto(false);
    setError('');
  };
  const entries = useMemo(() => (ledger?.entries || []).filter(e => !e.archived).sort((a, b) => b.period.localeCompare(a.period)), [ledger]);
  const sameMonth = mode === 'entry' && workloadId && workloadId !== TENANT
    ? entries.filter(e => e.workload_id === workloadId && e.period === form.period && e.id !== editingEntry?.id) : [];
  const profit = form.customer_amount !== '' && form.distributor_amount !== '' ? Number(form.customer_amount) - Number(form.distributor_amount) : null;
  const set = patch => setForm(prev => ({ ...prev, ...patch }));
  const togglePayment = () => {
    if (!showPayment && form.received_amount === '' && form.customer_amount !== '') {
      set({ received_amount: form.customer_amount, received_on: form.received_on || new Date().toLocaleDateString('en-CA') });
      setRecvAuto(true);
    }
    setShowPayment(!showPayment);
  };

  const chooseCustomer = id => {
    setCustomerId(id);
    setLedger(null);
    setExtras(null); setBills(null); setCredits(null);
    setEditingEntry(null); setEditingCn(null); setEditingBill(null);
    setParams(prev => { const next = new URLSearchParams(prev); if (id) next.set('customer', id); else next.delete('customer'); return next; }, { replace: true });
  };

  const addCustomer = async name => {
    setBusy(true);
    try {
      const created = await createBillingCustomer({ name });
      setCustomers(list => [...(list || []), created].sort((a, b) => a.name.localeCompare(b.name)));
      chooseCustomer(created.id);
      setAdding('');
      toast.success(`Customer ${name} added`);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };

  const addSubscription = async name => {
    setBusy(true);
    try {
      const created = await saveBillingWorkload(customerId, null, { name });
      setLedger(prev => ({ ...prev, workloads: [...(prev?.workloads || []), created] }));
      setWorkloadId(created.id);
      setAdding('');
      toast.success(`Subscription ${name} added`);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };

  const addDistributor = name => {
    setDistributors(list => (list.some(d => d.toLowerCase() === name.toLowerCase()) ? list : [...list, name]));
    set({ distributor: name });
    setAdding('');
  };

  const renameCustomer = async name => {
    const current = (customers || []).find(c => c.id === customerId);
    if (!current || name === current.name) { setAdding(''); return; }
    setBusy(true);
    try {
      const saved = await updateBillingCustomer(customerId, { name, company: current.company || '', contact_email: current.contact_email || '', notes: current.notes || '' });
      setCustomers(list => (list || []).map(c => (c.id === customerId ? { ...c, ...saved } : c)).sort((a, b) => a.name.localeCompare(b.name)));
      setAdding('');
      toast.success('Customer renamed');
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  const renameSubscription = async name => {
    const sub = subscriptions.find(w => w.id === workloadId);
    if (!sub || name === sub.name) { setAdding(''); return; }
    setBusy(true);
    try {
      const fields = ['po_id', 'po_date', 'period_start', 'period_end', 'frequency', 'plan_name', 'requirement_id', 'distributor', 'notes'];
      const body = { name, owner: sub.owner || '', revision: sub.revision, ...Object.fromEntries(fields.map(f => [f, sub[f] ?? ''])) };
      await saveBillingWorkload(customerId, sub.id, body);
      setLedger(await getBillingLedger(customerId));
      setAdding('');
      toast.success('Subscription renamed');
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };

  const subName = id => subscriptions.find(w => w.id === id)?.name || (ledger?.workloads || []).find(w => w.id === id)?.name || '—';
  const removeEntry = async entry => {
    if (!window.confirm(`Delete bill ${entry.invoice_number || ''} (${monthName(entry.period)}, ${subName(entry.workload_id)})? This cannot be undone.`)) return;
    try {
      await deleteBillingItem('entry', entry.id);
      if (editingEntry?.id === entry.id) resetForm('entry');
      setLedger(await getBillingLedger(customerId));
      toast.success('Bill deleted');
    } catch (e) { toast.error(errorMessage(e)); }
  };
  const removeSubscription = async () => {
    setSubMenu(false);
    const sub = subscriptions.find(w => w.id === workloadId);
    if (!sub) return;
    const count = entries.filter(e => e.workload_id === sub.id).length;
    if (!window.confirm(`Delete subscription "${sub.name}" and its ${count} bill${count === 1 ? '' : 's'}? This cannot be undone.`)) return;
    try { await deleteBillingItem('workload', sub.id); setWorkloadId(''); setLedger(await getBillingLedger(customerId)); toast.success('Subscription deleted'); } catch (e) { toast.error(errorMessage(e)); }
  };

  const focusForm = () => formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  const edit = entry => {
    setWorkloadId(entry.workload_id);
    setEditingEntry(entry);
    setEditingCn(null);
    setForm({
      ...EMPTY,
      period: entry.period, invoice_number: entry.invoice_number || '', customer_amount: entry.customer_amount ?? '',
      billing_type: entry.billing_type || 'Azure usage', distributor: entry.distributor || '', distributor_invoice: entry.distributor_invoice || '', distributor_amount: entry.distributor_amount ?? '', currency: entry.currency || 'INR',
      amount_basis: entry.amount_basis || 'unspecified',
      received_amount: entry.received_amount ?? '', received_on: entry.received_on || '', payment_status: entry.payment_status || '',
      notes: entry.notes || '',
    });
    setShowNotes(Boolean(entry.notes));
    setShowPayment(entry.received_amount != null || Boolean(entry.payment_status));
    setRecvAuto(false);
    focusForm();
  };
  const editCn = cn => {
    setEditingCn(cn.id);
    setEditingEntry(null);
    if (cn.workload_id) setWorkloadId(cn.workload_id);
    setForm({ ...EMPTY, is_cn: true, period: cn.period, customer_amount: cn.amount, currency: cn.currency, amount_basis: cn.amount_basis, distributor: cn.distributor || '', cn_number: cn.cn_number || '', cn_date: cn.cn_date || '', reason: cn.reason || 'Other', notes: cn.notes || '' });
    setShowNotes(Boolean(cn.notes));
    focusForm();
  };

  const save = async event => {
    event.preventDefault();
    if (form.is_cn) {
      if (!customerId) return;
      if (!(Number(form.customer_amount) > 0)) { setError('Enter the credit note amount.'); return; }
      setBusy(true); setError('');
      try {
        const body = {
          period: form.period, amount: form.customer_amount, currency: form.currency, amount_basis: form.amount_basis === 'gross' ? 'gross' : 'net',
          distributor: form.distributor.trim(), cn_number: form.cn_number.trim(), cn_date: form.cn_date || '', reason: form.reason,
          workload_id: workloadId && workloadId !== TENANT ? workloadId : '', notes: form.notes.trim(),
        };
        const saved = editingCn ? await updateBillingCreditNote(editingCn, body) : await createBillingCreditNote(customerId, body);
        setCredits(list => [saved, ...(list || []).filter(c => c.id !== saved.id)]);
        if (form.distributor) addDistributor(form.distributor);
        toast.success(editingCn ? 'Credit note updated' : 'Credit note saved');
        resetForm('cn');
      } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
      return;
    }
    if (form.is_extra) {
      if (!customerId) return;
      if (!(Number(form.customer_amount) > 0)) { setError('Enter our billing amount for the extra charge.'); return; }
      setBusy(true); setError('');
      try {
        const saved = await createBillingExtraCharge(customerId, {
          period: form.period, charge_type: form.charge_type, description: form.description.trim(), invoice_number: form.invoice_number.trim(),
          amount: form.customer_amount, currency: form.currency, amount_basis: form.amount_basis === 'net' ? 'net' : 'gross',
          distributor: form.distributor.trim(), distributor_invoice: form.distributor_invoice.trim(), distributor_amount: form.distributor_amount === '' ? null : form.distributor_amount,
          notes: form.notes.trim(), invoice_date: form.invoice_date || null, due_date: form.due_date || null,
          ...(Number(form.received_amount) > 0 ? { received_amount: form.received_amount, received_on: form.received_on || null, payment_reference: form.payment_status.trim().slice(0, 200) } : {}),
        });
        setExtras(list => [saved, ...(list || [])]);
        toast.success('Extra charge saved');
        resetForm('extra');
      } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
      return;
    }
    if (!workloadId) return;
    setBusy(true);
    setError('');
    try {
      const body = {
        period: form.period, currency: form.currency, billing_type: form.billing_type, amount_basis: form.amount_basis,
        invoice_number: form.invoice_number.trim(),
        customer_amount: form.customer_amount === '' ? null : form.customer_amount,
        distributor: form.distributor.trim(), distributor_invoice: form.distributor_invoice.trim(),
        distributor_amount: form.distributor_amount === '' ? null : form.distributor_amount,
        received_amount: form.received_amount === '' ? null : form.received_amount,
        received_on: form.received_on || '',
        payment_status: form.payment_status.trim(),
        notes: form.notes.trim(),
        ...(editingEntry ? { revision: editingEntry.revision, usage_amount: editingEntry.usage_amount, status: editingEntry.status } : {}),
      };
      await saveBillingEntry(workloadId, editingEntry?.id, body);
      setLedger(await getBillingLedger(customerId));
      if (form.distributor) addDistributor(form.distributor);
      toast.success(editingEntry ? 'Bill updated' : sameMonth.length ? `Bill added — ${sameMonth.length + 1} bills for ${monthName(form.period)}` : 'Bill saved');
      resetForm('entry');
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };

  const extraRows = (extras || []).map(x => ({ ...x, _kind: 'extra' }));
  const billRows = (bills || []).map(b => ({ ...b, _kind: 'bill', amount: b.lines.reduce((t, l) => t + Number(l.amount), 0), distributor_amount: b.lines.some(l => l.distributor_amount != null) ? b.lines.reduce((t, l) => t + Number(l.distributor_amount || 0), 0) : null }));
  const cnRows = (credits || []).map(c => ({ ...c, _kind: 'cn' }));
  const entryRows = entries.map(e => ({ ...e, _kind: 'entry' }));
  const allRows = [...entryRows, ...extraRows, ...billRows, ...cnRows];
  const billedOf = r => (r._kind === 'cn' ? 0 : Number(r._kind === 'entry' ? r.customer_amount : r.amount) || 0);
  const costOf = r => (r._kind === 'cn' ? -(Number(r.amount) || 0) : Number(r.distributor_amount) || 0);
  const q = query.trim().toLowerCase();
  const visible = allRows.filter(r => (kind === 'all' || r._kind === kind) && (!q || [r.invoice_number, r.cn_number, r.distributor, r.distributor_invoice, r.notes, r.payment_status, r.description, r.charge_type, r.reason, r.billing_type, r.workload_id && subName(r.workload_id), monthName(r.period)].some(v => (v || '').toLowerCase().includes(q))));
  const months = (() => {
    const map = new Map();
    for (const r of visible) {
      if (!map.has(r.period)) map.set(r.period, []);
      map.get(r.period).push(r);
    }
    const order = { entry: 0, bill: 1, extra: 2, cn: 3 };
    return [...map.entries()].sort((a, b) => b[0].localeCompare(a[0])).map(([period, list]) => ({ period, rows: list.sort((a, b) => order[a._kind] - order[b._kind] || subName(a.workload_id).localeCompare(subName(b.workload_id))) }));
  })();
  const totals = allRows.reduce((t, r) => ({ billed: t.billed + billedOf(r), cost: t.cost + (r._kind === 'cn' ? 0 : costOf(r)), credit: t.credit + (r._kind === 'cn' ? Number(r.amount) || 0 : 0), due: t.due + (r._kind === 'entry' && r.customer_amount != null ? Math.max(Number(r.customer_amount) - Number(r.received_amount || 0), 0) : r._kind === 'extra' ? Number(r.balance || 0) : 0) }), { billed: 0, cost: 0, credit: 0, due: 0 });
  const counts = allRows.reduce((c, r) => ({ ...c, [r._kind]: (c[r._kind] || 0) + 1 }), {});

  const removeCn = async cn => {
    if (!window.confirm(`Delete credit note ${cn.cn_number || ''} for ${monthName(cn.period)}? This cannot be undone.`)) return;
    try { await deleteBillingCreditNote(cn.id); setCredits(list => list.filter(c => c.id !== cn.id)); if (editingCn === cn.id) resetForm('cn'); toast.success('Credit note deleted'); } catch (err) { toast.error(errorMessage(err)); }
  };
  const removeExtra = async x => {
    if (!window.confirm(`Delete the ${x.charge_type} charge for ${monthName(x.period)}?`)) return;
    try { await deleteBillingExtraCharge(x.id); setExtras(list => list.filter(i => i.id !== x.id)); toast.success('Extra charge deleted'); } catch (err) { toast.error(errorMessage(err)); }
  };
  const removeBill = async b => {
    if (!window.confirm(`Delete the tenant bill for ${monthName(b.period)}?`)) return;
    try { await deleteCombinedBill(b.id); setBills(list => list.filter(i => i.id !== b.id)); toast.success('Tenant bill deleted'); } catch (err) { toast.error(errorMessage(err)); }
  };
  const saveRowNotes = async (row, notes) => {
    if (row._kind === 'cn') {
      const saved = await updateBillingCreditNote(row.id, { period: row.period, amount: row.amount, currency: row.currency, amount_basis: row.amount_basis, distributor: row.distributor, cn_number: row.cn_number, cn_date: row.cn_date, reason: row.reason, workload_id: row.workload_id, notes });
      setCredits(list => list.map(c => (c.id === saved.id ? saved : c)));
    } else if (row._kind === 'extra') {
      await updateBillingExtraChargeNotes(row.id, notes);
      setExtras(list => list.map(x => (x.id === row.id ? { ...x, notes } : x)));
    } else {
      const fields = ['period', 'currency', 'invoice_number', 'customer_amount', 'distributor_amount', 'usage_amount', 'payment_status', 'amount_basis', 'status', 'distributor', 'distributor_invoice', 'billing_type', 'received_amount', 'received_on', 'revision'];
      await saveBillingEntry(row.workload_id, row.id, { ...Object.fromEntries(fields.map(f => [f, row[f] ?? (['customer_amount', 'distributor_amount', 'usage_amount', 'received_amount'].includes(f) ? null : '')])), notes });
      setLedger(await getBillingLedger(customerId));
    }
    toast.success('Notes saved');
  };
  const currency = entries[0]?.currency || form.currency;
  const customer = (customers || []).find(c => c.id === customerId);
  const editingLabel = editingEntry ? `Editing ${editingEntry.invoice_number || 'bill'} · ${monthName(editingEntry.period)}` : editingCn ? 'Editing credit note' : '';
  const modeTone = mode === 'cn' ? 'bg-violet-600 hover:bg-violet-700' : '';

  const rowSubject = r => {
    if (r._kind === 'entry') return <><span className="font-medium text-slate-100">{subName(r.workload_id)}</span>{r.billing_type && r.billing_type !== 'Azure usage' && <span className="ml-1.5 rounded-full bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-500">{r.billing_type}</span>}</>;
    if (r._kind === 'extra') return <><span className={`mr-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${TYPE_BADGE.extra}`}>Extra · {r.charge_type}</span><span className="text-slate-300">{r.description}</span></>;
    if (r._kind === 'cn') return <><span className={`mr-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${TYPE_BADGE.cn}`}>CN</span><span className="text-slate-300">{r.reason}{r.workload_id ? ` · ${subName(r.workload_id)}` : ''}</span></>;
    return <><span className={`mr-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${TYPE_BADGE.bill}`}>Tenant bill</span><span className="text-xs text-slate-400">{r.lines.map(l => l.type).join(' · ')}</span></>;
  };
  const openRow = r => {
    if (r._kind === 'extra') { setInvoiceFor(r.id); return; }
    if (!canEdit) return;
    if (r._kind === 'entry') edit(r);
    else if (r._kind === 'cn') editCn(r);
    else if (r._kind === 'bill') { setWorkloadId(TENANT); setEditingBill(r); focusForm(); }
  };
  const deleteRow = r => (r._kind === 'entry' ? removeEntry(r) : r._kind === 'cn' ? removeCn(r) : r._kind === 'extra' ? removeExtra(r) : removeBill(r));
  const isActive = r => (r._kind === 'entry' && editingEntry?.id === r.id) || (r._kind === 'cn' && editingCn === r.id) || (r._kind === 'bill' && editingBill?.id === r.id);

  return (
    <BillingPage
      title="Billing entries"
      description="Record customer bills, extra charges and distributor credit notes. A subscription can have any number of bills in a month."
      actions={<div className="relative">
        <Button variant="outline" size="sm" onClick={() => setToolsOpen(v => !v)} aria-expanded={toolsOpen} aria-haspopup="menu"><MoreHorizontal />Import / export<ChevronDown /></Button>
        {toolsOpen && <>
          <div className="fixed inset-0 z-10" onClick={() => setToolsOpen(false)} aria-hidden="true" />
          <div role="menu" className="absolute right-0 z-20 mt-1 w-56 rounded-lg border border-slate-700 bg-slate-900 p-1 shadow-xl">
            <button role="menuitem" type="button" onClick={() => { setToolsOpen(false); exportCsv(); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-slate-200 hover:bg-slate-800"><Download className="h-4 w-4" />Export entries (CSV)</button>
            {canEdit && <button role="menuitem" type="button" disabled={busy} onClick={() => { setToolsOpen(false); fileRef.current?.click(); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-slate-200 hover:bg-slate-800"><FileUp className="h-4 w-4" />Import customers (CSV)</button>}
            <button role="menuitem" type="button" onClick={() => { setToolsOpen(false); template(); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-slate-200 hover:bg-slate-800"><Download className="h-4 w-4" />Download import template</button>
          </div>
        </>}
        <input ref={fileRef} type="file" accept=".csv,text/csv" className="hidden" onChange={e => importCsv(e.target.files?.[0])} />
      </div>}
    >
      {/* Context bar: who are we billing */}
      <section className="rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="grid gap-4 p-4 sm:p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] lg:items-end">
          <div className="min-w-0">
            <div className="flex items-center justify-between"><Label htmlFor="be-customer">Customer</Label>{canEdit && adding !== 'customer' && <button type="button" onClick={() => setAdding('customer')} className="inline-flex items-center gap-1 text-xs font-medium text-[#c2410c] hover:underline"><Plus className="h-3 w-3" />New</button>}</div>
            <div className="mt-1.5 flex items-center gap-2.5">
              {customer ? <Avatar name={customer.name} size="sm" /> : <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-800 text-slate-500"><Building2 className="h-4 w-4" /></span>}
<div className="min-w-0 flex-1"><NativeSelect id="be-customer" value={customerId} onChange={e => chooseCustomer(e.target.value)} disabled={!customers}>
                <option value="">{customers ? 'Choose a customer' : 'Loading…'}</option>
                {(customers || []).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
              </NativeSelect></div>
              {canEdit && customerId && !adding && <button type="button" title="Rename customer" aria-label="Rename customer" onClick={() => setAdding('rename-customer')} className="rounded-md p-2 text-slate-500 hover:bg-slate-800 hover:text-[#c2410c]"><Pencil className="h-3.5 w-3.5" /></button>}
            </div>
            {adding === 'customer' && <AddInline placeholder="Customer name" busy={busy} onAdd={addCustomer} onCancel={() => setAdding('')} />}
            {adding === 'rename-customer' && <AddInline placeholder="New customer name" label="Save" initial={customer?.name || ''} busy={busy} onAdd={renameCustomer} onCancel={() => setAdding('')} />}
          </div>
          <div className="min-w-0">
            <div className="flex items-center justify-between"><Label htmlFor="be-sub">Subscription</Label>{canEdit && customerId && adding !== 'sub' && <button type="button" onClick={() => setAdding('sub')} className="inline-flex items-center gap-1 text-xs font-medium text-[#c2410c] hover:underline"><Plus className="h-3 w-3" />New</button>}</div>
            <div className="relative mt-1.5 flex items-center gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-800 text-slate-400"><Layers className="h-4 w-4" /></span>
              <div className="min-w-0 flex-1"><NativeSelect id="be-sub" value={workloadId} onChange={e => { setWorkloadId(e.target.value); setEditingEntry(null); }} disabled={!customerId || !ledger}>
                <option value="">{!customerId ? 'Choose a customer first' : !ledger ? 'Loading…' : subscriptions.length ? 'Choose a subscription' : 'No subscriptions yet — add one'}</option>
                {subscriptions.map(w => <option key={w.id} value={w.id}>{w.name}{w.owner ? ` · ${w.owner}` : ''}</option>)}
                {subscriptions.length > 0 && <option value={TENANT}>★ Whole tenant — one bill split by type / subscription</option>}
              </NativeSelect></div>
              {canEdit && workloadId && workloadId !== TENANT && !adding && <>
                <button type="button" aria-label="Subscription actions" aria-expanded={subMenu} onClick={() => setSubMenu(v => !v)} className="rounded-md p-2 text-slate-500 hover:bg-slate-800 hover:text-slate-200"><MoreHorizontal className="h-4 w-4" /></button>
                {subMenu && <>
                  <div className="fixed inset-0 z-10" onClick={() => setSubMenu(false)} aria-hidden="true" />
                  <div role="menu" className="absolute right-0 top-10 z-20 w-52 rounded-lg border border-slate-700 bg-slate-900 p-1 shadow-xl">
                    <button role="menuitem" type="button" onClick={() => { setSubMenu(false); setAdding('rename-sub'); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-slate-200 hover:bg-slate-800"><Pencil className="h-4 w-4" />Rename subscription</button>
                    <button role="menuitem" type="button" onClick={removeSubscription} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-rose-400 hover:bg-rose-500/10"><Trash2 className="h-4 w-4" />Delete subscription…</button>
                  </div>
                </>}
              </>}
            </div>
            {adding === 'rename-sub' && <AddInline placeholder="New subscription name" label="Save" initial={subscriptions.find(w => w.id === workloadId)?.name || ''} busy={busy} onAdd={renameSubscription} onCancel={() => setAdding('')} />}
            {adding === 'sub' && <AddInline placeholder="Subscription name" busy={busy} onAdd={addSubscription} onCancel={() => setAdding('')} />}
          </div>
          {customerId && <div className="grid grid-cols-4 gap-4 rounded-lg border border-slate-800 bg-slate-950/40 px-4 py-2.5 lg:min-w-[30rem]">
            <Stat label="Billed" value={money(totals.billed, currency)} />
            <Stat label="Distributor" value={money(totals.cost - totals.credit, currency)} />
            <Stat label="Profit" value={money(totals.billed - totals.cost + totals.credit, currency)} tone={totals.billed - totals.cost + totals.credit >= 0 ? 'text-emerald-500' : 'text-rose-500'} />
            <Stat label="Due" value={money(totals.due, currency)} tone={totals.due > 0.005 ? 'text-amber-500' : 'text-slate-100'} />
          </div>}
        </div>
      </section>

      {!customerId ? (
        <div className="rounded-xl border border-dashed border-slate-700 px-6 py-16 text-center">
          <ReceiptText className="mx-auto h-8 w-8 text-slate-500" />
          <h2 className="mt-3 font-semibold text-slate-200">Choose a customer to start</h2>
          <p className="mx-auto mt-1 max-w-md text-sm text-slate-400">Pick a customer above to see every bill, extra charge and credit note, and to add new ones.</p>
        </div>
      ) : (
        <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,27rem)_minmax(0,1fr)]">
          {/* ---------- form ---------- */}
          <div ref={formRef} className="scroll-mt-6 overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm xl:sticky xl:top-4">
            {workloadId === TENANT ? <div className="p-5"><CombinedBillForm key={editingBill?.id || 'new'} customerId={customerId} subscriptions={subscriptions} distributors={distributors} existing={editingBill} period={form.period} monthHasEntries={entries.some(e => e.period === (editingBill?.period || form.period))} onCancel={editingBill ? () => setEditingBill(null) : undefined} onSaved={saved => { setBills(list => [saved, ...(list || []).filter(b => b.id !== saved.id)]); setEditingBill(null); }} /></div> : (
              <form onSubmit={save}>
                <div className="border-b border-slate-800 p-4">
                  <div role="radiogroup" aria-label="Record type" className="grid grid-cols-3 gap-1 rounded-lg bg-slate-950/60 p-1">
                    {[['entry', 'Bill', ReceiptText], ['extra', 'Extra charge', Sparkles], ['cn', 'Credit note', Undo2]].map(([key, label, Icon]) => (
                      <button key={key} type="button" role="radio" aria-checked={mode === key} onClick={() => mode !== key && resetForm(key)}
                        className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2 py-2 text-xs font-semibold transition ${mode === key ? (key === 'cn' ? 'bg-violet-600 text-white shadow-sm' : 'bg-[#ea580c] text-white shadow-sm') : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'}`}>
                        <Icon className="h-3.5 w-3.5" />{label}
                      </button>
                    ))}
                  </div>
                  {editingLabel
                    ? <div className="mt-3 flex items-center justify-between gap-2 rounded-lg border border-sky-500/30 bg-sky-500/5 px-3 py-2 text-xs text-sky-500"><span className="inline-flex items-center gap-1.5 font-medium"><Pencil className="h-3.5 w-3.5" />{editingLabel}</span><button type="button" onClick={() => resetForm()} className="inline-flex items-center gap-1 font-medium hover:underline"><Plus className="h-3 w-3" />New instead</button></div>
                    : <p className="mt-2.5 text-xs text-slate-500">{mode === 'cn' ? 'Money the distributor gave back. Lowers your cost for the month; what you billed is unchanged.' : mode === 'extra' ? 'One-off charge for the customer — implementation, migration, bandwidth… No subscription needed.' : `New bill for ${subName(workloadId) === '—' ? 'the selected subscription' : subName(workloadId)}.`}</p>}
                </div>

                <Section step="1" title={mode === 'cn' ? 'Credit note' : mode === 'extra' ? 'Charge' : 'Bill'}>
                  {mode === 'entry' && sameMonth.length > 0 && <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs">
                    <p className="flex items-center gap-1.5 font-semibold text-amber-600"><Info className="h-3.5 w-3.5" />{sameMonth.length} bill{sameMonth.length === 1 ? '' : 's'} already in {monthName(form.period)} for this subscription</p>
                    <ul className="mt-2 space-y-1">{sameMonth.map(e => <li key={e.id} className="flex items-center justify-between gap-2 text-slate-300"><span className="truncate">{e.invoice_number || 'No invoice no.'} · {e.billing_type}</span><span className="flex shrink-0 items-center gap-2 tabular-nums">{money(e.customer_amount, e.currency)}{canEdit && <button type="button" onClick={() => edit(e)} className="text-[#c2410c] hover:underline">Edit</button>}</span></li>)}</ul>
                    <p className="mt-2 text-slate-500">{editingEntry ? 'You are editing a different bill.' : `Saving adds bill #${sameMonth.length + 1}. It does not replace these.`}</p>
                  </div>}
                  {mode === 'extra' && <div className="grid grid-cols-2 gap-3">
                    <div><Label htmlFor="be-xtype">Type</Label><NativeSelect id="be-xtype" className="mt-1.5" value={form.charge_type} onChange={e => set({ charge_type: e.target.value })}>{EXTRA_KINDS.map(t => <option key={t}>{t}</option>)}</NativeSelect></div>
                    <div><Label htmlFor="be-xdesc">Description</Label><Input id="be-xdesc" className="mt-1.5" value={form.description} onChange={e => set({ description: e.target.value })} placeholder="e.g. Bandwidth charge" /></div>
                    <div><Label htmlFor="be-xinv-date">Invoice date</Label><Input id="be-xinv-date" className="mt-1.5" type="date" value={form.invoice_date} onChange={e => set({ invoice_date: e.target.value })} /></div>
                    <div><Label htmlFor="be-xdue">Payment due by</Label><Input id="be-xdue" className="mt-1.5" type="date" value={form.due_date} onChange={e => set({ due_date: e.target.value })} /></div>
                  </div>}
                  {mode === 'cn' && <div className="grid grid-cols-2 gap-3">
                    <div><Label htmlFor="be-cn-no">CN number</Label><Input id="be-cn-no" className="mt-1.5" value={form.cn_number} onChange={e => set({ cn_number: e.target.value })} placeholder="e.g. CN-2291" /></div>
                    <div><Label htmlFor="be-cn-date">CN date</Label><Input id="be-cn-date" className="mt-1.5" type="date" value={form.cn_date} onChange={e => set({ cn_date: e.target.value })} /></div>
                    <div className="col-span-2"><Label htmlFor="be-cn-reason">Reason</Label><NativeSelect id="be-cn-reason" className="mt-1.5" value={form.reason} onChange={e => set({ reason: e.target.value })}>{CN_REASONS.map(r => <option key={r}>{r}</option>)}</NativeSelect></div>
                  </div>}
                  <div className="grid grid-cols-2 gap-3">
                    <div><Label htmlFor="be-month">Month</Label><Input id="be-month" className="mt-1.5" type="month" required value={form.period} onChange={e => set({ period: e.target.value })} /></div>
                    {mode !== 'cn' ? <div><Label htmlFor="be-invoice">Our invoice no.</Label><Input id="be-invoice" className="mt-1.5" value={form.invoice_number} onChange={e => set({ invoice_number: e.target.value })} placeholder="e.g. INV-1042" /></div>
                      : <div><Label htmlFor="be-currency">Currency</Label><NativeSelect id="be-currency" className="mt-1.5" value={form.currency} onChange={e => set({ currency: e.target.value })}>{['INR', 'USD', 'EUR', 'GBP'].map(c => <option key={c}>{c}</option>)}</NativeSelect></div>}
                  </div>
                  <div className={`grid gap-3 ${mode === 'cn' ? 'grid-cols-1' : 'grid-cols-[minmax(0,1fr)_6rem]'}`}>
                    <div><Label htmlFor="be-billed">{mode === 'cn' ? 'Credit note amount' : 'Our billing amount'}</Label><Input id="be-billed" className="mt-1.5 text-base font-semibold tabular-nums" type="number" step="0.01" inputMode="decimal" value={form.customer_amount} onChange={e => set({ customer_amount: e.target.value, ...(recvAuto && mode === 'entry' ? { received_amount: e.target.value } : {}) })} placeholder="0.00" /></div>
                    {mode !== 'cn' && <div><Label htmlFor="be-currency">Currency</Label><NativeSelect id="be-currency" className="mt-1.5" value={form.currency} onChange={e => set({ currency: e.target.value })}>{['INR', 'USD', 'EUR', 'GBP'].map(c => <option key={c}>{c}</option>)}</NativeSelect></div>}
                  </div>
                  {mode === 'entry' && <div><Label htmlFor="be-type">Bill type</Label><NativeSelect id="be-type" className="mt-1.5" value={form.billing_type} onChange={e => set({ billing_type: e.target.value })}>{BILLING_TYPES.map(t => <option key={t}>{t}</option>)}</NativeSelect></div>}
                </Section>

                <Section step="2" title={mode === 'cn' ? 'Issued by' : 'Distributor'} aside={adding !== 'dist' && <button type="button" onClick={() => setAdding('dist')} className="inline-flex items-center gap-1 text-xs font-medium text-[#c2410c] hover:underline"><Plus className="h-3 w-3" />Add</button>}>
                  <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Distributor">
                    {distributors.map(name => (
                      <button key={name} type="button" role="radio" aria-checked={form.distributor === name} onClick={() => set({ distributor: form.distributor === name ? '' : name })}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition ${form.distributor === name ? 'border-[#fdba74] bg-[#ffedd5] text-[#9a3412]' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}>{name}</button>
                    ))}
                  </div>
                  {adding === 'dist' && <AddInline placeholder="Distributor name" onAdd={addDistributor} onCancel={() => setAdding('')} />}
                  {mode !== 'cn' && <div className="grid grid-cols-2 gap-3">
                    <div><Label htmlFor="be-dist-inv">Their invoice no.</Label><Input id="be-dist-inv" className="mt-1.5" value={form.distributor_invoice} onChange={e => set({ distributor_invoice: e.target.value })} placeholder="e.g. RD-5521" /></div>
                    <div><Label htmlFor="be-dist-amt">Distributor amount</Label><Input id="be-dist-amt" className="mt-1.5 tabular-nums" type="number" step="0.01" inputMode="decimal" value={form.distributor_amount} onChange={e => set({ distributor_amount: e.target.value })} placeholder="0.00" /></div>
                  </div>}
                  <div className={`flex items-center justify-between gap-3 rounded-lg px-3 py-2.5 ${mode === 'cn' ? 'border border-violet-500/30 bg-violet-500/5' : 'border border-slate-800 bg-slate-950/40'}`}>
                    <span className="text-xs text-slate-400">{mode === 'cn' ? `Adds to profit for ${monthName(form.period)}` : 'Profit on this bill'}</span>
                    {mode === 'cn'
                      ? <span className="text-sm font-semibold tabular-nums text-emerald-500">{form.customer_amount !== '' ? `+ ${money(form.customer_amount, form.currency)}` : '—'}</span>
                      : <span className={`text-sm font-semibold tabular-nums ${profit == null ? 'text-slate-500' : profit >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{profit == null ? 'Enter both amounts' : `${money(profit, form.currency)}${Number(form.customer_amount) > 0 ? ` · ${((profit / Number(form.customer_amount)) * 100).toFixed(1)}%` : ''}`}</span>}
                  </div>
                </Section>

                <Section step="3" title="Details" hint="Optional">
                  <div className="flex flex-wrap gap-2">
                    {(mode === 'entry' || mode === 'extra') && <button type="button" onClick={togglePayment} aria-expanded={showPayment} className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition ${showPayment || form.received_amount !== '' ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}><Wallet className="h-3.5 w-3.5" />{form.received_amount !== '' ? 'Payment recorded' : 'Payment received'}</button>}
                    <button type="button" onClick={() => setShowNotes(v => !v)} aria-expanded={showNotes} aria-controls="be-notes" className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition ${showNotes || form.notes ? 'border-amber-500/40 bg-amber-500/10 text-amber-600' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}><StickyNote className="h-3.5 w-3.5" />{form.notes ? 'Notes added' : 'Add notes'}</button>
                  </div>
                  {(mode === 'entry' || mode === 'extra') && showPayment && <div className="space-y-3 rounded-lg border border-slate-800 p-3">
                    <div className="grid grid-cols-2 gap-3">
                      <div><div className="flex items-center justify-between gap-2"><Label htmlFor="be-recv">Amount received</Label>{form.customer_amount !== '' && form.received_amount !== form.customer_amount && <button type="button" className="text-[11px] font-semibold text-[#c2410c] hover:underline" onClick={() => { set({ received_amount: form.customer_amount, received_on: form.received_on || new Date().toLocaleDateString('en-CA') }); setRecvAuto(true); }}>Full amount</button>}</div><Input id="be-recv" className="mt-1.5 tabular-nums" type="number" min="0" step="0.01" inputMode="decimal" value={form.received_amount} onChange={e => { set({ received_amount: e.target.value }); setRecvAuto(false); }} placeholder="0.00" />{recvAuto && <p className="mt-1 text-[11px] text-slate-500">Filled with the billed amount. Change it if the customer paid less (e.g. TDS).</p>}</div>
                      <div><Label htmlFor="be-recv-on">Received on</Label><Input id="be-recv-on" className="mt-1.5" type="date" value={form.received_on} onChange={e => set({ received_on: e.target.value })} /></div>
                    </div>
                    <div><Label htmlFor="be-remark">{mode === 'extra' ? 'Payment reference (UTR / cheque no.)' : 'Payment remark'}</Label><textarea id="be-remark" rows={2} maxLength={1000} value={form.payment_status} onChange={e => set({ payment_status: e.target.value })} placeholder="e.g. TDS deducted 2%, balance due next month" className={`mt-1.5 ${fieldBox}`} /></div>
                    {form.customer_amount !== '' && form.received_amount !== '' && <p className="text-xs text-slate-400">Balance due: <span className={`font-semibold ${Number(form.customer_amount) - Number(form.received_amount) > 0 ? 'text-amber-500' : 'text-emerald-500'}`}>{money(Number(form.customer_amount) - Number(form.received_amount), form.currency)}</span></p>}
                  </div>}
                  {showNotes && <div>
                    <Label htmlFor="be-notes" className="sr-only">Notes</Label>
                    <textarea id="be-notes" rows={4} maxLength={4000} value={form.notes} onChange={e => set({ notes: e.target.value })} placeholder="PO reference, who approved, why the amount changed, follow-up date…" className={fieldBox} />
                    <p className="mt-1 text-right text-[11px] text-slate-500">{form.notes.length} / 4000</p>
                  </div>}
                  <label className="flex items-center justify-between text-xs text-slate-400">Amounts are
                    <select value={form.amount_basis} onChange={e => set({ amount_basis: e.target.value })} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200">
                      {form.amount_basis === 'unspecified' && <option value="unspecified">not set — choose</option>}<option value="net">before tax</option><option value="gross">including tax</option>
                    </select>
                  </label>
                </Section>

                <div className="sticky bottom-0 space-y-2 border-t border-slate-800 bg-slate-900/95 px-5 py-4 backdrop-blur">
                  {error && <p role="alert" className="flex items-start gap-1.5 text-sm text-rose-400"><AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />{error}</p>}
                  <div className="flex gap-2">
                    <Button type="submit" className={`flex-1 ${modeTone}`} disabled={!canEdit || busy || (mode === 'entry' && !workloadId)}>
                      {busy ? <Loader2 className="animate-spin" /> : editingLabel ? <Check /> : <Plus />}
                      {mode === 'cn' ? (editingCn ? 'Update credit note' : 'Save credit note') : mode === 'extra' ? 'Save extra charge' : editingEntry ? 'Update bill' : sameMonth.length ? `Add bill #${sameMonth.length + 1}` : 'Save bill'}
                    </Button>
                    <Button type="button" variant="outline" onClick={() => resetForm()} disabled={busy} title="Clear the form" aria-label="Clear the form"><RotateCcw /></Button>
                  </div>
                  {!canEdit && <p className="text-center text-xs text-slate-500">Workspace admins only</p>}
                  {mode === 'entry' && !workloadId && canEdit && <p className="text-center text-xs text-slate-500">Choose a subscription above to save a bill.</p>}
                </div>
              </form>
            )}
          </div>

          {/* ---------- ledger ---------- */}
          <div className="min-w-0 overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 p-3">
              <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Filter records">
                {[['all', 'All', allRows.length], ['entry', 'Bills', counts.entry || 0], ['extra', 'Extras', counts.extra || 0], ['cn', 'Credit notes', counts.cn || 0], ['bill', 'Tenant bills', counts.bill || 0]].filter(([k, , n]) => k === 'all' || n > 0).map(([k, l, n]) => (
                  <button key={k} role="tab" aria-selected={kind === k} type="button" onClick={() => setKind(k)} className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${kind === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{l}<span className="tabular-nums text-slate-500">{n}</span></button>
                ))}
              </div>
              <label className="relative ml-auto min-w-[12rem] flex-1 sm:max-w-xs">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search invoice, month, notes…" aria-label="Search records" className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" />
              </label>
            </div>
            {!ledger ? <p className="flex items-center gap-2 p-8 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p> : !months.length ? (
              <div className="px-6 py-14 text-center"><ReceiptText className="mx-auto h-7 w-7 text-slate-500" /><p className="mt-3 font-medium text-slate-200">{q || kind !== 'all' ? 'Nothing matches this filter' : 'No bills recorded yet'}</p><p className="mt-1 text-sm text-slate-400">{q || kind !== 'all' ? 'Clear the search or pick another filter.' : 'Use the form to add the first bill for this customer.'}</p></div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[60rem] text-sm">
                  <thead className="bg-slate-950/40 text-left text-[11px] font-medium uppercase tracking-wide text-slate-500">
                    <tr>{['Subscription / item', 'Invoice', 'Billed', 'Distributor', 'Cost', 'Profit', 'Received', 'Notes', ''].map(h => <th key={h} className={`px-3 py-2 font-medium ${['Billed', 'Cost', 'Profit', 'Received'].includes(h) ? 'text-right' : ''}`}>{h}</th>)}</tr>
                  </thead>
                  {months.map(({ period, rows }) => {
                    const billed = rows.reduce((t, r) => t + billedOf(r), 0);
                    const cost = rows.reduce((t, r) => t + costOf(r), 0);
                    const billsIn = rows.filter(r => r._kind === 'entry').length;
                    return (
                      <tbody key={period}>
                        <tr className="border-y border-slate-800 bg-slate-950/50">
                          <th colSpan={2} scope="rowgroup" className="px-3 py-2 text-left">
                            <span className="text-sm font-semibold text-slate-100">{monthName(period)}</span>
                            <span className="ml-2 text-xs font-normal text-slate-500">{rows.length} record{rows.length === 1 ? '' : 's'}{billsIn > 1 ? ` · ${billsIn} bills` : ''}</span>
                          </th>
                          <td className="px-3 py-2 text-right text-xs font-semibold tabular-nums text-slate-200">{money(billed, currency)}</td>
                          <td />
                          <td className="px-3 py-2 text-right text-xs font-semibold tabular-nums text-slate-200">{money(cost, currency)}</td>
                          <td className={`px-3 py-2 text-right text-xs font-semibold tabular-nums ${billed - cost >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{money(billed - cost, currency)}</td>
                          <td colSpan={3} />
                        </tr>
                        {rows.map(r => {
                          const b = billedOf(r);
                          const c = costOf(r);
                          const hasProfit = r._kind === 'cn' || (b && r.distributor_amount != null) || r._kind === 'extra';
                          return (
                            <tr key={`${r._kind}-${r.id}`} onClick={() => openRow(r)} className={`group border-b border-slate-800/60 transition ${canEdit || r._kind === 'extra' ? 'cursor-pointer hover:bg-slate-800/40' : ''} ${isActive(r) ? 'bg-sky-500/5 shadow-[inset_3px_0_0_#0ea5e9]' : ''}`}>
                              <td className="max-w-[18rem] px-3 py-2.5"><div className="truncate">{rowSubject(r)}</div></td>
                              <td className="whitespace-nowrap px-3 py-2.5 text-slate-400">{(r._kind === 'cn' ? r.cn_number : r.invoice_number) || '—'}</td>
                              <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-slate-100">{r._kind === 'cn' ? '—' : money(b, r.currency)}</td>
                              <td className="max-w-[10rem] truncate px-3 py-2.5 text-slate-300" title={r.distributor_invoice || ''}>{r.distributor || '—'}{r.distributor_invoice && <span className="block truncate text-[11px] text-slate-500">{r.distributor_invoice}</span>}</td>
                              <td className={`whitespace-nowrap px-3 py-2.5 text-right tabular-nums ${r._kind === 'cn' ? 'text-violet-500' : 'text-slate-100'}`}>{r._kind === 'cn' ? `− ${money(r.amount, r.currency)}` : r.distributor_amount != null ? money(c, r.currency) : '—'}</td>
                              <td className={`whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums ${!hasProfit ? 'text-slate-500' : b - c >= 0 ? 'text-emerald-500' : 'text-rose-500'}`}>{r._kind === 'cn' ? `+ ${money(r.amount, r.currency)}` : hasProfit ? money(b - c, r.currency) : '—'}</td>
                              <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{r.received_amount != null ? <><span className="text-slate-100">{money(r.received_amount, r.currency)}</span>{r._kind === 'entry' && r.customer_amount != null && Number(r.customer_amount) - Number(r.received_amount) > 0.005 && <span className="block text-[11px] text-amber-500">due {money(Number(r.customer_amount) - Number(r.received_amount), r.currency)}</span>}{r._kind === 'extra' && Number(r.balance) > 0.005 && <span className="block text-[11px] text-amber-500">due {money(r.balance, r.currency)}</span>}</> : r._kind === 'extra' ? <span className="text-[11px] text-amber-500">due {money(r.balance, r.currency)}</span> : <span className="text-slate-600">—</span>}{r._kind === 'extra' && r.payment_state && <span className={`mt-0.5 inline-block rounded-full px-1.5 py-px text-[10px] font-semibold ${PAYMENT_STATE_STYLE[r.payment_state]}`}>{r.payment_status}</span>}</td>
                              <td className="px-2 py-1.5">{r._kind === 'bill' ? <span className="text-xs text-slate-600">—</span> : <NotesCell notes={r.notes} onOpen={() => setNotesFor(r)} />}</td>
                              <td className="whitespace-nowrap px-2 py-2.5 text-right">
                                {canEdit && <span className="inline-flex gap-0.5 opacity-60 transition group-hover:opacity-100">
                                  {<button type="button" aria-label={r._kind === 'extra' ? 'Open' : 'Edit'} title={r._kind === 'extra' ? 'Open invoice & payments' : 'Edit'} onClick={ev => { ev.stopPropagation(); openRow(r); }} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"><Pencil className="h-3.5 w-3.5" /></button>}
                                  <button type="button" aria-label="Delete" title="Delete" onClick={ev => { ev.stopPropagation(); deleteRow(r); }} className="rounded p-1.5 text-slate-400 hover:bg-rose-500/10 hover:text-rose-400"><Trash2 className="h-3.5 w-3.5" /></button>
                                </span>}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    );
                  })}
                </table>
              </div>
            )}
          </div>
        </div>
      )}
      {invoiceFor && <ExtraChargeInvoice chargeId={invoiceFor} canEdit={canEdit} onClose={() => setInvoiceFor('')} onChanged={d => setExtras(list => (list || []).map(x => (x.id === d.id ? { ...x, ...d } : x)))} />}
      {notesFor && <NotesDialog
        title={notesFor._kind === 'cn' ? 'Credit note notes' : notesFor._kind === 'extra' ? 'Extra charge notes' : 'Bill notes'}
        subtitle={`${monthName(notesFor.period)} · ${notesFor._kind === 'cn' ? (notesFor.cn_number || notesFor.reason) : notesFor._kind === 'extra' ? notesFor.charge_type : `${subName(notesFor.workload_id)}${notesFor.invoice_number ? ` · ${notesFor.invoice_number}` : ''}`}`}
        initial={notesFor.notes} canEdit={canEdit} onClose={() => setNotesFor(null)} onSave={notes => saveRowNotes(notesFor, notes)} />}
    </BillingPage>
  );
}
