import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { BellRing, Sparkles } from 'lucide-react';
import { getCostAlertSummary } from '../../api/client';

function money(amount, currency) {
  const n = Number(amount || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
  return currency === 'INR' ? `₹${n}` : `${currency ? `${currency} ` : ''}${n}`;
}

/** Cost alerts and new services of the last 7 days, from stored data. Hidden when there are none. */
export default function CostAlertsCard() {
  const [data, setData] = useState(null);
  useEffect(() => {
    let live = true;
    getCostAlertSummary().then(d => { if (live) setData(d); }).catch(() => {});
    return () => { live = false; };
  }, []);
  if (!data || (!data.spike_count && !data.new_count)) return null;
  return (
    <Link to="/cost-alerts" className="block rounded-2xl border border-[#fed7aa] bg-[#fff7ed] p-4 transition hover:border-[#ea580c]">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <p className="flex items-center gap-2 text-sm font-semibold text-[#9a3412]">
          <BellRing className="h-4 w-4" /> Last 7 days: {data.spike_count} cost alert{data.spike_count === 1 ? '' : 's'}
          {data.new_count ? <>, <Sparkles className="h-4 w-4" /> {data.new_count} new service{data.new_count === 1 ? '' : 's'}</> : null}
        </p>
        <div className="flex min-w-0 flex-1 flex-wrap gap-2 text-xs text-slate-700">
          {data.spikes.slice(0, 3).map(s => (
            <span key={`${s.subscription_name}-${s.day}`} className="rounded-full bg-white px-2 py-0.5">
              {s.day} · {s.subscription_name}: <b>{money(s.amount, s.currency)}</b> (limit {money(s.threshold, s.currency)})
            </span>
          ))}
          {data.new_services.slice(0, 2).map(n => (
            <span key={n.resource_id} className="rounded-full bg-white px-2 py-0.5">
              New: {n.resource_id.split('/').pop()} ({n.service})
            </span>
          ))}
        </div>
        <span className="text-xs font-semibold text-[#c2410c]">Open Cost alerts →</span>
      </div>
    </Link>
  );
}
