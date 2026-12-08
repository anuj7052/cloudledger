import { useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { CheckCircle2, ExternalLink, FileCheck2, FileSpreadsheet, Lightbulb, Loader2, Mail, Paperclip, RefreshCw, Search, StickyNote, TrendingDown, TrendingUp, Receipt, ShieldAlert } from 'lucide-react';
import Modal from './Modal';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { billingMonth } from '../../utils/billingPresentation';

/*
 * Customer profile → Mail. Reads the signed-in user's own Outlook (read-only)
 * for this customer's name, email domain and PO / BOQ numbers, tags each mail
 * and explains month-to-month bill changes with the mails around them.
 * Nothing is saved until the user adds a note or attaches a mail to a PO.
 */

const KIND = {
  increase: [TrendingUp, 'text-amber-600 bg-amber-500/10', 'Bill increase'],
  reduction: [TrendingDown, 'text-sky-600 bg-sky-500/10', 'Bill reduction'],
  boq: [FileSpreadsheet, 'text-violet-600 bg-violet-500/10', 'BOQ'],
  po: [Receipt, 'text-[#c2410c] bg-[#ffedd5]', 'PO'],
  approval: [FileCheck2, 'text-emerald-600 bg-emerald-500/10', 'Approval'],
  invoice: [Receipt, 'text-slate-400 bg-slate-800', 'Invoice / payment'],
};
const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white shadow-sm hover:bg-[#c2410c] disabled:opacity-50';
const field = 'mt-1 h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const day = d => (d ? new Date(`${d}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
const ENTRY_FIELDS = ['period', 'currency', 'invoice_number', 'customer_amount', 'distributor_amount', 'usage_amount', 'payment_status', 'amount_basis', 'status', 'distributor', 'distributor_invoice', 'billing_type', 'received_amount', 'received_on', 'revision'];

function Chip({ kind }) {
  const [Icon, cls, label] = KIND[kind] || KIND.invoice;
  return <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${cls}`}><Icon className="h-3 w-3" />{label}</span>;
}

function NoteDialog({ suggestion, services, entries, onClose }) {
  const bills = entries.filter(e => !e.archived && (!suggestion.period || e.period === suggestion.period));
  const targets = [...bills.map(e => [`bill:${e.id}`, `Bill · ${e.workload} · ${billingMonth(e.period)}${e.invoice_number ? ` · ${e.invoice_number}` : ''}`]), ...services.map(s => [`po:${s.id}`, `PO · ${s.name}${s.po_number ? ` (${s.po_number})` : ''}`])];
  const [target, setTarget] = useState(targets[0]?.[0] || '');
  const [text, setText] = useState(suggestion.text);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const [type, id] = target.split(':');
      if (type === 'po') await api.addBillingServiceNote(id, text.trim());
      else {
        const row = entries.find(e => e.id === id);
        const notes = [row.notes, text.trim()].filter(Boolean).join('\n');
        await api.saveBillingEntry(row.workload_id, row.id, { ...Object.fromEntries(ENTRY_FIELDS.map(f => [f, row[f] ?? (['customer_amount', 'distributor_amount', 'usage_amount', 'received_amount'].includes(f) ? null : '')])), notes });
      }
      toast.success('Note added');
      onClose(true);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="Add as note" subtitle={suggestion.title} icon={StickyNote} onClose={() => onClose(false)} busy={busy}
      footer={<div className="flex justify-end gap-2"><button type="button" className={btn} onClick={() => onClose(false)}>Cancel</button><button type="button" className={primary} disabled={busy || !target || !text.trim()} onClick={save}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Save note</button></div>}>
      {!targets.length ? <p className="text-sm text-slate-400">There is no bill{suggestion.period ? ` in ${billingMonth(suggestion.period)}` : ''} or PO to add this to yet.</p> : <div className="space-y-3">
        <label className="block text-xs text-slate-400">Add to<select className={field} value={target} onChange={e => setTarget(e.target.value)}>{targets.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="block text-xs text-slate-400">Note<textarea rows={4} maxLength={1000} className={`${field} h-auto py-2`} value={text} onChange={e => setText(e.target.value)} /></label>
      </div>}
    </Modal>
  );
}

function AttachDialog({ message, services, onClose }) {
  const [service, setService] = useState(services[0]?.id || '');
  const [kind, setKind] = useState(message.tags.includes('boq') ? 'boq' : message.tags.includes('po') ? 'po' : 'approval');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await api.attachMailToService(service, message.id, kind); toast.success('Mail attached to the PO'); onClose(true); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return (
    <Modal title="Attach mail to a PO" subtitle={message.subject} icon={Paperclip} onClose={() => onClose(false)} busy={busy}
      footer={<div className="flex justify-end gap-2"><button type="button" className={btn} onClick={() => onClose(false)}>Cancel</button><button type="button" className={primary} disabled={busy || !service} onClick={save}>{busy && <Loader2 className="h-4 w-4 animate-spin" />}Attach</button></div>}>
      {!services.length ? <p className="text-sm text-slate-400">Add a PO under Services &amp; POs first, then attach this mail to it.</p> : <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs text-slate-400 sm:col-span-2">PO / service<select className={field} value={service} onChange={e => setService(e.target.value)}>{services.map(s => <option key={s.id} value={s.id}>{s.name}{s.po_number ? ` (${s.po_number})` : ''}</option>)}</select></label>
        <label className="block text-xs text-slate-400">Save as<select className={field} value={kind} onChange={e => setKind(e.target.value)}><option value="approval">Approval / email</option><option value="boq">BOQ</option><option value="po">PO</option><option value="proof">Proof</option></select></label>
        <p className="self-end text-[11px] text-slate-500 sm:col-span-2">The full mail (with its attachments) is saved as an .eml file in this customer's documents.</p>
      </div>}
    </Modal>
  );
}

export default function CustomerMail({ customerId, canEdit }) {
  const [months, setMonths] = useState(18);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [query, setQuery] = useState('');
  const [services, setServices] = useState([]);
  const [entries, setEntries] = useState([]);
  const [noting, setNoting] = useState(null);
  const [attaching, setAttaching] = useState(null);
  useEffect(() => {
    let live = true;
    api.listBillingServices(customerId).then(d => { if (live) setServices(d.items || []); }).catch(() => {});
    api.getBillingLedger(customerId).then(d => { if (live) setEntries(d.entries || []); }).catch(() => {});
    return () => { live = false; };
  }, [customerId]);
  const load = async (m = months) => {
    setLoading(true); setError('');
    try { setData(await api.getMailInsights(customerId, m)); } catch (e) { setError(errorMessage(e)); } finally { setLoading(false); }
  };
  const byId = useMemo(() => Object.fromEntries((data?.messages || []).map(m => [m.id, m])), [data]);
  const q = query.trim().toLowerCase();
  const mails = (data?.messages || []).filter(m => (!filter || m.tags.includes(filter)) && (!q || `${m.subject} ${m.from} ${m.preview}`.toLowerCase().includes(q)));
  const needsAdmin = /admin must approve|Mail\.Read/i.test(error);

  if (!data) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900 p-6 shadow-sm">
        <div className="mx-auto max-w-xl text-center">
          <span className="mx-auto grid h-11 w-11 place-items-center rounded-xl bg-[#ffedd5] text-[#c2410c]"><Mail className="h-5 w-5" /></span>
          <h2 className="mt-3 text-base font-semibold text-slate-100">Connect Outlook for this customer</h2>
          <p className="mt-1 text-sm text-slate-400">Finds approval mails, BOQs and POs from this customer, and explains bill increases with the mails around them. Read-only: your mailbox is searched when you open this tab, and nothing is saved until you add a note or attach a mail.</p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
            <select aria-label="How far back" className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm text-slate-200" value={months} onChange={e => setMonths(Number(e.target.value))}>{[6, 12, 18, 24, 36].map(m => <option key={m} value={m}>Last {m} months</option>)}</select>
            <button type="button" className={primary} disabled={loading} onClick={() => load()}>{loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Mail className="h-4 w-4" />}{loading ? 'Searching mail…' : 'Connect Outlook'}</button>
          </div>
          {error && <div role="alert" className={`mt-4 rounded-lg border px-4 py-3 text-left text-sm ${needsAdmin ? 'border-amber-500/30 bg-amber-500/5 text-amber-700' : 'border-rose-500/30 bg-rose-500/5 text-rose-500'}`}>
            <p className="flex items-start gap-2 font-medium"><ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />{error}</p>
            {needsAdmin && <ol className="mt-2 list-decimal space-y-0.5 pl-9 text-xs text-slate-400"><li>entra.microsoft.com → App registrations → <b>Azure Cost Analysis - anuj</b></li><li>API permissions → Add a permission → Microsoft Graph → Delegated → <b>Mail.Read</b> (and <b>Sites.Read.All</b> for SharePoint)</li><li><b>Grant admin consent</b>, then click Connect Outlook again.</li></ol>}
          </div>}
        </div>
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-600"><CheckCircle2 className="h-3.5 w-3.5" />Outlook connected</span>
        <span className="text-xs text-slate-500">Searched for {data.terms.map(t => `“${t}”`).join(', ')} · {data.messages.length} mail{data.messages.length === 1 ? '' : 's'}</span>
        <div className="ml-auto flex items-center gap-2">
          <select aria-label="How far back" className="h-8 rounded-md border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200" value={months} onChange={e => { setMonths(Number(e.target.value)); load(Number(e.target.value)); }}>{[6, 12, 18, 24, 36].map(m => <option key={m} value={m}>Last {m} months</option>)}</select>
          <button type="button" className={btn} disabled={loading} onClick={() => load()}><RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />Refresh</button>
        </div>
      </div>
      {error && <p role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/5 px-3 py-2 text-sm text-rose-500">{error}</p>}

      {/* Suggested notes */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="flex items-center gap-2 border-b border-slate-800 px-4 py-3"><Lightbulb className="h-4 w-4 text-amber-500" /><h3 className="text-sm font-semibold text-slate-100">Suggested notes</h3><span className="text-xs text-slate-500">· bill changes, BOQs, POs and approvals found in mail</span></div>
        {!data.suggestions.length ? <p className="px-4 py-8 text-center text-sm text-slate-400">No bill changes or BOQ / PO / approval mails found for this period.</p> : (
          <ul className="divide-y divide-slate-800">{data.suggestions.map((s, i) => {
            const m = byId[s.message_id];
            return (
              <li key={`${s.kind}-${s.period}-${s.message_id}-${i}`} className="flex flex-wrap items-start gap-3 px-4 py-3">
                <Chip kind={s.kind} />
                <div className="min-w-0 flex-1"><p className="text-sm font-medium text-slate-100">{s.title}</p><p className="mt-0.5 text-xs leading-5 text-slate-400">{s.text}</p></div>
                <div className="flex flex-wrap gap-1.5">
                  {canEdit && <button type="button" className={btn} onClick={() => setNoting(s)}><StickyNote className="h-3.5 w-3.5" />Add as note</button>}
                  {canEdit && m && <button type="button" className={btn} onClick={() => setAttaching(m)}><Paperclip className="h-3.5 w-3.5" />Attach to PO</button>}
                  {m?.web_link && <a href={m.web_link} target="_blank" rel="noreferrer" className={btn}><ExternalLink className="h-3.5 w-3.5" />Open</a>}
                </div>
              </li>
            );
          })}</ul>
        )}
      </div>

      {/* Related mail */}
      <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 shadow-sm">
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-2.5">
          <h3 className="text-sm font-semibold text-slate-100">Related mail</h3>
          <div className="flex flex-wrap gap-1">{[['', 'All', data.messages.length], ...Object.keys(KIND).map(k => [k, KIND[k][2], data.counts?.[k] || 0])].filter(([k, , n]) => !k || n).map(([k, l, n]) => <button key={k || 'all'} type="button" onClick={() => setFilter(k)} className={`rounded-md px-2 py-1 text-xs font-medium ${filter === k ? 'bg-[#ffedd5] text-[#9a3412]' : 'text-slate-400 hover:text-slate-200'}`}>{l} <span className="tabular-nums opacity-70">{n}</span></button>)}</div>
          <label className="relative ml-auto w-full max-w-xs"><Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search subject, sender…" aria-label="Search mail" className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 pl-8 pr-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /></label>
        </div>
        {!mails.length ? <p className="px-4 py-8 text-center text-sm text-slate-400">No mail matches.</p> : (
          <ul className="divide-y divide-slate-800">{mails.map(m => (
            <li key={m.id} className="flex flex-wrap items-start gap-3 px-4 py-3">
              <div className="w-20 shrink-0 text-xs tabular-nums text-slate-500">{day(m.date)}</div>
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-1.5"><span className="truncate text-sm font-medium text-slate-100">{m.subject}</span>{m.has_attachments && <Paperclip className="h-3 w-3 text-slate-500" />}{m.tags.map(t => <Chip key={t} kind={t} />)}</p>
                <p className="mt-0.5 truncate text-xs text-slate-500"><span className="text-slate-400">{m.from}</span> — {m.preview}</p>
              </div>
              <div className="flex gap-1.5">
                {canEdit && <button type="button" className={btn} onClick={() => setNoting({ kind: m.tags[0] || 'invoice', period: '', title: m.subject, text: `Mail on ${day(m.date)} from ${m.from}: “${m.subject}”.` })}><StickyNote className="h-3.5 w-3.5" />Note</button>}
                {canEdit && <button type="button" className={btn} onClick={() => setAttaching(m)}><Paperclip className="h-3.5 w-3.5" />Attach</button>}
                {m.web_link && <a href={m.web_link} target="_blank" rel="noreferrer" aria-label={`Open ${m.subject} in Outlook`} className={btn}><ExternalLink className="h-3.5 w-3.5" /></a>}
              </div>
            </li>
          ))}</ul>
        )}
      </div>

      {noting && <NoteDialog suggestion={noting} services={services} entries={entries} onClose={changed => { setNoting(null); if (changed) api.getBillingLedger(customerId).then(d => setEntries(d.entries || [])).catch(() => {}); }} />}
      {attaching && <AttachDialog message={attaching} services={services} onClose={() => setAttaching(null)} />}
    </section>
  );
}
