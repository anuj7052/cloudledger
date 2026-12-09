import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { ExternalLink, LifeBuoy, Loader2, Lock, MessageSquare, Plus, Send, StickyNote } from 'lucide-react';
import Modal from './Modal';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';

/*
 * Freshdesk tickets of one billing customer: list, open a ticket with its
 * conversation, reply, add a note, change status / priority, raise a new one.
 * Every action is a click by the user; text is sent as plain text.
 */

const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-xs font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50';
const field = 'mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const STATUS = [[2, 'Open'], [3, 'Pending'], [4, 'Resolved'], [5, 'Closed']];
const PRIORITY = [[1, 'Low'], [2, 'Medium'], [3, 'High'], [4, 'Urgent']];
const OPEN = ['Open', 'Pending'];
const when = d => (d ? new Date(d.length === 10 ? `${d}T00:00:00` : d).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', ...(d.length > 10 ? { hour: '2-digit', minute: '2-digit' } : {}) }) : '—');
const statusCls = s => (s === 'Open' ? 'bg-amber-500/10 text-amber-600' : s === 'Pending' ? 'bg-sky-500/10 text-sky-600' : 'bg-slate-800 text-slate-400');
const prioCls = p => (p === 'Urgent' ? 'text-rose-500' : p === 'High' ? 'text-amber-600' : 'text-slate-400');

export function TicketDialog({ customerId, ticketId, canEdit, onClose, onChanged }) {
  const [t, setT] = useState(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const [mode, setMode] = useState('reply');
  const [busy, setBusy] = useState('');

  useEffect(() => { let live = true; api.getCrmTicket(customerId, ticketId).then(d => live && setT(d)).catch(e => live && setError(errorMessage(e))); return () => { live = false; }; }, [customerId, ticketId]);

  const run = async (key, fn, done) => {
    setBusy(key);
    try { const r = await fn(); if (r?.id) setT(prev => ({ ...prev, ...r })); toast.success(done); onChanged(); return true; } catch (e) { toast.error(errorMessage(e)); return false; } finally { setBusy(''); }
  };
  const send = async () => {
    const ok = await run('send', () => (mode === 'reply' ? api.replyCrmTicket(customerId, ticketId, text.trim()) : api.noteCrmTicket(customerId, ticketId, text.trim(), true)), mode === 'reply' ? 'Reply sent to the customer' : 'Private note added');
    if (ok) setText('');
  };
  const change = (key, value) => run(key, () => api.updateCrmTicket(customerId, ticketId, { [key]: Number(value) }), `${key === 'status' ? 'Status' : 'Priority'} updated`);

  return <Modal title={t ? `#${t.id} ${t.subject}` : `Ticket #${ticketId}`} subtitle={t ? `${t.requester || ''}${t.requester_email ? ` · ${t.requester_email}` : ''} · opened ${when(t.created_at)}` : ''} icon={LifeBuoy} onClose={onClose} busy={!!busy} size="xl"
    footer={t && canEdit ? <div className="space-y-2">
      <div className="flex items-center gap-1 text-xs">
        {[['reply', 'Reply to customer', MessageSquare], ['note', 'Private note', StickyNote]].map(([k, l, Icon]) => <button key={k} type="button" onClick={() => setMode(k)} className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium ${mode === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}><Icon className="h-3.5 w-3.5" />{l}</button>)}
      </div>
      <textarea rows={3} maxLength={10000} value={text} onChange={e => setText(e.target.value)} placeholder={mode === 'reply' ? 'Write a reply. It is emailed to the customer.' : 'Note for your team only. The customer does not see it.'} className={`${field} ${mode === 'note' ? 'border-amber-500/40 bg-amber-500/5' : ''}`} />
      <div className="flex items-center justify-between gap-2"><span className="text-[11px] text-slate-500">{mode === 'reply' ? 'Sent from Freshdesk as the support agent.' : <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" />Private</span>}</span>
        <button type="button" className={primary} disabled={!text.trim() || !!busy} onClick={send}>{busy === 'send' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : mode === 'reply' ? <Send className="h-3.5 w-3.5" /> : <StickyNote className="h-3.5 w-3.5" />}{mode === 'reply' ? 'Send reply' : 'Add note'}</button></div>
    </div> : null}>
    {error ? <p className="text-sm text-rose-600">{error}</p> : !t ? <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Opening ticket…</p> : <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label className="flex items-center gap-1.5 text-slate-400">Status<select disabled={!canEdit || !!busy} value={t.status_code || ''} onChange={e => change('status', e.target.value)} className="h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-100">{STATUS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="flex items-center gap-1.5 text-slate-400">Priority<select disabled={!canEdit || !!busy} value={t.priority_code || ''} onChange={e => change('priority', e.target.value)} className="h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-100">{PRIORITY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        {t.due_by && <span className="text-slate-500">Due {when(t.due_by)}</span>}
        <a href={t.url} target="_blank" rel="noreferrer noopener" className={`${btn} ml-auto`}><ExternalLink className="h-3.5 w-3.5" />Open in Freshdesk</a>
      </div>
      <ol className="space-y-3">
        <li className="rounded-lg border border-slate-800 bg-slate-950/60 p-3"><p className="text-[11px] font-semibold text-slate-400">{t.requester || 'Customer'} · {when(t.created_at)}</p><p className="mt-1 whitespace-pre-wrap text-sm text-slate-200">{t.description || '(no description)'}</p></li>
        {(t.conversations || []).map(c => <li key={c.id} className={`rounded-lg border p-3 ${c.private ? 'border-amber-500/30 bg-amber-500/5' : c.incoming ? 'border-slate-800 bg-slate-950/60' : 'ml-6 border-[#fed7aa] bg-[#fff7ed]/40'}`}>
          <p className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-400">{c.private && <Lock className="h-3 w-3" />}{c.from || (c.incoming ? 'Customer' : 'Agent')} · {when(c.created_at)}{c.private && ' · private note'}</p>
          <p className="mt-1 whitespace-pre-wrap text-sm text-slate-200">{c.body}</p>
        </li>)}
      </ol>
    </div>}
  </Modal>;
}

function NewTicket({ customerId, contacts, onClose, onCreated }) {
  const emails = [...new Set(contacts.flatMap(c => c.emails?.length ? c.emails : c.email ? [c.email] : []))];
  const [form, setForm] = useState({ email: emails[0] || '', subject: '', description: '', priority: 2 });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { const t = await api.createCrmTicket(customerId, { ...form, priority: Number(form.priority), status: 2 }); toast.success(`Ticket #${t.id} raised`); onCreated(t); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return <Modal title="Raise a ticket" subtitle="Creates a Freshdesk ticket for one of this customer's contacts." icon={Plus} onClose={onClose} busy={busy}
    footer={<div className="flex justify-end gap-2"><button type="button" className={btn} onClick={onClose}>Cancel</button><button type="button" className={primary} disabled={busy || !form.email || !form.subject.trim() || !form.description.trim()} onClick={save}>{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Create ticket</button></div>}>
    {!emails.length ? <p className="text-sm text-slate-400">This Freshsales account has no contact email to raise a ticket for.</p> : <div className="space-y-3">
      <label className="block text-xs text-slate-400">Requester<select className={field} value={form.email} onChange={e => setForm({ ...form, email: e.target.value })}>{emails.map(e => <option key={e} value={e}>{e}</option>)}</select></label>
      <label className="block text-xs text-slate-400">Subject<input className={field} maxLength={255} value={form.subject} onChange={e => setForm({ ...form, subject: e.target.value })} /></label>
      <label className="block text-xs text-slate-400">Description<textarea rows={5} maxLength={10000} className={field} value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} /></label>
      <label className="block text-xs text-slate-400">Priority<select className={field} value={form.priority} onChange={e => setForm({ ...form, priority: e.target.value })}>{PRIORITY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
    </div>}
  </Modal>;
}

export default function CrmTickets({ customerId, tickets, error, contacts, canEdit, onChanged }) {
  const [open, setOpen] = useState(null);
  const [creating, setCreating] = useState(false);
  const [filter, setFilter] = useState('open');
  const openCount = tickets.filter(t => OPEN.includes(t.status)).length;
  const shown = filter === 'open' ? tickets.filter(t => OPEN.includes(t.status)) : tickets;
  return <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
    <header className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-2.5">
      <LifeBuoy className="h-4 w-4 text-[#ea580c]" /><h3 className="text-sm font-semibold text-slate-100">Support tickets</h3>
      {!error && <nav className="ml-2 flex gap-1">{[['open', `Open ${openCount}`], ['all', `All ${tickets.length}`]].map(([k, l]) => <button key={k} type="button" onClick={() => setFilter(k)} className={`rounded-md px-2 py-0.5 text-xs font-medium ${filter === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{l}</button>)}</nav>}
      {canEdit && !error && <button type="button" className={`${primary} ml-auto`} onClick={() => setCreating(true)}><Plus className="h-3.5 w-3.5" />New ticket</button>}
    </header>
    {error ? <p className="px-4 py-4 text-xs leading-5 text-amber-600">{error}</p> : !shown.length ? <p className="px-4 py-6 text-center text-xs text-slate-500">{filter === 'open' ? 'No open tickets.' : 'No Freshdesk tickets for this customer.'}</p> : <table className="w-full text-left text-xs">
      <thead className="text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">Ticket</th><th className="px-2 py-2 font-medium">Status</th><th className="px-2 py-2 font-medium">Priority</th><th className="px-2 py-2 font-medium">Requester</th><th className="px-2 py-2 font-medium">Updated</th><th className="px-4 py-2" /></tr></thead>
      <tbody className="divide-y divide-slate-800">{shown.map(t => <tr key={t.id} className="cursor-pointer hover:bg-slate-800/40" onClick={() => setOpen(t.id)}>
        <td className="px-4 py-2 text-slate-100">#{t.id} {t.subject}</td>
        <td className="px-2 py-2"><span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${statusCls(t.status)}`}>{t.status}</span></td>
        <td className={`px-2 py-2 ${prioCls(t.priority)}`}>{t.priority}</td>
        <td className="px-2 py-2 text-slate-400">{t.requester}</td>
        <td className="px-2 py-2 text-slate-400">{when((t.updated_at || '').slice(0, 10) || t.created_at)}</td>
        <td className="px-4 py-2 text-right"><button type="button" className={btn} onClick={e => { e.stopPropagation(); setOpen(t.id); }}>Open</button></td>
      </tr>)}</tbody>
    </table>}
    {open && <TicketDialog customerId={customerId} ticketId={open} canEdit={canEdit} onClose={() => setOpen(null)} onChanged={onChanged} />}
    {creating && <NewTicket customerId={customerId} contacts={contacts} onClose={() => setCreating(false)} onCreated={t => { setCreating(false); onChanged(); setOpen(t.id); }} />}
  </section>;
}
