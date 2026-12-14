import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Archive, Building2, CheckCheck, CheckCircle2, ChevronDown, Download, ExternalLink, Link2, Unlink, FileCheck2, FileSpreadsheet, FileText, Inbox, Paperclip, ScanText, Loader2, Mail, Receipt, RefreshCw, Trash2, Undo2, UserPlus, X, Eye, MoreHorizontal } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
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
const FILED = ['approved', 'saved'];
const STATUS_TEXT = { review: ['To check', 'text-amber-600'], approved: ['Filed', 'text-emerald-600'], saved: ['Saved', 'text-emerald-600'], unmatched: ['Customer not found', 'text-rose-500'], undone: ['Rejected', 'text-slate-500'], ignored: ['Ignored', 'text-slate-500'] };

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
  // Where an approved file is filed: bills under Bills & uploads (never Monthly billing).
  const view = { invoice: 'bills', quote: 'quotes', po: 'services', boq: 'services', approval: 'services' }[item.kind] || 'timeline';
  return `/azure-billing?customer=${encodeURIComponent(item.customer_id)}&view=${view}${item.kind === 'invoice' ? '&review=1' : ''}`;
}


// What an imported file can be filed as, and where it then goes.
const FILE_AS = [['invoice', 'Bill → Bills'], ['po', 'PO → Services & POs'], ['boq', 'BOQ → Services & POs'], ['quote', 'Quotation → Quotations'], ['document', 'Other document → Files']];

/* Choose what the file is (and the customer), then Approve or Reject. */
function Decide({ item, customers, fixedCustomer = '', busy, onFile, onReject, onRemove }) {
  const [kind, setKind] = useState(FILE_AS.some(([k]) => k === item.kind) ? item.kind : 'document');
  const [customer, setCustomer] = useState(fixedCustomer || item.customer_id || '');
  const filed = ['approved', 'saved'].includes(item.status);
  const same = filed && kind === (item.kind || 'document') && customer === item.customer_id;
  const sel = 'h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
  return <span className="flex flex-wrap items-center gap-1.5">
    <select aria-label="File as" value={kind} onChange={e => setKind(e.target.value)} className={`${sel} w-44`}>{FILE_AS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select>
    {!fixedCustomer && <select aria-label="Customer" value={customer} onChange={e => setCustomer(e.target.value)} className={`${sel} w-40 ${customer ? '' : 'border-amber-500/60'}`}>
      <option value="">Choose customer…</option>
      {customers.filter(c => !c.archived || c.id === customer).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
    </select>}
    <button type="button" disabled={busy || !customer} title={same ? 'Approve it where it is' : filed ? 'Move it to the chosen type / customer' : undefined} onClick={() => onFile(kind, customer)} className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-xs font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50">{busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}{filed && !same ? 'Move' : 'Approve'}</button>
    {onReject && <button type="button" disabled={busy} onClick={onReject} className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-medium text-slate-300 hover:border-rose-400 hover:text-rose-500 disabled:opacity-50"><X className="h-3.5 w-3.5" />Reject</button>}
    {onRemove && <button type="button" disabled={busy} onClick={onRemove} aria-label="Remove" title="Remove: not needed, delete the saved file" className="grid h-8 w-8 place-items-center rounded-lg text-slate-500 hover:bg-slate-800 hover:text-rose-500 disabled:opacity-50"><Trash2 className="h-3.5 w-3.5" /></button>}
  </span>;
}

export default function MailInbox({ customerId = '', customers = [], canEdit = false, onChanged, autoRun = false, collapsible = false }) {
  const [data, setData] = useState(null);
  const [view, setView] = useState('inbox');
  const [closed, setClosed] = useState({});
  const [busy, setBusy] = useState('');
  const [changing, setChanging] = useState('');
  const [preview, setPreview] = useState(null);
  const [custTabPick, setCustTab] = useState('');
  // The main page remembers whether you left the inbox open, so it does not snap shut after an action or reload.
  const [open, setOpenRaw] = useState(() => !collapsible || localStorage.getItem('mailInboxOpen') === '1');
  const [menu, setMenu] = useState(false);
  const menuRef = useRef(null);
  const setOpen = next => setOpenRaw(cur => { const v = typeof next === 'function' ? next(cur) : next; if (collapsible) localStorage.setItem('mailInboxOpen', v ? '1' : '0'); if (!v) setMenu(false); return v; });
  useEffect(() => {
    if (!menu) return undefined;
    const away = e => { if (menuRef.current && !menuRef.current.contains(e.target)) setMenu(false); };
    const esc = e => { if (e.key === 'Escape') setMenu(false); };
    document.addEventListener('mousedown', away); document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [menu]);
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

  // The change shows at once (patch); the full list reloads in the background.
  const act = async (key, fn, done, patch) => {
    setBusy(key); setError('');
    try {
      const r = await fn();
      if (patch) setData(d => (d ? { ...d, items: d.items.map(i => (patch(i) || i)) } : d));
      if (done) toast.success(typeof done === 'function' ? done(r) : done);
      setBusy('');
      load(); onChanged?.();
    } catch (e) { const m = errorMessage(e); setError(m); toast.error(m, { duration: 8000 }); } finally { setBusy(''); }
  };
  const REREAD = { updated: 'suggestion refreshed', unchanged: 'already right', not_read: 'still not readable', kept: 'already checked, kept', no_file: 'file missing', failed: 'failed' };
  const rereadSummary = counts => Object.entries(counts).filter(([, n]) => n).map(([k, n]) => `${n} ${REREAD[k] || k}`).join(', ') || 'No imported bills to read';
  const rereadAll = () => window.confirm('Read imported bills again to refresh the suggested amounts? Nothing in Monthly billing or Bills & uploads changes; you enter amounts yourself.')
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
  const importNow = () => act('run', () => api.runMailImport(60), r => `Checked ${r.checked} mail${r.checked === 1 ? '' : 's'}: ${(r.approved || 0) + (r.saved || 0)} filed, ${r.review} to check, ${r.unmatched} need a customer.`);
  const connect = () => act('connect', async () => { const s = await api.connectMail(); toast.success(`Mail connected: ${s.mailbox}. Reading the last 60 days…`); return api.runMailImport(60); },
    r => `Checked ${r.checked} mail${r.checked === 1 ? '' : 's'}: ${(r.approved || 0) + (r.saved || 0)} filed, ${r.review} to check, ${r.unmatched} need a customer.`);
  const disconnect = () => window.confirm(`Disconnect ${data?.sync?.mailbox || 'mail'}? No more mail is read. Items already imported stay here until you undo them.`)
    && act('disconnect', api.disconnectMail, 'Mail disconnected. No more mail will be read.');

  const mainFile = item => (item.fields?.stored || []).findIndex(f => f.name !== 'message.eml');
  const reject = (item, after) => window.confirm(item.status === 'approved' ? 'Undo this approved item? The bill / PO / quotation it created is taken out again. Your own edits to existing records stay.' : 'Reject this item? Nothing is saved from it: the bill, PO or quotation it created is removed. The mail stays in Outlook.')
    && act(item.id, async () => { await api.undoMailItem(item.id); after?.(); }, item.status === 'approved' ? 'Undone' : 'Rejected: not saved');
  // Folders: Inbox -> Archive (kept, out of the way) -> Deleted (Undo or Delete forever).
  const ids = items => new Set(items.map(i => i.id));
  const moveTo = (items, folder, after) => { const pick = ids(items); return act(items.length === 1 ? items[0].id : `folder-${folder}`, async () => { await api.moveMailItems(items.map(i => i.id), folder); after?.(); },
    folder === 'archive' ? `${items.length} moved to Archive` : folder === 'deleted' ? `${items.length} moved to Deleted` : folder === 'restore' ? 'Restored' : 'Moved to Inbox',
    i => pick.has(i.id) && { ...i, folder: folder === 'restore' ? (i.folder_from || 'inbox') : folder, folder_from: folder === 'deleted' ? (i.folder || 'inbox') : '' }); };
  const removeItem = (item, after) => moveTo([item], 'deleted', after);
  const purge = item => window.confirm(`Are you sure? Delete ${item.filename || 'this mail'} forever?\n\nThe saved copy of the mail is deleted and cannot be brought back.${(item.created || []).length ? ' The bill / PO / quotation already filed from it stays where it is.' : ''}`)
    && act(item.id, () => api.purgeMailItem(item.id), 'Deleted forever');
  const restore = item => window.confirm(`Undo delete? ${item.filename || 'This mail'} goes back to ${item.folder_from === 'archive' ? 'Archive' : 'Inbox'}.`)
    && moveTo([item], 'restore');
  const where = { invoice: 'Bills & uploads (to check)', po: 'Services & POs', boq: 'Services & POs', quote: 'Quotations', document: 'the customer’s Timeline' };
  const fileItem = (item, kind, customer, after) => {
    const same = ['approved', 'saved'].includes(item.status) && kind === item.kind && customer === item.customer_id;
    const name = (customers.find(c => c.id === customer) || {}).name || item.customer_name || 'the customer';
    return act(item.id, async () => { await api.fileMailItem(item.id, kind, customer); after?.(); }, same ? `Approved: stays in ${name} → ${where[kind]}` : `Approved: filed in ${name} → ${where[kind]}. It is now under Archive.`,
      i => i.id === item.id && { ...i, kind, customer_id: customer, customer_name: name, status: kind === 'document' ? 'saved' : 'approved' });
  };
  // Reject: nothing is saved from it and it goes to Deleted (Undo there brings it back).
  const rejectNew = (item, after) => act(item.id, async () => {
    await (item.status === 'unmatched' ? api.ignoreMailItem(item.id) : api.undoMailItem(item.id));
    await api.moveMailItems([item.id], 'deleted');
    after?.();
  }, 'Rejected: nothing saved. It is in Deleted if you need it back.', i => i.id === item.id && { ...i, status: item.status === 'unmatched' ? 'ignored' : 'undone', folder: 'deleted', folder_from: 'inbox' });
  const decide = (item, after, fixed = '') => canEdit && <Decide key={item.id + item.kind + item.status + item.customer_id} item={item} customers={customers} fixedCustomer={fixed} busy={busy === item.id}
    onFile={(kind, customer) => fileItem(item, kind, customer, after)} onReject={['undone', 'ignored'].includes(item.status) ? null : () => rejectNew(item, after)} />;
  const DECIDE = ['review', 'unmatched', 'approved', 'saved', 'undone', 'ignored'];
  const approve = (item, after) => act(item.id, async () => { await api.approveMailItem(item.id); after?.(); }, item.kind === 'invoice' ? 'Approved: saved under Bills' : 'Approved');
  const actionButtons = (item, after) => canEdit && <>
    {item.status === 'review' && <button type="button" className={primary} disabled={!!busy} onClick={() => approve(item, after)}>{busy === item.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}Approve</button>}
    {['review', 'approved'].includes(item.status) && <button type="button" className={btn} disabled={!!busy} onClick={() => reject(item, after)}><Undo2 className="h-3 w-3" />{item.status === 'review' ? 'Reject' : 'Undo'}</button>}
    {!['removed'].includes(item.status) && <button type="button" className={`${btn} hover:!border-rose-400 hover:!text-rose-500`} disabled={!!busy} onClick={() => removeItem(item, after)} title="Move to Deleted"><Trash2 className="h-3 w-3" />Delete</button>}
  </>;
  const cleanEntries = () => act('clean', async () => {
    const { items: made } = await api.listMailMadeEntries();
    if (!made.length) { toast.success('Monthly billing has no entries made from mail'); return; }
    const names = [...new Set(made.map(e => e.customer_name || 'Unknown'))];
    if (!window.confirm(`Remove ${made.length} Monthly billing ${made.length === 1 ? 'entry' : 'entries'} that mail import made and nobody has edited?\n\nCustomers: ${names.join(', ')}\nMonths: ${[...new Set(made.map(e => e.period))].sort().join(', ')}\n\nThe bill files stay under Bills & uploads. This cannot be undone.`)) return;
    const r = await api.removeMailMadeEntries();
    toast.success(`Removed ${r.removed} ${r.removed === 1 ? 'entry' : 'entries'} made from mail`);
  });
  const setAuto = on => act('auto', () => api.setMailAutoApprove(on), on ? 'Sure matches are now filed automatically' : 'Everything now waits for your review');
  const counts = data?.counts || {};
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
        actions={(item.folder || 'inbox') === 'deleted' ? null : DECIDE.includes(item.status) ? <>{link && <Link className={btn} to={link} onClick={close}>Open</Link>}{decide(item, close, customerId)}</> : <>{link && <Link className={btn} to={link} onClick={close}>Open &amp; edit</Link>}{actionButtons(item, close)}</>}>
        <div className="mb-3 rounded-lg bg-slate-950/40 px-3 py-2 text-xs text-slate-400">
          <p className="font-medium text-slate-200">{item.title}</p>
          <p className="mt-0.5">{item.detail}</p>
          <p className="mt-1 text-[11px] text-slate-500">From {item.mail_from} · {day(item.mail_date)} · “{item.mail_subject}”</p>
          {DECIDE.includes(item.status) && <p className="mt-1.5 text-[11px] text-sky-600">Choose what this is, then Approve: a bill goes to Bills, a PO to Services &amp; POs, a quotation to Quotations. Reject and nothing is saved.</p>}
        </div>
      </FilePreviewDialog>;
  })();

  // Inside a customer: just this customer's mailed files, one line each. Connecting
  // mail, auto-filing and reading amounts again live on the main Billing page.
  if (customerId) {
    const live = (data?.items || []).filter(i => !['undone', 'ignored', 'skipped', 'removed'].includes(i.status) && (i.folder || 'inbox') !== 'deleted');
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
              {FILED.includes(item.status) && changing !== item.id ? <>
                {recordLink(item) && <Link className={btn} to={recordLink(item)}><ExternalLink className="h-3 w-3" />Open</Link>}
                {canEdit && <button type="button" className={`${btn} ml-1`} disabled={!!busy} onClick={() => setChanging(item.id)}>Change</button>}
              </> : DECIDE.includes(item.status) ? decide(item, () => setChanging(''), customerId) : <>
              {canEdit && ['review', 'approved'].includes(item.status) && <button type="button" aria-label={item.status === 'review' ? 'Reject' : 'Undo'} title={item.status === 'review' ? 'Reject' : 'Undo'} className={icon} disabled={!!busy} onClick={() => reject(item)}><Undo2 className="h-4 w-4" /></button>}
              {canEdit && <button type="button" aria-label="Delete" title="Move to Deleted" className={`${icon} hover:text-rose-500`} disabled={!!busy} onClick={() => removeItem(item)}><Trash2 className="h-4 w-4" /></button>}
              </>}
            </span>
          </li>;
        })}</ul>}
      {previewDialog}
    </section>;
  }

  // Main Billing page: Inbox (grouped by company), Archive and Deleted.
  const all = data?.items || [];
  // Approved / filed items never stay in the Inbox: they are under Archive.
  const folderOf = i => ((i.folder || 'inbox') === 'inbox' && FILED.includes(i.status) ? 'archive' : i.folder || 'inbox');
  const inFolder = f => all.filter(i => folderOf(i) === f);
  const inbox = inFolder('inbox');
  const archived = inFolder('archive');
  const trash = inFolder('deleted');
  const newItems = inbox.filter(i => ['review', 'unmatched'].includes(i.status));
  const isNew = i => ['review', 'unmatched'].includes(i.status);
  const rows = view === 'archive' ? archived : view === 'deleted' ? trash : inbox;
  const groups = Object.values(rows.reduce((g, i) => {
    const key = i.customer_id || '~none';
    (g[key] ||= { key, name: i.customer_name || 'Customer not found', items: [] }).items.push(i);
    return g;
  }, {})).sort((x, y) => (x.key === '~none') - (y.key === '~none') || x.name.localeCompare(y.name));
  const iconBtn = 'grid h-8 w-8 place-items-center rounded-lg text-slate-500 hover:bg-slate-800 disabled:opacity-40';
  const row = item => {
    const [Icon, cls, label] = KIND[item.kind] || KIND.document;
    const [st, stCls] = STATUS_TEXT[item.status] || [item.status, 'text-slate-500'];
    const file = mainFile(item);
    const link = recordLink(item);
    return <li key={item.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5 pl-11 pr-4">
      <span className={`inline-flex w-24 shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${cls}`}><Icon className="h-3 w-3" />{label}</span>
      <div className="min-w-[12rem] flex-1">
        <button type="button" disabled={file < 0} onClick={() => setPreview({ item, index: file })} className="block max-w-full truncate text-left text-sm font-medium text-slate-100 enabled:hover:text-[#c2410c]">{item.filename || item.title}</button>
        <p className="truncate text-[11px] text-slate-500"><span className={`font-medium ${stCls}`}>{st}</span> · {item.mail_from} · {day(item.mail_date)} · “{item.mail_subject}”</p>
      </div>
      <span className="flex flex-wrap items-center gap-1.5">
        {view === 'deleted' ? canEdit && <>
          <button type="button" className={btn} disabled={!!busy} onClick={() => restore(item)}>{busy === item.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Undo2 className="h-3 w-3" />}Undo</button>
          <button type="button" className="inline-flex h-7 items-center gap-1 rounded-md bg-rose-600 px-2.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50" disabled={!!busy} onClick={() => purge(item)}><Trash2 className="h-3 w-3" />Delete forever</button>
        </> : <>
          {FILED.includes(item.status) && changing !== item.id ? <>
            <span className="text-[11px] text-emerald-600">Filed → {where[item.kind] || 'Files'}</span>
            {link && <Link className={btn} to={link}><ExternalLink className="h-3 w-3" />Open</Link>}
            {canEdit && <button type="button" className={btn} disabled={!!busy} onClick={() => setChanging(item.id)} title="File it as another type or for another customer">Change</button>}
          </> : decide(item, () => setChanging(''))}
          {canEdit && !FILED.includes(item.status) && (view === 'archive'
            ? <button type="button" aria-label="Move to Inbox" title="Move back to Inbox" className={`${iconBtn} hover:text-[#c2410c]`} disabled={!!busy} onClick={() => moveTo([item], 'inbox')}><Inbox className="h-4 w-4" /></button>
            : <button type="button" aria-label="Archive" title="Archive: keep it, out of the inbox" className={`${iconBtn} hover:text-[#c2410c]`} disabled={!!busy} onClick={() => moveTo([item], 'archive')}><Archive className="h-4 w-4" /></button>)}
          {canEdit && <button type="button" aria-label="Delete" title="Move to Deleted" className={`${iconBtn} hover:text-rose-500`} disabled={!!busy} onClick={() => removeItem(item)}><Trash2 className="h-4 w-4" /></button>}
        </>}
      </span>
    </li>;
  };
  return <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
    <header className="flex flex-wrap items-center gap-3 px-4 py-3">
      <button type="button" disabled={!collapsible} onClick={() => setOpen(v => !v)} className="flex min-w-0 flex-1 items-center gap-3 text-left">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Inbox className="h-4 w-4" /></span>
        <span className="min-w-0">
          <span className="flex items-center gap-2 text-sm font-semibold text-slate-100">Mail inbox{newItems.length > 0 && <span className="rounded-full bg-[#ea580c] px-2 py-0.5 text-[11px] font-semibold text-white">{newItems.length} new</span>}</span>
          <span className="block truncate text-xs text-slate-500">{sync.connected ? `${sync.mailbox} · checked ${ago(sync.last_run)}` : data ? 'Mail is not connected' : 'Loading…'}</span>
        </span>
        {collapsible && <ChevronDown className={`ml-auto h-4 w-4 text-slate-500 transition ${open ? 'rotate-180' : ''}`} />}
      </button>
      {canEdit && data && <div className="flex items-center gap-1.5">
        {sync.connected
          ? <button type="button" className={btn} disabled={!!busy} onClick={importNow}>{busy === 'run' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}{busy === 'run' ? 'Checking…' : 'Check mail'}</button>
          : <button type="button" className={primary} disabled={!!busy} onClick={connect}>{busy === 'connect' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Link2 className="h-3.5 w-3.5" />}Connect my mail</button>}
        <div ref={menuRef} className="relative">
          <button type="button" aria-label="More mail options" aria-expanded={menu} onClick={() => setMenu(v => !v)} className={`grid h-7 w-7 place-items-center rounded-md hover:bg-slate-800 hover:text-slate-100 ${menu ? 'bg-slate-800 text-slate-100' : 'text-slate-400'}`}><MoreHorizontal className="h-4 w-4" /></button>
          {menu && <div onClick={e => { if (e.target.closest('button')) setMenu(false); }} className="absolute right-0 z-20 mt-1 w-72 space-y-1 rounded-lg border border-slate-700 bg-slate-900 p-2 text-xs shadow-xl">
            <label className="flex items-start gap-2 rounded px-2 py-1.5 text-slate-300 hover:bg-slate-800"><input type="checkbox" className="mt-0.5 accent-[#ea580c]" checked={sync.auto_approve !== false} disabled={!!busy} onChange={e => setAuto(e.target.checked)} /><span>File automatically when the customer is certain<span className="block text-[11px] text-slate-500">Off: every new file waits here for you.</span></span></label>
            {(counts.review || counts.approved) > 0 && <button type="button" className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-slate-300 hover:bg-slate-800" disabled={!!busy} onClick={rereadAll}><ScanText className="h-3.5 w-3.5" />Refresh suggested amounts</button>}
            <button type="button" className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-slate-300 hover:bg-slate-800" disabled={!!busy} onClick={cleanEntries}><Trash2 className="h-3.5 w-3.5" />Remove Monthly billing entries made from mail</button>
            {sync.connected && <button type="button" className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-rose-500 hover:bg-slate-800" disabled={!!busy} onClick={disconnect}><Unlink className="h-3.5 w-3.5" />Disconnect mail</button>}
          </div>}
        </div>
      </div>}
    </header>
    {open && <>
      {error && <p role="alert" className="mx-4 mb-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600">{error}</p>}
      <nav className="flex flex-wrap items-center gap-1 border-y border-slate-800 bg-slate-950/40 px-3 py-1.5" role="tablist">
        {[['inbox', 'Inbox', inbox.length, Inbox], ['archive', 'Archive', archived.length, Archive], ['deleted', 'Deleted', trash.length, Trash2]].map(([k, label, n, Icon]) => <button key={k} role="tab" type="button" aria-selected={view === k} onClick={() => setView(k)} className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ${view === k ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'}`}><Icon className="h-3.5 w-3.5" />{label} <span className="tabular-nums opacity-70">{n}</span></button>)}
        {view === 'inbox' && <span className="ml-auto text-[11px] text-slate-500">Approve files it and moves it to Archive. Reject moves it to Deleted.</span>}
        {view === 'archive' && <span className="ml-auto text-[11px] text-slate-500">Approved files and anything you archived.</span>}
        {view === 'deleted' && <span className="ml-auto text-[11px] text-slate-500">Undo puts it back. Delete forever cannot be undone.</span>}
      </nav>
      {!data ? <p className="px-4 py-6 text-sm text-slate-400" role="status">Loading…</p> : !rows.length ? <div className="px-4 py-8 text-center">
        <CheckCheck className="mx-auto h-6 w-6 text-emerald-500" />
        <p className="mt-2 text-sm font-medium text-slate-200">{view === 'inbox' ? 'Inbox is clean' : view === 'archive' ? 'Nothing archived' : 'Deleted is empty'}</p>
        {view === 'inbox' && <p className="mt-1 text-xs text-slate-500">New files from mail appear here, grouped by company.</p>}
      </div> : <div className="divide-y divide-slate-800">{groups.map(g => {
        const shut = closed[`${view}:${g.key}`];
        return <section key={g.key}>
          <div className="flex items-center gap-2 bg-slate-950/30 px-4 py-2">
            <button type="button" onClick={() => setClosed(c => ({ ...c, [`${view}:${g.key}`]: !shut }))} aria-expanded={!shut} className="flex min-w-0 flex-1 items-center gap-2 text-left">
              <ChevronDown className={`h-4 w-4 shrink-0 text-slate-500 transition ${shut ? '-rotate-90' : ''}`} />
              <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-md text-[11px] font-bold ${g.key === '~none' ? 'bg-amber-500/15 text-amber-600' : 'bg-[#ffedd5] text-[#c2410c]'}`}>{g.key === '~none' ? '?' : g.name.slice(0, 1).toUpperCase()}</span>
              <span className={`truncate text-sm font-semibold ${g.key === '~none' ? 'text-amber-600' : 'text-slate-100'}`}>{g.name}</span>
              <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] tabular-nums text-slate-400">{g.items.length}</span>
              {g.items.some(isNew) && <span className="rounded-full bg-[#ea580c] px-1.5 py-0.5 text-[10px] font-semibold text-white">{g.items.filter(isNew).length} new</span>}
            </button>
            {canEdit && view === 'inbox' && <button type="button" className={btn} disabled={!!busy} onClick={() => window.confirm(`Archive all ${g.items.length} mail file${g.items.length === 1 ? '' : 's'} from ${g.name}? They stay in Archive and nothing filed changes.`) && moveTo(g.items, 'archive')}><Archive className="h-3 w-3" />Archive all</button>}
            {canEdit && view === 'archive' && g.items.some(i => !FILED.includes(i.status)) && <button type="button" className={btn} disabled={!!busy} onClick={() => moveTo(g.items.filter(i => !FILED.includes(i.status)), 'inbox')}><Inbox className="h-3 w-3" />All to Inbox</button>}
          </div>
          {!shut && <ul className="divide-y divide-slate-800/60">{g.items.slice(0, 200).map(row)}</ul>}
        </section>;
      })}</div>}
    </>}
    {previewDialog}
  </section>;
}
