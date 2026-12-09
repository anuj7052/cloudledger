import { Link, NavLink, useLocation } from 'react-router-dom';
import { SECTIONS } from '../../nav';

const BILLING = SECTIONS.find(section => section.key === 'billing');
import { Database, Link2, Menu, Plug, ReceiptText, ScrollText, Settings } from 'lucide-react';
import { useNav } from '../../store/useNav';

export const billingInput = 'mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500';
export const billingButton = 'inline-flex items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50';
export const billingSecondary = 'inline-flex items-center justify-center gap-2 rounded-lg border border-slate-700 px-4 py-2.5 text-sm font-medium text-slate-300 hover:bg-slate-800 disabled:opacity-50';
export const billingPanel = 'rounded-xl border border-slate-800 bg-slate-900 p-5 sm:p-6';

export function BillingTopbar() {
  const openNav = useNav(s => s.openNav);
  return <header className="flex min-h-16 items-center justify-between gap-4 border-b border-slate-800 bg-slate-900 px-4 sm:px-6">
    <div className="flex items-center gap-3"><button onClick={openNav} className="rounded-lg p-2 text-slate-300 lg:hidden" aria-label="Open navigation"><Menu size={20} /></button><ReceiptText size={20} className="text-[#ea580c]" /><Link to="/azure-billing/dashboard" className="text-sm font-semibold text-slate-100">Azure Billing</Link><span className="hidden text-xs text-slate-500 sm:inline">Your customer billing workspace</span></div>

  </header>;
}

export function BillingPage({ title, description, actions, children }) {
  return <div className="billing-workspace mx-auto max-w-screen-2xl space-y-6 p-4 text-slate-100 sm:p-6 lg:p-8">
    <BillingTabs />
    {(title || actions) && <div className="flex flex-wrap items-start justify-between gap-4"><div><h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>{description && <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">{description}</p>}</div>{actions && <div className="flex flex-wrap gap-2">{actions}</div>}</div>}
    {children}
  </div>;
}

const tabClass = active => `inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c] ${
  active ? 'bg-[#ffedd5] font-semibold text-[#9a3412] ring-1 ring-[#fdba74]' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-100'}`;

/** Main billing navigation: the everyday sections, with Settings set apart on the right. */
export function BillingTabs() {
  const { pathname } = useLocation();
  const main = BILLING.items.filter(item => !item.settings);
  const settings = BILLING.items.find(item => item.settings);
  const inSettings = settings && [settings.to, ...(settings.also || [])].some(path => pathname === path);
  return (
    <div className="flex items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 p-1.5 shadow-sm">
      <nav aria-label="Billing workspace" className="flex min-w-0 flex-1 gap-1 overflow-x-auto">
        {main.map(({ to, label, icon: Icon, end }) => (
          <NavLink key={to} to={to} end={end} className={({ isActive }) => tabClass(isActive)}>
            <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />{label}
          </NavLink>
        ))}
      </nav>
      {settings && <Link to={settings.to} aria-current={inSettings ? 'page' : undefined} className={`${tabClass(inSettings)} border-l border-slate-800`} title="Settings, Azure mapping and audit log">
        <Settings className="h-4 w-4 shrink-0" aria-hidden="true" /><span className="hidden sm:inline">Settings</span>
      </Link>}
    </div>
  );
}

const SETTINGS_TABS = [
  ['/azure-billing/connections', 'Connections', Plug],
  ['/azure-billing/settings', 'Storage & extraction', Database],
  ['/azure-billing/mapping', 'Azure mapping', Link2],
  ['/azure-billing/audit', 'Audit log', ScrollText],
];

/** Sub-navigation shared by the three admin pages that live under Settings. */
export function BillingSettingsTabs() {
  const { pathname } = useLocation();
  return (
    <nav aria-label="Billing settings" className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-slate-800">
      {SETTINGS_TABS.map(([to, label, Icon]) => (
        <Link key={to} to={to} aria-current={pathname === to ? 'page' : undefined}
          className={`-mb-px inline-flex shrink-0 items-center gap-2 border-b-2 px-3.5 py-2.5 text-sm font-medium transition ${pathname === to ? 'border-[#ea580c] text-slate-100' : 'border-transparent text-slate-400 hover:text-slate-200'}`}>
          <Icon className="h-4 w-4" aria-hidden="true" />{label}
        </Link>
      ))}
    </nav>
  );
}

export function BillingNotice({ children, error = false }) {
  return <p role={error ? 'alert' : 'status'} className={`rounded-lg border px-4 py-3 text-sm leading-6 ${error ? 'border-rose-500/30 bg-rose-500/5 text-rose-300' : 'border-blue-500/20 bg-blue-500/5 text-slate-300'}`}>{children}</p>;
}

export function BillingEmpty({ title, children, action }) {
  return <div className="rounded-xl border border-dashed border-slate-700 px-6 py-12 text-center"><ReceiptText className="mx-auto mb-4 text-slate-500" size={28} /><h3 className="font-semibold text-slate-200">{title}</h3><p className="mx-auto mt-2 max-w-md text-sm leading-6 text-slate-400">{children}</p>{action && <div className="mt-5">{action}</div>}</div>;
}
