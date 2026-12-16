import { useEffect, useMemo, useState } from 'react';
import { ClipboardList, FileText, Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { getQuotePlan, listPlans } from '../../api/client';
import { useAppStore } from '../../store/useAppStore';
import { formatAmount } from '../../utils/currency';
import { errorMessage } from '../../utils/apiError';

/*
 * Quotations and BOQs saved under Azure Billing customers, ready to compare:
 * the customers linked to the selected tenant come first. Tick one to add it to
 * the comparison below; a Pricing Calculator file compares line by line,
 * otherwise the amount is taken as the monthly plan.
 */
const field = 'h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs text-slate-100 outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]';
const day = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—');

export default function SavedPlans() {
  const tenantId = useAppStore(s => s.selectedTenantId);
  const boqs = useAppStore(s => s.boqs);
  const addBoq = useAppStore(s => s.addBoq);
  const removeBoq = useAppStore(s => s.removeBoq);
  const [result, setResult] = useState({ key: null, data: null, error: '' });
  const [scope, setScope] = useState('auto');
  const [kind, setKind] = useState('');
  const [busy, setBusy] = useState('');
  const key = tenantId || '';

  useEffect(() => {
    let live = true;
    listPlans(key).then(data => { if (live) setResult({ key, data, error: '' }); })
      .catch(e => { if (live) setResult({ key, data: null, error: errorMessage(e) }); });
    return () => { live = false; };
  }, [key]);
  const data = result.key === key ? result.data : null;
  const error = result.key === key ? result.error : '';
  const items = useMemo(() => data?.items || [], [data]);
  const hasLinked = items.some(i => i.linked);
  const effective = scope === 'auto' ? (hasLinked ? 'linked' : 'all') : scope;
  const shown = items.filter(i => (effective === 'all' || (effective === 'linked' ? i.linked : i.customer_id === effective)) && (!kind || i.kind === kind));
  const chosen = new Set(boqs.map(b => b.file_name));

  const toggle = async item => {
    const name = `saved:${item.id}`;
    if (chosen.has(name)) { removeBoq(name); return; }
    setBusy(item.id);
    try {
      const plan = await getQuotePlan(item.id);
      addBoq({ ...plan, name: `${plan.name} — ${item.customer_name}` });
      toast.success(plan.amount_only ? `${item.title}: amount taken as the monthly plan` : `${item.title}: ${plan.items.length} line${plan.items.length === 1 ? "" : "s"} added`);
    } catch (e) { toast.error(errorMessage(e)); } finally { setBusy(''); }
  };

  if (error) return <p className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-sm text-rose-600">{error}</p>;
  return (
    <section className="space-y-3 rounded-2xl border border-slate-800 bg-slate-900 p-5" aria-labelledby="saved-plans-title">
      <div className="flex flex-wrap items-center gap-2">
        <div className="mr-auto">
          <h2 id="saved-plans-title" className="text-sm font-semibold text-white">Saved quotations &amp; BOQs</h2>
          <p className="mt-0.5 text-xs text-slate-500">From Azure Billing → customer → Quotations. {hasLinked ? 'Customers linked to this tenant are shown first.' : 'No customer is linked to this tenant yet, so all are shown.'} Tick to compare.</p>
        </div>
        <select aria-label="Customer" className={field} value={scope} onChange={e => setScope(e.target.value)}>
          <option value="auto">{hasLinked ? 'This tenant’s customers' : 'All customers'}</option>
          {hasLinked && <option value="all">All customers</option>}
          {(data?.customers || []).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <select aria-label="Type" className={field} value={kind} onChange={e => setKind(e.target.value)}>
          <option value="">Quotations and BOQs</option><option value="quotation">Quotations</option><option value="boq">BOQs</option>
        </select>
      </div>
      {!data ? <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>
        : !shown.length ? <p className="rounded-xl border border-dashed border-slate-700 px-4 py-6 text-center text-sm text-slate-500">No saved quotations or BOQs here. Add them under Azure Billing → a customer → Quotations.</p>
          : <div className="overflow-x-auto"><table className="w-full min-w-[44rem] text-sm">
            <thead className="text-left text-[11px] uppercase tracking-wide text-slate-500"><tr><th className="w-10 px-2 py-2"><span className="sr-only">Compare</span></th><th className="px-2 py-2 font-medium">What</th><th className="px-2 py-2 font-medium">Customer</th><th className="px-2 py-2 font-medium">Date</th><th className="px-2 py-2 text-right font-medium">Amount</th><th className="px-2 py-2 font-medium">Compares</th></tr></thead>
            <tbody className="divide-y divide-slate-800">{shown.map(i => {
              const on = chosen.has(`saved:${i.id}`);
              return (
                <tr key={i.id} className={on ? 'bg-[#ea580c]/5' : 'hover:bg-slate-800/30'}>
                  <td className="px-2 py-2">{busy === i.id ? <Loader2 className="h-4 w-4 animate-spin text-[#ea580c]" />
                    : <input type="checkbox" aria-label={`Compare ${i.title}`} checked={on} onChange={() => toggle(i)} className="h-4 w-4 accent-[#ea580c]" />}</td>
                  <td className="max-w-[22rem] px-2 py-2"><p className="flex items-center gap-1.5 truncate font-medium text-slate-100">
                    {i.kind === 'boq' ? <ClipboardList className="h-3.5 w-3.5 shrink-0 text-[#ea580c]" /> : <FileText className="h-3.5 w-3.5 shrink-0 text-sky-600" />}
                    <span className="truncate">{i.title}</span></p>
                    <p className="truncate text-[11px] text-slate-500">{i.kind === 'boq' ? 'BOQ' : 'Quotation'}{i.number ? ` ${i.number}` : ''} · {i.status}</p></td>
                  <td className="px-2 py-2 text-slate-300">{i.customer_name}{i.linked && <span className="ml-1.5 rounded-full bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-600">this tenant</span>}</td>
                  <td className="whitespace-nowrap px-2 py-2 text-slate-400">{day(i.quote_date)}</td>
                  <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums text-slate-100">{i.amount == null ? '—' : formatAmount(Number(i.amount), i.currency || 'INR')}</td>
                  <td className="px-2 py-2 text-xs text-slate-400">{i.estimate ? 'Line by line (estimate file)' : i.amount != null ? 'Amount as monthly plan' : 'Needs an amount or file'}</td>
                </tr>
              );
            })}</tbody>
          </table></div>}
    </section>
  );
}
