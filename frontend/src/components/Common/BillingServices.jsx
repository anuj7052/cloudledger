import { useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { CalendarCheck, ChevronDown, Download, Eye, FileText, Layers, Loader2, MessageSquare, Paperclip, Pencil, Plus, Search, Trash2, X } from 'lucide-react';
import Modal from './Modal';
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
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const when = d => (d ? new Date(d.replace(' ', 'T') + 'Z').toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
const size = n => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

function ServiceForm({ initial, subscriptions, onSave, onCancel, busy }) {
  const [form, setForm] = useState(initial);
  const set = patch => setForm(f => ({ ...f, ...patch }));
  const input = (key, label, props = {}) => <label className="block text-xs text-slate-400">{label}<input className={field} value={form[key] ?? ''} onChange={e => set({ [key]: e.target.value })} {...props} /></label>;
  return (
    <Modal title={initial.id ? 'Edit PO / service' : 'New PO / service'} subtitle={subscriptions.find(w => w.id === form.workload_id)?.name} icon={FileText} onClose={onCancel} busy={busy}
      footer={<div className="flex justify-end gap-2"><button type="button" className={ghost} onClick={onCancel}>Cancel</button><button form="service-form" className={primary} disabled={busy || !form.name.trim() || !form.workload_id}>{busy && <Loader2 size={15} className="animate-spin" />}Save PO</button></div>}>
    <form id="service-form" className="space-y-4" onSubmit={e => { e.preventDefault(); onSave({ ...form, monthly_cost: form.monthly_cost === '' ? null : form.monthly_cost }); }}>
      <div className="grid gap-4 sm:grid-cols-2">
        {!initial.id && <label className="block text-xs text-slate-400 sm:col-span-2">Subscription<select className={field} value={form.workload_id || ''} onChange={e => set({ workload_id: e.target.value })} required>{subscriptions.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>}
        {input('po_number', 'PO number', { placeholder: 'e.g. PO-2026-0142' })}
        {input('po_date', 'PO date', { type: 'date' })}
        {input('boq_ref', 'BOQ reference', { placeholder: 'e.g. BOQ v3 · line 12' })}
        {input('name', 'Service activated', { required: true, placeholder: 'e.g. Azure SQL Database, VM D4s v5' })}
        <label className="block text-xs text-slate-400">Status<select className={field} value={form.status} onChange={e => set({ status: e.target.value })}>{Object.entries(STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}</select></label>
        {input('activated_on', 'Activated on', { type: 'date' })}
        {form.status === 'stopped' && input('stopped_on', 'Stopped on', { type: 'date' })}
        {input('monthly_cost', 'Expected monthly cost (INR)', { type: 'number', min: 0, step: '0.01', placeholder: '0.00' })}
      </div>
      <label className="block text-xs text-slate-400">Description<textarea rows={2} className={`${field} h-auto py-2`} value={form.description} onChange={e => set({ description: e.target.value })} placeholder="What was activated and why" /></label>
    </form>
    </Modal>
  );
}

function ServiceCard({ service, subName, canEdit, onChanged, onEdit, onDeleted }) {
  const [kind, setKind] = useState('po');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);
  const [status, statusClass] = STATUS[service.status] || STATUS.active;
  const act = async (fn, ok) => { setBusy(true); try { await fn(); if (ok) toast.success(ok); await onChanged(); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); } };
  const upload = files => act(async () => { for (const f of files) await api.uploadBillingServiceFile(service.id, kind, f); if (fileRef.current) fileRef.current.value = ''; }, files.length > 1 ? `${files.length} documents uploaded` : 'Document uploaded');
  const MIME = { pdf: 'application/pdf', png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', txt: 'text/plain', csv: 'text/plain' };
  const viewable = f => !!MIME[f.filename.split('.').pop().toLowerCase()];
  const view = async f => {
    const tab = window.open('', '_blank');
    try {
      const raw = await api.downloadBillingServiceFile(f.id);
      const blob = new Blob([raw], { type: MIME[f.filename.split('.').pop().toLowerCase()] });
      const url = URL.createObjectURL(blob);
      if (tab) tab.location.href = url; else window.open(url, '_blank');
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) { tab?.close(); toast.error(errorMessage(e)); }
  };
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
      <div className="mt-5 grid gap-5 lg:grid-cols-2">
        <section>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><Paperclip size={13} />Documents & proof</h4>
          {canEdit && <div className="mt-2 flex flex-wrap items-center gap-2"><select aria-label="Document type" value={kind} onChange={e => setKind(e.target.value)} className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm text-slate-200">{Object.entries(KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select><input ref={fileRef} type="file" multiple className="hidden" onChange={e => e.target.files?.length && upload([...e.target.files])} /><button type="button" className={ghost} disabled={busy} onClick={() => fileRef.current?.click()}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}Upload</button></div>}
          {!service.files.length ? <p className="mt-2 text-xs text-slate-500">No documents yet. Upload the PO, BOQ or approval email as proof.</p> : <ul className="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800">{service.files.map(f => <li key={f.id} className="flex items-center gap-2 px-3 py-2 text-sm"><FileText size={15} className="shrink-0 text-[#ea580c]" /><span className="rounded bg-[#ffedd5] px-1.5 text-[11px] font-medium text-[#9a3412]">{KINDS[f.kind] || f.kind}</span><span className="min-w-0 flex-1 truncate text-slate-200" title={f.filename}>{f.filename}</span><span className="hidden text-xs text-slate-500 sm:inline">{size(f.size)} · {when(f.created_at)}</span>{viewable(f) && <button type="button" aria-label={`View ${f.filename}`} title="View" onClick={() => view(f)} className="rounded p-1 text-slate-500 hover:text-[#c2410c]"><Eye size={14} /></button>}<button type="button" aria-label={`Download ${f.filename}`} onClick={() => download(f)} className="rounded p-1 text-slate-500 hover:text-[#c2410c]"><Download size={14} /></button>{canEdit && <button type="button" aria-label={`Delete ${f.filename}`} onClick={() => window.confirm(`Delete ${f.filename}?`) && act(() => api.deleteBillingServiceFile(f.id), 'Document deleted')} className="rounded p-1 text-slate-500 hover:text-red-400"><X size={14} /></button>}</li>)}</ul>}
        </section>
        <section>
          <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><MessageSquare size={13} />Notes</h4>
          {canEdit && <form className="mt-2 flex gap-2" onSubmit={e => { e.preventDefault(); if (note.trim()) act(async () => { await api.addBillingServiceNote(service.id, note.trim()); setNote(''); }, 'Note added'); }}><input value={note} onChange={e => setNote(e.target.value)} placeholder="e.g. Approved by Ravi on call, PO to follow" className="h-9 min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /><button className={ghost} disabled={busy || !note.trim()}>Add</button></form>}
          {!service.notes.length ? <p className="mt-2 text-xs text-slate-500">No notes yet.</p> : <ol className="mt-2 space-y-2">{service.notes.map(n => <li key={n.id} className="rounded-lg border-l-2 border-[#ea580c] bg-slate-800/40 px-3 py-2"><p className="whitespace-pre-wrap text-sm text-slate-200">{n.body}</p><p className="mt-1 flex items-center justify-between text-[11px] text-slate-500"><span>{n.author} · {when(n.created_at)}</span>{canEdit && <button type="button" aria-label="Delete note" onClick={() => window.confirm('Delete this note?') && act(() => api.deleteBillingServiceNote(n.id))} className="hover:text-red-400"><Trash2 size={12} /></button>}</p></li>)}</ol>}
        </section>
      </div>
    </article>
  );
}

export default function BillingServices({ customerId, canEdit }) {
  const [ledger, setLedger] = useState(null);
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
      .catch(e => { if (live) { toast.error(errorMessage(e)); setItems([]); setLedger({ workloads: [] }); } });
    return () => { live = false; };
  }, [customerId]);
  const subscriptions = useMemo(() => (ledger?.workloads || []).filter(w => !w.archived), [ledger]);
  const subName = id => subscriptions.find(w => w.id === id)?.name || 'Unknown subscription';
  const save = async body => {
    setBusy(true);
    try {
      if (editing === 'new') await api.createBillingService(customerId, body); else await api.updateBillingService(editing.id, body);
      toast.success(editing === 'new' ? 'PO added' : 'PO updated');
      setEditing(null);
      await load();
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  if (!items || !ledger) return <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 size={15} className="animate-spin" />Loading subscriptions…</p>;
  if (!subscriptions.length) return <div className="rounded-xl border border-dashed border-slate-700 p-10 text-center"><Layers className="mx-auto text-slate-500" size={26} /><p className="mt-3 font-medium text-slate-200">No subscriptions yet</p><p className="mt-1 text-sm text-slate-400">Add a subscription on the Entries page, then record its POs, BOQs and documents here.</p></div>;

  const q = query.trim().toLowerCase();
  const scoped = items.filter(x => !sub || x.workload_id === sub).sort((x, y) => (y.po_date || y.activated_on || '').localeCompare(x.po_date || x.activated_on || ''));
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
            {canEdit && <button type="button" className={primary} onClick={() => setEditing('new')}><Plus size={15} />New PO</button>}
          </div>
          {!scoped.length ? <p className="px-4 py-12 text-center text-sm text-slate-400"><CalendarCheck className="mx-auto mb-2 text-[#ea580c]" size={22} />No PO recorded {sub ? 'for this subscription ' : ''}yet.{canEdit ? ' Click "New PO" to add one with its BOQ and documents.' : ''}</p>
            : !shown.length ? <p className="px-4 py-10 text-center text-sm text-slate-400">No PO matches your search.</p> : (
            <ul className="divide-y divide-slate-800">
              {shown.map(x => {
                const [label, cls] = STATUS[x.status] || STATUS.active;
                const expanded = open === x.id;
                const gaps = [!x.po_number && 'PO no.', !x.files.some(f => f.kind === 'po') && 'PO doc'].filter(Boolean);
                return (
                  <li key={x.id}>
                    <button type="button" aria-expanded={expanded} onClick={() => setOpen(expanded ? '' : x.id)} className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-3 text-left transition hover:bg-slate-800/40 sm:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_7rem_6rem_auto]">
                      <span className="min-w-0"><span className="block truncate text-sm font-semibold text-slate-100">{x.name}</span><span className="block truncate text-xs text-slate-500">{x.po_number ? `PO ${x.po_number}` : 'No PO number'}{x.boq_ref ? ` · ${x.boq_ref}` : ''}{!sub ? ` · ${subName(x.workload_id)}` : ''}</span></span>
                      <span className="hidden truncate text-xs text-slate-400 sm:block">{x.po_date ? `PO ${day(x.po_date)}` : ''}{x.activated_on ? `${x.po_date ? ' · ' : ''}live ${day(x.activated_on)}` : ''}</span>
                      <span className="hidden text-right text-sm tabular-nums text-slate-200 sm:block">{money(x.monthly_cost, x.currency)}</span>
                      <span className="hidden sm:block"><span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${cls}`}>{label}</span></span>
                      <span className="flex flex-wrap items-center justify-end gap-2 text-xs text-slate-500">{gaps.length > 0 && <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-600">Missing {gaps.join(', ')}</span>}<span className="inline-flex items-center gap-0.5"><Paperclip size={12} />{x.files.length}</span><span className="inline-flex items-center gap-0.5"><MessageSquare size={12} />{x.notes.length}</span><ChevronDown size={16} className={`transition ${expanded ? 'rotate-180' : ''}`} /></span>
                    </button>
                    {expanded && <div className="border-t border-slate-800"><ServiceCard service={x} subName={subName(x.workload_id)} canEdit={canEdit} onChanged={load} onEdit={() => setEditing(x)} onDeleted={() => { setItems(list => list.filter(i => i.id !== x.id)); setOpen(''); }} /></div>}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
      {editing && <ServiceForm key={editing === 'new' ? 'new' : editing.id} busy={busy} subscriptions={subscriptions} initial={editing === 'new' ? { ...EMPTY, workload_id: sub || subscriptions[0]?.id } : { ...EMPTY, ...Object.fromEntries(Object.entries(editing).map(([k, v]) => [k, v ?? ''])) }} onSave={save} onCancel={() => setEditing(null)} />}
    </div>
  );
}
