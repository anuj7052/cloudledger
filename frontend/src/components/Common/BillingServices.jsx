import { useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { CalendarCheck, ChevronDown, ChevronRight, CloudDownload, Download, ExternalLink, Eye, FileText, Folder, Layers, Loader2, MessageSquare, Paperclip, FileSpreadsheet, Pencil, Plus, Receipt, ScanText, Search, Sparkles, Trash2, Upload, X } from 'lucide-react';
import Modal from './Modal';
import FilePreviewDialog from './FilePreview';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';

/*
 * Subscription → services trail. Each service records the PO and BOQ it was
 * activated under, when, its expected monthly cost, the proof documents and a
 * running notes log — so every cost can be traced back to its approval.
 */

const KINDS = { po: 'PO', boq: 'BOQ', approval: 'Approval / email', proof: 'Proof', other: 'Other' };
const STATUS = { planned: ['Planned', 'bg-slate-700/40 text-slate-300'], active: ['Active', 'bg-emerald-500/10 text-emerald-500'], stopped: ['Stopped', 'bg-rose-500/10 text-rose-400'] };
const EMPTY = { name: '', po_number: '', po_date: '', boq_ref: '', activated_on: '', stopped_on: '', monthly_cost: '', currency: 'INR', status: 'active', description: '' };
const field = 'mt-1.5 h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const btn = 'inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-semibold disabled:opacity-50';
const primary = `${btn} bg-[#ea580c] text-[#ffffff] hover:bg-[#c2410c]`;
const ghost = `${btn} border border-slate-700 text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c]`;
const money = (v, c = 'INR') => (v == null || v === '' ? '—' : `${c} ${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const month = p => (p ? new Date(`${p}-01T00:00:00`).toLocaleDateString('en-GB', { month: 'short', year: 'numeric' }) : '—');
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const when = d => (d ? new Date(d.replace(' ', 'T') + 'Z').toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
const size = n => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

const PO_ACCEPT = '.pdf,.png,.jpg,.jpeg,.xlsx,.csv,.txt,.docx,.doc,.xls,.msg,.eml';
const READ_LABELS = { po_number: 'PO number', po_date: 'PO date', activated_on: 'Activated on', boq_ref: 'BOQ', name: 'Service', monthly_cost: 'Monthly cost', description: 'Description', currency: 'Currency' };

/* Picks a PO file, asks the server to read it, and reports what was found. */
function PoReader({ file, scan, onPick, onRemove }) {
  const ref = useRef(null);
  const [drag, setDrag] = useState(false);
  const pick = list => { const f = list?.[0]; if (f) onPick(f); if (ref.current) ref.current.value = ''; };
  if (!file) {
    return (
      <div onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={e => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files); }}
        className={`rounded-xl border-2 border-dashed p-4 text-center transition ${drag ? 'border-[#ea580c] bg-[#fff7ed]' : 'border-slate-700'}`}>
        <input ref={ref} type="file" accept={PO_ACCEPT} className="hidden" onChange={e => pick(e.target.files)} />
        <ScanText className="mx-auto text-[#ea580c]" size={22} />
        <p className="mt-1.5 text-sm font-medium text-slate-200">Drop the PO here, or <button type="button" className="font-semibold text-[#c2410c] underline-offset-2 hover:underline" onClick={() => ref.current?.click()}>choose a file</button></p>
        <p className="mt-0.5 text-xs text-slate-500">PDF, scan or photo. We read it and fill the form; the file is attached as the PO document when you save.</p>
      </div>
    );
  }
  const found = Object.keys(scan?.fields || {}).filter(k => READ_LABELS[k]);
  return (
    <div className="rounded-xl border border-slate-700 bg-slate-950/40 p-3">
      <div className="flex items-center gap-2">
        <FileText size={16} className="shrink-0 text-[#ea580c]" />
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-200" title={file.name}>{file.name}</span>
        <span className="text-xs text-slate-500">{size(file.size)}</span>
        {scan !== 'loading' && <button type="button" aria-label="Remove PO file" className="rounded p-1 text-slate-500 hover:text-red-400" onClick={onRemove}><X size={14} /></button>}
      </div>
      {scan === 'loading' ? <p className="mt-2 flex items-center gap-2 text-xs text-slate-400"><Loader2 size={13} className="animate-spin" />Reading the PO… scans can take up to 30 seconds.</p> : scan && (
        <div className="mt-2 space-y-1.5 text-xs">
          <p className={found.length ? 'flex items-center gap-1.5 text-emerald-600' : 'text-amber-600'}>{found.length > 0 && <Sparkles size={13} />}{found.length ? `Filled ${found.length} field${found.length > 1 ? 's' : ''}: ${found.map(k => READ_LABELS[k]).join(', ')}. Check them before saving.` : scan.message}</p>
          {(scan.fields?.vendor || scan.fields?.total_amount) && <p className="text-slate-400">{scan.fields.vendor && <>Vendor <span className="font-medium text-slate-200">{scan.fields.vendor}</span></>}{scan.fields.vendor && scan.fields.total_amount && ' · '}{scan.fields.total_amount && <>PO total <span className="font-medium text-slate-200">{money(scan.fields.total_amount, scan.fields.currency || 'INR')}</span></>}{scan.fields.net_amount && <> · before tax {money(scan.fields.net_amount, scan.fields.currency || 'INR')}</>}</p>}
          {(scan.notes || []).map(n => <p key={n} className="text-amber-600">{n}</p>)}
        </div>
      )}
    </div>
  );
}

/* Company PO library in SharePoint: search (starting with the customer's name)
   or browse folders, pick a file, and it goes through the same read-and-fill
   flow as "Upload PO". The file is copied into app storage when the PO is saved. */
function SharePointPicker({ customerName, onPick, onClose, kindLabel = 'PO' }) {
  const firstWord = (customerName || '').replace(/\b(pvt|private|ltd|limited|llp|inc|technologies|solutions|services)\b\.?/gi, '').trim().split(/\s+/).slice(0, 2).join(' ');
  const [query, setQuery] = useState(firstWord ? `${firstWord} ${kindLabel}` : kindLabel);
  const [trail, setTrail] = useState([]); // [{id, name}] when browsing folders
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [taking, setTaking] = useState('');
  const load = async (q, folder) => {
    setLoading(true); setError('');
    try { setData(await api.browsePoSource(q ? { q } : { folder_id: folder?.id || '', drive_id: data?.drive_id || '' })); } catch (e) { setError(errorMessage(e)); } finally { setLoading(false); }
  };
  useEffect(() => { load(query); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const openFolder = item => { const next = [...trail, { id: item.id, name: item.name }]; setTrail(next); setQuery(''); load('', item); };
  const goTo = index => { const next = index < 0 ? [] : trail.slice(0, index + 1); setTrail(next); setQuery(''); load('', next[next.length - 1]); };
  const take = async item => {
    setTaking(item.id);
    try {
      const blob = await api.downloadPoSource(item.drive_id, item.id);
      onPick(new File([blob], item.name, { type: blob.type || 'application/octet-stream' }));
    } catch (e) { toast.error(errorMessage(e)); setTaking(''); }
  };
  const when = d => (d ? new Date(d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
  return (
    <Modal title={`Pick a ${kindLabel} from SharePoint`} subtitle={data?.site || 'Company PO library'} icon={CloudDownload} onClose={onClose} busy={!!taking}>
      <form className="flex gap-2" onSubmit={e => { e.preventDefault(); setTrail([]); load(query.trim()); }}>
        <label className="relative flex-1"><Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" /><input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Search PO number, customer, file name…" aria-label="Search SharePoint" className="h-9 w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-2 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /></label>
        <button className={primary} disabled={loading}>Search</button>
        <button type="button" className={ghost} disabled={loading} onClick={() => goTo(-1)}><Folder size={14} />Browse</button>
      </form>
      {!query && <nav aria-label="Folder" className="mt-3 flex flex-wrap items-center gap-1 text-xs text-slate-400"><button type="button" className="hover:text-[#c2410c]" onClick={() => goTo(-1)}>{data?.drives?.find(d => d.id === data?.drive_id)?.name || 'Documents'}</button>{trail.map((f, i) => <span key={f.id} className="flex items-center gap-1"><ChevronRight size={12} /><button type="button" className="hover:text-[#c2410c]" onClick={() => goTo(i)}>{f.name}</button></span>)}</nav>}
      <div className="mt-3 max-h-[55vh] min-h-[12rem] overflow-y-auto rounded-lg border border-slate-800">
        {loading ? <p className="flex items-center justify-center gap-2 py-12 text-sm text-slate-400"><Loader2 size={15} className="animate-spin" />Reading SharePoint…</p>
          : error ? <p className="px-4 py-10 text-center text-sm text-rose-400">{error}</p>
          : !data?.items?.length ? <p className="px-4 py-10 text-center text-sm text-slate-400">Nothing found. Try the PO number, a shorter name, or Browse.</p>
          : <ul className="divide-y divide-slate-800">{data.items.map(item => (
            <li key={item.id} className={`flex items-center gap-3 px-3 py-2.5 ${item.supported ? '' : 'opacity-50'}`}>
              {item.folder ? <Folder size={18} className="shrink-0 text-amber-500" /> : <FileText size={18} className="shrink-0 text-[#ea580c]" />}
              <button type="button" disabled={!item.supported || !!taking} onClick={() => (item.folder ? openFolder(item) : take(item))} className="min-w-0 flex-1 text-left disabled:cursor-not-allowed">
                <span className="block truncate text-sm font-medium text-slate-100" title={item.name}>{item.name}</span>
                <span className="block truncate text-[11px] text-slate-500">{item.folder ? `${item.children ?? ''} item${item.children === 1 ? '' : 's'}` : [item.path, when(item.modified), item.size != null && size(item.size)].filter(Boolean).join(' · ')}</span>
              </button>
              {item.web_url && <a href={item.web_url} target="_blank" rel="noreferrer" title="Open in SharePoint" aria-label={`Open ${item.name} in SharePoint`} className="rounded p-1 text-slate-500 hover:text-[#c2410c]"><ExternalLink size={14} /></a>}
              {!item.folder && item.supported && <button type="button" disabled={!!taking} onClick={() => take(item)} className={`${ghost} h-8 py-0 text-xs`}>{taking === item.id ? <Loader2 size={13} className="animate-spin" /> : <ScanText size={13} />}Use</button>}
            </li>))}</ul>}
      </div>
      <p className="mt-2 text-[11px] text-slate-500">Opened with your own Microsoft sign-in. {kindLabel === 'PO' ? 'The PO is read automatically and copied into this customer\'s files when you save.' : `The file is copied into this PO's documents as ${kindLabel}.`}</p>
    </Modal>
  );
}

function ServiceForm({ initial, customerId, subscriptions, onSave, onCancel, busy, startFile }) {
  const [form, setForm] = useState(initial);
  const [file, setFile] = useState(null);
  const [scan, setScan] = useState(null);
  const [filled, setFilled] = useState({});
  const set = patch => setForm(f => ({ ...f, ...patch }));
  const read = async f => {
    setFile(f); setScan('loading');
    try {
      const result = await api.extractBillingPo(customerId, f);
      const x = result.fields || {};
      const patch = {};
      for (const k of ['po_number', 'po_date', 'activated_on', 'boq_ref', 'name', 'monthly_cost', 'currency']) if (x[k]) patch[k] = x[k];
      const extra = [x.description, x.vendor && `Vendor: ${x.vendor}`, x.total_amount && `PO total: ${money(x.total_amount, x.currency || 'INR')}`].filter(Boolean).join('\n');
      if (extra) patch.description = form.description ? `${form.description}\n${extra}` : extra;
      setForm(cur => ({ ...cur, ...patch }));
      setFilled(Object.fromEntries(Object.keys(patch).map(k => [k, true])));
      setScan(result);
    } catch (e) { setScan({ fields: {}, notes: [], message: `${errorMessage(e)} Fill the details by hand; the file will still be attached.` }); }
  };
  useEffect(() => { if (startFile) read(startFile); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const ring = key => (filled[key] ? ' border-emerald-500/60 bg-emerald-500/5' : '');
  const input = (key, label, props = {}) => <label className="block text-xs text-slate-400">{label}{filled[key] && <span className="ml-1.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-600">from PO</span>}<input className={field + ring(key)} value={form[key] ?? ''} onChange={e => { set({ [key]: e.target.value }); setFilled(f => ({ ...f, [key]: false })); }} {...props} /></label>;
  const reading = scan === 'loading';
  return (
    <Modal title={initial.id ? 'Edit PO / service' : 'New PO / service'} subtitle={subscriptions.find(w => w.id === form.workload_id)?.name} icon={FileText} onClose={onCancel} busy={busy}
      footer={<div className="flex items-center justify-end gap-2">{file && !reading && <span className="mr-auto hidden items-center gap-1 text-xs text-slate-500 sm:inline-flex"><Paperclip size={12} />PO file will be attached</span>}<button type="button" className={ghost} onClick={onCancel}>Cancel</button><button form="service-form" className={primary} disabled={busy || reading || !form.name.trim() || !form.workload_id}>{busy && <Loader2 size={15} className="animate-spin" />}Save PO</button></div>}>
    <form id="service-form" className="space-y-4" onSubmit={e => { e.preventDefault(); onSave({ ...form, monthly_cost: form.monthly_cost === '' ? null : form.monthly_cost }, file); }}>
      <PoReader file={file} scan={scan} onPick={read} onRemove={() => { setFile(null); setScan(null); setFilled({}); }} />
      <div className="grid gap-4 sm:grid-cols-2">
        {!initial.id && <label className="block text-xs text-slate-400 sm:col-span-2">Subscription<select className={field} value={form.workload_id || ''} onChange={e => set({ workload_id: e.target.value })} required>{subscriptions.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>}
        {input('po_number', 'PO number', { placeholder: 'e.g. PO-2026-0142' })}
        {input('po_date', 'PO date', { type: 'date' })}
        {input('boq_ref', 'BOQ reference', { placeholder: 'e.g. BOQ v3 · line 12' })}
        {input('name', 'Service activated', { required: true, placeholder: 'e.g. Azure SQL Database, VM D4s v5' })}
        <label className="block text-xs text-slate-400">Status<select className={field} value={form.status} onChange={e => set({ status: e.target.value })}>{Object.entries(STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</select></label>
        {input('activated_on', 'Activated on', { type: 'date' })}
        {form.status === 'stopped' && input('stopped_on', 'Stopped on', { type: 'date' })}
        {input('monthly_cost', `Expected monthly cost (${form.currency || 'INR'})`, { type: 'number', min: 0, step: '0.01', placeholder: '0.00' })}
      </div>
      <label className="block text-xs text-slate-400">Description{filled.description && <span className="ml-1.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-600">from PO</span>}<textarea rows={3} className={`${field} h-auto py-2${ring('description')}`} value={form.description} onChange={e => { set({ description: e.target.value }); setFilled(f => ({ ...f, description: false })); }} placeholder="What was activated and why" /></label>
    </form>
    </Modal>
  );
}

function ServiceCard({ service, subName, canEdit, onChanged, onEdit, onDeleted, customerName = '', poSource = false, quotes = [], entries = [], documents = [], customerId = '', provider = 'azure_blob', onDataChanged }) {
  const [tab, setTab] = useState('po');
  const quoteRef = useRef(null);
  const billRef = useRef(null);
  const [billKind, setBillKind] = useState('customer');
  const [billMonth, setBillMonth] = useState(new Date().toISOString().slice(0, 7));
  const addQuote = file => act(async () => {
    const q = await api.createQuote(customerId, { title: file.name.replace(/\.[^.]+$/, '').slice(0, 200) || 'Quotation', status: 'received', service_id: service.id });
    await api.uploadQuoteFile(q.id, file);
    if (quoteRef.current) quoteRef.current.value = '';
    await onDataChanged?.();
  }, 'Quotation added to this PO');
  const addBill = file => act(async () => {
    const form = new FormData(); form.append('file', file); form.append('kind', billKind); form.append('period', billMonth);
    const r = await api.uploadBillingDocument(customerId, form, provider);
    const entry = entries.find(e => e.workload_id === service.workload_id && e.period === billMonth && !e.archived);
    if (entry && r?.document?.id && !(entry.proof_documents || []).includes(r.document.id)) await api.updateBillingEntryMeta(entry.id, { proof_documents: [...(entry.proof_documents || []), r.document.id] });
    if (billRef.current) billRef.current.value = '';
    await onDataChanged?.();
  }, 'Bill uploaded to Bills & uploads');
  const [previewOther, setPreviewOther] = useState(null);
  const myQuotes = quotes.filter(q => q.service_id === service.id);
  const from = (service.activated_on || '').slice(0, 7);
  const to = service.status === 'stopped' ? (service.stopped_on || '').slice(0, 7) : '';
  const myBills = entries.filter(e => e.workload_id === service.workload_id && !e.archived && (!from || e.period >= from) && (!to || e.period <= to)).sort((a, b) => b.period.localeCompare(a.period));
  const [fromSp, setFromSp] = useState(false);
  const [kind, setKind] = useState('po');
  const [note, setNote] = useState('');
  const [previewFile, setPreviewFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [status, statusClass] = STATUS[service.status] || STATUS.active;
  const act = async (fn, ok) => { setBusy(true); try { await fn(); if (ok) toast.success(ok); await onChanged(); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); } };
  const upload = (files, as = kind) => act(async () => { for (const f of files) await api.uploadBillingServiceFile(service.id, as, f); }, files.length > 1 ? `${files.length} documents uploaded` : 'Document uploaded');
  const viewable = () => true;
  const filesBlock = (kinds, list, empty) => <>
          {canEdit && <div className="mt-2 flex flex-wrap items-center gap-2">{kinds.length > 1 && <select aria-label="Document type" value={kinds.includes(kind) ? kind : kinds[0]} onChange={e => setKind(e.target.value)} className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm text-slate-200">{kinds.map(k => <option key={k} value={k}>{KINDS[k]}</option>)}</select>}<label className={`${ghost} cursor-pointer ${busy ? 'pointer-events-none opacity-50' : ''}`}><input type="file" multiple className="hidden" disabled={busy} onChange={e => { const list = [...(e.target.files || [])]; e.target.value = ''; if (list.length) upload(list, kinds.includes(kind) ? kind : kinds[0]); }} />{busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}{kinds.length === 1 ? `Upload ${KINDS[kinds[0]]}` : 'Upload'}</label>{poSource && <button type="button" className={ghost} disabled={busy} onClick={() => setFromSp(true)}><CloudDownload size={14} />From SharePoint</button>}</div>}
          {fromSp && <SharePointPicker customerName={customerName} kindLabel={KINDS[kinds.includes(kind) ? kind : kinds[0]].split(' ')[0]} onClose={() => setFromSp(false)} onPick={f => { setFromSp(false); upload([f], kinds.includes(kind) ? kind : kinds[0]); }} />}
          {!list.length ? <p className="mt-3 text-xs text-slate-500">{empty}</p> : <ul className="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800">{list.map(f => <li key={f.id} className="flex items-center gap-2 px-3 py-2 text-sm"><FileText size={15} className="shrink-0 text-[#ea580c]" /><span className="rounded bg-[#ffedd5] px-1.5 text-[11px] font-medium text-[#9a3412]">{KINDS[f.kind] || f.kind}</span><span className="min-w-0 flex-1 truncate text-slate-200" title={f.filename}>{f.filename}</span><span className="hidden text-xs text-slate-500 sm:inline">{size(f.size)} · {when(f.created_at)}</span>{viewable(f) && <button type="button" aria-label={`View ${f.filename}`} title="View" onClick={() => view(f)} className="rounded p-1 text-slate-500 hover:text-[#c2410c]"><Eye size={14} /></button>}<button type="button" aria-label={`Download ${f.filename}`} onClick={() => download(f)} className="rounded p-1 text-slate-500 hover:text-[#c2410c]"><Download size={14} /></button>{canEdit && <button type="button" aria-label={`Delete ${f.filename}`} onClick={() => window.confirm(`Delete ${f.filename}?`) && act(() => api.deleteBillingServiceFile(f.id), 'Document deleted')} className="rounded p-1 text-slate-500 hover:text-red-400"><X size={14} /></button>}</li>)}</ul>}
  </>;
  const view = f => setPreviewFile(f);
  const download = async f => { try { const blob = await api.downloadBillingServiceFile(f.id); const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = f.filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); } catch (e) { toast.error(errorMessage(e)); } };
  const missing = [!service.po_number && 'PO', !service.files.some(f => f.kind === 'po') && 'PO document'].filter(Boolean);
  return (
    <article className="bg-slate-950/30 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2"><h3 className="text-base font-semibold text-slate-100">{service.name}</h3><span className={`rounded-full px-2 py-0.5 text-xs font-medium ${statusClass}`}>{status}</span>{missing.length > 0 && <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-xs text-amber-600">Missing: {missing.join(', ')}</span>}</div>
          <p className="mt-1 text-xs text-slate-500">Subscription: {subName}</p>
        </div>
        {canEdit && <div className="flex gap-1"><button type="button" className="rounded p-1.5 text-slate-500 hover:text-[#c2410c]" aria-label="Edit service" onClick={onEdit}><Pencil size={15} /></button><button type="button" className="rounded p-1.5 text-slate-500 hover:text-red-400" aria-label="Delete service" onClick={() => window.confirm(`Delete "${service.name}" with its ${service.files.length} document(s) and ${service.notes.length} note(s)? This cannot be undone.`) && act(async () => { await api.deleteBillingService(service.id); onDeleted(); }, 'Service deleted')}><Trash2 size={15} /></button></div>}
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
        {[['PO number', service.po_number || '—'], ['PO date', day(service.po_date)], ['BOQ', service.boq_ref || '—'], ['Activated', day(service.activated_on)], [service.status === 'stopped' ? 'Stopped' : 'Monthly cost', service.status === 'stopped' ? day(service.stopped_on) : money(service.monthly_cost, service.currency)], ['Documents', service.files.length]].map(([k, v]) => <div key={k}><dt className="text-xs text-slate-500">{k}</dt><dd className="mt-0.5 break-words font-medium text-slate-200">{v}</dd></div>)}
      </dl>
      {service.description && <p className="mt-3 whitespace-pre-wrap text-sm text-slate-400">{service.description}</p>}
      <div className="mt-5 grid items-start gap-4 md:grid-cols-[11rem_minmax(0,1fr)]">
        <nav role="tablist" aria-orientation="vertical" aria-label="Service records" className="flex gap-1 overflow-x-auto rounded-xl border border-slate-800 bg-slate-900 p-1.5 md:block md:space-y-0.5">
          <p className="hidden px-2.5 pb-1.5 pt-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500 md:block">This PO</p>
          {[['po', 'PO files', service.files.filter(f => f.kind !== 'boq').length, Paperclip], ['boq', 'BOQ', service.files.filter(f => f.kind === 'boq').length, FileSpreadsheet], ['quotes', 'Quotations', myQuotes.length, FileText], ['bills', 'Bills', myBills.length, Receipt], ['notes', 'Notes', service.notes.length, MessageSquare]].map(([k, label, n, Icon]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)} className={`flex w-full shrink-0 items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition ${tab === k ? 'bg-[#ffedd5] font-semibold text-[#9a3412]' : 'text-slate-300 hover:bg-slate-800'}`}><Icon size={14} className="shrink-0" /><span className="flex-1 truncate">{label}</span><span className={`rounded-full px-1.5 text-[11px] tabular-nums ${tab === k ? 'bg-white/60' : 'bg-slate-800 text-slate-400'}`}>{n}</span></button>
          ))}
        </nav>
        <div className="min-w-0">
          {tab === 'po' && filesBlock(['po', 'approval', 'proof', 'other'], service.files.filter(f => f.kind !== 'boq'), 'No PO yet. Upload the PO, the approval mail or other proof.')}
          {tab === 'boq' && filesBlock(['boq'], service.files.filter(f => f.kind === 'boq'), 'No BOQ yet. Upload the BOQ for this PO.')}
          {tab === 'quotes' && canEdit && <div className="mb-2 flex flex-wrap items-center gap-2"><input ref={quoteRef} type="file" className="hidden" onChange={e => e.target.files?.[0] && addQuote(e.target.files[0])} /><button type="button" className={ghost} disabled={busy} onClick={() => quoteRef.current?.click()}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}Upload quotation</button><span className="text-[11px] text-slate-500">Added to Quotations and linked to this PO.</span></div>}
          {tab === 'quotes' && (!myQuotes.length ? <p className="text-xs text-slate-500">No quotation linked to this PO yet.</p> : <ul className="divide-y divide-slate-800 rounded-lg border border-slate-800">{myQuotes.map(q => (
            <li key={q.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
              <FileText size={15} className="shrink-0 text-[#ea580c]" />
              <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium text-slate-100">{q.title || q.number || 'Quotation'}</span><span className="block truncate text-[11px] text-slate-500">{[q.number, day(q.quote_date), q.status].filter(v => v && v !== '—').join(' · ')}</span></span>
              <span className="text-sm tabular-nums text-slate-200">{money(q.amount, q.currency)}</span>
              {q.file_path && <button type="button" title="View" aria-label={`View ${q.file_name || 'quotation'}`} onClick={() => setPreviewOther({ name: q.file_name || 'Quotation', key: `q:${q.id}`, load: inline => api.downloadQuoteFile(q.id, inline) })} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"><Eye size={15} /></button>}
            </li>))}</ul>)}
          {tab === 'bills' && canEdit && <div className="mb-2 flex flex-wrap items-center gap-2">
            <select aria-label="Bill type" value={billKind} onChange={e => setBillKind(e.target.value)} className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm text-slate-200"><option value="customer">Customer invoice</option><option value="distributor">Distributor invoice</option><option value="azure_usage">Azure usage bill</option></select>
            <input type="month" aria-label="Billing month" value={billMonth} onChange={e => setBillMonth(e.target.value)} className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm text-slate-200" />
            <input ref={billRef} type="file" accept=".pdf,.png,.jpg,.jpeg,.xlsx,.csv" className="hidden" onChange={e => e.target.files?.[0] && addBill(e.target.files[0])} />
            <button type="button" className={ghost} disabled={busy || !billMonth} onClick={() => billRef.current?.click()}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}Upload bill</button>
            <span className="w-full text-[11px] text-slate-500">Goes to Bills &amp; uploads for that month and is linked as proof to this subscription’s monthly bill. Amounts are entered when you check it.</span>
          </div>}
          {tab === 'bills' && (!myBills.length ? <p className="text-xs text-slate-500">No monthly bill for this subscription{service.activated_on ? ` since ${day(service.activated_on)}` : ''} yet.</p> : <>
            <p className="mb-2 text-[11px] text-slate-500">Monthly billing of the subscription “{subName}”{service.activated_on ? ` since ${day(service.activated_on)}` : ''}. Bills are per subscription, so every service on it shares them.</p>
            <div className="overflow-x-auto rounded-lg border border-slate-800"><table className="w-full min-w-[34rem] text-xs">
              <thead className="bg-slate-950/40 text-left text-[10px] uppercase tracking-wide text-slate-500"><tr>{['Month', 'Invoice', 'Billed', 'Cost', 'Remark', ''].map(h => <th key={h} className={`px-3 py-1.5 font-medium ${['Billed', 'Cost'].includes(h) ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
              <tbody>{myBills.map(e => { const linked = (e.proof_documents || []).map(id => documents.find(d => d.id === id)).filter(Boolean); const proof = linked.length ? linked : documents.filter(d => d.period === e.period && d.invoice_number && [e.invoice_number, e.distributor_invoice].includes(d.invoice_number)); return (
                <tr key={e.id} className="border-t border-slate-800/70">
                  <td className="whitespace-nowrap px-3 py-1.5 font-medium text-slate-200">{month(e.period)}</td>
                  <td className="px-3 py-1.5 text-slate-400">{e.invoice_number || '—'}</td>
                  <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums text-slate-100">{money(e.customer_amount, e.currency)}</td>
                  <td className="whitespace-nowrap px-3 py-1.5 text-right tabular-nums text-slate-300">{money(e.allocated_cost ?? e.distributor_amount, e.currency)}</td>
                  <td className="max-w-[12rem] truncate px-3 py-1.5 text-slate-400" title={e.notes || ''}>{e.notes || '—'}</td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right">{proof.length ? proof.map(d => <button key={d.id} type="button" title={`View ${d.filename}`} aria-label={`View ${d.filename}`} onClick={() => setPreviewOther({ name: d.filename, key: `d:${d.id}`, load: inline => api.downloadBillingDocument(d.id, inline) })} className="rounded p-1 text-[#ea580c] hover:bg-slate-800"><Paperclip size={13} /></button>) : <span className="text-[10px] text-slate-600" title="Link the bill PDF in Monthly billing (paperclip)">no PDF</span>}</td>
                </tr>); })}</tbody>
            </table></div>
          </>)}
          {tab === 'notes' && <>
          {canEdit && <form className="mt-2 flex gap-2" onSubmit={e => { e.preventDefault(); if (note.trim()) act(async () => { await api.addBillingServiceNote(service.id, note.trim()); setNote(''); }, 'Note added'); }}><input value={note} onChange={e => setNote(e.target.value)} placeholder="e.g. Approved by Ravi on call, PO to follow" className="h-9 min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /><button className={ghost} disabled={busy || !note.trim()}>Add</button></form>}
          {!service.notes.length ? <p className="mt-2 text-xs text-slate-500">No notes yet.</p> : <ol className="mt-2 space-y-2">{service.notes.map(n => <li key={n.id} className="rounded-lg border-l-2 border-[#ea580c] bg-slate-800/40 px-3 py-2"><p className="whitespace-pre-wrap text-sm text-slate-200">{n.body}</p><p className="mt-1 flex items-center justify-between text-[11px] text-slate-500"><span>{n.author} · {when(n.created_at)}</span>{canEdit && <button type="button" aria-label="Delete note" onClick={() => window.confirm('Delete this note?') && act(() => api.deleteBillingServiceNote(n.id))} className="hover:text-red-400"><Trash2 size={12} /></button>}</p></li>)}</ol>}
        </>}
        </div>
      </div>
      {previewOther && <FilePreviewDialog name={previewOther.name} fileKey={previewOther.key} subtitle={service.name} load={previewOther.load} onClose={() => setPreviewOther(null)} />}
      {previewFile && <FilePreviewDialog name={previewFile.filename} fileKey={previewFile.id} subtitle={service.name} load={inline => api.downloadBillingServiceFile(previewFile.id, inline)} onClose={() => setPreviewFile(null)} />}
    </article>
  );
}

export default function BillingServices({ customerId, customerName = '', canEdit }) {
  const [ledger, setLedger] = useState(null);
  const [quotes, setQuotes] = useState([]);
  const [provider, setProvider] = useState('azure_blob');
  useEffect(() => { api.getBillingConnection().then(d => setProvider(d?.connection?.provider || 'azure_blob')).catch(() => {}); }, []);
  const reloadAll = async () => { const [l, q] = await Promise.all([api.getBillingLedger(customerId), api.listQuotes(customerId)]); setLedger(l); setQuotes(q.items || []); await load(); };
  const [items, setItems] = useState(null);
  const [sub, setSub] = useState('');
  const [editing, setEditing] = useState(null);
  const [open, setOpen] = useState('');
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState('');
  const load = async () => { const d = await api.listBillingServices(customerId); setItems(d.items || []); };
  useEffect(() => {
    let live = true;
    Promise.all([api.getBillingLedger(customerId), api.listBillingServices(customerId)])
      .then(([l, s]) => { if (live) { setLedger(l); setItems(s.items || []); } })
      .then(() => api.listQuotes(customerId)).then(q => { if (live && q) setQuotes(q.items || []); })
      .catch(e => { if (live) { toast.error(errorMessage(e)); setItems([]); setLedger({ workloads: [] }); } });
    return () => { live = false; };
  }, [customerId]);
  const subscriptions = useMemo(() => (ledger?.workloads || []).filter(w => !w.archived), [ledger]);
  const subName = id => subscriptions.find(w => w.id === id)?.name || 'Unknown subscription';
  const [startFile, setStartFile] = useState(null);
  const [picking, setPicking] = useState(false);
  const [poSource, setPoSource] = useState(false);
  useEffect(() => { api.getPoSource().then(d => setPoSource(!!d.configured)).catch(() => {}); }, []);
  const poRef = useRef(null);
  const save = async (body, file) => {
    setBusy(true);
    let saved = null;
    try {
      saved = editing === 'new' ? await api.createBillingService(customerId, body) : await api.updateBillingService(editing.id, body);
      if (file) {
        try { await api.uploadBillingServiceFile(saved.id, 'po', file); } catch (e) { toast.error(`PO saved, but the file was not attached: ${errorMessage(e)}`); }
      }
      toast.success(editing === 'new' ? 'PO added' : 'PO updated');
      setEditing(null); setStartFile(null);
      if (saved?.id) { setOpen(saved.id); if (sub && saved.workload_id !== sub) setSub(''); }
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); if (saved) await load().catch(() => {}); }
  };
  if (!items || !ledger) return <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 size={15} className="animate-spin" />Loading subscriptions…</p>;
  if (!subscriptions.length) return <div className="rounded-xl border border-dashed border-slate-700 p-10 text-center"><Layers className="mx-auto text-slate-500" size={26} /><p className="mt-3 font-medium text-slate-200">No subscriptions yet</p><p className="mt-1 text-sm text-slate-400">Add a subscription on the Entries page, then record its POs, BOQs and documents here.</p></div>;

  const q = query.trim().toLowerCase();
  const scoped = items.filter(x => !sub || x.workload_id === sub).sort((x, y) => (y.po_date || y.activated_on || '').localeCompare(x.po_date || x.activated_on || ''));
  // #1 is the oldest PO; every new PO gets the next number.
  const order = Object.fromEntries([...items].sort((x, y) => (x.po_date || x.activated_on || x.created_at || '').localeCompare(y.po_date || y.activated_on || y.created_at || '')).map((x, i) => [x.id, i + 1]));
  const shown = scoped.filter(s => !q || [s.name, s.po_number, s.boq_ref, s.description, ...s.notes.map(n => n.body), ...s.files.map(f => f.filename)].some(v => (v || '').toLowerCase().includes(q)));
  const activeCost = scoped.filter(s => s.status === 'active').reduce((t, s) => t + (Number(s.monthly_cost) || 0), 0);
  const missing = scoped.filter(x => !x.po_number || !x.files.some(f => f.kind === 'po')).length;
  const rail = [['', 'All subscriptions', items.length], ...subscriptions.map(w => [w.id, w.name, items.filter(x => x.workload_id === w.id).length])];

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[15rem_minmax(0,1fr)]">
      <nav aria-label="Subscriptions" className="min-w-0 rounded-xl border border-slate-800 bg-slate-900 p-1.5 shadow-sm lg:sticky lg:top-4">
        <p className="px-2.5 pb-1.5 pt-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Subscriptions</p>
        <ul className="flex gap-1 overflow-x-auto lg:block lg:space-y-0.5">
          {rail.map(([id, name, n]) => (
            <li key={id || 'all'} className="shrink-0"><button type="button" aria-current={sub === id ? 'true' : undefined} onClick={() => { setSub(id); setOpen(''); }}
              className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition ${sub === id ? 'bg-[#ffedd5] font-semibold text-[#9a3412]' : 'text-slate-300 hover:bg-slate-800'}`}>
              <span className="truncate">{name}</span><span className={`rounded-full px-1.5 text-[11px] tabular-nums ${sub === id ? 'bg-white/60' : 'bg-slate-800 text-slate-400'}`}>{n}</span>
            </button></li>
          ))}
        </ul>
      </nav>

      <div className="min-w-0 space-y-4">
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800 sm:grid-cols-4">
          {[['POs', new Set(scoped.map(x => x.po_number).filter(Boolean)).size], ['Services', scoped.length], ['Active monthly cost', money(activeCost)], ['Missing PO / proof', missing]].map(([k, v], i) => <div key={k} className="bg-slate-900 p-4"><p className="text-xs text-slate-500">{k}</p><p className={`mt-1 text-lg font-semibold tabular-nums ${i === 3 && v ? 'text-amber-500' : 'text-slate-100'}`}>{v}</p></div>)}
        </div>

        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
          <div className="flex flex-wrap items-center gap-3 border-b border-slate-800 px-4 py-3">
            <h3 className="text-sm font-semibold text-slate-100">{sub ? subName(sub) : 'All POs & services'}</h3>
            <label className="relative ml-auto w-full max-w-xs"><Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" /><input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search PO, BOQ, service, note, file…" aria-label="Search POs" className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /></label>
            {canEdit && <><input ref={poRef} type="file" accept={PO_ACCEPT} className="hidden" onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) { setStartFile(f); setEditing('new'); } }} />
              <button type="button" className={ghost} onClick={() => { setStartFile(null); setEditing('new'); }}><Plus size={15} />New PO</button>
              {poSource && <button type="button" className={ghost} onClick={() => setPicking(true)} title="Pick a PO from the company SharePoint library and fill the details automatically"><CloudDownload size={15} />From SharePoint</button>}
              <button type="button" className={primary} onClick={() => poRef.current?.click()} title="Upload a PO file and fill the details automatically"><Upload size={15} />Upload PO</button></>}
          </div>
          {!scoped.length ? <p className="px-4 py-12 text-center text-sm text-slate-400"><CalendarCheck className="mx-auto mb-2 text-[#ea580c]" size={22} />No PO recorded {sub ? 'for this subscription ' : ''}yet.{canEdit ? ' Click "Upload PO" to read a PO file and fill the details, or "New PO" to type them.' : ''}</p>
            : !shown.length ? <p className="px-4 py-10 text-center text-sm text-slate-400">No PO matches your search.</p> : (
            <ul className="divide-y divide-slate-800">
              {shown.map(x => {
                const [label, cls] = STATUS[x.status] || STATUS.active;
                const expanded = open === x.id;
                const gaps = [!x.po_number && 'PO no.', !x.files.some(f => f.kind === 'po') && 'PO doc'].filter(Boolean);
                return (
                  <li key={x.id}>
                    <button type="button" aria-expanded={expanded} onClick={() => setOpen(expanded ? '' : x.id)} className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-3 text-left transition hover:bg-slate-800/40 sm:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_7rem_6rem_auto]">
                      <span className="min-w-0"><span className="flex items-center gap-1.5"><span className="shrink-0 rounded-md bg-slate-800 px-1.5 text-[10px] font-semibold tabular-nums text-slate-400" title="PO number in order received">#{order[x.id]}</span><span className="truncate text-sm font-semibold text-slate-100">{x.name}</span></span><span className="block truncate text-xs text-slate-500">{x.po_number ? `PO ${x.po_number}` : 'No PO number'}{x.boq_ref ? ` · ${x.boq_ref}` : ''}{!sub ? ` · ${subName(x.workload_id)}` : ''}</span></span>
                      <span className="hidden truncate text-xs text-slate-400 sm:block">{x.po_date ? `PO ${day(x.po_date)}` : ''}{x.activated_on ? `${x.po_date ? ' · ' : ''}live ${day(x.activated_on)}` : ''}</span>
                      <span className="hidden text-right text-sm tabular-nums text-slate-200 sm:block">{money(x.monthly_cost, x.currency)}</span>
                      <span className="hidden sm:block"><span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${cls}`}>{label}</span></span>
                      <span className="flex flex-wrap items-center justify-end gap-2 text-xs text-slate-500">{gaps.length > 0 && <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-600">Missing {gaps.join(', ')}</span>}<span className="inline-flex items-center gap-0.5"><Paperclip size={12} />{x.files.length}</span><span className="inline-flex items-center gap-0.5"><MessageSquare size={12} />{x.notes.length}</span><ChevronDown size={16} className={`transition ${expanded ? 'rotate-180' : ''}`} /></span>
                    </button>
                    {expanded && <div className="border-t border-slate-800"><ServiceCard service={x} customerId={customerId} provider={provider} onDataChanged={reloadAll} quotes={quotes} entries={ledger.entries || []} documents={ledger.documents || []} subName={subName(x.workload_id)} canEdit={canEdit} customerName={customerName} poSource={poSource} onChanged={load} onEdit={() => setEditing(x)} onDeleted={() => { setItems(list => list.filter(i => i.id !== x.id)); setOpen(''); }} /></div>}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
      {picking && <SharePointPicker customerName={customerName} onClose={() => setPicking(false)} onPick={f => { setPicking(false); setStartFile(f); setEditing('new'); }} />}
      {editing && <ServiceForm key={editing === 'new' ? `new-${startFile?.name || ''}` : editing.id} busy={busy} customerId={customerId} startFile={editing === 'new' ? startFile : null} subscriptions={subscriptions} initial={editing === 'new' ? { ...EMPTY, workload_id: sub || subscriptions[0]?.id } : { ...EMPTY, ...Object.fromEntries(Object.entries(editing).map(([k, v]) => [k, v ?? ''])) }} onSave={save} onCancel={() => { setEditing(null); setStartFile(null); }} />}
    </div>
  );
}
