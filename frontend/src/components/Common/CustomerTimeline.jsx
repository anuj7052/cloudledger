import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, Bell, FileSignature, FileText, Handshake, Layers, Loader2, Mail, MessageSquare, ReceiptText, RefreshCw, Search, StickyNote, Undo2, Wallet } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import ExtraChargeInvoice from './ExtraChargeInvoice';
import { TicketDialog } from './CrmTickets';

/*
 * Everything about one customer in date order: bills, payments, extra charges,
 * credit notes, uploads, POs / services, notes, reminder mails, imported mails,
 * CRM tickets, and (on request) the Outlook conversations with them.
 * Click an item to open it: extra charges open as an invoice, tickets with
 * their full conversation, mails in Outlook.
 */

const KIND = {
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
const timeLabel = at => (at.slice(11, 19) && at.slice(11, 19) !== '00:00:00' ? when(at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '');
const monthLabel = at => when(at).toLocaleString('en', { month: 'long', year: 'numeric' });
const chip = on => `inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition ${on ? 'border-[#ea580c] bg-[#fff7ed] text-[#c2410c]' : 'border-slate-700 text-slate-400 hover:border-slate-500'}`;

export default function CustomerTimeline({ customer, canEdit, onOpenMonth, onOpenView }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [chats, setChats] = useState(null);
  const [chatBusy, setChatBusy] = useState(false);
  const [kinds, setKinds] = useState([]);
  const [q, setQ] = useState('');
  const [invoice, setInvoice] = useState('');
  const [ticket, setTicket] = useState('');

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
    return all.filter(e => (!kinds.length || kinds.includes(e.kind)) && (!t || `${e.title} ${e.detail} ${e.by}`.toLowerCase().includes(t)));
  }, [all, kinds, q]);
  const groups = useMemo(() => {
    const out = [];
    for (const e of shown) {
      const m = monthLabel(e.at);
      if (!out.length || out[out.length - 1].month !== m) out.push({ month: m, items: [] });
      out[out.length - 1].items.push(e);
    }
    return out;
  }, [shown]);
  const lastContact = all.find(e => ['mail', 'chat', 'ticket', 'reminder'].includes(e.kind));

  const open = e => {
    const r = e.ref || {};
    if (r.type === 'extra') setInvoice(r.id);
    else if (r.type === 'ticket') setTicket(r.id);
    else if (r.type === 'quote' && onOpenView) onOpenView('quotes');
    else if (r.type === 'service' && onOpenView) onOpenView('services');
    else if (r.url) window.open(r.url, '_blank', 'noopener,noreferrer');
    else if (r.period && onOpenMonth) onOpenMonth(r.period);
  };
  const toggle = k => setKinds(v => (v.includes(k) ? v.filter(x => x !== k) : [...v, k]));

  return <section className="space-y-4">
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-100">Timeline</h2>
          <p className="text-xs text-slate-500">{all.length} events{lastContact ? ` · last contact ${dayLabel(lastContact.at)} (${KIND[lastContact.kind][0].toLowerCase()})` : ''}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="relative"><Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" /><input value={q} onChange={e => setQ(e.target.value)} placeholder="Search timeline" aria-label="Search timeline" className="h-8 w-52 rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /></label>
          {!chats && <button type="button" onClick={loadChats} disabled={chatBusy} className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50">{chatBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <MessageSquare className="h-3.5 w-3.5" />}Add Outlook conversations</button>}
          <button type="button" onClick={load} aria-label="Refresh" className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700 text-slate-400 hover:text-slate-100"><RefreshCw className="h-3.5 w-3.5" /></button>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <button type="button" className={chip(!kinds.length)} onClick={() => setKinds([])}>All <span className="tabular-nums opacity-70">{all.length}</span></button>
        {Object.entries(KIND).filter(([k]) => counts[k]).map(([k, [label, Icon]]) => <button key={k} type="button" className={chip(kinds.includes(k))} onClick={() => toggle(k)}><Icon className="h-3 w-3" />{label} <span className="tabular-nums opacity-70">{counts[k]}</span></button>)}
      </div>
    </div>

    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {!data && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading timeline…</p>}
    {data && !shown.length && <p className="rounded-xl border border-dashed border-slate-700 p-6 text-center text-sm text-slate-500">{all.length ? 'Nothing matches these filters.' : 'Nothing recorded for this customer yet.'}</p>}

    {groups.map(g => <div key={g.month} className="rounded-xl border border-slate-800 bg-slate-900">
      <h3 className="sticky top-0 z-10 rounded-t-xl border-b border-slate-800 bg-slate-900/95 px-4 py-2 text-xs font-semibold uppercase tracking-wide text-slate-500 backdrop-blur">{g.month} <span className="font-normal normal-case">· {g.items.length}</span></h3>
      <ol className="relative px-4 py-2">
        <span aria-hidden="true" className="absolute bottom-3 left-[2.05rem] top-3 w-px bg-slate-800" />
        {g.items.map((e, i) => {
          const [, Icon, tone] = KIND[e.kind] || KIND.note;
          const clickable = e.ref?.type === 'extra' || e.ref?.type === 'ticket' || (['quote', 'service'].includes(e.ref?.type) && onOpenView) || e.ref?.url || (e.ref?.period && onOpenMonth);
          return <li key={`${e.kind}-${e.ref?.id || ''}-${e.at}-${i}`} className="relative">
            <button type="button" disabled={!clickable} onClick={() => open(e)} className={`flex w-full items-start gap-3 rounded-lg px-1 py-2.5 text-left ${clickable ? 'hover:bg-slate-800/40' : 'cursor-default'}`}>
              <span className={`relative z-10 grid h-8 w-8 shrink-0 place-items-center rounded-full ring-4 ring-slate-900 ${tone}`}><Icon className="h-4 w-4" /></span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-baseline justify-between gap-x-3">
                  <span className="truncate font-medium text-slate-100">{e.title}</span>
                  <span className="shrink-0 text-[11px] tabular-nums text-slate-500">{dayLabel(e.at)}{timeLabel(e.at) && ` · ${timeLabel(e.at)}`}</span>
                </span>
                {e.detail && <span className="mt-0.5 line-clamp-2 block text-xs text-slate-400">{e.detail}</span>}
                <span className="mt-1 flex flex-wrap items-center gap-2 text-[11px]">
                  {e.amount != null && e.amount !== '' && <span className={`font-semibold tabular-nums ${e.kind === 'payment' ? 'text-emerald-600' : e.kind === 'credit' ? 'text-violet-500' : 'text-slate-200'}`}>{e.kind === 'payment' ? '+ ' : ''}{money(e.amount, e.currency)}</span>}
                  {e.status && <span className="rounded-full bg-slate-800 px-1.5 py-px capitalize text-slate-400">{String(e.status).replace(/_/g, ' ')}</span>}
                  {e.by && <span className="text-slate-500">by {e.by}</span>}
                  {e.ref?.url && <span className="inline-flex items-center gap-0.5 text-[#c2410c]">Open<ArrowUpRight className="h-3 w-3" /></span>}
                </span>
              </span>
            </button>
          </li>;
        })}
      </ol>
    </div>)}

    {invoice && <ExtraChargeInvoice chargeId={invoice} canEdit={canEdit} onClose={() => setInvoice('')} onChanged={load} />}
    {ticket && <TicketDialog customerId={customer.id} ticketId={ticket} canEdit={canEdit} onClose={() => setTicket('')} onChanged={load} />}
  </section>;
}
