import { useEffect, useState } from 'react';
import { AlertTriangle, ArrowUpRight, FileText, Loader2, Mail } from 'lucide-react';
import * as api from '../../api/client';
import { errorMessage } from '../../utils/apiError';
import { trailColor, trailDay } from '../../utils/approvalTrail';
import FilePreviewDialog from './FilePreview';

/*
 * Approval trail: for each service / PO (and open quotations) — what was quoted,
 * who gave the go-ahead (PO, approval mail or document) and when it went live.
 * Steps with no written approval, or started before the PO, are flagged.
 * The same numbers and colours mark the Monthly billing chart.
 */
const FILE_LABEL = { po: 'PO', boq: 'BOQ', approval: 'Approval', invoice: 'Invoice', other: 'Document' };

export default function ApprovalTrail({ customerId, onOpenView, focus = 0 }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [file, setFile] = useState(null);
  useEffect(() => {
    let live = true;
    api.getApprovalTrail(customerId).then(d => { if (live) { setError(''); setData(d); } }).catch(e => { if (live) setError(errorMessage(e)); });
    return () => { live = false; };
  }, [customerId]);
  useEffect(() => {
    if (focus && data) document.getElementById(`trail-${focus}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [focus, data]);

  if (error) return <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-600">{error}</p>;
  if (!data) return <p className="flex items-center gap-2 text-sm text-slate-400" role="status"><Loader2 className="h-4 w-4 animate-spin" />Loading approval trail…</p>;
  if (!data.steps.length) return <div className="rounded-xl border border-dashed border-slate-700 p-6 text-center text-sm text-slate-500">No quotations or POs yet. Add them under <button type="button" className="text-[#c2410c] hover:underline" onClick={() => onOpenView?.('services')}>Services &amp; POs</button> or <button type="button" className="text-[#c2410c] hover:underline" onClick={() => onOpenView?.('quotes')}>Quotations</button>; approval mails are linked by the mail import.</div>;

  const row = (label, value) => <p className="flex gap-3 text-[13px]"><span className="w-20 shrink-0 font-semibold text-slate-500">{label}</span><span className="min-w-0 text-slate-200">{value}</span></p>;
  return <div className="space-y-3">
    <p className="text-xs text-slate-500">{data.steps.length} step{data.steps.length === 1 ? '' : 's'}{data.open ? <span className="text-amber-600"> · {data.open} need attention</span> : ' · all have a go-ahead on file'} · The numbers also mark the Monthly billing chart.</p>
    {data.steps.map(s => {
      const color = trailColor(s.n);
      return <article key={`${s.kind}-${s.service_id || s.quote_id}`} id={`trail-${s.n}`} className={`rounded-xl border border-slate-800 border-l-[6px] p-4 ${s.warn.length ? 'bg-amber-500/5' : 'bg-slate-900'} ${focus === s.n ? 'ring-2 ring-[#ea580c]' : ''}`} style={{ borderLeftColor: color }}>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h3 className="flex items-center gap-2 text-[15px] font-semibold text-slate-100"><span className="grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs font-bold text-white" style={{ background: color }}>{s.n}</span>{s.title}{s.workload && <span className="text-xs font-normal text-slate-500">· {s.workload}</span>}</h3>
          <span className="text-xs tabular-nums text-slate-500">{trailDay(s.date)}</span>
        </div>
        <div className="mt-2 space-y-1">
          {row('Quote', s.quote ? <>{s.quote.text}{s.quote.date ? ` (${trailDay(s.quote.date)})` : ''}</> : <span className="text-slate-500">—</span>)}
          {row('Approval', s.approval)}
          {row('Deployed', s.deployed)}
        </div>
        {s.warn.map(w => <p key={w} className="mt-1.5 flex items-center gap-1.5 text-xs font-medium text-rose-600"><AlertTriangle className="h-3.5 w-3.5" />{w}</p>)}
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
          {s.links.map((l, i) => l.type === 'mail'
            ? <a key={i} href={l.url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-[#0f6cbd] hover:underline"><Mail className="h-3.5 w-3.5" />{l.name}<ArrowUpRight className="h-3 w-3" /></a>
            : <button key={i} type="button" onClick={() => setFile(l)} className="inline-flex items-center gap-1 text-[#0f6cbd] hover:underline"><FileText className="h-3.5 w-3.5" />{l.type === 'quote' ? 'Quotation' : FILE_LABEL[l.kind] || 'Document'}: {l.name}</button>)}
          <button type="button" onClick={() => onOpenView?.(s.kind === 'quote' ? 'quotes' : 'services')} className="text-xs text-slate-400 hover:text-[#c2410c]">Open {s.kind === 'quote' ? 'quotation' : 'PO'} →</button>
        </div>
      </article>;
    })}
    {file && <FilePreviewDialog name={file.name} fileKey={`${file.type}:${file.id}`} onClose={() => setFile(null)}
      load={inline => (file.type === 'quote' ? api.downloadQuoteFile(file.id, inline) : api.downloadBillingServiceFile(file.id, inline))} />}
  </div>;
}
