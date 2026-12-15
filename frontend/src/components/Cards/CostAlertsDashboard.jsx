import { useMemo, useState } from 'react';
import { Activity, BellRing, CalendarClock, Gauge, Layers, Sparkles } from 'lucide-react';
import {
  Bar, CartesianGrid, Cell, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import HeroCard from './HeroCard';

const axis = { fill: 'var(--color-slate-400)', fontSize: 12 };

function money(amount, currency, compact = false) {
  if (amount == null) return '—';
  const opts = compact
    ? { notation: 'compact', maximumFractionDigits: 1 }
    : { minimumFractionDigits: 0, maximumFractionDigits: 0 };
  const n = Number(amount).toLocaleString('en-IN', opts);
  return currency === 'INR' ? `₹${n}` : `${currency ? `${currency} ` : ''}${n}`;
}

function shortDay(day) {
  const d = new Date(`${day}T00:00:00`);
  return Number.isNaN(d.getTime()) ? day : d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
}

function Card({ title, description, icon: Icon, actions, children }) {
  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-base font-semibold text-slate-100">
            {Icon && <Icon className="h-4 w-4 text-[#ea580c]" aria-hidden="true" />}
            {title}
          </h2>
          {description && <p className="mt-1 text-sm text-slate-400">{description}</p>}
        </div>
        {actions}
      </div>
      <div className="mt-5">{children}</div>
    </section>
  );
}

function ChartTip({ active, payload, currency }) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  const over = p.limit != null && p.amount > p.limit;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-100">{p.day}</p>
      <p className="text-slate-300">Spend: <b>{money(p.amount, currency)}</b></p>
      {p.limit != null && <p className="text-slate-400">Alert above: {money(p.limit, currency)}{p.spike ? ' (spike day)' : ''}</p>}
      {over && <p className="font-semibold text-[#c2410c]">Over the limit by {money(p.amount - p.limit, currency)}</p>}
      {p.alert && <p className="text-[#c2410c]">Alert sent</p>}
    </div>
  );
}

/** Next date in the coming `days` days that falls on a given day of month ('L' = last day). */
function nextOccurrence(dom, from, days = 14) {
  for (let i = 0; i <= days; i += 1) {
    const d = new Date(from);
    d.setDate(d.getDate() + i);
    const next = new Date(d);
    next.setDate(d.getDate() + 1);
    const isLast = next.getMonth() !== d.getMonth();
    if (dom === 'L' ? isLast : d.getDate() === Number(dom)) return d;
  }
  return null;
}

/**
 * The top of the Cost alerts page, laid out like the Cost dashboard: four tiles,
 * daily spend against the alert limit, the subscriptions closest to their limit
 * and the spike days coming up. Everything comes from stored data.
 */
export default function CostAlertsDashboard({ data }) {
  const subs = useMemo(() => data.subscriptions || [], [data.subscriptions]);
  const [scope, setScope] = useState('all');

  // The currency most subscriptions report in; others are not added to it.
  const currency = useMemo(() => {
    const count = {};
    for (const s of subs) if (s.currency) count[s.currency] = (count[s.currency] || 0) + 1;
    return Object.entries(count).sort((a, b) => b[1] - a[1])[0]?.[0] || 'INR';
  }, [subs]);

  const inScope = useMemo(
    () => subs.filter(s => (scope === 'all' ? (s.currency || currency) === currency : `${s.tenant_id}/${s.subscription_id}` === scope)),
    [subs, scope, currency],
  );
  const scopeCurrency = scope === 'all' ? currency : (inScope[0]?.currency || currency);

  const series = useMemo(() => {
    const byDay = {};
    for (const s of inScope) {
      for (const h of s.history || []) {
        const row = (byDay[h.day] ||= { day: h.day, amount: 0, limit: 0, limited: 0, count: 0, alert: false, spike: false });
        row.amount += h.amount;
        row.count += 1;
        if (h.limit != null) { row.limit += h.limit; row.limited += 1; }
        row.alert ||= h.alert;
        row.spike ||= h.spike_day;
      }
    }
    return Object.values(byDay)
      .sort((a, b) => a.day.localeCompare(b.day))
      .map(r => ({ ...r, limit: r.limited ? r.limit : null, label: shortDay(r.day) }));
  }, [inScope]);

  const today = new Date();
  const weekAgo = new Date(today);
  weekAgo.setDate(today.getDate() - 7);
  const since = weekAgo.toISOString().slice(0, 10);
  const alerts7 = (data.events || []).filter(e => e.day >= since);
  const fresh7 = (data.new_services || []).filter(n => n.day >= since);
  const latest = series[series.length - 1];
  const prev = series[series.length - 2];
  const change = latest && prev && prev.amount > 0 ? ((latest.amount - prev.amount) / prev.amount) * 100 : null;
  const tenants = new Set(subs.map(s => s.tenant_id)).size;
  const learning = subs.filter(s => !s.rule).length;
  const failing = subs.filter(s => s.error).length;

  const closest = subs
    .filter(s => s.latest_limit)
    .map(s => ({ ...s, pct: (s.latest_amount / s.latest_limit) * 100 }))
    .sort((a, b) => b.pct - a.pct)
    .slice(0, 6);

  const upcoming = [];
  for (const s of subs) {
    for (const sp of s.rule?.spike_days || []) {
      const d = nextOccurrence(sp.day_of_month, today);
      if (d) upcoming.push({ key: `${s.subscription_id}-${sp.day_of_month}`, date: d, sub: s, sp });
    }
  }
  upcoming.sort((a, b) => a.date - b.date);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <HeroCard
          title="Latest day"
          subtitle={latest ? `${shortDay(latest.day)} · ${scope === 'all' ? 'all subscriptions' : inScope[0]?.subscription_name}` : 'Nothing stored yet'}
          icon={Activity}
          accent={latest?.limit != null && latest.amount > latest.limit ? 'rose' : 'amber'}
          value={latest ? money(latest.amount, scopeCurrency, true) : '—'}
          exact={latest ? money(latest.amount, scopeCurrency) : undefined}
          amount={latest?.limit != null ? `limit ${money(latest.limit, scopeCurrency, true)}` : undefined}
          momChange={change}
          footnote="vs the day before"
          sharePct={latest?.limit ? (latest.amount / latest.limit) * 100 : undefined}
        />
        <HeroCard
          title="Cost alerts"
          subtitle="Last 7 days"
          icon={BellRing}
          accent={alerts7.length ? 'rose' : 'emerald'}
          value={String(alerts7.length)}
          unit={alerts7.length === 1 ? 'alert' : 'alerts'}
          footnote={alerts7[0] ? `Latest: ${alerts7[0].subscription_name}, ${shortDay(alerts7[0].day)}` : 'No day went over its limit'}
        />
        <HeroCard
          title="New services"
          subtitle="Started billing in the last 7 days"
          icon={Sparkles}
          accent={fresh7.length ? 'violet' : 'slate'}
          value={String(fresh7.length)}
          unit={fresh7.length === 1 ? 'service' : 'services'}
          footnote={fresh7[0] ? `${fresh7[0].resource_id.split('/').pop()} (${fresh7[0].service})` : 'Nothing new'}
        />
        <HeroCard
          title="Tracked"
          subtitle={`${tenants} tenant${tenants === 1 ? '' : 's'}`}
          icon={Layers}
          accent={failing ? 'amber' : 'blue'}
          value={String(subs.length)}
          unit="subscriptions"
          footnote={[learning ? `${learning} learning` : '', failing ? `${failing} not read` : ''].filter(Boolean).join(' · ') || 'All have limits'}
        />
      </div>

      <Card
        title="Daily spend against the alert limit"
        description="Bars are each day's cost; the dashed line is that day's alert limit. Orange bars went over it."
        icon={Gauge}
        actions={(
          <select value={scope} onChange={e => setScope(e.target.value)} aria-label="Subscription"
            className="max-w-xs rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm text-slate-100">
            <option value="all">All subscriptions ({currency})</option>
            {subs.map(s => <option key={`${s.tenant_id}/${s.subscription_id}`} value={`${s.tenant_id}/${s.subscription_id}`}>{s.tenant_name} / {s.subscription_name}</option>)}
          </select>
        )}
      >
        {!series.length ? (
          <div className="flex h-72 items-center justify-center text-sm text-slate-400">No daily cost stored yet. Press Refresh now.</div>
        ) : (
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={series} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--color-slate-800)" vertical={false} />
                <XAxis dataKey="label" tick={axis} axisLine={false} tickLine={false} minTickGap={16} />
                <YAxis tickFormatter={v => money(v, scopeCurrency, true)} tick={axis} axisLine={false} tickLine={false} width={64} />
                <Tooltip content={<ChartTip currency={scopeCurrency} />} cursor={{ fill: 'rgba(234,88,12,0.06)' }} />
                <Bar dataKey="amount" radius={[3, 3, 0, 0]} maxBarSize={18}>
                  {series.map(r => <Cell key={r.day} fill={r.limit != null && r.amount > r.limit ? '#ea580c' : '#94a3b8'} />)}
                </Bar>
                <Line type="stepAfter" dataKey="limit" stroke="#dc2626" strokeDasharray="5 4" strokeWidth={1.5} dot={false} connectNulls />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="Closest to the limit" description="Each subscription's latest day as a share of its limit." icon={Gauge}>
          {!closest.length ? <p className="text-sm text-slate-400">No limits yet. A subscription needs 14 days of data.</p> : (
            <ul className="space-y-3">
              {closest.map(s => (
                <li key={`${s.tenant_id}/${s.subscription_id}`}>
                  <div className="flex items-baseline justify-between gap-2 text-sm">
                    <span className="truncate text-slate-200">{s.subscription_name} <span className="text-xs text-slate-500">· {s.tenant_name}</span></span>
                    <span className="shrink-0 tabular-nums text-slate-300">{money(s.latest_amount, s.currency)} / {money(s.latest_limit, s.currency)}</span>
                  </div>
                  <div className="mt-1 h-2 overflow-hidden rounded-full bg-slate-800">
                    <div className={`h-full rounded-full ${s.pct > 100 ? 'bg-[#ea580c]' : s.pct > 85 ? 'bg-amber-500' : 'bg-emerald-500'}`} style={{ width: `${Math.min(100, s.pct)}%` }} />
                  </div>
                  <p className="mt-0.5 text-[11px] text-slate-500">{s.pct.toFixed(0)}% of limit on {shortDay(s.latest_day)}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Spike days coming up" description="Days of the month that spiked in the last 2 months, in the next 14 days, with their own limit." icon={CalendarClock}>
          {!upcoming.length ? <p className="text-sm text-slate-400">No spike days in the next 14 days.</p> : (
            <ul className="divide-y divide-slate-800">
              {upcoming.slice(0, 8).map(u => (
                <li key={u.key} className="flex items-center justify-between gap-3 py-2 text-sm">
                  <span className="w-20 shrink-0 font-medium text-slate-100">{u.date.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</span>
                  <span className="min-w-0 flex-1 truncate text-slate-300">{u.sub.subscription_name} <span className="text-xs text-slate-500">· {u.sub.tenant_name}</span></span>
                  <span className="shrink-0 text-right tabular-nums text-slate-300">
                    spike {money(u.sp.amount, u.sub.currency)}<span className="block text-[11px] text-[#c2410c]">alert &gt; {money(u.sp.limit, u.sub.currency)}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
