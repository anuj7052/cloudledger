import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { Trash2, ArrowLeft, ArrowUpRight, Building2, CalendarRange, FileText, Link2, CheckCircle2, Download, Eye, Layers, Mail, Upload, Settings, Handshake, History, FileSignature } from 'lucide-react';
import Modal from '../components/Common/Modal';
import * as api from '../api/client';
import { errorMessage } from '../utils/apiError';
import { billingMoney, billingMonth, documentStatus } from '../utils/billingPresentation';
import BillingLedger, { LedgerImport } from '../components/Common/BillingLedger';
import BillingServices from '../components/Common/BillingServices';
import CustomerMail from '../components/Common/CustomerMail';
import MailInbox from '../components/Common/MailInbox';
import CustomerCrm from '../components/Common/CustomerCrm';
import CustomerTimeline from '../components/Common/CustomerTimeline';
import { FilePreview } from '../components/Common/FilePreview';
import CustomerQuotes from '../components/Common/CustomerQuotes';
import toast from 'react-hot-toast';
import AzureLinks, { CustomerAzureChip } from '../components/Common/AzureLinks';
import { CustomerDirectory, CustomerHeader, ProfileTabs } from '../components/billing-ui/crm';
import { BillingPage, BillingNotice, BillingEmpty, BillingSettingsTabs, billingInput as input, billingButton as primary, billingSecondary as secondary, billingPanel as panel } from '../components/billing-ui/workspace';

const TYPES = { customer: 'Customer invoice', distributor: 'Distributor invoice', azure_usage: 'Azure usage bill' };

function Field({ label, ...props }) {
  return <label className="block text-sm text-slate-400">{label}<input className={input} {...props} /></label>;
}

function SharePointLink({ url }) {
  try { const parsed = new URL(url); if (parsed.protocol !== 'https:' || !parsed.hostname.endsWith('.sharepoint.com')) return null; } catch { return null; }
  return <a href={url} target="_blank" rel="noreferrer noopener" className={secondary}>Open original <ArrowUpRight size={14} /></a>;
}

function saveFile(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a'); link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const num = v => (v == null || v === '' || Number.isNaN(Number(v)) ? null : Number(v));
const fixed = v => (v == null ? '' : v.toFixed(2));
// What the file says, with the missing piece worked out: before tax = total - tax, tax = total - before tax.
function readAmounts(s) {
  const total = num(s.total_amount);
  const net = num(s.net_amount) ?? (total != null && num(s.tax_amount) != null ? total - num(s.tax_amount) : null);
  const tax = num(s.tax_amount) ?? (total != null && net != null && total >= net ? total - net : null);
  return { total, net, tax };
}
function fillForm(f, s, document) {
  const { net, tax } = readAmounts(s);
  return { ...f, invoice_number: s.invoice_number || f.invoice_number, period: s.period || f.period || document.period, currency: s.currency || f.currency || 'INR', net_amount: net != null ? fixed(net) : f.net_amount, tax_amount: tax != null ? fixed(tax) : (f.tax_amount || '0') };
}

function Review({ document, onSaved }) {
  const [suggestion, setSuggestion] = useState(document.extraction?.suggestions || {});
  const [form, setForm] = useState({ invoice_number: document.invoice_number || '', period: document.period, currency: document.currency || '', net_amount: document.net_amount ?? '', tax_amount: document.tax_amount ?? '' });
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState('');
  const [targets, setTargets] = useState(null);
  const [workloadId, setWorkloadId] = useState('');
  const [made, setMade] = useState('');
  const { total, net, tax } = readAmounts(suggestion);
  const cur = suggestion.currency || document.currency || 'INR';
  const found = [['invoice_number', 'Invoice no.', suggestion.invoice_number], ['net_amount', 'Before tax', net], ['tax_amount', 'Tax', tax], ['total_amount', 'Total', total]].filter(([, , v]) => v != null && v !== '');
  const fillFrom = s => setForm(f => fillForm(f, s, document));
  const fillAll = () => fillFrom(suggestion);
  // Read file again puts what it read straight into the form (nothing is saved).
  const readAgain = async () => { setReading(true); setError(''); setMade(''); try { const d = await api.readBillingDocumentAgain(document.id); const s = d.extraction?.suggestions || {}; setSuggestion(s); fillFrom(s); } catch (err) { setError(errorMessage(err)); } finally { setReading(false); } };
  useEffect(() => { let live = true; api.billingEntryTargets(document.id).then(t => { if (!live) return; setTargets(t); setWorkloadId(t.workload_id || (t.workloads.length === 1 ? t.workloads[0].id : '')); }).catch(() => {}); return () => { live = false; }; }, [document.id]);
  const formTotal = (Number(form.net_amount) || 0) + (Number(form.tax_amount) || 0);
  const canMake = form.net_amount !== '' && form.period && /^[A-Z]{3}$/.test(form.currency || '') && workloadId;
  // Only on this click: confirms the bill and puts its full amount (before tax + tax) on the month's entry.
  const makeEntry = async () => {
    setBusy(true); setError(''); setMade('');
    try {
      const r = await api.billingDocumentToEntry(document.id, { ...form, tax_amount: form.tax_amount === '' ? '0' : form.tax_amount, workload_id: workloadId });
      setTargets(t => ({ ...t, entry_id: r.entry_id }));
      setMade(`${r.created ? 'Entry made' : 'Entry updated'}: ${billingMoney(r.amount, form.currency)} including tax, ${form.period}.`);
      onSaved({ keepOpen: true });
    } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); }
  };
  return <form className="space-y-4" onSubmit={async e => {
    e.preventDefault(); setBusy(true); setError('');
    try { await api.reviewBillingDocument(document.id, form); onSaved(); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); }
  }}>
    <div className="rounded-lg border border-sky-500/30 bg-sky-500/5 px-3 py-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-sky-700">Read from the file</span>
        {found.length ? found.map(([k, label, v]) => <span key={k} className={`rounded-full border px-2.5 py-0.5 tabular-nums ${k === 'total_amount' ? 'border-sky-500/60 font-semibold text-sky-800' : 'border-slate-700 text-slate-300'}`}>{label} {k === 'invoice_number' ? v : billingMoney(v, cur)}</span>) : <span className="text-slate-500">Nothing read yet.</span>}
        <span className="ml-auto flex gap-1.5">
          {document.storage_provider === 'azure_blob' && <button type="button" onClick={readAgain} disabled={reading} className="rounded-md border border-slate-700 px-2.5 py-1 font-medium text-slate-300 hover:border-sky-500 disabled:opacity-50">{reading ? 'Reading…' : 'Read file again'}</button>}
          {found.length > 0 && <button type="button" onClick={fillAll} className="rounded-md bg-sky-600 px-2.5 py-1 font-semibold text-white hover:bg-sky-700">Fill from file</button>}
        </span>
      </div>
      <p className="mt-1.5 text-[11px] text-slate-500">Fill from file puts the invoice number, before-tax amount and tax in the form. Check them against the PDF before you approve; nothing is saved until you do.</p>
    </div>
    <div className="grid gap-4 sm:grid-cols-2">{[['invoice_number', 'Invoice number', 'text'], ['period', 'Billing month', 'month'], ['currency', 'Currency, e.g. INR', 'text'], ['net_amount', 'Amount before tax', 'number'], ['tax_amount', 'Tax', 'number']].map(([key, label, type]) => <Field key={key} label={label} type={type} required={key !== 'invoice_number'} step={type === 'number' ? '.0001' : undefined} pattern={key === 'currency' ? '[A-Z]{3}' : undefined} value={form[key]} onChange={e => setForm({ ...form, [key]: key === 'currency' ? e.target.value.toUpperCase() : e.target.value })} />)}</div>
    <div className="rounded-lg border border-orange-500/30 bg-orange-500/5 px-3 py-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-orange-700">Monthly entry</span>
        <span className="tabular-nums text-slate-300">Full amount {billingMoney(formTotal, form.currency || cur)} (before tax + tax)</span>
        {targets && targets.workloads.length > 1 && <select aria-label="Subscription" className="rounded-md border border-slate-700 bg-transparent px-2 py-1 text-slate-300" value={workloadId} onChange={e => setWorkloadId(e.target.value)}><option value="">Choose subscription…</option>{targets.workloads.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select>}
        {targets && targets.workloads.length === 1 && <span className="text-slate-500">{targets.workloads[0].name}</span>}
        <button type="button" onClick={makeEntry} disabled={busy || !canMake} className="ml-auto rounded-md bg-orange-600 px-2.5 py-1 font-semibold text-white hover:bg-orange-700 disabled:opacity-50">{targets?.entry_id ? 'Update entry' : 'Make entry'}</button>
      </div>
      <p className="mt-1.5 text-[11px] text-slate-500">{targets && !targets.workloads.length ? 'Add a subscription for this customer first (Monthly billing → Subscriptions).' : 'Approves this bill and puts the full amount on that month\'s entry (customer, distributor or usage side by bill type). Only when you click.'}</p>
      {made && <p className="mt-1.5 font-medium text-emerald-600">{made}</p>}
    </div>
    {error && <BillingNotice error>{error}</BillingNotice>}<button className={primary} disabled={busy}>{busy ? 'Saving…' : 'Approve — amounts are right'}</button>
  </form>;
}

const BLANK_COMPANY = { name: '', company: '', contact_email: '', notes: '', phone: '', gstin: '', billing_address: '', account_manager: '', status: 'active', payment_terms: '' };

function CompanyForm({ initial, onSave, busy, onCancel }) {
  const [form, setForm] = useState({ ...BLANK_COMPANY, ...Object.fromEntries(Object.entries(initial || {}).filter(([, v]) => v != null)) });
  const bind = key => ({ value: form[key], onChange: e => setForm({ ...form, [key]: key === 'gstin' ? e.target.value.toUpperCase() : e.target.value }) });
  return <form className="space-y-6" onSubmit={e => { e.preventDefault(); onSave(form); }}>
    <fieldset className="space-y-4"><legend className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500">Identity</legend>
      <div className="grid gap-4 sm:grid-cols-2"><Field label="Customer name" required maxLength={150} {...bind('name')} /><Field label="Company / legal name" maxLength={200} {...bind('company')} />
        <label className="block text-sm text-slate-400">Status<select className={input} {...bind('status')}><option value="active">Active</option><option value="prospect">Prospect</option><option value="on_hold">On hold</option><option value="churned">Churned</option></select></label>
        <Field label="GSTIN" maxLength={20} placeholder="e.g. 07AABCU9603R1ZM" {...bind('gstin')} /></div>
    </fieldset>
    <fieldset className="space-y-4"><legend className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500">Contact & account</legend>
      <div className="grid gap-4 sm:grid-cols-2"><Field label="Contact email" type="email" maxLength={254} {...bind('contact_email')} /><Field label="Phone" type="tel" maxLength={40} {...bind('phone')} /><Field label="Account manager" maxLength={150} {...bind('account_manager')} /><Field label="Payment terms" maxLength={100} placeholder="e.g. Net 30" {...bind('payment_terms')} /></div>
      <label className="block text-sm text-slate-400">Billing address<textarea className={input} rows={2} maxLength={1000} {...bind('billing_address')} /></label>
    </fieldset>
    <label className="block text-sm text-slate-400">Notes<textarea className={input} rows={3} maxLength={4000} {...bind('notes')} /></label>
    <div className="flex gap-3"><button className={primary} disabled={busy}>{busy ? 'Saving…' : initial ? 'Save customer details' : 'Create customer'}</button>{onCancel && <button className={secondary} type="button" onClick={onCancel} disabled={busy}>Cancel</button>}</div>
  </form>;
}

function StorageSettings({ settings, onReload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [form, setForm] = useState({ site_url: '', library: 'Documents', folder: '' });
  const run = async fn => { setBusy(true); setError(''); setMessage(''); try { await fn(); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } };
  const blob = settings?.connection?.provider === 'azure_blob';
  return <BillingPage title="Settings" description="Where original bills are stored, how amounts are read, Azure subscription mapping and the audit trail.">
    <BillingSettingsTabs />
    {error && <BillingNotice error>{error}</BillingNotice>}{message && <BillingNotice>{message}</BillingNotice>}
    <div className="grid gap-5 lg:grid-cols-2"><section className={panel}><CheckCircle2 className="mb-4 text-blue-400" size={24} /><h2 className="text-lg font-semibold">Document storage</h2><p className="mt-2 text-sm leading-7 text-slate-400">{blob ? 'Bills are saved privately in Azure cloud. Only people with access to this workspace can download them through the app.' : settings?.connection ? 'Bills are saved to your connected SharePoint library.' : 'Storage needs to be connected before you can upload bills.'}</p><p className="mt-4 text-sm font-medium text-slate-200">{settings?.connection ? 'Configured' : 'Setup required'}</p>{settings?.can_edit && blob && <button className={`${secondary} mt-5`} disabled={busy} onClick={() => run(async () => { const r = await api.checkBillingStorage(); setMessage(r.provider === 'app_disk' ? 'Azure Blob refused the app identity, so files are being kept on the app\'s private persistent disk. Uploads work. To move to Blob, a subscription Owner must give the app identity Storage Blob Data Contributor.' : 'Connection checked. Azure storage is available.'); })}>Check connection</button>}{!blob && settings?.connection?.folder_url && <div className="mt-5"><SharePointLink url={settings.connection.folder_url} /></div>}</section>
      <section className={panel}><FileScanIcon /><h2 className="text-lg font-semibold">Read amounts from bills</h2><p className="mt-2 text-sm leading-7 text-slate-400">{settings?.ocr_configured ? 'Scanned bills can be read automatically. Always check the extracted amounts before confirming them.' : 'Text-based bills can be read. Scanned-image reading needs setup; you can still enter amounts yourself.'}</p><p className="mt-4 text-sm font-medium text-slate-200">{settings?.ocr_configured ? 'Automatic scan reading configured' : 'Manual review available'}</p></section></div>
    {!blob && settings?.can_edit && <details className={panel}><summary className="cursor-pointer font-semibold">Connect SharePoint instead</summary><button className={`${secondary} mt-4`} disabled={busy} onClick={() => run(async () => { await api.connectBillingMicrosoft(); setMessage('Microsoft access connected. Save the destination below.'); })}>Connect Microsoft file access</button><form className="mt-5 space-y-4" onSubmit={e => { e.preventDefault(); run(async () => { await api.saveBillingConnection(form); await onReload(); setMessage('Storage destination saved.'); }); }}><Field label="SharePoint site URL" type="url" required value={form.site_url} onChange={e => setForm({ ...form, site_url: e.target.value })} /><Field label="Library" required value={form.library} onChange={e => setForm({ ...form, library: e.target.value })} /><Field label="Folder (optional)" value={form.folder} onChange={e => setForm({ ...form, folder: e.target.value })} /><button className={primary} disabled={busy}>Verify and save</button></form></details>}
    {!settings?.can_edit && <BillingNotice>You can view billing information. Ask a workspace administrator to change these settings.</BillingNotice>}
  </BillingPage>;
}

function FileScanIcon() { return <Upload className="mb-4 text-blue-400" size={24} />; }

function CustomerProfile({ customer, settings, summary, onCustomerChanged }) {
  const [params, setParams] = useSearchParams();
  const view = ['timeline', 'quotes', 'monthly', 'services', 'bills', 'mail', 'crm', 'details'].includes(params.get('view')) ? params.get('view') : params.get('review') === '1' || params.get('month') ? 'monthly' : 'timeline';
  const setView = next => setParams(previous => { const p = new URLSearchParams(previous); p.set('view', next); p.delete('review'); p.delete('mode'); p.delete('step'); return p; });
  const [data, setData] = useState(null);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [kind, setKind] = useState('customer');
  const [period, setPeriod] = useState(new Date().toISOString().slice(0, 7));
  const [file, setFile] = useState(null);
  const [fileVersion, setFileVersion] = useState(0);
  const [review, setReview] = useState('');
  const [onlyReview, setOnlyReview] = useState(params.get('review') === '1' && view === 'bills');
  const [showExcluded, setShowExcluded] = useState(false);
  const [docFilter, setDocFilter] = useState('all');
  const canEdit = settings.can_edit && !customer.archived;
  useEffect(() => { let live = true; api.getBillingCustomer(customer.id).then(result => { if (live) { setData(result); setError(''); } }).catch(err => { if (live) setError(errorMessage(err)); }); return () => { live = false; }; }, [customer.id, revision]);
  const run = async fn => { setBusy(true); setError(''); setMessage(''); try { await fn(); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } };
  const refresh = () => { setReview(''); setRevision(v => v + 1); };
  const pending = data?.documents.filter(d => d.status === 'needs_review').length || 0;
  const documents = (data?.documents || []).filter(d => (onlyReview ? d.status === 'needs_review' : docFilter === 'void' ? d.status === 'void' : docFilter === 'confirmed' ? d.status === 'confirmed' : d.status !== 'void'));
  const reviewDoc = review ? (data?.documents || []).find(d => d.id === review) : null;
  return <BillingPage>
    <nav aria-label="Breadcrumb" className="-mt-2 flex items-center gap-1.5 text-sm text-slate-500"><Link to="/azure-billing" className="inline-flex items-center gap-1 hover:text-[#ea580c]"><ArrowLeft size={14} />Customers</Link><span aria-hidden="true">/</span><span className="truncate text-slate-300">{customer.name}</span></nav>
    <CustomerHeader customer={customer} summary={summary} canEdit={canEdit} extra={<CustomerAzureChip customerId={customer.id} />} menu={[
      ...(canEdit ? [['Upload bill', Upload, () => { setView('bills'); setUploading(true); }]] : []),
      ['Export to Excel', Download, () => run(async () => saveFile(await api.exportBillingWorkbook(customer.id), 'billing-report.xlsx'))],
    ]} />
    {!!customer.archived && <BillingNotice>This customer is archived. Restore it in Customer details to make changes.</BillingNotice>}
    {error && <BillingNotice error>{error}</BillingNotice>}{message && <BillingNotice>{message}</BillingNotice>}
    <ProfileTabs value={view} onChange={setView} items={[['timeline', 'Timeline', History], ['quotes', 'Quotations', FileSignature], ['services', 'Services & POs', Layers], ['monthly', 'Monthly billing', CalendarRange], ['bills', 'Bills & uploads', FileText, pending], ['mail', 'Mail', Mail], ['crm', 'CRM', Handshake], ['details', 'Customer details', Building2]]} />
    {view === 'mail' && <div className="space-y-3"><MailInbox customerId={customer.id} customers={[customer]} canEdit={canEdit} onChanged={refresh} /><OutlookConversations customerId={customer.id} canEdit={canEdit} /></div>}
    {view === 'timeline' && <CustomerTimeline key={`${params.get('mode') || ''}:${params.get('step') || ''}`} customer={customer} canEdit={canEdit} initialMode={params.get('mode') === 'trail' ? 'trail' : 'events'} focusStep={Number(params.get('step')) || 0} onOpenView={v => setView(v)} onOpenMonth={month => setParams(p => { const n = new URLSearchParams(p); n.set('view', 'monthly'); n.set('month', month); n.delete('review'); return n; })} />}
    {view === 'quotes' && <CustomerQuotes customer={customer} canEdit={canEdit} />}
    {view === 'crm' && <CustomerCrm customer={customer} canEdit={canEdit} onCustomerChanged={onCustomerChanged} />}
    {view === 'monthly' && <BillingLedger customerId={customer.id} canEdit={canEdit} initialReview={params.get('review') === '1'} initialMonth={params.get('month') || ''} onOpenTrail={n => setParams(p => { const x = new URLSearchParams(p); x.set('view', 'timeline'); x.set('mode', 'trail'); x.set('step', String(n)); x.delete('month'); x.delete('review'); return x; })} />}
    {view === 'services' && <BillingServices customerId={customer.id} customerName={customer.name} canEdit={canEdit} />}
    {view === 'details' && <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <section className={panel}>
        <div className="mb-5 flex items-center gap-3"><span className="grid h-9 w-9 place-items-center rounded-lg bg-[#ffedd5] text-[#9a3412]"><Building2 size={18} /></span><div><h2 className="text-base font-semibold text-slate-100">Customer details</h2><p className="text-xs text-slate-500">Identity, contact and account information used across billing and reminders.</p></div></div>
        {canEdit ? <CompanyForm key={customer.id} initial={customer} busy={busy} onSave={form => run(async () => { await api.updateBillingCustomer(customer.id, form); await onCustomerChanged(); setMessage('Customer details saved.'); })} />
          : <dl className="grid gap-x-6 gap-y-4 text-sm sm:grid-cols-2">{[['Company', customer.company], ['Status', customer.status], ['Contact email', customer.contact_email], ['Phone', customer.phone], ['GSTIN', customer.gstin], ['Account manager', customer.account_manager], ['Payment terms', customer.payment_terms], ['Billing address', customer.billing_address], ['Notes', customer.notes]].map(([label, value]) => <div key={label} className={label === 'Notes' || label === 'Billing address' ? 'sm:col-span-2' : ''}><dt className="text-xs text-slate-500">{label}</dt><dd className="mt-1 whitespace-pre-wrap text-slate-200">{value || <span className="text-slate-500">Not entered</span>}</dd></div>)}</dl>}
      </section>
      <aside className="space-y-4">
        <section className={panel}>
          <h3 className="text-sm font-semibold text-slate-100">Account</h3>
          <dl className="mt-3 space-y-2.5 text-sm">{[['Customer since', summary?.first_period ? billingMonth(summary.first_period) : '—'], ['Last billed', summary?.last_period ? billingMonth(summary.last_period) : '—'], ['Subscriptions', summary?.subscriptions ?? '—'], ['Records', summary ? summary.records + summary.credit_notes : '—'], ['Created', customer.created_at ? String(customer.created_at).slice(0, 10) : '—']].map(([k, v]) => <div key={k} className="flex justify-between gap-3"><dt className="text-slate-500">{k}</dt><dd className="font-medium tabular-nums text-slate-200">{v}</dd></div>)}</dl>
        </section>
        {settings.can_edit && <section className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-5">
          <h3 className="text-sm font-semibold text-rose-500">{customer.archived ? 'Restore customer' : 'Archive customer'}</h3>
          <p className="mt-1.5 text-xs leading-5 text-slate-400">{customer.archived ? 'Bring this customer back to the active list.' : 'Archived customers leave the active list and totals. Bills and history are kept and it can be restored.'}</p>
          <button className={`${secondary} mt-3 w-full`} disabled={busy} onClick={() => { if (customer.archived || window.confirm('Archive this customer? You can restore it later.')) run(async () => { await api.archiveBillingItem('customer', customer.id, !!customer.archived); await onCustomerChanged(); }); }}>{customer.archived ? 'Restore customer' : 'Archive customer'}</button>
        </section>}
      </aside>
    </div>}
    {view === 'bills' && <>
      {!data && !error && <p role="status" className="text-sm text-slate-400">Loading bills…</p>}
      {data && <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-3">
          <div className="flex gap-1" role="tablist" aria-label="Filter bills">
            {[['all', 'All', (data.documents || []).filter(d => d.status !== 'void').length], ['review', 'To check', pending], ['confirmed', 'Reviewed', (data.documents || []).filter(d => d.status === 'confirmed').length], ['void', 'Excluded', (data.documents || []).filter(d => d.status === 'void').length]].map(([k, l, n]) => {
              const active = k === 'review' ? onlyReview : k === 'void' ? showExcluded && !onlyReview && docFilter === 'void' : !onlyReview && docFilter === k;
              return <button key={k} role="tab" aria-selected={active} type="button" onClick={() => { setOnlyReview(k === 'review'); setShowExcluded(k === 'void'); setDocFilter(k === 'review' ? 'all' : k); }} className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${active ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{l}<span className={`tabular-nums ${k === 'review' && n ? 'text-amber-500' : 'text-slate-500'}`}>{n}</span></button>;
            })}
          </div>
          <div className="ml-auto flex flex-wrap gap-2">
            {canEdit && settings.connection && <button className={`${secondary} h-8 px-3 py-0 text-xs`} disabled={busy} onClick={() => run(async () => { await api.exportBillingCloud(customer.id, settings.connection.provider); setMessage('Report saved to your customer’s cloud folder.'); })}>Save report to cloud</button>}
            {canEdit && <button className={`${primary} h-8 px-3 py-0 text-xs`} onClick={() => setUploading(true)}><Upload size={14} />Upload bill</button>}
          </div>
        </div>
        {!documents.length ? <div className="px-6 py-14 text-center"><FileText className="mx-auto text-slate-500" size={26} /><p className="mt-3 font-medium text-slate-200">{onlyReview ? 'Nothing waiting for review' : 'No bills here yet'}</p><p className="mt-1 text-sm text-slate-400">{onlyReview ? 'Every uploaded bill has been checked.' : 'Upload customer, distributor and Azure usage invoices to compare reviewed amounts.'}</p>{canEdit && !onlyReview && <button className={`${primary} mt-4`} onClick={() => setUploading(true)}><Upload size={15} />Upload first bill</button>}</div> : (
          <div className="overflow-x-auto"><table className="w-full min-w-[48rem] text-sm">
            <thead className="bg-slate-950/40 text-left text-[11px] font-medium uppercase tracking-wide text-slate-500"><tr>{['Document', 'Type', 'Month', 'Invoice', 'Amount (before tax)', 'Status', ''].map(h => <th key={h} className={`px-3 py-2 font-medium ${h.startsWith('Amount') ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
            <tbody>{documents.map(doc => <tr key={doc.id} className={`border-b border-slate-800/60 ${doc.status === 'void' ? 'opacity-50' : ''}`}>
              <td className="max-w-[18rem] px-3 py-2.5"><span className="flex items-center gap-2"><FileText size={15} className="shrink-0 text-[#ea580c]" /><button type="button" onClick={() => setReview(doc.id)} className="truncate text-left font-medium text-slate-100 hover:text-[#c2410c]" title={`Open ${doc.filename}`}>{doc.filename}</button></span></td>
              <td className="whitespace-nowrap px-3 py-2.5 text-slate-300">{TYPES[doc.kind]}</td>
              <td className="whitespace-nowrap px-3 py-2.5 text-slate-300">{billingMonth(doc.period)}</td>
              <td className="whitespace-nowrap px-3 py-2.5 text-slate-400">{doc.invoice_number || '—'}</td>
              <td className="whitespace-nowrap px-3 py-2.5 text-right font-medium tabular-nums text-slate-100">{doc.net_amount != null && doc.net_amount !== '' ? billingMoney(doc.net_amount, doc.currency || 'INR') : doc.extraction?.suggestions?.total_amount ? <span className="text-xs font-normal text-sky-600" title="Read from the file, not saved. Open the bill to check and enter it.">read: {billingMoney(doc.extraction.suggestions.total_amount, doc.extraction.suggestions.currency || 'INR')} total</span> : '—'}</td>
              <td className="px-3 py-2.5"><span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${doc.status === 'needs_review' ? 'bg-amber-500/10 text-amber-600' : doc.status === 'void' ? 'bg-slate-800 text-slate-400' : 'bg-emerald-500/10 text-emerald-600'}`}>{documentStatus(doc.status)}</span></td>
              <td className="whitespace-nowrap px-2 py-2.5 text-right"><span className="inline-flex items-center gap-1">
                {doc.storage_provider === 'azure_blob' && /\.(pdf|png|jpe?g)$/i.test(doc.filename) && <button title="View" aria-label={`View ${doc.filename}`} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100" disabled={busy} onClick={() => setReview(doc.id)}><Eye size={15} /></button>}
                {doc.storage_provider === 'azure_blob' ? <button title="Download" aria-label={`Download ${doc.filename}`} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100" disabled={busy} onClick={() => run(async () => saveFile(await api.downloadBillingDocument(doc.id), doc.filename))}><Download size={15} /></button> : <SharePointLink url={doc.web_url} />}
                {canEdit && doc.status !== 'void' && <button className={`ml-1 rounded-md px-2.5 py-1 text-xs font-semibold ${doc.status === 'needs_review' ? 'bg-[#ea580c] text-white hover:bg-[#c2410c]' : 'border border-slate-700 text-slate-300 hover:bg-slate-800'}`} onClick={() => setReview(doc.id)}>{doc.status === 'needs_review' ? 'Check amounts' : 'Edit'}</button>}
                {canEdit && <button title="Delete" aria-label={`Delete ${doc.filename}`} className="rounded p-1.5 text-slate-400 hover:bg-rose-500/10 hover:text-rose-500" disabled={busy} onClick={() => { if (window.confirm(`Delete ${doc.filename}? The bill and its file are removed for good. This cannot be undone.`)) run(async () => { await api.deleteBillingDocument(doc.id); refresh(); setMessage(`${doc.filename} deleted.`); }); }}><Trash2 size={15} /></button>}
              </span></td>
            </tr>)}</tbody>
          </table></div>
        )}
      </div>}
      {!!data?.comparison.length && <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="border-b border-slate-800 px-4 py-3"><h3 className="text-sm font-semibold text-slate-100">Reviewed invoices compared</h3><p className="text-xs text-slate-500">Customer before tax minus distributor before tax. Azure usage is a reference. Separate from monthly billing records.</p></div>
        <div className="overflow-x-auto"><table className="w-full text-sm"><thead className="bg-slate-950/40 text-left text-[11px] uppercase tracking-wide text-slate-500"><tr>{['Month', 'Customer', 'Distributor', 'Azure usage', 'Profit / loss', 'To check'].map(label => <th key={label} className={`whitespace-nowrap px-3 py-2 font-medium ${label !== 'Month' ? 'text-right' : ''}`}>{label}</th>)}</tr></thead><tbody>{data.comparison.map(row => <tr key={`${row.period}:${row.currency}`} className="border-t border-slate-800/60"><td className="whitespace-nowrap px-3 py-2 text-slate-200">{billingMonth(row.period)}</td>{['customer', 'distributor', 'azure_usage', 'profit'].map(key => <td key={key} className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${key === 'profit' && row.profit != null ? (Number(row.profit) >= 0 ? 'text-emerald-500' : 'text-rose-500') : 'text-slate-200'}`}>{billingMoney(row[key], row.currency)}</td>)}<td className="px-3 py-2 text-right tabular-nums text-slate-400">{row.pending}</td></tr>)}</tbody></table></div>
      </section>}
      {uploading && canEdit && <Modal title="Upload a bill" subtitle={customer.name} icon={Upload} onClose={() => setUploading(false)} busy={busy}
        footer={<div className="flex justify-end gap-2"><button className={secondary} type="button" disabled={busy} onClick={() => setUploading(false)}>Cancel</button><button form="bill-upload" className={primary} disabled={busy || !file || !settings.connection}>{busy ? 'Saving and reading bill…' : 'Save bill'}</button></div>}>
        <form id="bill-upload" className="space-y-5" onSubmit={e => { e.preventDefault(); run(async () => { const form = new FormData(); form.append('file', file); form.append('kind', kind); form.append('period', period); const result = await api.uploadBillingDocument(customer.id, form, settings.connection?.provider); setMessage(result.duplicate ? 'This bill is already saved. No duplicate was added.' : 'Bill saved. Check the extracted amounts.'); setRevision(v => v + 1); setReview(result.document.id); setUploading(false); setFile(null); setFileVersion(v => v + 1); setOnlyReview(false); }); }}>
          <div className="grid gap-4 sm:grid-cols-2"><label className="text-sm text-slate-400">Bill type<select className={input} value={kind} onChange={e => setKind(e.target.value)}>{Object.entries(TYPES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><Field label="Billing month" type="month" required value={period} onChange={e => setPeriod(e.target.value)} /></div>
          <label className="block cursor-pointer rounded-xl border-2 border-dashed border-slate-700 p-6 text-center transition hover:border-[#ea580c]"><Upload className="mx-auto mb-3 text-[#ea580c]" size={24} /><span className="block text-sm font-medium text-slate-200">{file ? file.name : 'Choose the original bill'}</span><span className="mt-1 block text-xs text-slate-400">PDF, photo, Excel or CSV · up to 10 MB · one invoice per file</span><input key={fileVersion} className="sr-only" type="file" required accept=".pdf,.png,.jpg,.jpeg,.csv,.xlsx" onChange={e => setFile(e.target.files[0] || null)} /></label>
          {!settings.connection && <BillingNotice>Document storage needs setup. Open Settings before uploading.</BillingNotice>}
        </form>
      </Modal>}
      {reviewDoc && <Modal size="2xl" title={reviewDoc.status === 'needs_review' ? 'Check and approve' : reviewDoc.status === 'void' ? 'Rejected bill' : 'Bill'} subtitle={`${reviewDoc.filename} · ${TYPES[reviewDoc.kind]}`} icon={FileText} onClose={() => setReview('')}
        footer={canEdit && reviewDoc.status !== 'void' ? <span className="flex items-center gap-4"><button className="text-xs text-rose-400 hover:underline" disabled={busy} onClick={() => { if (window.confirm('Exclude this bill from totals? The original document is kept.')) run(async () => { await api.excludeBillingDocument(reviewDoc.id); refresh(); }); }}>Reject (leave out of totals)</button><DeleteDocButton doc={reviewDoc} busy={busy} run={run} onDone={() => { setReview(''); refresh(); }} /></span> : canEdit ? <DeleteDocButton doc={reviewDoc} busy={busy} run={run} onDone={() => { setReview(''); refresh(); }} /> : null}>
        {reviewDoc.storage_provider === 'azure_blob' && <div className="mb-4"><FilePreview name={reviewDoc.filename} fileKey={reviewDoc.id} height="50vh" load={inline => api.downloadBillingDocument(reviewDoc.id, inline)} /></div>}
        {canEdit && reviewDoc.status !== 'void' ? <Review document={reviewDoc} onSaved={opts => (opts?.keepOpen ? setRevision(v => v + 1) : refresh())} /> : <p className="text-xs text-slate-500">{reviewDoc.status === 'void' ? 'This bill was rejected and is left out of totals.' : ''}</p>}
        {reviewDoc.extraction_message && <p className="mt-4 rounded-lg bg-slate-800/40 px-3 py-2 text-xs leading-5 text-slate-400">{reviewDoc.extraction_message}</p>}
      </Modal>}
    </>}
  </BillingPage>;
}

export default function AzureBilling() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const id = params.get('customer') || '';
  const [customers, setCustomers] = useState([]);
  const [settings, setSettings] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const [summary, setSummary] = useState({});
  const [mailRev, setMailRev] = useState(0);
  const loadSummary = useCallback(() => api.getBillingCustomersSummary().then(d => setSummary(Object.fromEntries((d.items || []).map(r => [r.customer_id, r])))).catch(() => {}), []);
  const load = useCallback(async () => { const [list, config] = await Promise.all([api.listBillingCustomers(), api.getBillingConnection()]); setCustomers(list.items); setSettings(config); loadSummary(); }, [loadSummary]);
  useEffect(() => { let live = true; Promise.all([api.listBillingCustomers(), api.getBillingConnection()]).then(([list, config]) => { if (live) { setCustomers(list.items); setSettings(config); } }).catch(err => { if (live) setError(errorMessage(err)); }); loadSummary(); return () => { live = false; }; }, [loadSummary]);
  const canImportMail = !!settings?.can_edit;
  // Mail auto-import: runs by itself (silent sign-in only, at most every 30 min).
  useEffect(() => {
    if (!canImportMail) return undefined;
    let live = true;
    api.autoMailImport().then(result => {
      if (!live || !result || !(result.review || result.unmatched)) return;
      toast.success(`From mail: ${result.review} new item${result.review === 1 ? '' : 's'} added for review${result.unmatched ? `, ${result.unmatched} need a customer` : ''}.`);
      setMailRev(v => v + 1);
      load().catch(() => {});
    });
    return () => { live = false; };
  }, [canImportMail, load]);
  const run = async fn => { setBusy(true); setError(''); try { await fn(); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } };
  if (!settings) return <BillingPage title="Azure Billing" description="Your customer billing workspace.">{error ? <><BillingNotice error>{error}</BillingNotice><button className={secondary} onClick={() => run(load)}>Try again</button></> : <p role="status">Loading workspace…</p>}</BillingPage>;
  if (location.pathname.endsWith('/settings')) return <StorageSettings settings={settings} onReload={load} />;
  const customer = customers.find(item => item.id === id);
  if (customer) return <CustomerProfile key={id} customer={customer} settings={settings} summary={summary[customer.id]} onCustomerChanged={load} />;
  const canDelete = !!settings.can_edit;
  const onDelete = item => {
    const typed = window.prompt(`Permanently delete "${item.name}", its subscriptions and all its monthly entries?\n\nThis cannot be undone. Type DELETE to confirm:`);
    if (typed == null) return;
    if (typed.trim().toUpperCase() !== 'DELETE') { setError('You did not type DELETE, so nothing was deleted.'); return; }
    run(async () => { const r = await api.deleteBillingItem('customer', item.id, 'DELETE'); await load(); setError(''); window.alert(`Deleted ${item.name} (${r.subscriptions} subscriptions, ${r.entries} monthly entries).`); });
  };
  if (params.get('map') === '1' || location.pathname.endsWith('/mapping')) return <BillingPage title="Settings" description="Link Azure subscriptions to billing customers so PO / BOQ notes show on the cost dashboard."><BillingSettingsTabs /><AzureLinks canEdit={!!settings.can_edit} /></BillingPage>;
  const linkCrm = () => run(async () => {
    const r = await api.linkAllCrm();
    await load();
    const sync = await api.syncAllCrm(true).catch(() => null);
    toast.success(`Freshsales: ${r.linked.length} customer${r.linked.length === 1 ? '' : 's'} linked${r.needs_choice.length ? `; ${r.needs_choice.length} need you to pick the account (open the customer → CRM)` : ''}${r.remaining ? `; run again for ${r.remaining} more` : ''}.${sync?.started ? ' Fetching contacts, deals and all tickets for every linked customer in the background.' : ''}`, { duration: 9000 });
  });
  const exportCsv = () => run(async () => saveFile(await api.exportBillingCustomersCsv(), 'customers.csv'));
  return <BillingPage title="Customers" description="Your customer book: billing, profit, dues and credit notes for every account in one place." actions={settings.can_edit && <><button type="button" className={secondary} disabled={busy} onClick={linkCrm}><Handshake size={16} />Link &amp; sync CRM</button><Link className={secondary} to="/azure-billing/mapping"><Link2 size={16} />Map Azure subscriptions</Link></>}>
    {error && <BillingNotice error>{error}</BillingNotice>}{id && !customer && <BillingNotice error>That customer could not be found in this workspace.</BillingNotice>}
    {adding && settings.can_edit && <section className={panel}><h2 className="mb-5 text-lg font-semibold">New customer</h2><CompanyForm busy={busy} onCancel={() => setAdding(false)} onSave={async form => run(async () => { const created = await api.createBillingCustomer(form); await load(); setParams({ customer: created.id }); setAdding(false); })} /></section>}
    {importing && settings.can_edit && <LedgerImport onImported={load} />}
    {!settings.connection && <BillingNotice>Connect document storage before uploading bills. <Link to="/azure-billing/settings" className="text-blue-400 underline">Open settings</Link></BillingNotice>}
    <MailInbox key={mailRev} customers={customers} canEdit={!!settings.can_edit} onChanged={load} collapsible />
    <CustomerDirectory customers={customers} summary={summary} canEdit={canDelete} busy={busy} onAdd={() => { setAdding(v => !v); window.scrollTo({ top: 0, behavior: 'smooth' }); }} onImport={() => setImporting(v => !v)} onExport={exportCsv} onDelete={onDelete} />
    <p className="flex items-center gap-2 text-xs text-slate-500"><Settings size={14} />{settings.can_edit ? 'You can manage customers and bills.' : 'You have read-only access.'} Storage and extraction settings are separate from your billing records.</p>
  </BillingPage>;
}


function DeleteDocButton({ doc, busy, run, onDone }) {
  return <button className="inline-flex items-center gap-1 text-xs font-medium text-rose-500 hover:underline" disabled={busy} onClick={() => { if (window.confirm(`Delete ${doc.filename}? The bill and its uploaded file are removed for good. This cannot be undone.`)) run(async () => { await api.deleteBillingDocument(doc.id); onDone(); }); }}>Delete bill</button>;
}


/* Outlook conversations are many; show them only when asked. */
function OutlookConversations({ customerId, canEdit }) {
  const [open, setOpen] = useState(false);
  if (!open) return <button type="button" onClick={() => setOpen(true)} className="flex w-full items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 px-4 py-2.5 text-left text-sm text-slate-300 hover:border-slate-600"><Mail size={15} className="text-slate-500" /><span className="flex-1">Outlook conversations with this customer</span><span className="text-xs text-[#c2410c]">Show</span></button>;
  return <div className="space-y-2"><button type="button" onClick={() => setOpen(false)} className="text-xs text-slate-400 hover:text-slate-100">Hide Outlook conversations</button><CustomerMail customerId={customerId} canEdit={canEdit} /></div>;
}
