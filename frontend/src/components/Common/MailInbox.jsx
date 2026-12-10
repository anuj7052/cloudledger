import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Building2, CheckCheck, CheckCircle2, ChevronDown, Download, ExternalLink, Link2, Unlink, FileCheck2, FileSpreadsheet, FileText, Inbox, Paperclip, ScanText, Loader2, Mail, Receipt, RefreshCw, Trash2, Undo2, UserPlus, X, Eye } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { downloadBlob } from '../../utils/csv';
import FilePreviewDialog from './FilePreview';

/*
 * What the mail importer did on its own: POs, BOQs, bills and approvals read
 * from Outlook and saved against customers. Every item starts as "To review";
 * the user approves it, opens the record to correct it, or undoes it.
 */

const KIND = {
  po: [Receipt, 'text-[#c2410c] bg-[#ffedd5]', 'PO'],
  boq: [FileSpreadsheet, 'text-violet-600 bg-violet-500/10', 'BOQ'],
  invoice: [Receipt, 'text-sky-600 bg-sky-500/10', 'Bill'],
  approval: [FileCheck2, 'text-emerald-600 bg-emerald-500/10', 'Approval'],
  quote: [FileText, 'text-indigo-600 bg-indigo-500/10', 'Quotation'],
  document: [Paperclip, 'text-slate-300 bg-slate-800', 'Document'],
};
const TABS = [['company', 'By company'], ['review', 'To review'], ['unmatched', 'Customer not found'], ['approved', 'Approved'], ['saved', 'Documents'], ['undone', 'Rejected']];
const STATUS_TEXT = { review: ['To check', 'text-amber-600'], approved: ['Filed', 'text-emerald-600'], saved: ['Saved', 'text-emerald-600'], unmatched: ['Customer not found', 'text-rose-500'], undone: ['Rejected', 'text-slate-500'], ignored: ['Ignored', 'text-slate-500'] };

/* Imported items grouped by company, then by mail, each with its files. */
function byCompany(items) {
  const groups = new Map();
  for (const i of items) {
    if (['undone', 'ignored', 'skipped'].includes(i.status)) continue;
    const key = i.customer_id || '';
    if (!groups.has(key)) groups.set(key, { id: key, name: i.customer_name || (key ? 'Customer' : 'Customer not found'), mails: new Map(), files: 0, last: '' });
    const g = groups.get(key);
    if (!g.mails.has(i.message_id)) g.mails.set(i.message_id, { id: i.message_id, subject: i.mail_subject, from: i.mail_from, date: i.mail_date, link: i.web_link, items: [] });
    g.mails.get(i.message_id).items.push(i);
    g.files += 1;
    if ((i.mail_date || '') > g.last) g.last = i.mail_date || '';
  }
  return [...groups.values()].map(g => ({ ...g, mails: [...g.mails.values()].sort((a, b) => (b.date || '').localeCompare(a.date || '')) }))
    .sort((a, b) => (!a.id) - (!b.id) || a.name.localeCompare(b.name));
}
const btn = 'inline-flex h-7 items-center gap-1 rounded-md border border-slate-700 px-2 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-7 items-center gap-1 rounded-md bg-[#ea580c] px-2.5 text-xs font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50';
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
const ago = iso => {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  return mins < 1 ? 'just now' : mins < 60 ? `${mins} min ago` : mins < 1440 ? `${Math.round(mins / 60)} h ago` : day(iso);
};

function recordLink(item) {
  if (!item.customer_id) return '';
  if (item.kind === 'document') return `/azure-billing?customer=${encodeURIComponent(item.customer_id)}&view=timeline`;
  const view = item.kind === 'invoice' ? 'monthly' : item.kind === 'quote' ? 'quotes' : 'services';
  const month = item.kind === 'invoice' && item.fields?.period ? `&month=${item.fields.period}&review=1` : '';
  return `/azure-billing?customer=${encodeURIComponent(item.customer_id)}&view=${view}${month}`;
}

function Assign({ item, customers, onDone }) {
  const [customer, setCustomer] = useState('');
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try { await api.assignMailItem(item.id, customer); toast.success('Imported for the chosen customer'); onDone(); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(false); }
  };
  return <span className="flex items-center gap-1.5">
    <select aria-label="Customer" value={customer} onChange={e => setCustomer(e.target.value)} className="h-7 max-w-[11rem] rounded-md border border-slate-700 bg-slate-950 px-1.5 text-xs text-slate-200">
      <option value="">Choose customer…</option>
      {customers.filter(c => !c.archived).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
    </select>
    <button type="button" className={primary} disabled={!customer || busy} onClick={go}>{busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <UserPlus className="h-3 w-3" />}Import</button>
  </span>;
}

export default function MailInbox({ customerId = '', customers = [], canEdit = false, onChanged, autoRun = false, collapsible = false }) {
  const [data, setData] = useState(null);
  const [tab, setTab] = useState('company');
  const [busy, setBusy] = useState('');
  const [preview, setPreview] = useState(null);
  const [custTabPick, setCustTab] = useState('');
  const [open, setOpen] = useState(!collapsible);
  const [error, setError] = useState('');

  const load = useCallback(() => api.getMailImport(customerId ? { customer_id: customerId } : {}).then(setData).catch(e => setError(errorMessage(e))), [customerId]);

  useEffect(() => {
    let live = true;
    load();
    if (autoRun && canEdit) {
      api.autoMailImport().then(result => {
        if (!live || !result) return;
        load();
        if (result.review || result.unmatched) { toast.success(`Mail import: ${result.review} new item${result.review === 1 ? '' : 's'} to review${result.unmatched ? `, ${result.unmatched} need a customer` : ''}.`); onChanged?.(); }
      });
    }
    return () => { live = false; };
  }, [load, autoRun, canEdit, onChanged]);

  const act = async (key, fn, done) => {
    setBusy(key); setError('');
    try { const r = await fn(); if (done) toast.success(typeof done === 'function' ? done(r) : done); await load(); onChanged?.(); } catch (e) { setError(errorMessage(e)); } finally { setBusy(''); }
  };
  const REREAD = { updated: 'amount updated', unchanged: 'already right', not_read: 'still not readable', kept: 'already checked, kept', no_file: 'file missing', failed: 'failed' };
  const rereadSummary = counts => Object.entries(counts).filter(([, n]) => n).map(([k, n]) => `${n} ${REREAD[k] || k}`).join(', ') || 'No imported bills to read';
  const rereadAll = () => window.confirm('Read the amounts of imported bills again with the improved reader? Only bills still marked “to check” change; bills you checked or edited keep their amounts.')
    && act('reread', async () => {
      const total = {};
      let after = '';
      do {
        const r = await api.rereadAllMailItems(after, customerId);
        for (const [k, n] of Object.entries(r.counts)) total[k] = (total[k] || 0) + n;
        after = r.next;
      } while (after);
      return total;
    }, rereadSummary);
  const rereadOne = item => act(item.id, () => api.rereadMailItem(item.id), r => ({ updated: `Amount updated: ${r.amount} (${r.basis === 'net' ? 'before tax' : 'with tax'})`, unchanged: 'The amount was already right', not_read: 'No amount could be read from this file', kept: 'This bill was already checked; its amount is kept', no_file: 'The saved file was not found' }[r.result] || 'Done'));
  const importNow = () => act('run', () => api.runMailImport(60), r => `Checked ${r.checked} mail${r.checked === 1 ? '' : 's'}: ${(r.approved || 0) + (r.saved || 0)} filed, ${r.review} to check, ${r.unmatched} need a customer.`);
  const connect = () => act('connect', async () => { const s = await api.connectMail(); toast.success(`Mail connected: ${s.mailbox}. Reading the last 60 days…`); return api.runMailImport(60); },
    r => `Checked ${r.checked} mail${r.checked === 1 ? '' : 's'}: ${(r.approved || 0) + (r.saved || 0)} filed, ${r.review} to check, ${r.unmatched} need a customer.`);
  const disconnect = () => window.confirm(`Disconnect ${data?.sync?.mailbox || 'mail'}? No more mail is read. Items already imported stay here until you undo them.`)
    && act('disconnect', api.disconnectMail, 'Mail disconnected. No more mail will be read.');

  const items = (data?.items || []).filter(i => (tab === 'undone' ? ['undone', 'ignored'].includes(i.status) : i.status === tab));
  const companies = tab === 'company' ? byCompany(data?.items || []) : [];
  const mainFile = item => (item.fields?.stored || []).findIndex(f => f.name !== 'message.eml');
  const fileButtons = item => (item.fields?.stored || []).map((f, i) => f.name !== 'message.eml' ? <button key={f.path} type="button" className={btn} title={`Preview ${f.name}`} onClick={() => setPreview({ item, index: i })}><Eye className="h-3 w-3" />Preview</button> : <button key={f.path} type="button" className={btn} title={`Saved copy in billing storage (${f.stored === 'app_disk' ? 'app disk, moves to Blob automatically' : 'Blob'})`} onClick={() => api.downloadMailItemFile(item.id, i).then(b => downloadBlob(b, f.name)).catch(e => toast.error(errorMessage(e)))}><Download className="h-3 w-3" />{f.name === 'message.eml' ? 'Saved mail' : 'File'}</button>);
  const reject = (item, after) => window.confirm(item.status === 'approved' ? 'Undo this approved item? The bill / PO / quotation it created is taken out again. Your own edits to existing records stay.' : 'Reject this item? Nothing is saved from it: the bill, PO or quotation it created is removed. The mail stays in Outlook.')
    && act(item.id, async () => { await api.undoMailItem(item.id); after?.(); }, item.status === 'approved' ? 'Undone' : 'Rejected: not saved');
  const removeItem = (item, after) => window.confirm(`Remove ${item.filename || 'this item'}? It is not needed: the saved file and anything created from it are deleted, and it leaves this list. The mail stays in Outlook.`)
    && act(item.id, async () => { await api.removeMailItem(item.id); after?.(); }, 'Removed');
  const approve = (item, after) => act(item.id, async () => { await api.approveMailItem(item.id); after?.(); }, item.kind === 'invoice' ? 'Approved: saved under Bills' : 'Approved');
  const actionButtons = (item, after) => canEdit && <>
    {item.status === 'review' && <button type="button" className={primary} disabled={!!busy} onClick={() => approve(item, after)}>{busy === item.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}Approve</button>}
    {['review', 'approved'].includes(item.status) && <button type="button" className={btn} disabled={!!busy} onClick={() => reject(item, after)}><Undo2 className="h-3 w-3" />{item.status === 'review' ? 'Reject' : 'Undo'}</button>}
    {!['removed'].includes(item.status) && <button type="button" className={`${btn} hover:!border-rose-400 hover:!text-rose-500`} disabled={!!busy} onClick={() => removeItem(item, after)} title="Not needed: delete the saved file and take it out of this list"><Trash2 className="h-3 w-3" />Remove</button>}
  </>;
  const setAuto = on => act('auto', () => api.setMailAutoApprove(on), on ? 'Sure matches are now filed automatically' : 'Everything now waits for your review');
  const counts = data?.counts || {};
  const waiting = (counts.review || 0) + (counts.unmatched || 0);
  const sync = data?.sync || {};

  const previewDialog = preview && (() => {
      const item = (data?.items || []).find(i => i.id === preview.item.id) || preview.item;
      const file = (item.fields?.stored || [])[preview.index] || {};
      const [st] = STATUS_TEXT[item.status] || [item.status];
      const link = recordLink(item);
      const close = () => setPreview(null);
      return <FilePreviewDialog name={file.name || item.filename} fileKey={`${item.id}:${preview.index}`} busy={!!busy} onClose={close}
        subtitle={`${(KIND[item.kind] || KIND.document)[2]} · ${item.customer_name || 'No customer yet'} · ${st}`}
        load={inline => api.downloadMailItemFile(item.id, preview.index, inline)}
        actions={<>{link && <Link className={btn} to={link} onClick={close}>Open &amp; edit</Link>}{actionButtons(item, close)}</>}>
        <div className="mb-3 rounded-lg bg-slate-950/40 px-3 py-2 text-xs text-slate-400">
          <p className="font-medium text-slate-200">{item.title}</p>
          <p className="mt-0.5">{item.detail}</p>
          <p className="mt-1 text-[11px] text-slate-500">From {item.mail_from} · {day(item.mail_date)} · “{item.mail_subject}”</p>
          {item.kind === 'invoice' && item.status === 'review' && <p className="mt-1.5 text-[11px] text-sky-600">Approve to save it under Bills (checked). Reject and nothing is saved.</p>}
        </div>
      </FilePreviewDialog>;
  })();

  // Inside a customer: just this customer's mailed files, one line each. Connecting
  // mail, auto-filing and reading amounts again live on the main Billing page.
  if (customerId) {
    const live = (data?.items || []).filter(i => !['undone', 'ignored', 'skipped', 'removed'].includes(i.status));
    const toCheck = live.filter(i => ['review', 'unmatched'].includes(i.status));
    const custTab = custTabPick || (toCheck.length ? 'check' : 'all');
    const list = custTab === 'check' ? toCheck : live;
    const icon = 'grid h-7 w-7 place-items-center rounded-md text-slate-400 hover:bg-slate-800 disabled:opacity-40';
    return <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-4 py-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100"><Paperclip className="h-4 w-4 text-slate-500" />Files from mail</h3>
        <span className="inline-flex rounded-lg border border-slate-700 p-0.5 text-xs">{[['check', `To check (${toCheck.length})`], ['all', `All (${live.length})`]].map(([k, label]) => <button key={k} type="button" onClick={() => setCustTab(k)} className={`rounded-md px-2.5 py-1 font-medium ${custTab === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{label}</button>)}</span>
        <span className="ml-auto text-[11px] text-slate-500">{sync.connected ? `Checked ${ago(sync.last_run)}` : 'Mail not connected'}</span>
        {canEdit && sync.connected && <button type="button" aria-label="Check mail now" title="Check mail now" className={icon} disabled={!!busy} onClick={importNow}>{busy === 'run' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}</button>}
      </header>
      {error && <p role="alert" className="px-4 py-2 text-xs text-rose-600">{error}</p>}
      {!data ? <p className="px-4 py-6 text-sm text-slate-400" role="status">Loading…</p> : !list.length ? <p className="px-4 py-6 text-center text-sm text-slate-500">{custTab === 'check' ? 'Nothing to check.' : 'No files from mail yet.'}</p>
        : <ul className="divide-y divide-slate-800/60">{list.map(item => {
          const [Icon, cls, label] = KIND[item.kind] || KIND.document;
          const [st, stCls] = STATUS_TEXT[item.status] || [item.status, 'text-slate-500'];
          const file = mainFile(item);
          return <li key={item.id} className="flex items-center gap-3 px-4 py-2">
            <span className={`inline-flex w-20 shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${cls}`}><Icon className="h-3 w-3" />{label}</span>
            <button type="button" disabled={file < 0} onClick={() => setPreview({ item, index: file })} title={`${item.mail_subject} · ${item.mail_from}`} className="min-w-0 flex-1 truncate text-left text-sm text-slate-100 enabled:hover:text-[#c2410c]">{item.filename || item.title}</button>
            <span className={`shrink-0 text-[11px] font-medium ${stCls}`}>{st}</span>
            <span className="w-14 shrink-0 text-right text-[11px] tabular-nums text-slate-500">{day(item.mail_date).replace(/ \d{4}$/, '')}</span>
            <span className="flex shrink-0 items-center">
              {canEdit && item.status === 'review' && <button type="button" aria-label="Approve" title="Approve" className={`${icon} hover:text-emerald-500`} disabled={!!busy} onClick={() => approve(item)}><CheckCircle2 className="h-4 w-4" /></button>}
              {canEdit && ['review', 'approved'].includes(item.status) && <button type="button" aria-label={item.status === 'review' ? 'Reject' : 'Undo'} title={item.status === 'review' ? 'Reject' : 'Undo'} className={icon} disabled={!!busy} onClick={() => reject(item)}><Undo2 className="h-4 w-4" /></button>}
              {canEdit && <button type="button" aria-label="Remove" title="Remove (not needed)" className={`${icon} hover:text-rose-500`} disabled={!!busy} onClick={() => removeItem(item)}><Trash2 className="h-4 w-4" /></button>}
            </span>
          </li>;
        })}</ul>}
      {previewDialog}
    </section>;
  }

  return <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
    <header className="flex flex-wrap items-center gap-3 px-4 py-3">
      <button type="button" className="flex min-w-0 flex-1 items-center gap-2 text-left" onClick={() => collapsible && setOpen(v => !v)} aria-expanded={open}>
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Inbox className="h-4 w-4" /></span>
        <span className="min-w-0">
          <span className="flex items-center gap-2 text-sm font-semibold text-slate-100">Imported from mail{waiting > 0 && <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-600">{waiting} to check</span>}</span>
          <span className="block truncate text-xs text-slate-500">{sync.connected ? <><span className="font-medium text-emerald-600">Connected</span>{` · ${sync.mailbox} · last checked ${ago(sync.last_run)}${sync.background ? ' · runs every 30 min' : ' · runs when its owner opens Billing'}`}</> : data ? 'Mail is not connected. Connect your Outlook to add POs, BOQs, bills and approvals here automatically.' : ''}</span>
        </span>
        {collapsible && <ChevronDown className={`ml-auto h-4 w-4 text-slate-500 transition ${open ? 'rotate-180' : ''}`} />}
      </button>
      {canEdit && <div className="flex items-center gap-2">
        {open && (counts.review || 0) > 1 && !customerId && <button type="button" className={btn} disabled={!!busy} onClick={() => window.confirm(`Approve all ${counts.review} imported items? Bills become recorded.`) && act('all', api.approveAllMailItems, r => `${r.approved} approved`)}><CheckCheck className="h-3.5 w-3.5" />Approve all</button>}
        {canEdit && (counts.review || counts.approved) > 0 && <button type="button" className={btn} disabled={!!busy} onClick={rereadAll} title="Read amounts of imported bills again (only bills still to check change)">{busy === 'reread' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ScanText className="h-3.5 w-3.5" />}{busy === 'reread' ? 'Reading amounts…' : 'Read amounts again'}</button>}
        {sync.connected && <button type="button" className={btn} disabled={!!busy} onClick={importNow}>{busy === 'run' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}{busy === 'run' ? 'Reading mail…' : 'Check mail now'}</button>}
        {data && (sync.connected
          ? <button type="button" className={btn} disabled={!!busy} onClick={disconnect} title="Stop reading this mailbox">{busy === 'disconnect' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Unlink className="h-3.5 w-3.5" />}Disconnect mail</button>
          : <button type="button" className={primary} disabled={!!busy} onClick={connect} title="Read POs, BOQs, bills and approvals from your Outlook">{busy === 'connect' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Link2 className="h-3.5 w-3.5" />}{busy === 'connect' ? 'Connecting…' : 'Connect my mail'}</button>)}
      </div>}
    </header>
    {open && <>
      {error && <p role="alert" className="mx-4 mb-3 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600">{error}</p>}
      <nav role="tablist" className="flex gap-1 border-y border-slate-800 bg-slate-950/40 px-3 py-1.5">
        {TABS.map(([k, label]) => {
          const n = k === 'company' ? new Set((data?.items || []).filter(i => !['undone', 'ignored', 'skipped'].includes(i.status)).map(i => i.customer_id)).size : k === 'undone' ? (counts.undone || 0) + (counts.ignored || 0) : counts[k] || 0;
          return <button key={k} role="tab" type="button" aria-selected={tab === k} onClick={() => setTab(k)} className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ${tab === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}>{label}<span className={`tabular-nums ${n && (k === 'review' || k === 'unmatched') ? 'text-amber-500' : 'text-slate-500'}`}>{n}</span></button>;
        })}
      </nav>
      {canEdit && data && <label className="flex items-center gap-2 border-b border-slate-800 px-4 py-2 text-xs text-slate-400"><input type="checkbox" className="accent-[#ea580c]" checked={sync.auto_approve !== false} disabled={!!busy} onChange={e => setAuto(e.target.checked)} />File automatically when the company is certain (contact, CRM contact, mail domain or PO reference). Bills without a readable amount still wait for you. Every file is saved in the company's storage either way.</label>}
      {tab === 'company' && data ? (!companies.length ? <p className="px-4 py-8 text-center text-sm text-slate-500">No mail imported yet.</p> : <div className="divide-y divide-slate-800">
        {companies.map(g => <details key={g.id || 'none'} open={companies.length <= 3} className="group">
          <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-3 hover:bg-slate-800/30">
            <span className={`grid h-8 w-8 shrink-0 place-items-center rounded-lg ${g.id ? 'bg-[#ffedd5] text-[#c2410c]' : 'bg-rose-500/10 text-rose-500'}`}><Building2 className="h-4 w-4" /></span>
            <span className="min-w-0 flex-1"><span className="block truncate text-sm font-semibold text-slate-100">{g.name}</span><span className="text-[11px] text-slate-500">{g.mails.length} mail{g.mails.length === 1 ? '' : 's'} · {g.files} file{g.files === 1 ? '' : 's'}{g.last && ` · last ${day(g.last)}`}</span></span>
            {g.id && !customerId && <Link to={`/azure-billing?customer=${encodeURIComponent(g.id)}&view=timeline`} onClick={e => e.stopPropagation()} className={btn}>Open company</Link>}
            <ChevronDown className="h-4 w-4 text-slate-500 transition group-open:rotate-180" />
          </summary>
          <ul className="space-y-2 bg-slate-950/30 px-4 py-3">{g.mails.map(m => <li key={m.id} className="rounded-lg border border-slate-800 bg-slate-900">
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-800/70 px-3 py-2">
              <Mail className="h-3.5 w-3.5 shrink-0 text-slate-500" /><span className="min-w-0 flex-1 truncate text-xs font-medium text-slate-200">{m.subject || '(no subject)'}</span>
              <span className="text-[11px] text-slate-500">{m.from} · {day(m.date)}</span>
              {m.link && <a className={btn} href={m.link} target="_blank" rel="noreferrer noopener"><ExternalLink className="h-3 w-3" />Mail</a>}
            </div>
            <ul className="divide-y divide-slate-800/60">{m.items.map(item => {
              const [Icon, cls, label] = KIND[item.kind] || KIND.document;
              const [st, stCls] = STATUS_TEXT[item.status] || [item.status, 'text-slate-500'];
              const link = recordLink(item);
              return <li key={item.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${cls}`}><Icon className="h-3 w-3" />{label}</span>
                <button type="button" disabled={mainFile(item) < 0} onClick={() => setPreview({ item, index: mainFile(item) })} className="min-w-0 flex-1 text-left enabled:hover:text-[#c2410c]"><span className="block truncate text-xs text-slate-200">{item.filename || item.title}</span><span className="block truncate text-[11px] text-slate-500">{item.detail}</span></button>
                <span className={`text-[11px] font-medium ${stCls}`}>{st}</span>
                {fileButtons(item)}
                {link && <Link className={btn} to={link}>Open</Link>}
                {actionButtons(item)}
                {canEdit && item.status === 'unmatched' && <Assign item={item} customers={customers} onDone={() => { load(); onChanged?.(); }} />}
              </li>;
            })}</ul>
          </li>)}</ul>
        </details>)}
      </div>) : !data ? <p className="px-4 py-6 text-sm text-slate-400" role="status">Loading…</p> : !items.length ? <div className="px-4 py-8 text-center">
        <Mail className="mx-auto h-6 w-6 text-slate-500" />
        <p className="mt-2 text-sm font-medium text-slate-200">{tab === 'review' ? 'Nothing waiting for review' : tab === 'unmatched' ? 'Every mail was matched to a customer' : 'Nothing here'}</p>
        {tab === 'review' && !sync.connected && <p className="mt-1 text-xs text-slate-500">Click “Connect my mail”. After that it runs on its own; disconnect any time.</p>}
      </div> : <ul className="divide-y divide-slate-800">
        {items.map(item => {
          const [Icon, cls, label] = KIND[item.kind] || KIND.po;
          const link = recordLink(item);
          return <li key={item.id} className="flex flex-wrap items-start gap-3 px-4 py-3">
            <span className={`mt-0.5 inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${cls}`}><Icon className="h-3 w-3" />{label}</span>
            <div className="min-w-0 flex-1">
              <button type="button" disabled={mainFile(item) < 0} onClick={() => setPreview({ item, index: mainFile(item) })} className="text-left text-sm font-medium text-slate-100 enabled:hover:text-[#c2410c]">{item.title}</button>
              <p className="mt-0.5 text-xs leading-5 text-slate-400">{item.detail}</p>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 text-[11px] text-slate-500">
                <span>{day(item.mail_date)}</span><span>·</span><span className="truncate">{item.mail_from}</span><span>·</span><span className="max-w-[22rem] truncate">“{item.mail_subject}”</span>
                {item.filename && <><span>·</span><span className="truncate">{item.filename}</span></>}
                {!customerId && item.customer_name && <><span>·</span><span className="inline-flex items-center gap-1"><Building2 className="h-3 w-3" />{item.customer_name}</span></>}
                {item.reviewed_by && <><span>·</span><span>{item.status} by {item.reviewed_by}</span></>}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {fileButtons(item)}
              {item.web_link && <a className={btn} href={item.web_link} target="_blank" rel="noreferrer noopener" title="Open the mail in Outlook"><ExternalLink className="h-3 w-3" />Mail</a>}
              {link && item.status !== 'undone' && <Link className={btn} to={link} title="Open the record to check or correct it">Open &amp; edit</Link>}
              {canEdit && item.kind === 'invoice' && item.fields?.entry_id && ['review', 'approved'].includes(item.status) && <button type="button" className={btn} disabled={!!busy} onClick={() => rereadOne(item)} title="Read this bill's amount again from the saved file">{busy === item.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <ScanText className="h-3 w-3" />}Read amount again</button>}
              {actionButtons(item)}
              {canEdit && item.status === 'unmatched' && <><Assign item={item} customers={customers} onDone={() => { load(); onChanged?.(); }} /><button type="button" className={btn} disabled={!!busy} onClick={() => act(item.id, () => api.ignoreMailItem(item.id), 'Ignored')}><X className="h-3 w-3" />Ignore</button></>}
              {canEdit && item.status === 'ignored' && <Assign item={item} customers={customers} onDone={() => { load(); onChanged?.(); }} />}
            </div>
          </li>;
        })}
      </ul>}
    </>}
    {previewDialog}
  </section>;
}
