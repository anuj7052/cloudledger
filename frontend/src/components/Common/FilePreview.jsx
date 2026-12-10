import { useEffect, useRef, useState } from 'react';
import { Download, FileText, Loader2 } from 'lucide-react';
import { errorMessage } from '../../utils/apiError';
import { downloadBlob } from '../../utils/csv';
import Modal from './Modal';

/*
 * Shows a stored PDF or image right in the page. `load(inline)` returns the file
 * as a Blob; the server only serves PDFs and images inline (other types come as
 * a download), so nothing from a file can run here.
 */
const SHOWN = /^(application\/pdf|image\/(png|jpeg|gif|webp))$/;

export function FilePreview({ name, load, fileKey = name, height = '60vh' }) {
  const [state, setState] = useState({ url: '', type: '', error: '', blob: null, loading: true });
  const loader = useRef(load);
  useEffect(() => { loader.current = load; }, [load]);
  useEffect(() => {
    let live = true;
    let url = '';
    loader.current(true).then(blob => {
      if (!live) return;
      const type = (blob?.type || '').split(';')[0];
      if (SHOWN.test(type)) url = URL.createObjectURL(blob);
      setState({ url, type, error: '', blob, loading: false });
    }).catch(e => { if (live) setState({ url: '', type: '', error: errorMessage(e), blob: null, loading: false }); });
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [fileKey]);
  const box = 'flex w-full flex-col items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-950/40 text-center text-sm text-slate-400';
  if (state.loading) return <div className={box} style={{ height }} role="status"><Loader2 className="h-5 w-5 animate-spin" />Opening {name}…</div>;
  if (state.error) return <div className={box} style={{ height }}><FileText className="h-6 w-6" /><span className="text-rose-500">{state.error}</span></div>;
  if (!state.url) return <div className={box} style={{ height: 160 }}>
    <FileText className="h-6 w-6" />
    <span>No preview for this type of file{name ? ` (${name.split('.').pop().toUpperCase()})` : ''}.</span>
    {state.blob && <button type="button" onClick={() => downloadBlob(state.blob, name)} className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs font-medium text-slate-200 hover:bg-slate-800"><Download className="h-3.5 w-3.5" />Download to open it</button>}
  </div>;
  if (state.type.startsWith('image/')) return <div className="overflow-auto rounded-lg border border-slate-800 bg-slate-950/40" style={{ maxHeight: height }}><img src={state.url} alt={name} className="mx-auto max-w-full" /></div>;
  return <iframe title={`Preview of ${name}`} src={state.url} className="w-full rounded-lg border border-slate-800 bg-white" style={{ height }} />;
}

/* A dialog with the preview, a Download button and the caller's actions (Approve, Reject...). */
export default function FilePreviewDialog({ name, subtitle, load, fileKey = name, onClose, actions = null, children = null, busy = false }) {
  const download = () => load(false).then(b => downloadBlob(b, name)).catch(() => {});
  return <Modal title={name || 'Document'} subtitle={subtitle} icon={FileText} size="2xl" onClose={onClose} busy={busy}
    footer={<div className="flex flex-wrap items-center justify-between gap-2">
      <button type="button" onClick={download} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm font-medium text-slate-200 hover:bg-slate-800"><Download className="h-4 w-4" />Download</button>
      <div className="flex flex-wrap items-center gap-2">{actions}</div>
    </div>}>
    {children}
    <FilePreview name={name} load={load} fileKey={fileKey} />
  </Modal>;
}
