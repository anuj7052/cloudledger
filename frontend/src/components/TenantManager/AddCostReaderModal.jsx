import { useEffect, useState } from 'react';
import { Building2, Copy, Link2, ShieldCheck } from 'lucide-react';
import toast from 'react-hot-toast';
import { addCostReaderTenant, getCostReaderStatus } from '../../api/client';
import { useAppStore } from '../../store/useAppStore';
import Modal from '../Common/Modal';
import { tenantText } from '../../utils/identity';

const GUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Connect a customer tenant through Foetron's cost-reader app. The server signs
 * in with its managed identity (no secret), so all that is asked for is which
 * tenant. Works once that customer's admin has approved the app.
 */
export default function AddCostReaderModal({ onClose }) {
  const [status, setStatus] = useState(null);
  const [form, setForm] = useState({ tenant_id: '', tenant_name: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const addTenantToList = useAppStore(s => s.addTenantToList);

  useEffect(() => {
    getCostReaderStatus().then(setStatus).catch(() => setStatus({ configured: false, allowed: false }));
  }, []);

  const tenantId = form.tenant_id.trim();
  const valid = GUID.test(tenantId);
  const ready = status?.configured && status?.allowed;
  const consent = valid && status?.app_id
    ? `https://login.microsoftonline.com/${tenantId}/adminconsent?client_id=${status.app_id}`
    : status?.consent_url || '';

  const submit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      const tenant = await addCostReaderTenant({ tenant_id: tenantId, tenant_name: form.tenant_name.trim() || undefined });
      addTenantToList(tenant);
      toast.success(`Connected "${tenantText(tenant.tenant_name)}" - ${tenant.subscription_count ?? 0} subscription(s)`);
      onClose();
    } catch (err) {
      setError(err.response?.data?.detail || err.message);
    } finally {
      setSaving(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(consent);
      toast.success('Approval link copied');
    } catch {
      toast.error('Could not copy. Select the link and copy it.');
    }
  };

  return (
    <Modal
      title="Connect customer (cost-reader app)"
      subtitle="Read-only access to a customer's Azure costs. No secret needed."
      icon={Building2}
      onClose={onClose}
      busy={saving}
      size="md"
      footer={
        <div className="flex gap-3">
          <button type="button" onClick={onClose} disabled={saving} className="flex-1 py-2.5 rounded-xl border border-slate-700 text-slate-400 hover:text-white disabled:opacity-50 text-sm">
            Cancel
          </button>
          <button
            type="submit"
            form="cost-reader-form"
            disabled={saving || !valid || !ready}
            className="flex-1 py-2.5 rounded-xl bg-[#ea580c] hover:bg-[#c2410c] disabled:opacity-50 text-[#fff] font-semibold text-sm"
          >
            {saving ? 'Checking access…' : 'Connect'}
          </button>
        </div>
      }
    >
      {status === null ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : !status.allowed ? (
        <p className="rounded-lg bg-slate-800 p-3 text-sm text-slate-300">
          The cost-reader app belongs to Foetron, so only Foetron&apos;s own workspace can use it.
          Use <span className="font-medium">Session token</span> or <span className="font-medium">Add Tenant</span> instead.
        </p>
      ) : !status.configured ? (
        <p className="rounded-lg bg-slate-800 p-3 text-sm text-slate-300">
          The cost-reader app is not set up on this server yet (app settings COST_READER_CLIENT_ID and COST_READER_MI_CLIENT_ID).
        </p>
      ) : (
        <form id="cost-reader-form" onSubmit={submit} className="space-y-4">
          <Field label="Customer name" value={form.tenant_name} onChange={v => setForm(f => ({ ...f, tenant_name: v }))} placeholder="e.g. Contoso Ltd" />
          <Field label="Customer tenant ID (GUID)" value={form.tenant_id} onChange={v => setForm(f => ({ ...f, tenant_id: v }))} placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" mono />
          {form.tenant_id && !valid && <p className="text-xs text-red-500">Tenant ID must be a GUID.</p>}
          {error && <p className="rounded-lg border border-red-200 bg-red-50 p-2.5 text-xs text-red-700">{error}</p>}

          <Discovery info={status.discovery} />

          <div className="rounded-lg bg-slate-800 p-3 text-xs leading-relaxed text-slate-400 space-y-2">
            <p className="flex gap-2"><ShieldCheck className="h-4 w-4 shrink-0 text-emerald-500" />
              The app signs in with its own managed identity. Access is read-only (costs and resources); nothing in the customer&apos;s tenant is changed.
            </p>
            <p className="flex gap-2"><Link2 className="h-4 w-4 shrink-0 text-slate-500" />
              <span>Not approved yet? Send this link to the customer&apos;s Global Admin. After they approve it and give the app Reader and Cost Management Reader, click Connect.</span>
            </p>
            {consent && (
              <div className="flex items-center gap-2">
                <input readOnly value={consent} className="min-w-0 flex-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-slate-300" onFocus={e => e.target.select()} />
                <button type="button" onClick={copy} className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-slate-300 hover:text-white">
                  <Copy className="h-3.5 w-3.5" /> Copy
                </button>
              </div>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}

function Field({ label, value, onChange, placeholder, mono }) {
  return (
    <div>
      <label className="block text-xs font-medium text-slate-400 mb-1.5">{label}</label>
      <input
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
        className={`w-full bg-slate-800 border border-slate-700 rounded-xl px-3 py-2.5 text-sm text-white placeholder-slate-600 focus:outline-none focus:border-[#ea580c] ${mono ? 'font-mono' : ''}`}
      />
    </div>
  );
}

/** Approved customers are connected on their own; listed ones still waiting are shown. */
function Discovery({ info }) {
  if (!info) return null;
  const waiting = info.waiting || [];
  return (
    <div className="rounded-lg border border-slate-700 p-3 text-xs leading-relaxed text-slate-400 space-y-1.5">
      <p>
        Every customer whose admin approves the app is connected on its own and read every 15 minutes
        (found from your customers&apos; mail domains, Key Vault and the app settings).
        {info.checked_at
          ? ` ${info.approved} approved right now; ${info.customer_tenants_checked || 0} customer tenants checked.`
          : ' First check runs shortly after the app starts.'}
      </p>
      {waiting.length > 0 && (
        <div>
          <p className="font-medium text-slate-300">Waiting for their admin to approve ({waiting.length})</p>
          <ul className="mt-1 space-y-0.5">
            {waiting.slice(0, 20).map(w => (
              <li key={w.tenant_id} className="truncate" title={w.reason}>
                {w.name || 'Unnamed'} <span className="font-mono text-[11px] text-slate-500">{w.tenant_id}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {(info.errors || []).map(e => <p key={e} className="text-amber-500">{e}</p>)}
    </div>
  );
}
