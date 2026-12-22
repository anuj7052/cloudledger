import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { ExternalLink, LifeBuoy, Loader2, Lock, Paperclip, Plus, Reply, Send, StickyNote, X } from 'lucide-react';
import Modal from './Modal';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { splitQuoted } from '../../utils/mailText';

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

const initials = s => (s || '?').replace(/@.*/, '').split(/[\s._-]+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('') || '?';
const TONES = ['bg-sky-600', 'bg-emerald-600', 'bg-violet-600', 'bg-rose-600', 'bg-amber-600', 'bg-teal-600', 'bg-indigo-600', 'bg-fuchsia-600'];
const tone = s => TONES[[...(s || '')].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % TONES.length];
const size = n => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

function ThreadMessage({ m, open, onToggle }) {
  const [quoted, setQuoted] = useState(false);
  const [text, rest] = splitQuoted(m.body);
  const who = m.name || m.from || (m.incoming ? 'Customer' : 'Agent');
  return <li className={`overflow-hidden rounded-lg border ${m.private ? 'border-amber-500/40 bg-amber-500/5' : 'border-slate-800 bg-slate-900'}`}>
    <button type="button" onClick={onToggle} aria-expanded={open} className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-slate-800/30">
      <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-full text-xs font-semibold text-white ${m.private ? 'bg-amber-600' : tone(m.from || who)}`}>{m.private ? <Lock className="h-4 w-4" /> : initials(who)}</span>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline justify-between gap-3">
          <span className="truncate text-sm font-semibold text-slate-100">{who}{m.from && m.name && m.name !== m.from && <span className="ml-1.5 font-normal text-slate-500">&lt;{m.from}&gt;</span>}</span>
          <span className="shrink-0 text-[11px] tabular-nums text-slate-500">{when(m.created_at)}</span>
        </span>
        {open ? <span className="mt-0.5 block truncate text-[11px] text-slate-500">
          {m.private ? 'Private note · only your team sees this' : <>{m.to?.length ? <>To: {m.to.join(', ')}</> : m.incoming ? 'To: Support' : 'To: Customer'}{m.cc?.length ? <> · Cc: {m.cc.join(', ')}</> : null}</>}
        </span> : <span className="mt-0.5 block truncate text-xs text-slate-400">{(text || rest).replace(/\s+/g, ' ').slice(0, 160) || '(no text)'}</span>}
      </span>
      {!open && m.attachments?.length > 0 && <Paperclip className="mt-1 h-3.5 w-3.5 shrink-0 text-slate-500" />}
    </button>
    {open && <div className="border-t border-slate-800/70 px-4 pb-4 pl-16 pt-3">
      <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-200">{text || (rest ? '' : '(no text)')}</p>
      {rest && <div className="mt-2">
        <button type="button" onClick={() => setQuoted(v => !v)} className="rounded border border-slate-700 px-2 text-xs leading-5 text-slate-400 hover:text-slate-200" title={quoted ? 'Hide quoted text' : 'Show quoted text'}>···</button>
        {quoted && <p className="mt-2 whitespace-pre-wrap break-words border-l-2 border-slate-700 pl-3 text-xs leading-5 text-slate-500">{rest}</p>}
      </div>}
      {m.attachments?.length > 0 && <div className="mt-3 flex flex-wrap gap-2">{m.attachments.map(a => <a key={a.url} href={a.url} target="_blank" rel="noreferrer noopener" className="inline-flex max-w-[16rem] items-center gap-2 rounded-lg border border-slate-700 px-2.5 py-1.5 text-xs text-slate-300 hover:border-[#ea580c]"><Paperclip className="h-3.5 w-3.5 shrink-0 text-slate-500" /><span className="truncate">{a.name}</span><span className="shrink-0 text-slate-500">{size(a.size)}</span></a>)}</div>}
    </div>}
  </li>;
}

export function TicketDialog({ customerId: customer, ticketId, canEdit, onClose, onChanged }) {
  // A ticket of a company not linked to any customer still opens.
  const customerId = customer || '__unlinked__';
  const [t, setT] = useState(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const [mode, setMode] = useState('');
  const [busy, setBusy] = useState('');
  const [opened, setOpened] = useState({});
  const [newest, setNewest] = useState(false);

  const load = useCallback(() => api.getCrmTicket(customerId, ticketId).then(setT).catch(e => setError(errorMessage(e))), [customerId, ticketId]);
  useEffect(() => { let live = true; api.getCrmTicket(customerId, ticketId).then(d => live && setT(d)).catch(e => live && setError(errorMessage(e))); return () => { live = false; }; }, [customerId, ticketId]);

  const run = async (key, fn, done) => {
    setBusy(key);
    try { const r = await fn(); if (r?.id) setT(prev => ({ ...prev, ...r })); toast.success(done); onChanged?.(); return true; } catch (e) { toast.error(errorMessage(e)); return false; } finally { setBusy(''); }
  };
  const send = async () => {
    const ok = await run('send', () => (mode === 'reply' ? api.replyCrmTicket(customerId, ticketId, text.trim()) : api.noteCrmTicket(customerId, ticketId, text.trim(), true)), mode === 'reply' ? 'Reply sent to the customer' : 'Private note added');
    if (ok) { setText(''); setMode(''); load(); }
  };
  const change = (key, value) => run(key, () => api.updateCrmTicket(customerId, ticketId, { [key]: Number(value) }), `${key === 'status' ? 'Status' : 'Priority'} updated`);

  const thread = t ? [{ id: 'first', body: t.description, from: t.requester_email || '', name: t.requester || '', to: t.to_emails || [], cc: t.cc_emails || [], incoming: true, created_at: t.created_at, attachments: t.attachments || [] }, ...(t.conversations || [])] : [];
  const lastId = thread.length ? thread[thread.length - 1].id : null;
  const isOpen = m => opened[m.id] ?? (m.id === lastId || thread.length <= 3);
  const ordered = newest ? [...thread].reverse() : thread;

  return <Modal title={t ? t.subject : `Ticket #${ticketId}`} subtitle={t ? `Ticket #${t.id} · ${thread.length} message${thread.length === 1 ? '' : 's'} · opened ${when(t.created_at)}` : ''} icon={LifeBuoy} onClose={onClose} busy={!!busy} size="2xl"
    footer={t && canEdit ? (mode ? <div className="space-y-2">
      <div className="flex items-center justify-between text-xs"><span className="inline-flex items-center gap-1.5 font-medium text-slate-200">{mode === 'reply' ? <><Reply className="h-3.5 w-3.5" />Reply to {t.requester || t.requester_email || 'customer'}</> : <><Lock className="h-3.5 w-3.5 text-amber-600" />Private note for your team</>}</span><button type="button" className="text-slate-500 hover:text-slate-200" onClick={() => { setMode(''); setText(''); }} aria-label="Discard"><X className="h-4 w-4" /></button></div>
      <textarea autoFocus rows={5} maxLength={10000} value={text} onChange={e => setText(e.target.value)} placeholder={mode === 'reply' ? 'Write your reply. It is emailed to the customer from Freshdesk.' : 'Only your team sees this note.'} className={`${field} ${mode === 'note' ? 'border-amber-500/40 bg-amber-500/5' : ''}`} />
      <div className="flex items-center gap-2"><button type="button" className={primary} disabled={!text.trim() || !!busy} onClick={send}>{busy === 'send' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : mode === 'reply' ? <Send className="h-3.5 w-3.5" /> : <StickyNote className="h-3.5 w-3.5" />}{mode === 'reply' ? 'Send' : 'Add note'}</button><button type="button" className={btn} onClick={() => { setMode(''); setText(''); }}>Discard</button></div>
    </div> : <div className="flex flex-wrap items-center gap-2">
      <button type="button" className={primary} onClick={() => setMode('reply')}><Reply className="h-3.5 w-3.5" />Reply</button>
      <button type="button" className={btn} onClick={() => setMode('note')}><StickyNote className="h-3.5 w-3.5" />Private note</button>
      <a href={t.url} target="_blank" rel="noreferrer noopener" className={`${btn} ml-auto`}><ExternalLink className="h-3.5 w-3.5" />Open in Freshdesk</a>
    </div>) : null}>
    {error ? <p className="text-sm text-rose-600">{error}</p> : !t ? <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Opening ticket…</p> : <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${statusCls(t.status)}`}>{t.status}</span>
        <span className={`text-[11px] font-medium ${prioCls(t.priority)}`}>{t.priority} priority</span>
        {t.due_by && <span className="text-[11px] text-slate-500">· due {when(t.due_by)}</span>}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {canEdit && <><select aria-label="Status" disabled={!!busy} value={t.status_code || ''} onChange={e => change('status', e.target.value)} className="h-7 rounded-md border border-slate-700 bg-slate-950 px-1.5 text-xs text-slate-100">{STATUS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
            <select aria-label="Priority" disabled={!!busy} value={t.priority_code || ''} onChange={e => change('priority', e.target.value)} className="h-7 rounded-md border border-slate-700 bg-slate-950 px-1.5 text-xs text-slate-100">{PRIORITY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></>}
          <button type="button" className="text-[11px] text-slate-400 hover:text-slate-100" onClick={() => setNewest(v => !v)}>{newest ? 'Oldest first' : 'Newest first'}</button>
          {thread.length > 3 && <button type="button" className="text-[11px] text-slate-400 hover:text-slate-100" onClick={() => setOpened(Object.fromEntries(thread.map(m => [m.id, !thread.every(isOpen)])))}>{thread.every(isOpen) ? 'Collapse all' : 'Expand all'}</button>}
        </span>
      </div>
      <ol className="space-y-2">{ordered.map(m => <ThreadMessage key={m.id} m={m} open={isOpen(m)} onToggle={() => setOpened(o => ({ ...o, [m.id]: !isOpen(m) }))} />)}</ol>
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
  const [type, setType] = useState('');
  const types = [...new Set(tickets.map(t => t.type).filter(Boolean))].sort();
  const ofType = type ? tickets.filter(t => (t.type || '') === type) : tickets;
  const openCount = ofType.filter(t => OPEN.includes(t.status)).length;
  const shown = filter === 'open' ? ofType.filter(t => OPEN.includes(t.status)) : ofType;
  return <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
    <header className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-2.5">
      <LifeBuoy className="h-4 w-4 text-[#ea580c]" /><h3 className="text-sm font-semibold text-slate-100">Support tickets</h3>
      {!error && <nav className="ml-2 flex gap-1">{[['open', `Open ${openCount}`], ['all', `All ${ofType.length}`]].map(([k, l]) => <button key={k} type="button" onClick={() => setFilter(k)} className={`rounded-md px-2 py-0.5 text-xs font-medium ${filter === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{l}</button>)}</nav>}
      {!error && types.length > 0 && <select aria-label="Ticket type" value={type} onChange={e => setType(e.target.value)} className="ml-2 h-7 rounded-md border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]"><option value="">All types</option>{types.map(o => <option key={o} value={o}>{o}</option>)}</select>}
      {canEdit && !error && <button type="button" className={`${primary} ml-auto`} onClick={() => setCreating(true)}><Plus className="h-3.5 w-3.5" />New ticket</button>}
    </header>
    {error ? <p className="px-4 py-4 text-xs leading-5 text-amber-600">{error}</p> : !shown.length ? <p className="px-4 py-6 text-center text-xs text-slate-500">{filter === 'open' ? 'No open tickets.' : 'No Freshdesk tickets for this customer.'}</p> : <table className="w-full text-left text-xs">
      <thead className="text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">Ticket</th><th className="px-2 py-2 font-medium">Type</th><th className="px-2 py-2 font-medium">Status</th><th className="px-2 py-2 font-medium">Priority</th><th className="px-2 py-2 font-medium">Requester</th><th className="px-2 py-2 font-medium">Updated</th><th className="px-4 py-2" /></tr></thead>
      <tbody className="divide-y divide-slate-800">{shown.map(t => <tr key={t.id} className="cursor-pointer hover:bg-slate-800/40" onClick={() => setOpen(t.id)}>
        <td className="px-4 py-2 text-slate-100">#{t.id} {t.subject}</td>
        <td className="px-2 py-2">{t.type ? <span className="whitespace-nowrap rounded-full bg-sky-500/10 px-2 py-0.5 text-[10px] font-semibold text-sky-600">{t.type}</span> : <span className="text-slate-500">—</span>}</td>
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
