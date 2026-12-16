import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { BellRing, ChevronDown, ChevronRight, Mail, Plus, RefreshCw, Search, Send, X } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  getCostAlerts, refreshCostAlerts, saveCostAlertSettings, saveCostAlertSubscription, sendCostAlertTest,
} from '../api/client';
import { useAppStore } from '../store/useAppStore';
import CostAlertsDashboard from '../components/Cards/CostAlertsDashboard';
import { CostStrip } from '../components/Layout/CostNavigation';

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function money(amount, currency) {
  if (amount == null) return '—';
  const n = Number(amount).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency === 'INR' ? `₹${n}` : `${currency ? `${currency} ` : ''}${n}`;
}

function dayLabel(d) {
  if (d === 'L') return 'Last day';
  const n = Number(d);
  const suffix = n % 10 === 1 && n !== 11 ? 'st' : n % 10 === 2 && n !== 12 ? 'nd' : n % 10 === 3 && n !== 13 ? 'rd' : 'th';
  return `${n}${suffix}`;
}

function when(iso) {
  if (!iso) return 'never';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
}

/** A tiny bar chart of the last 14 days, with the limit as a line. */
function Spark({ recent, limit }) {
  if (!recent?.length) return <span className="text-xs text-slate-500">no data yet</span>;
  const top = Math.max(limit || 0, ...recent.map(r => r.amount)) || 1;
  return (
    <div className="relative flex h-8 w-36 items-end gap-[2px]" title="Last 14 days">
      {recent.map(r => (
        <div key={r.day} title={`${r.day}: ${r.amount.toLocaleString('en-IN')}`}
          className={`flex-1 rounded-sm ${limit && r.amount > limit ? 'bg-[#ea580c]' : 'bg-slate-600'}`}
          style={{ height: `${Math.max(4, (r.amount / top) * 100)}%` }} />
      ))}
      {limit ? <div className="pointer-events-none absolute inset-x-0 border-t border-dashed border-red-500" style={{ bottom: `${(limit / top) * 100}%` }} /> : null}
    </div>
  );
}

export default function CostAlerts() {
  const me = useAppStore(s => s.me);
  const canEdit = me?.can_administer !== false;
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [form, setForm] = useState(null);
  const [newMail, setNewMail] = useState('');
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState({});
  const [limits, setLimits] = useState({});

  const load = useCallback(async () => {
    try {
      const d = await getCostAlerts();
      setData(d);
      setForm(f => f || d.settings);
      setError('');
      return d;
    } catch (err) {
      setError(err.response?.data?.detail || err.message);
      return null;
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // While a refresh runs in the background, look again every 10 seconds.
  useEffect(() => {
    if (!data?.running) return undefined;
    const t = setTimeout(load, 10000);
    return () => clearTimeout(t);
  }, [data, load]);

  const save = async (patch) => {
    const next = { ...form, ...patch };
    setForm(next);
    setSaving(true);
    try {
      const saved = await saveCostAlertSettings(next);
      setForm(saved);
      toast.success('Alert setup saved');
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message);
    } finally {
      setSaving(false);
    }
  };

  const addMail = () => {
    const v = newMail.trim().toLowerCase();
    if (!EMAIL.test(v)) { toast.error('Enter a valid mail address'); return; }
    if (form.recipients.includes(v)) { setNewMail(''); return; }
    setNewMail('');
    save({ recipients: [...form.recipients, v] });
  };

  const refresh = async () => {
    try {
      await refreshCostAlerts();
      toast.success('Reading every tenant from Azure. This page updates when it is done.');
      setData(d => ({ ...d, running: true }));
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message);
    }
  };

  const test = async () => {
    try {
      await sendCostAlertTest();
      toast.success(`Test mail sent to ${form.recipients.join(', ')}`);
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message);
    }
  };

  const setSub = async (s, patch) => {
    try {
      await saveCostAlertSubscription(s.tenant_id, s.subscription_id, {
        enabled: patch.enabled ?? s.enabled,
        fixed_limit: 'fixed_limit' in patch ? patch.fixed_limit : s.fixed_limit,
      });
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || err.message);
    }
  };

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const out = {};
    for (const s of data?.subscriptions || []) {
      if (q && !`${s.tenant_name} ${s.subscription_name} ${s.subscription_id}`.toLowerCase().includes(q)) continue;
      (out[s.tenant_id] ||= { name: s.tenant_name, subs: [] }).subs.push(s);
    }
    return Object.entries(out);
  }, [data, query]);

  if (error && !data) {
    return <div className="mx-auto max-w-screen-2xl space-y-4 p-4 sm:p-6"><CostStrip /><p className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">{error}</p></div>;
  }
  if (!data || !form) return <div className="mx-auto max-w-screen-2xl space-y-4 p-4 sm:p-6"><CostStrip /><p className="text-sm text-slate-500">Loading…</p></div>;

  const subs = data.subscriptions;
  const over = subs.filter(s => s.latest_limit != null && s.latest_amount > s.latest_limit).length;
  const failed = subs.filter(s => s.error).length;
  const lastSync = subs.reduce((m, s) => (s.synced_at > m ? s.synced_at : m), '');

  return (
    <div className="mx-auto max-w-screen-2xl space-y-6 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-white"><BellRing className="h-6 w-6 text-[#ea580c]" /> Cost alerts</h1>
          <p className="mt-1 text-sm text-slate-400">
            Daily cost of every resource, for every tenant and subscription, read from Azure every {data.sync_minutes || 15} minutes and stored.
            A mail goes out when a day costs more than its usual level.
          </p>
        </div>
        {canEdit && (
          <button onClick={refresh} disabled={data.running}
            className="inline-flex items-center gap-2 rounded-xl bg-[#ea580c] px-3 py-2 text-sm font-semibold text-[#fff] hover:bg-[#c2410c] disabled:opacity-60">
            <RefreshCw className={`h-4 w-4 ${data.running ? 'animate-spin' : ''}`} />
            {data.running ? 'Reading Azure…' : 'Refresh now'}
          </button>
        )}
      </div>

      <p className="text-xs text-slate-500">
        {subs.length} subscriptions stored · last read {when(lastSync)}
        {over ? <> · <span className="font-semibold text-[#c2410c]">{over} over the limit on their latest day</span></> : null}
        {failed ? <> · <span className="text-red-500">{failed} could not be read</span></> : null}
      </p>

      <CostStrip />

      <CostAlertsDashboard data={data} />

      {/* Setup */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-white">Alert setup</h2>
          <label className="inline-flex items-center gap-2 text-sm text-slate-300">
            <input type="checkbox" checked={!!form.enabled} disabled={!canEdit || saving} onChange={e => save({ enabled: e.target.checked })} />
            Alerts on
          </label>
        </div>

        <div className="grid gap-5 lg:grid-cols-2">
          <div>
            <p className="mb-2 text-xs font-medium text-slate-400">Send alerts to</p>
            <div className="flex flex-wrap gap-2">
              {form.recipients.map(r => (
                <span key={r} className="inline-flex items-center gap-1 rounded-full bg-slate-800 px-2.5 py-1 text-xs text-slate-200">
                  <Mail className="h-3 w-3" /> {r}
                  {canEdit && (
                    <button aria-label={`Remove ${r}`} onClick={() => save({ recipients: form.recipients.filter(x => x !== r) })} className="text-slate-500 hover:text-red-500">
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </span>
              ))}
              {!form.recipients.length && <span className="text-xs text-slate-500">No one yet. Add at least one mail address.</span>}
            </div>
            {canEdit && (
              <div className="mt-3 flex gap-2">
                <input value={newMail} onChange={e => setNewMail(e.target.value)} onKeyDown={e => e.key === 'Enter' && addMail()}
                  placeholder="name@company.com" type="email"
                  className="min-w-0 flex-1 rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white placeholder-slate-600 focus:border-[#ea580c] focus:outline-none" />
                <button onClick={addMail} disabled={saving} className="inline-flex items-center gap-1 rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-300 hover:text-white">
                  <Plus className="h-4 w-4" /> Add
                </button>
                <button onClick={test} disabled={!form.recipients.length || !data.mail_ready} className="inline-flex items-center gap-1 rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-300 hover:text-white disabled:opacity-50">
                  <Send className="h-4 w-4" /> Test mail
                </button>
              </div>
            )}
            {!data.mail_ready && (
              <p className="mt-2 text-xs text-red-500">No ACS mail sender is connected for this workspace. Connect one in Azure Billing → Settings.</p>
            )}
          </div>

          <div>
            <p className="mb-2 text-xs font-medium text-slate-400">When to alert (day-wise, per subscription)</p>
            <div className="space-y-2 rounded-xl bg-slate-800 p-3 text-sm text-slate-300">
              <p className="flex flex-wrap items-center gap-1.5">
                <b>Normal day:</b> alert above the daily amount
                +<NumberBox key={`a${form.avg_pct}`} value={form.avg_pct} min={0} max={1000} disabled={!canEdit} onSave={v => save({ avg_pct: v })} />%
              </p>
              <p className="flex flex-wrap items-center gap-1.5">
                <b>Spike day:</b> a day of the month that spiked in the last 2 months, alert above that spike
                +<NumberBox key={`p${form.spike_pct}`} value={form.spike_pct} min={0} max={1000} disabled={!canEdit} onSave={v => save({ spike_pct: v })} />%
              </p>
              <p className="flex flex-wrap items-center gap-1.5">
                Daily amount = the usual day over the last
                <NumberBox key={`b${form.baseline_days}`} value={form.baseline_days} min={14} max={90} disabled={!canEdit} onSave={v => save({ baseline_days: v })} /> days
              </p>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={!!form.new_services} disabled={!canEdit || saving} onChange={e => save({ new_services: e.target.checked })} />
                Also mail when a new service or resource starts billing
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={!!form.changes} disabled={!canEdit || saving} onChange={e => save({ changes: e.target.checked })} />
                Also mail when a resource is created, changed or deleted (Azure Activity Log)
              </label>
              <p className="text-xs text-slate-500">
                Example: usual day ₹1,000 → alert above ₹1,250. If the 1st was ₹2,000 in the last 2 months, on the 1st alert above ₹2,200.
                You can set a fixed limit per subscription below. One mail per subscription per day.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Every tenant and subscription */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-white">Every tenant and subscription</h2>
          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-slate-500" />
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search"
              className="rounded-xl border border-slate-700 bg-slate-800 py-2 pl-8 pr-3 text-sm text-white placeholder-slate-600 focus:border-[#ea580c] focus:outline-none" />
          </div>
        </div>
        {!subs.length && (
          <p className="py-6 text-center text-sm text-slate-500">
            Nothing stored yet. Press <b>Refresh now</b> to read every connected tenant. The first read takes a few minutes.
          </p>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            {groups.length > 0 && (
              <thead>
                <tr className="border-b border-slate-800 text-left text-xs text-slate-500">
                  <th className="py-2 pr-2">Alert</th>
                  <th className="py-2 pr-2">Subscription</th>
                  <th className="py-2 pr-2 text-right">Daily amount<span className="block font-normal">alert above</span></th>
                  <th className="py-2 pr-2">Spike days<span className="block font-normal">day: spike → alert above</span></th>
                  <th className="py-2 pr-2 text-right">Today&apos;s limit</th>
                  <th className="py-2 pr-2 text-right">Latest day</th>
                  <th className="py-2 pr-2">Last 14 days</th>
                  <th className="py-2">Fixed limit</th>
                </tr>
              </thead>
            )}
            <tbody>
              {groups.map(([tid, g]) => (
                <Fragment key={tid}>
                  <tr className="bg-slate-800/60">
                    <td colSpan={8} className="px-2 py-1.5 text-xs font-semibold text-slate-300">
                      <button onClick={() => setOpen(o => ({ ...o, [tid]: !o[tid] }))} className="inline-flex items-center gap-1">
                        {open[tid] === false ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                        {g.name} <span className="font-normal text-slate-500">· {g.subs.length} subscriptions</span>
                      </button>
                    </td>
                  </tr>
                  {open[tid] !== false && g.subs.map(s => {
                    const r = s.rule;
                    const hot = s.latest_limit != null && s.latest_amount > s.latest_limit;
                    const key = `${s.tenant_id}/${s.subscription_id}`;
                    return (
                      <tr key={key} className="border-b border-slate-800/70 align-middle">
                        <td className="py-2 pr-2">
                          <input type="checkbox" aria-label="Alert on" checked={s.enabled} disabled={!canEdit} onChange={e => setSub(s, { enabled: e.target.checked })} />
                        </td>
                        <td className="py-2 pr-2">
                          <p className="text-white">{s.subscription_name}</p>
                          <p className="font-mono text-[11px] text-slate-500">{s.subscription_id}</p>
                          {s.billing && (s.billing.customer || s.billing.workload) && (
                            <p className="text-[11px] text-sky-700">Billing: {[s.billing.customer, s.billing.workload].filter(Boolean).join(' · ')}</p>
                          )}
                          {s.error && <p className="text-[11px] text-red-500">{s.error}</p>}
                          {s.changes_error && <p className="text-[11px] text-amber-600">Resource changes: {s.changes_error}</p>}
                        </td>
                        <td className="py-2 pr-2 text-right tabular-nums">
                          {r ? <>{money(r.normal, s.currency)}<span className="block text-[11px] text-[#c2410c]">alert &gt; {money(r.normal_limit, s.currency)}</span></> : <span className="text-xs text-slate-500">learning ({s.days_stored} of 14 days)</span>}
                        </td>
                        <td className="py-2 pr-2 text-xs">
                          {r?.spike_days?.length ? r.spike_days.map(sp => (
                            <span key={sp.day_of_month} className="mb-0.5 mr-1 inline-block rounded bg-amber-500/10 px-1.5 py-0.5 text-amber-700" title={`Spiked on ${sp.dates.join(', ')}`}>
                              {dayLabel(sp.day_of_month)}: {money(sp.amount, s.currency)} → {money(sp.limit, s.currency)}
                            </span>
                          )) : <span className="text-slate-500">{r ? 'none' : '—'}</span>}
                        </td>
                        <td className="py-2 pr-2 text-right tabular-nums font-medium" title={r ? (r.fixed ? 'Fixed limit' : r.spike_day ? 'Today is a spike day' : 'Normal day') : ''}>
                          {r ? <>{money(r.limit, s.currency)}<span className="block text-[11px] font-normal text-slate-500">{r.fixed ? 'fixed' : r.spike_day ? 'spike day' : 'normal day'}</span></> : '—'}
                        </td>
                        <td className={`py-2 pr-2 text-right tabular-nums ${hot ? 'font-semibold text-[#c2410c]' : ''}`}>
                          {s.latest_day ? <>{money(s.latest_amount, s.currency)}<br /><span className="text-[11px] font-normal text-slate-500">{s.latest_day}</span></> : '—'}
                        </td>
                        <td className="py-2 pr-2"><Spark recent={s.recent} limit={r?.normal_limit} /></td>
                        <td className="py-2">
                          <input type="number" min="0" placeholder="auto" disabled={!canEdit}
                            value={limits[key] ?? (s.fixed_limit ?? '')}
                            onChange={e => setLimits(l => ({ ...l, [key]: e.target.value }))}
                            onBlur={e => {
                              const v = e.target.value === '' ? null : Number(e.target.value);
                              if (v !== (s.fixed_limit ?? null)) setSub(s, { fixed_limit: v });
                            }}
                            className="w-24 rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-right text-sm text-white placeholder-slate-600" />
                        </td>
                      </tr>
                    );
                  })}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ResourceChanges changes={data.changes || []} />

      {/* New services */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <h2 className="mb-3 text-sm font-semibold text-white">New services started billing</h2>
        {!data.new_services?.length ? <p className="text-sm text-slate-500">None yet.</p> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="border-b border-slate-800 text-left text-xs text-slate-500"><th className="py-2 pr-2">First day</th><th className="py-2 pr-2">Tenant / subscription</th><th className="py-2 pr-2">Resource</th><th className="py-2 pr-2">Service</th><th className="py-2 pr-2 text-right">Cost that day</th><th className="py-2">Mail</th></tr></thead>
              <tbody>
                {data.new_services.map(n => (
                  <tr key={n.id} className="border-b border-slate-800/70">
                    <td className="py-1.5 pr-2">{n.day}</td>
                    <td className="py-1.5 pr-2 text-slate-300">{n.tenant_name} / {n.subscription_name}</td>
                    <td className="py-1.5 pr-2 text-white" title={n.resource_id}>{n.resource_id.split('/').pop()}</td>
                    <td className="py-1.5 pr-2 text-slate-400">{n.service}</td>
                    <td className="py-1.5 pr-2 text-right tabular-nums">{money(n.amount, n.currency)}</td>
                    <td className={`py-1.5 text-xs ${n.error ? 'text-red-500' : 'text-emerald-600'}`}>{n.error || (n.sent_to ? `Mailed to ${n.sent_to}` : '')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* History */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <h2 className="mb-3 text-sm font-semibold text-white">Alerts sent</h2>
        {!data.events.length && <p className="text-sm text-slate-500">No alerts yet.</p>}
        <div className="space-y-2">
          {data.events.map(ev => {
            const top = JSON.parse(ev.top || '[]');
            return (
              <details key={ev.id} className="rounded-xl border border-slate-800 bg-slate-800/40 px-3 py-2">
                <summary className="flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                  <span className="font-medium text-white">{ev.day}</span>
                  <span className="text-slate-300">{ev.tenant_name} / {ev.subscription_name}</span>
                  <span className="font-semibold text-[#c2410c]">{money(ev.amount, ev.currency)}</span>
                  <span className="text-xs text-slate-500">limit {money(ev.threshold, ev.currency)}</span>
                  <span className={`ml-auto text-xs ${ev.error ? 'text-red-500' : 'text-emerald-600'}`}>
                    {ev.error ? ev.error : `Mailed to ${ev.sent_to}`}
                  </span>
                </summary>
                {top.length > 0 && (
                  <table className="mt-2 w-full text-xs">
                    <thead><tr className="text-left text-slate-500"><th className="py-1">Resource</th><th>Service</th><th className="text-right">That day</th><th className="text-right">Usual / day</th></tr></thead>
                    <tbody>
                      {top.map(t => (
                        <tr key={t.resource_id} className="border-t border-slate-800">
                          <td className="py-1 text-slate-200" title={t.resource_id}>{t.resource}</td>
                          <td className="text-slate-400">{t.service}</td>
                          <td className="text-right tabular-nums">{money(t.amount, ev.currency)}</td>
                          <td className="text-right tabular-nums text-slate-400">{money(t.usual, ev.currency)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </details>
            );
          })}
        </div>
      </section>
    </div>
  );
}

function NumberBox({ value, min, max, disabled, onSave }) {
  // Keyed on the saved value by the parent row, so a fresh value resets it.
  const [v, setV] = useState(value);
  return (
    <input type="number" min={min} max={max} value={v} disabled={disabled}
      onChange={e => setV(e.target.value)}
      onBlur={() => { const n = Number(v); if (!Number.isNaN(n) && n !== Number(value)) onSave(n); }}
      className="w-16 rounded-md border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-right text-sm text-white" />
  );
}

const KIND_STYLE = {
  created: 'bg-emerald-500/15 text-emerald-600',
  changed: 'bg-sky-500/15 text-sky-600',
  deleted: 'bg-red-500/15 text-red-600',
};

/** Resources created, changed or deleted, from each subscription's Activity Log. */
function ResourceChanges({ changes }) {
  const [kind, setKind] = useState('all');
  const [sub, setSub] = useState('all');
  const subs = [...new Map(changes.map(c => [`${c.tenant_id}/${c.subscription_id}`, `${c.tenant_name} / ${c.subscription_name}`])).entries()];
  const shown = changes.filter(c => (kind === 'all' || c.kind === kind) && (sub === 'all' || `${c.tenant_id}/${c.subscription_id}` === sub));
  const count = k => changes.filter(c => c.kind === k).length;
  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 className="mr-auto text-sm font-semibold text-white">Resources created, changed or deleted</h2>
        {['all', 'created', 'changed', 'deleted'].map(k => (
          <button key={k} type="button" onClick={() => setKind(k)}
            className={`rounded-lg px-2.5 py-1 text-xs font-medium ${kind === k ? 'bg-[#ea580c] text-[#fff]' : 'border border-slate-700 text-slate-300 hover:bg-slate-800'}`}>
            {k === 'all' ? `All (${changes.length})` : `${k[0].toUpperCase()}${k.slice(1)} (${count(k)})`}
          </button>
        ))}
        {subs.length > 1 && (
          <select value={sub} onChange={e => setSub(e.target.value)} aria-label="Subscription"
            className="max-w-xs rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100">
            <option value="all">All subscriptions</option>
            {subs.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        )}
      </div>
      {!changes.length ? (
        <p className="text-sm text-slate-500">None yet. Changes are read from the Azure Activity Log on every run, starting from the first run.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="border-b border-slate-800 text-left text-xs text-slate-500"><th className="py-2 pr-2">When (UTC)</th><th className="py-2 pr-2">What</th><th className="py-2 pr-2">Resource</th><th className="py-2 pr-2">Tenant / subscription</th><th className="py-2 pr-2">By</th><th className="py-2">Mail</th></tr></thead>
            <tbody>
              {shown.map(c => (
                <tr key={c.id} className="border-b border-slate-800/70 align-top">
                  <td className="whitespace-nowrap py-1.5 pr-2 text-slate-300">{c.at.replace('T', ' ').slice(0, 16)}</td>
                  <td className="py-1.5 pr-2">
                    <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${KIND_STYLE[c.kind] || ''}`}>{c.kind}</span>
                    <span className="block text-[11px] text-slate-500">{c.summary}</span>
                  </td>
                  <td className="py-1.5 pr-2 text-white" title={c.resource_id}>{c.resource_id.split('/').pop()}<span className="block text-[11px] text-slate-500">{c.resource_group}</span></td>
                  <td className="py-1.5 pr-2 text-slate-300">{c.tenant_name} / {c.subscription_name}</td>
                  <td className="max-w-[14rem] truncate py-1.5 pr-2 text-slate-400" title={c.caller}>{c.caller}</td>
                  <td className={`py-1.5 text-xs ${c.error ? 'text-red-500' : 'text-emerald-600'}`}>{c.error || (c.sent_to ? `Mailed to ${c.sent_to}` : '')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
