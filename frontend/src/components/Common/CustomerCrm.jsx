import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { Briefcase, Building2, CheckCircle2, ExternalLink, Globe, Handshake, LifeBuoy, Link2, Link2Off, Loader2, Mail, MapPin, Phone, RefreshCw, Search, UserRound, Users } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';

/*
 * Customer profile → CRM. The Freshsales account linked to this billing
 * customer: company details, contacts, deals and Freshdesk tickets. Only
 * billing customers are looked up; linking fills empty profile fields and
 * lets the mail importer recognise every contact's mail.
 */

const btn = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 text-xs font-medium text-slate-300 hover:border-[#ea580c] hover:text-[#c2410c] disabled:opacity-50';
const primary = 'inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#ea580c] px-3 text-xs font-semibold text-white hover:bg-[#c2410c] disabled:opacity-50';
const card = 'overflow-hidden rounded-xl border border-slate-800 bg-slate-900';
const LABEL = { company: 'Company', phone: 'Phone', billing_address: 'Billing address', contact_email: 'Contact email', account_manager: 'Account manager' };
const money = v => (v == null || v === '' ? '—' : `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`);
const day = d => (d ? new Date(d.length === 10 ? `${d}T00:00:00` : d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');
const safeUrl = u => { try { const x = new URL(u.startsWith('http') ? u : `https://${u}`); return ['https:', 'http:'].includes(x.protocol) ? x.href : ''; } catch { return ''; } };

function Section({ icon: Icon, title, count, children, right }) {
  return <section className={card}>
    <header className="flex items-center gap-2 border-b border-slate-800 px-4 py-2.5"><Icon className="h-4 w-4 text-[#ea580c]" /><h3 className="text-sm font-semibold text-slate-100">{title}</h3>{count != null && <span className="text-xs text-slate-500">{count}</span>}<span className="ml-auto">{right}</span></header>
    {children}
  </section>;
}

function Empty({ text }) { return <p className="px-4 py-6 text-center text-xs text-slate-500">{text}</p>; }

function LinkPicker({ customer, candidates, canEdit, onLinked }) {
  const [q, setQ] = useState('');
  const [results, setResults] = useState(null);
  const [busy, setBusy] = useState('');
  const find = async e => { e.preventDefault(); if (q.trim().length < 2) return; setBusy('search'); try { setResults((await api.searchCrmAccounts(q.trim())).items); } catch (err) { toast.error(errorMessage(err)); } finally { setBusy(''); } };
  const link = async acc => {
    setBusy(acc.id);
    try {
      const r = await api.linkCustomerCrm(customer.id, acc.id);
      const filled = Object.keys(r.filled || {});
      toast.success(filled.length ? `Linked. Filled ${filled.map(f => LABEL[f]).join(', ')}.` : 'Linked to Freshsales');
      onLinked();
    } catch (err) { toast.error(errorMessage(err)); } finally { setBusy(''); }
  };
  const list = results ?? candidates;
  return <section className={`${card} p-5`}>
    <div className="flex items-start gap-3">
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Link2 className="h-4 w-4" /></span>
      <div><h3 className="text-sm font-semibold text-slate-100">Link {customer.name} to its Freshsales account</h3>
        <p className="mt-0.5 text-xs leading-5 text-slate-400">Shows contacts, deals and tickets here, fills empty customer details, and lets mail from any of its contacts be matched automatically. Only this customer is looked up.</p></div>
    </div>
    {canEdit && <form onSubmit={find} className="mt-4 flex gap-2"><div className="relative flex-1"><Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-slate-500" /><input value={q} onChange={e => setQ(e.target.value)} placeholder="Search Freshsales by name or domain" className="h-8 w-full rounded-lg border border-slate-700 bg-slate-950 pl-8 pr-2 text-sm text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]" /></div><button className={btn} disabled={busy === 'search'}>{busy === 'search' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}Search</button></form>}
    <p className="mt-4 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{results ? 'Search results' : 'Suggested matches'}</p>
    {!list?.length ? <p className="mt-2 text-xs text-slate-500">{results ? 'No accounts found.' : 'No likely match found. Search by company name or website domain.'}</p> : <ul className="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800">
      {list.map(acc => <li key={acc.id} className="flex items-center gap-3 px-3 py-2">
        <Building2 className="h-4 w-4 text-slate-500" />
        <div className="min-w-0 flex-1"><p className="truncate text-sm text-slate-100">{acc.name}</p>{acc.website && <p className="truncate text-xs text-slate-500">{acc.website}</p>}</div>
        {acc.score != null && <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${acc.score >= 95 ? 'bg-emerald-500/10 text-emerald-600' : 'bg-slate-800 text-slate-400'}`}>{acc.score}% match</span>}
        {canEdit && <button type="button" className={primary} disabled={!!busy} onClick={() => link(acc)}>{busy === acc.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Link2 className="h-3.5 w-3.5" />}Link</button>}
      </li>)}
    </ul>}
  </section>;
}

export default function CustomerCrm({ customer, canEdit, onCustomerChanged }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [picked, setPicked] = useState([]);

  const load = useCallback((refresh = false) => api.getCustomerCrm(customer.id, refresh).then(d => { setData(d); setError(''); setPicked(Object.keys(d.proposed || {})); }).catch(e => setError(errorMessage(e))), [customer.id]);
  useEffect(() => { load(); }, [load]);

  const act = async (key, fn, done) => { setBusy(key); try { await fn(); if (done) toast.success(done); await load(); onCustomerChanged?.(); } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); } };

  if (error) return <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-600">{error} <button type="button" className="ml-2 underline" onClick={() => load()}>Retry</button></div>;
  if (!data) return <p className="flex items-center gap-2 px-1 py-6 text-sm text-slate-400" role="status"><Loader2 className="h-4 w-4 animate-spin" />Loading CRM…</p>;
  if (!data.configured) return <section className={`${card} p-5 text-sm text-slate-400`}><p className="font-semibold text-slate-100">CRM is not connected yet</p><p className="mt-1">{data.message || 'The app needs read access to the Freshsales key in Key Vault. Ask your Azure admin to finish the CRM setup.'}</p></section>;
  if (!data.linked) return <LinkPicker customer={customer} candidates={data.candidates || []} canEdit={canEdit} onLinked={() => { load(); onCustomerChanged?.(); }} />;

  const a = data.account;
  const site = safeUrl(a.website || '');
  const proposed = data.proposed || {};
  const facts = [
    [Globe, site ? <a href={site} target="_blank" rel="noreferrer noopener" className="hover:text-[#c2410c]">{a.website}</a> : null],
    [Phone, a.phone], [MapPin, a.address], [UserRound, a.owner && `Owner: ${a.owner}`],
    [Users, a.employees && `${a.employees} employees`], [Briefcase, a.tier && `Tier: ${a.tier}`],
  ].filter(([, v]) => v);

  return <div className="space-y-4">
    <section className={card}>
      <div className="flex flex-wrap items-start gap-4 px-4 py-4">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-[#ffedd5] text-[#c2410c]"><Building2 className="h-5 w-5" /></span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h3 className="text-base font-semibold text-slate-100">{a.name}</h3><span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-600">Linked to Freshsales</span></div>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400">{facts.map(([Icon, v], i) => <span key={i} className="inline-flex items-center gap-1"><Icon className="h-3.5 w-3.5 text-slate-500" />{v}</span>)}</div>
          {data.domains?.length > 0 && <p className="mt-1.5 text-[11px] text-slate-500">Mail from {data.domains.join(', ')} is matched to this customer automatically.</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <a className={btn} href={a.url} target="_blank" rel="noreferrer noopener"><ExternalLink className="h-3.5 w-3.5" />Open in Freshsales</a>
          <button type="button" className={btn} disabled={!!busy} onClick={() => { setBusy('refresh'); load(true).finally(() => setBusy('')); }}>{busy === 'refresh' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}Refresh</button>
          {canEdit && <button type="button" className={btn} disabled={!!busy} onClick={() => window.confirm('Unlink this customer from Freshsales? Customer details already filled stay as they are.') && act('unlink', () => api.unlinkCustomerCrm(customer.id), 'Unlinked')}><Link2Off className="h-3.5 w-3.5" />Unlink</button>}
        </div>
      </div>
      <div className="grid grid-cols-2 border-t border-slate-800 sm:grid-cols-4">
        {[['Open deals', a.open_deals_count ?? 0, money(a.open_deals_amount)], ['Won deals', a.won_deals_count ?? 0, money(a.won_deals_amount)], ['Contacts', data.contacts.length, ''], ['Tickets', data.tickets_error ? '—' : data.tickets.length, data.tickets.filter(t => ['Open', 'Pending'].includes(t.status)).length ? `${data.tickets.filter(t => ['Open', 'Pending'].includes(t.status)).length} open` : '']].map(([l, v, sub]) =>
          <div key={l} className="border-slate-800 px-4 py-2.5 [&:not(:first-child)]:border-l"><p className="text-[11px] text-slate-500">{l}</p><p className="text-lg font-semibold tabular-nums text-slate-100">{v}</p>{sub && <p className="text-[11px] text-slate-500">{sub}</p>}</div>)}
      </div>
    </section>

    {canEdit && Object.keys(proposed).length > 0 && <section className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
      <p className="text-sm font-semibold text-slate-100">Freshsales has different details</p>
      <p className="mt-0.5 text-xs text-slate-400">Tick what to copy into this customer. Nothing changes until you click Update.</p>
      <div className="mt-3 space-y-1.5">{Object.entries(proposed).map(([f, v]) => <label key={f} className="flex items-start gap-2 text-xs">
        <input type="checkbox" className="mt-0.5 accent-[#ea580c]" checked={picked.includes(f)} onChange={e => setPicked(p => (e.target.checked ? [...p, f] : p.filter(x => x !== f)))} />
        <span className="w-28 shrink-0 font-medium text-slate-300">{LABEL[f]}</span><span className="text-slate-500 line-through">{v.current || 'empty'}</span><span className="text-slate-500">→</span><span className="text-slate-100">{v.crm}</span>
      </label>)}</div>
      <button type="button" className={`${primary} mt-3`} disabled={!picked.length || !!busy} onClick={() => act('apply', () => api.applyCustomerCrm(customer.id, picked), 'Customer details updated from Freshsales')}>{busy === 'apply' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}Update {picked.length} field{picked.length === 1 ? '' : 's'}</button>
    </section>}

    <div className="grid items-start gap-4 xl:grid-cols-2">
      <Section icon={Users} title="Contacts" count={data.contacts.length}>
        {!data.contacts.length ? <Empty text="No contacts on this Freshsales account." /> : <ul className="divide-y divide-slate-800">
          {data.contacts.map(c => <li key={c.id} className="flex items-start gap-3 px-4 py-2.5">
            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-800 text-xs font-semibold text-slate-300">{(c.name || c.email || '?').slice(0, 1).toUpperCase()}</span>
            <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium text-slate-100">{c.name || c.email}</p>{c.job_title && <p className="truncate text-xs text-slate-500">{c.job_title}</p>}
              <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-slate-400">{c.email && <a href={`mailto:${c.email}`} className="inline-flex items-center gap-1 hover:text-[#c2410c]"><Mail className="h-3 w-3" />{c.email}</a>}{c.phone && <a href={`tel:${c.phone.replace(/\s/g, '')}`} className="inline-flex items-center gap-1 hover:text-[#c2410c]"><Phone className="h-3 w-3" />{c.phone}</a>}</p></div>
            {c.last_contacted && <span className="shrink-0 text-[11px] text-slate-500">Last contact {day(c.last_contacted)}</span>}
          </li>)}
        </ul>}
      </Section>
      <Section icon={Handshake} title="Deals" count={data.deals.length}>
        {!data.deals.length ? <Empty text="No deals on this Freshsales account." /> : <table className="w-full text-left text-xs"><thead className="text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">Deal</th><th className="px-2 py-2 font-medium">Stage</th><th className="px-2 py-2 text-right font-medium">Amount</th><th className="px-4 py-2 text-right font-medium">Close</th></tr></thead>
          <tbody className="divide-y divide-slate-800">{data.deals.map(d => <tr key={d.id}>
            <td className="px-4 py-2"><a href={d.url} target="_blank" rel="noreferrer noopener" className="font-medium text-slate-100 hover:text-[#c2410c]">{d.name}</a>{d.owner && <p className="text-[11px] text-slate-500">{d.owner}</p>}</td>
            <td className="px-2 py-2"><span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${/won/.test(d.stage_type) || /won/i.test(d.stage) ? 'bg-emerald-500/10 text-emerald-600' : /lost/.test(d.stage_type) || /lost/i.test(d.stage) ? 'bg-rose-500/10 text-rose-600' : 'bg-sky-500/10 text-sky-600'}`}>{d.stage || '—'}</span></td>
            <td className="px-2 py-2 text-right tabular-nums text-slate-200">{money(d.amount)}</td>
            <td className="px-4 py-2 text-right text-slate-400">{day(d.expected_close)}</td>
          </tr>)}</tbody></table>}
      </Section>
    </div>

    <Section icon={LifeBuoy} title="Support tickets" count={data.tickets_error ? null : data.tickets.length}>
      {data.tickets_error ? <p className="px-4 py-4 text-xs text-amber-600">{data.tickets_error}</p> : !data.tickets.length ? <Empty text="No Freshdesk tickets for this customer." /> : <table className="w-full text-left text-xs"><thead className="text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="px-4 py-2 font-medium">Ticket</th><th className="px-2 py-2 font-medium">Status</th><th className="px-2 py-2 font-medium">Priority</th><th className="px-2 py-2 font-medium">Requester</th><th className="px-4 py-2 text-right font-medium">Created</th></tr></thead>
        <tbody className="divide-y divide-slate-800">{data.tickets.map(t => <tr key={t.id}>
          <td className="px-4 py-2"><a href={t.url} target="_blank" rel="noreferrer noopener" className="text-slate-100 hover:text-[#c2410c]">#{t.id} {t.subject}</a></td>
          <td className="px-2 py-2"><span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${['Open', 'Pending'].includes(t.status) ? 'bg-amber-500/10 text-amber-600' : 'bg-slate-800 text-slate-400'}`}>{t.status}</span></td>
          <td className="px-2 py-2 text-slate-400">{t.priority}</td><td className="px-2 py-2 text-slate-400">{t.requester}</td><td className="px-4 py-2 text-right text-slate-400">{day(t.created_at)}</td>
        </tr>)}</tbody></table>}
    </Section>
    <p className="text-[11px] text-slate-500">Read-only from Freshsales{data.tickets_error ? '' : ' and Freshdesk'} · fetched {day(data.fetched_at)} · only billing customers are looked up.</p>
  </div>;
}
