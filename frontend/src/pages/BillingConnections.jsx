import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { CheckCircle2, Database, FileSearch, Handshake, Inbox, Link2, LifeBuoy, Loader2, Lock, Mail, Plug, Share2, Trash2, Unlink } from 'lucide-react';
import { BillingPage, BillingSettingsTabs, billingInput } from '../components/billing-ui/workspace';
import * as api from '../api/client';
import { errorMessage } from '../utils/apiError';

/*
 * Each workspace connects its own storage, CRM, OCR, reminder mail and PO
 * library. Every connection is tested before it is saved; keys are stored
 * encrypted on the server and never shown again.
 */

const SECTIONS = [
  { key: 'storage', title: 'Storage (Azure Blob)', icon: Database, need: true,
    what: 'Bills, POs, BOQs, imported mail and the CRM copy are saved in your own storage account.',
    how: 'Azure portal → your storage account → Containers → (container) → Shared access tokens. Permissions: Read, Add, Create, Write, Delete, List. Set an expiry, generate, and paste the "Blob SAS URL".',
    fields: [['url', 'Container SAS URL', 'https://ACCOUNT.blob.core.windows.net/CONTAINER?sv=…&sig=…', true]],
    shown: v => `${v.account} / ${v.container}${v.expires ? ` · SAS expires ${v.expires.slice(0, 10)}` : ''}` },
  { key: 'freshsales', title: 'Freshsales (CRM)', icon: Handshake,
    what: 'Company details, contacts and deals of your billing customers.',
    how: 'Freshsales → profile picture → Settings → API Settings → copy "Your API key".',
    fields: [['domain', 'Freshsales domain', 'yourcompany.freshsales.io'], ['key', 'API key', '', true]],
    shown: v => v.domain },
  { key: 'freshdesk', title: 'Freshdesk (tickets)', icon: LifeBuoy,
    what: 'Support tickets and the ticket report.',
    how: 'Freshdesk → profile picture → Profile settings → View API key. Use an active, full-time agent with global ticket access.',
    fields: [['domain', 'Freshdesk domain', 'yourcompany.freshdesk.com'], ['key', 'API key', '', true]],
    shown: v => v.domain },
  { key: 'ocr', title: 'OCR (Azure Document Intelligence)', icon: FileSearch,
    what: 'Reads scanned bills and POs. Optional: without it you type the amounts.',
    how: 'Azure portal → your Document Intelligence resource → Keys and Endpoint.',
    fields: [['endpoint', 'Endpoint', 'https://NAME.cognitiveservices.azure.com/'], ['key', 'Key', '', true]],
    shown: v => v.endpoint },
  { key: 'mail', title: 'Reminder mail (Azure Communication Services)', icon: Mail,
    what: 'Sends payment reminders from your own address, only when you approve each one.',
    how: 'Azure portal → Communication Services → Keys → Connection string; sender is a verified address of your Email domain.',
    fields: [['connection_string', 'Connection string', 'endpoint=https://….communication.azure.com/;accesskey=…', true], ['sender', 'Sender address', 'billing@yourcompany.com']],
    shown: v => v.sender },
  { key: 'po_site', title: 'SharePoint PO library', icon: Share2,
    what: 'Browse your PO library when adding a PO. Access is always checked with your own Microsoft sign-in.',
    how: 'Copy the SharePoint site address from the browser.',
    fields: [['url', 'Site URL', 'https://yourcompany.sharepoint.com/sites/Finance']],
    shown: v => v.url },
];

function Badge({ source }) {
  if (source === 'own') return <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600"><CheckCircle2 className="h-3 w-3" />Connected</span>;
  if (source === 'shared') return <span className="rounded-full bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-600">Foetron shared setup</span>;
  return <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-400">Not connected</span>;
}

function Section({ s, state, canEdit, onSaved }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({});
  const [busy, setBusy] = useState('');
  const Icon = s.icon;
  const save = async () => {
    setBusy('save');
    try { onSaved(await api.saveConnection(s.key, form)); toast.success(`${s.title}: tested and saved`); setOpen(false); setForm({}); } catch (e) { toast.error(errorMessage(e), { duration: 8000 }); } finally { setBusy(''); }
  };
  const remove = async () => {
    if (!window.confirm(`Disconnect ${s.title}? Saved keys for it are deleted from this app. Files already in your storage stay there.`)) return;
    setBusy('remove');
    try { onSaved(await api.removeConnection(s.key)); toast.success('Disconnected'); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); }
  };
  return <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
    <div className="flex flex-wrap items-start gap-3">
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Icon className="h-4 w-4" /></span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-100">{s.title}<Badge source={state.source} />{s.need && state.source === 'none' && <span className="text-[11px] font-medium text-amber-600">Needed to save files</span>}</p>
        <p className="mt-0.5 text-xs text-slate-400">{s.what}</p>
        {state.source === 'own' && <p className="mt-1 truncate text-xs text-slate-300">{s.shown(state)}</p>}
      </div>
      {canEdit && <div className="flex gap-1.5">
        <button type="button" className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c]" onClick={() => setOpen(o => !o)}><Plug className="h-3 w-3" />{state.source === 'own' ? 'Change' : 'Connect'}</button>
        {state.source === 'own' && <button type="button" className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-rose-400 hover:text-rose-600" disabled={!!busy} onClick={remove}>{busy === 'remove' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}Disconnect</button>}
      </div>}
    </div>
    {open && <div className="mt-3 space-y-3 border-t border-slate-800 pt-3">
      <p className="text-xs leading-5 text-slate-400"><span className="font-medium text-slate-300">Where to find it: </span>{s.how}</p>
      {s.fields.map(([name, label, placeholder, secret]) => <label key={name} className="block text-xs font-medium text-slate-300">{label}
        <input className={billingInput} type={secret ? 'password' : 'text'} autoComplete="off" spellCheck={false} placeholder={placeholder} value={form[name] || ''} onChange={e => setForm(f => ({ ...f, [name]: e.target.value }))} />
      </label>)}
      <div className="flex items-center gap-2">
        <button type="button" className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-sm font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50" disabled={!!busy || s.fields.some(([n]) => !(form[n] || '').trim())} onClick={save}>{busy === 'save' ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}Test &amp; save</button>
        <p className="flex items-center gap-1 text-[11px] text-slate-500"><Lock className="h-3 w-3" />Saved encrypted, only for this workspace, never shown again.</p>
      </div>
    </div>}
  </div>;
}

function MailCard({ canEdit }) {
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState('');
  useEffect(() => { api.getMailStatus().then(setState).catch(() => setState({ connected: false })); }, []);
  const run = async (key, fn, done) => {
    setBusy(key);
    try { const s = await fn(); setState(s); toast.success(done(s)); } catch (e) { toast.error(errorMessage(e), { duration: 8000 }); } finally { setBusy(''); }
  };
  const connect = () => run('connect', api.connectMail, s => `Mail connected: ${s.mailbox}. New POs, BOQs, bills and approvals appear under Customers → Imported from mail.`);
  const disconnect = () => window.confirm(`Disconnect ${state.mailbox}? No more mail is read. Items already imported stay until you undo them.`)
    && run('disconnect', api.disconnectMail, () => 'Mail disconnected. No more mail will be read.');
  const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
  return <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
    <div className="flex flex-wrap items-start gap-3">
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Inbox className="h-4 w-4" /></span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-100">Mail import (Outlook)<Badge source={state?.connected ? 'own' : 'none'} /></p>
        <p className="mt-0.5 text-xs text-slate-400">Reads POs, BOQs, bills and approvals from one mailbox and queues them for your review. Only the connected mailbox is read, with its owner's own Microsoft sign-in.</p>
        {state?.connected && <p className="mt-1 truncate text-xs text-slate-300">{state.mailbox}{state.connected_by && ` · connected by ${state.connected_by}`}</p>}
      </div>
      {canEdit && state && <div className="flex gap-1.5">
        {state.connected
          ? <button type="button" className={btn} disabled={!!busy} onClick={disconnect}>{busy === 'disconnect' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Unlink className="h-3 w-3" />}Disconnect</button>
          : <button type="button" className={btn} disabled={!!busy} onClick={connect}>{busy === 'connect' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Link2 className="h-3 w-3" />}Connect my mail</button>}
      </div>}
    </div>
  </div>;
}

export default function BillingConnections() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { api.getConnections().then(setData).catch(e => setError(errorMessage(e))); }, []);
  return <BillingPage title="Settings" description="Your workspace's own connections. Nothing is shared with other workspaces: your files, CRM, tickets and mail stay in the accounts you connect here.">
    <BillingSettingsTabs />
    {error && <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>}
    {!data && !error && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
    {data && <>
      {data.unreadable && <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-700">Saved keys could not be read (the server key changed). Connect them again.</p>}
      <p className="text-xs text-slate-500">{data.home ? 'This is a Foetron workspace: anything you do not connect here uses Foetron\'s shared setup.' : 'Connect at least Storage before uploading files. Only workspace admins can change these.'}</p>
      <div className="grid gap-3 lg:grid-cols-2"><MailCard canEdit={data.can_edit} />{SECTIONS.map(s => <Section key={s.key} s={s} state={data[s.key] || { source: 'none' }} canEdit={data.can_edit} onSaved={v => setData(d => ({ ...d, ...v }))} />)}</div>
    </>}
  </BillingPage>;
}
