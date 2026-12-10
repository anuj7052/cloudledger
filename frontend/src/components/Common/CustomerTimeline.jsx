import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, Bell, Check, CheckCircle2, ClipboardList, FileSignature, Plus, Trash2, X, FileText, Handshake, Layers, Loader2, Mail, MessageSquare, ReceiptText, RefreshCw, Search, StickyNote, Undo2, Wallet } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import ExtraChargeInvoice from './ExtraChargeInvoice';
import { TicketDialog } from './CrmTickets';
import FilePreviewDialog from './FilePreview';
import ApprovalTrail from './ApprovalTrail';

/*
 * Everything about one customer in date order: bills, payments, extra charges,
 * credit notes, uploads, POs / services, notes, reminder mails, imported mails,
 * CRM tickets, and (on request) the Outlook conversations with them.
 * Click an item to open it: extra charges open as an invoice, tickets with
 * their full conversation, mails in Outlook.
 */

const KIND = {
  request: ['Requests', ClipboardList, 'bg-orange-500/10 text-orange-600'],
  quote: ['Quotations', FileSignature, 'bg-indigo-500/10 text-indigo-500'],
  bill: ['Bills', FileText, 'bg-slate-800 text-slate-300'],
  payment: ['Payments', Wallet, 'bg-emerald-500/10 text-emerald-600'],
  extra: ['Extra charges', ReceiptText, 'bg-[#ffedd5] text-[#9a3412]'],
  credit: ['Credit notes', Undo2, 'bg-violet-500/10 text-violet-500'],
  document: ['Uploads', FileText, 'bg-sky-500/10 text-sky-600'],
  service: ['POs & services', Layers, 'bg-indigo-500/10 text-indigo-500'],
  note: ['Notes', StickyNote, 'bg-amber-500/10 text-amber-600'],
  reminder: ['Reminders', Bell, 'bg-rose-500/10 text-rose-500'],
  mail: ['Imported mail', Mail, 'bg-sky-500/10 text-sky-600'],
  chat: ['Outlook conversations', MessageSquare, 'bg-cyan-500/10 text-cyan-600'],
  ticket: ['Tickets', Handshake, 'bg-fuchsia-500/10 text-fuchsia-600'],
};
const money = (v, cur) => (v == null || v === '' ? '' : `${cur || 'INR'} ${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const when = at => new Date(at.length <= 10 ? `${at}T00:00:00` : at);
const dayLabel = at => when(at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
const monthLabel = at => when(at).toLocaleString('en', { month: 'long', year: 'numeric' });
const GROUPS = { month: 'Month', year: 'Year', type: 'Type' };
// "Important" hides the noise (every imported file, upload, note and reminder); "Everything" shows it.
const KEY_KINDS = ['request', 'quote', 'service', 'bill', 'payment', 'extra', 'credit', 'ticket'];
// Only statuses that need a look get a badge.
const FLAG = { review: ['To check', 'bg-amber-500/10 text-amber-600'], needs_review: ['To check', 'bg-amber-500/10 text-amber-600'], open: ['Open', 'bg-orange-500/10 text-orange-600'], unmatched: ['No customer', 'bg-rose-500/10 text-rose-500'], failed: ['Failed', 'bg-rose-500/10 text-rose-500'] };
const shortDay = at => when(at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
const groupKey = (by, e) => (by === 'type' ? (KIND[e.kind] || KIND.note)[0] : by === 'year' ? String(when(e.at).getFullYear()) : monthLabel(e.at));

export default function CustomerTimeline({ customer, canEdit, onOpenMonth, onOpenView, initialMode = 'events', focusStep = 0 }) {
  const [mode, setMode] = useState(initialMode);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [chats, setChats] = useState(null);
  const [chatBusy, setChatBusy] = useState(false);
  const [show, setShow] = useState('key');
  const [limit, setLimit] = useState(25);
  const [searching, setSearching] = useState(false);
  const [q, setQ] = useState('');
  const [invoice, setInvoice] = useState('');
  const [ticket, setTicket] = useState('');
  const [groupBy, setGroupBy] = useState('month');
  const [preview, setPreview] = useState(null);
  const [mailBusy, setMailBusy] = useState(false);

  const load = useCallback(() => {
    api.getCustomerTimeline(customer.id).then(d => { setError(''); setData(d); }).catch(e => setError(errorMessage(e)));
  }, [customer.id]);
  useEffect(() => { load(); }, [load]);

  const loadChats = async () => {
    setChatBusy(true);
    try {
      const d = await api.getMailInsights(customer.id, 36);
      setChats((d.messages || []).map(m => ({ kind: 'chat', at: m.date, title: m.subject, detail: `${m.from}${m.preview ? ` — ${m.preview}` : ''}`, ref: { type: 'outlook', url: m.web_link }, status: m.has_attachments ? 'attachment' : '' })));
    } catch (e) { setError(errorMessage(e)); } finally { setChatBusy(false); }
  };

  const all = useMemo(() => {
    const items = [...(data?.items || []), ...(chats || [])];
    return items.sort((a, b) => b.at.localeCompare(a.at));
  }, [data, chats]);
  const counts = useMemo(() => all.reduce((c, e) => ({ ...c, [e.kind]: (c[e.kind] || 0) + 1 }), {}), [all]);
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    const pick = e => (show === 'all' ? true : show === 'key' ? KEY_KINDS.includes(e.kind) : e.kind === show);
    return all.filter(e => pick(e) && (!t || `${e.title} ${e.detail} ${e.by}`.toLowerCase().includes(t)));
  }, [all, show, q]);
  const groups = useMemo(() => {
    const out = new Map();
    for (const e of shown.slice(0, limit)) {
      const key = groupKey(groupBy, e);
      if (!out.has(key)) out.set(key, { month: key, items: [] });
      out.get(key).items.push(e);
    }
    const list = [...out.values()];
    // By type: the busiest kinds first; by date: newest first (already in order).
    return groupBy === 'type' ? list.sort((a, b) => b.items.length - a.items.length) : list;
  }, [shown, groupBy, limit]);

  const open = e => {
    const r = e.ref || {};
    if (r.type === 'extra') setInvoice(r.id);
    else if (r.type === 'ticket') setTicket(r.id);
    else if (r.type === 'request' && r.source === 'ticket') setTicket(Number(r.source_key));
    else if (r.type === 'mail_item' && r.file >= 0) setPreview({ ...r, status: e.status, title: e.title });
    else if (r.type === 'quote' && onOpenView) onOpenView('quotes');
    else if (r.type === 'service' && onOpenView) onOpenView('services');
    else if (r.url) window.open(r.url, '_blank', 'noopener,noreferrer');
    else if (r.period && onOpenMonth) onOpenMonth(r.period);
  };

  const sel = 'h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-300 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
  return <section className="space-y-3">
    {/* One quiet toolbar: view, what to show, search. */}
    <div className="flex flex-wrap items-center gap-2">
      <span className="inline-flex rounded-lg border border-slate-700 p-0.5 text-xs" role="tablist">{[['events', 'Activity'], ['trail', 'Approvals']].map(([k, label]) => <button key={k} type="button" role="tab" aria-selected={mode === k} onClick={() => setMode(k)} className={`rounded-md px-3 py-1 font-medium ${mode === k ? 'bg-[#ea580c] text-white' : 'text-slate-400 hover:text-slate-100'}`}>{label}</button>)}</span>
      {mode === 'events' && <>
        <select aria-label="Show" value={show} onChange={e => { setShow(e.target.value); setLimit(25); }} className={sel}>
          <option value="key">Important ({all.filter(e => KEY_KINDS.includes(e.kind)).length})</option>
          <option value="all">Everything ({all.length})</option>
          {Object.entries(KIND).filter(([k]) => counts[k]).map(([k, [label]]) => <option key={k} value={k}>{label} ({counts[k]})</option>)}
        </select>
        <select aria-label="Group by" value={groupBy} onChange={e => setGroupBy(e.target.value)} className={sel}>{Object.entries(GROUPS).map(([k, label]) => <option key={k} value={k}>By {label.toLowerCase()}</option>)}</select>
        <span className="ml-auto flex items-center gap-1">
          {searching || q ? <input autoFocus value={q} onChange={e => setQ(e.target.value)} onBlur={() => !q && setSearching(false)} placeholder="Search" aria-label="Search timeline" className={`${sel} w-44`} />
            : <button type="button" onClick={() => setSearching(true)} aria-label="Search" className="grid h-8 w-8 place-items-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-slate-100"><Search className="h-4 w-4" /></button>}
          <button type="button" onClick={load} aria-label="Refresh" className="grid h-8 w-8 place-items-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-slate-100"><RefreshCw className="h-3.5 w-3.5" /></button>
        </span>
      </>}
    </div>

    {mode === 'trail' ? <ApprovalTrail customerId={customer.id} onOpenView={onOpenView} focus={focusStep} /> : <>
    <RequestNotes customerId={customer.id} canEdit={canEdit} onChanged={load} onOpenTicket={id => setTicket(id)} />

    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {!data && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
    {data && !shown.length && <p className="rounded-xl border border-dashed border-slate-700 p-6 text-center text-sm text-slate-500">{all.length ? 'Nothing here. Choose “Everything” to see all activity.' : 'Nothing recorded for this customer yet.'}</p>}

    {groups.length > 0 && <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
      {groups.map(g => <div key={g.month}>
        <h3 className="border-b border-slate-800 bg-slate-950/40 px-4 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{g.month}</h3>
        <ul className="divide-y divide-slate-800/60">{g.items.map((e, i) => {
          const [, Icon, tone] = KIND[e.kind] || KIND.note;
          const clickable = e.ref?.type === 'extra' || e.ref?.type === 'ticket' || (e.ref?.type === 'request' && (e.ref.source === 'ticket' || e.ref.url)) || (e.ref?.type === 'mail_item' && e.ref.file >= 0) || (['quote', 'service'].includes(e.ref?.type) && onOpenView) || e.ref?.url || (e.ref?.period && onOpenMonth);
          const flag = FLAG[e.status];
          return <li key={`${e.kind}-${e.ref?.id || ''}-${e.at}-${i}`}>
            <button type="button" disabled={!clickable} onClick={() => open(e)} title={[e.title, e.detail, e.by && `by ${e.by}`].filter(Boolean).join('\n')} className={`flex w-full items-center gap-3 px-4 py-2 text-left ${clickable ? 'hover:bg-slate-800/40' : 'cursor-default'}`}>
              <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full ${tone}`}><Icon className="h-3.5 w-3.5" /></span>
              <span className="min-w-0 flex-1 truncate text-sm text-slate-100">{e.title}</span>
              {flag && <span className={`shrink-0 rounded-full px-1.5 py-px text-[10px] font-medium ${flag[1]}`}>{flag[0]}</span>}
              {e.amount != null && e.amount !== '' && <span className={`shrink-0 text-xs font-medium tabular-nums ${e.kind === 'payment' ? 'text-emerald-600' : e.kind === 'credit' ? 'text-violet-500' : 'text-slate-300'}`}>{e.kind === 'payment' ? '+' : ''}{money(e.amount, e.currency)}</span>}
              <span className="w-14 shrink-0 text-right text-[11px] tabular-nums text-slate-500">{shortDay(e.at)}</span>
            </button>
          </li>;
        })}</ul>
      </div>)}
      {shown.length > limit && <button type="button" onClick={() => setLimit(n => n + 50)} className="w-full border-t border-slate-800 px-4 py-2 text-xs font-medium text-[#c2410c] hover:bg-slate-800/40">Show more ({shown.length - limit})</button>}
    </div>}
    {!chats && data && <p className="text-center"><button type="button" onClick={loadChats} disabled={chatBusy} className="inline-flex items-center gap-1.5 text-xs text-slate-500 hover:text-[#c2410c] disabled:opacity-50">{chatBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <MessageSquare className="h-3 w-3" />}Add Outlook conversations</button></p>}
    </>}
    {invoice && <ExtraChargeInvoice chargeId={invoice} canEdit={canEdit} onClose={() => setInvoice('')} onChanged={load} />}
    {preview && <FilePreviewDialog name={preview.name} fileKey={`${preview.id}:${preview.file}`} subtitle={`${preview.title} · ${String(preview.status || '').replace(/_/g, ' ')}`} busy={mailBusy}
      load={inline => api.downloadMailItemFile(preview.id, preview.file, inline)} onClose={() => setPreview(null)}
      actions={<>
        {preview.url && <a href={preview.url} target="_blank" rel="noreferrer noopener" className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-medium text-slate-300 hover:bg-slate-800">Mail<ArrowUpRight className="h-3 w-3" /></a>}
        {canEdit && <MailActions item={preview} busy={mailBusy} setBusy={setMailBusy} onError={setError} onDone={() => { setPreview(null); load(); }} />}
      </>} />}
    {ticket && <TicketDialog customerId={customer.id} ticketId={ticket} canEdit={canEdit} onClose={() => setTicket('')} onChanged={load} />}
  </section>;
}

const smallBtn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-medium text-slate-300 hover:bg-slate-800 disabled:opacity-50';

/* Approve / Reject / Remove for a mailed file opened from the timeline. */
function MailActions({ item, busy, setBusy, onError, onDone }) {
  const run = async (fn, ask) => {
    if (ask && !window.confirm(ask)) return;
    setBusy(true);
    try { await fn(); onDone(); } catch (e) { onError(errorMessage(e)); } finally { setBusy(false); }
  };
  return <>
    {item.status === 'review' && <button type="button" disabled={busy} className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-xs font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50" onClick={() => run(() => api.approveMailItem(item.id))}><CheckCircle2 className="h-3 w-3" />Approve</button>}
    {['review', 'approved'].includes(item.status) && <button type="button" disabled={busy} className={smallBtn} onClick={() => run(() => api.undoMailItem(item.id), item.status === 'review' ? 'Reject this? Nothing is saved from it (no bill, PO or quotation).' : 'Undo this approved item? What it created is taken out again.')}><Undo2 className="h-3 w-3" />{item.status === 'review' ? 'Reject' : 'Undo'}</button>}
    <button type="button" disabled={busy} className={`${smallBtn} hover:text-rose-500`} onClick={() => run(() => api.removeMailItem(item.id), 'Remove this file? It is not needed: the saved copy and anything made from it are deleted. The mail stays in Outlook.')}><Trash2 className="h-3 w-3" />Remove</button>
  </>;
}

/* What the customer asked for in mail and tickets ("please upgrade the VM"), as notes to act on. */
function RequestNotes({ customerId, canEdit, onChanged, onOpenTicket }) {
  const [data, setData] = useState(null);
  const [showDone, setShowDone] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(() => { api.listActionNotes(customerId).then(d => { setError(''); setData(d); }).catch(e => setError(errorMessage(e))); }, [customerId]);
  useEffect(() => { load(); }, [load]);
  const act = async fn => { setBusy(true); try { await fn(); load(); onChanged?.(); } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); } };
  const items = (data?.items || []).filter(n => showDone || n.status === 'open');
  const closed = (data?.items || []).length - (data?.open || 0);
  if (!data) return null;
  if (!expanded) return <button type="button" onClick={() => setExpanded(true)} className={`flex w-full items-center gap-2 rounded-xl border px-4 py-2 text-left text-sm ${data.open ? 'border-orange-500/30 bg-orange-500/5 text-slate-100' : 'border-slate-800 bg-slate-900 text-slate-400'}`}>
    <ClipboardList className="h-4 w-4 text-orange-600" />
    {data.open ? <><span className="font-medium">{data.open} request{data.open === 1 ? '' : 's'} to act on</span><span className="min-w-0 flex-1 truncate text-xs text-slate-500">{data.items.find(n => n.status === 'open')?.text}</span></> : <span className="flex-1 text-xs">No open requests{canEdit ? ' · add a note' : ''}</span>}
    <span className="text-xs text-[#c2410c]">Open</span>
  </button>;
  return <div className="rounded-xl border border-slate-800 bg-slate-900">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-2">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100"><ClipboardList className="h-4 w-4 text-orange-600" />Requests to act on{!!data.open && <span className="rounded-full bg-orange-500/10 px-2 py-0.5 text-[11px] font-semibold text-orange-600">{data.open} open</span>}</h3>
      <span className="flex items-center gap-3">{closed > 0 && <button type="button" onClick={() => setShowDone(v => !v)} className="text-xs text-slate-400 hover:text-slate-100">{showDone ? 'Hide done' : `Show done (${closed})`}</button>}<button type="button" onClick={() => setExpanded(false)} className="text-xs text-slate-400 hover:text-slate-100">Close</button></span>
    </div>
    {error && <p className="px-4 py-2 text-xs text-rose-500">{error}</p>}
    {!items.length ? <p className="px-4 py-3 text-xs text-slate-500">No open requests.</p> : <ul className="divide-y divide-slate-800/70">{items.map(n => <li key={n.id} className={`flex flex-wrap items-start gap-3 px-4 py-2.5 ${n.status !== 'open' ? 'opacity-60' : ''}`}>
      <span className="mt-0.5 rounded-full bg-orange-500/10 px-2 py-0.5 text-[10px] font-semibold text-orange-600">{n.action}{n.target ? ` · ${n.target}` : ''}</span>
      <div className="min-w-0 flex-1">
        <p className={`text-sm text-slate-100 ${n.status !== 'open' ? 'line-through' : ''}`}>{n.text}</p>
        <p className="mt-0.5 text-[11px] text-slate-500">
          {n.source === 'ticket' ? <button type="button" className="text-[#c2410c] hover:underline" onClick={() => onOpenTicket(Number(n.source_key))}>{n.source_label}</button> : n.source_link ? <a className="text-[#c2410c] hover:underline" href={n.source_link} target="_blank" rel="noreferrer noopener">{n.source_label}</a> : n.source === 'manual' ? 'Added by you' : n.source_label}
          {n.requested_by && ` · ${n.requested_by}`}{(n.requested_at || n.created_at) && ` · ${dayLabel(n.requested_at || n.created_at)}`}
          {n.status !== 'open' && ` · ${n.status} by ${n.done_by}`}
        </p>
      </div>
      {canEdit && <span className="flex items-center gap-1">
        {n.status === 'open' ? <>
          <button type="button" disabled={busy} onClick={() => act(() => api.setActionNoteStatus(n.id, 'done'))} className={smallBtn}><Check className="h-3 w-3" />Done</button>
          <button type="button" disabled={busy} title="Not a real request" aria-label="Dismiss" onClick={() => act(() => api.setActionNoteStatus(n.id, 'dismissed'))} className={smallBtn}><X className="h-3 w-3" /></button>
        </> : <button type="button" disabled={busy} onClick={() => act(() => api.setActionNoteStatus(n.id, 'open'))} className={smallBtn}>Reopen</button>}
        <button type="button" disabled={busy} aria-label="Delete note" title="Delete" onClick={() => window.confirm('Delete this note?') && act(() => api.deleteActionNote(n.id))} className={`${smallBtn} hover:text-rose-500`}><Trash2 className="h-3 w-3" /></button>
      </span>}
    </li>)}</ul>}
    {canEdit && <form className="flex gap-2 border-t border-slate-800 px-4 py-2.5" onSubmit={e => { e.preventDefault(); if (text.trim()) act(async () => { await api.addActionNote(customerId, text.trim()); setText(''); }); }}>
      <input value={text} onChange={e => setText(e.target.value)} maxLength={2000} placeholder="Add a note, e.g. Upgrade vm-app-01 to D4s_v5 on Friday" aria-label="New note" className="h-8 min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" />
      <button type="submit" disabled={busy || !text.trim()} className={smallBtn}><Plus className="h-3 w-3" />Add note</button>
    </form>}
  </div>;
}
