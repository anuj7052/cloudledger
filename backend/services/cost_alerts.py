"""Daily cost per resource for every connected tenant, and per-day cost alerts by mail.

Storage
  cost_daily   one row per workspace / tenant / subscription / day / resource.
               The first read takes BASELINE + a few days; later reads only the
               last few days (Azure keeps updating recent days). Older than
               KEEP_DAYS is pruned.
  cost_sync    when each subscription was last read, and any error.

Alert rule, per subscription, for each recent day D:
  average  = average daily cost over the BASELINE days before D (default 60)
  highest  = highest single day in the SPIKE days before D (default 30)
  limit    = max(average x (1 + avg_pct), highest x (1 + spike_pct))
             e.g. average 1000, +25% -> 1250; a 2000 day last month, +10% -> 2200,
             so the limit is 2200.
  alert    when D's cost is above the limit (or above a fixed limit set for that
           subscription). One alert per subscription per day, never repeated.

Mail goes through the workspace's ACS sender (workspace_config.mail_sender) to
the recipients saved in the alert setup. Only amounts read from Azure are
stored; nothing here writes to billing.

Each run also refreshes the stored monthly cost per subscription
(billing_estate_costs: All tenants, and "Azure billed" on each bill) once a day.

The background loop reads tenants that can be reached without a person signed
in (service principals, unexpired session tokens, cost-reader tenants). The
signed-in tenant is read when someone presses Refresh (with their own sign-in).
"""
import asyncio
import html
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

import aiosqlite

from core import db as db_module
from core.config import settings

log = logging.getLogger(__name__)

BASELINE_DAYS = 60
SPIKE_DAYS = 30
CHECK_DAYS = 3          # recent days checked each run (Azure fills them in late)
KEEP_DAYS = 120
REFETCH_DAYS = 4        # recent days read again each run
MIN_HISTORY_DAYS = 14   # no alert until a subscription has this much history
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
DEFAULTS = {'enabled': 1, 'recipients': [], 'avg_pct': 25.0, 'spike_pct': 10.0,
            'baseline_days': BASELINE_DAYS, 'spike_days': SPIKE_DAYS}

SCHEMAS = {
    'cost_daily': """CREATE TABLE IF NOT EXISTS cost_daily (
        owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL, subscription_id TEXT NOT NULL, day TEXT NOT NULL,
        resource_id TEXT NOT NULL, service TEXT NOT NULL DEFAULT '', amount REAL NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT '', PRIMARY KEY(owner_id, tenant_id, subscription_id, day, resource_id))""",
    'cost_sync': """CREATE TABLE IF NOT EXISTS cost_sync (
        owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL, subscription_id TEXT NOT NULL,
        tenant_name TEXT NOT NULL DEFAULT '', subscription_name TEXT NOT NULL DEFAULT '',
        synced_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_id, tenant_id, subscription_id))""",
    'cost_alert_settings': """CREATE TABLE IF NOT EXISTS cost_alert_settings (
        owner_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, recipients TEXT NOT NULL DEFAULT '[]',
        avg_pct REAL NOT NULL DEFAULT 25, spike_pct REAL NOT NULL DEFAULT 10,
        baseline_days INTEGER NOT NULL DEFAULT 60, spike_days INTEGER NOT NULL DEFAULT 30,
        updated_at TEXT NOT NULL DEFAULT '')""",
    'cost_alert_subs': """CREATE TABLE IF NOT EXISTS cost_alert_subs (
        owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL, subscription_id TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, fixed_limit REAL,
        PRIMARY KEY(owner_id, tenant_id, subscription_id))""",
    'cost_alert_events': """CREATE TABLE IF NOT EXISTS cost_alert_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL,
        subscription_id TEXT NOT NULL, tenant_name TEXT NOT NULL DEFAULT '', subscription_name TEXT NOT NULL DEFAULT '',
        day TEXT NOT NULL, amount REAL NOT NULL, threshold REAL NOT NULL, avg_daily REAL NOT NULL DEFAULT 0,
        max_daily REAL NOT NULL DEFAULT 0, currency TEXT NOT NULL DEFAULT '', top TEXT NOT NULL DEFAULT '[]',
        sent_to TEXT NOT NULL DEFAULT '', sent_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '', UNIQUE(owner_id, tenant_id, subscription_id, day))""",
}
INDEXES = ['CREATE INDEX IF NOT EXISTS idx_cost_daily_sub ON cost_daily(owner_id, tenant_id, subscription_id, day)']
_running: set = set()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


async def ensure(db):
    for ddl in SCHEMAS.values():
        await db.execute(ddl)
    for ddl in INDEXES:
        await db.execute(ddl)


# ── Settings ───────────────────────────────────────────────────────────────

def clean_recipients(values):
    out = []
    for v in values or []:
        v = str(v).strip().lower()
        if v and EMAIL.match(v) and v not in out:
            out.append(v)
    return out[:25]


async def get_settings(db, owner):
    async with db.execute('SELECT * FROM cost_alert_settings WHERE owner_id=?', (owner,)) as cursor:
        row = await cursor.fetchone()
    if not row:
        return dict(DEFAULTS)
    out = {k: row[k] for k in DEFAULTS if k != 'recipients'}
    out['recipients'] = json.loads(row['recipients'] or '[]')
    return out


async def save_settings(db, owner, body):
    cur = await get_settings(db, owner)
    cur.update({k: v for k, v in body.items() if k in DEFAULTS and v is not None})
    cur['recipients'] = clean_recipients(cur['recipients'])
    cur['avg_pct'] = min(max(float(cur['avg_pct']), 0), 1000)
    cur['spike_pct'] = min(max(float(cur['spike_pct']), 0), 1000)
    cur['baseline_days'] = min(max(int(cur['baseline_days']), 14), 90)
    cur['spike_days'] = min(max(int(cur['spike_days']), 7), 90)
    cur['enabled'] = 1 if cur['enabled'] else 0
    await db.execute(
        """INSERT INTO cost_alert_settings(owner_id,enabled,recipients,avg_pct,spike_pct,baseline_days,spike_days,updated_at)
           VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET enabled=excluded.enabled, recipients=excluded.recipients,
           avg_pct=excluded.avg_pct, spike_pct=excluded.spike_pct, baseline_days=excluded.baseline_days,
           spike_days=excluded.spike_days, updated_at=excluded.updated_at""",
        (owner, cur['enabled'], json.dumps(cur['recipients']), cur['avg_pct'], cur['spike_pct'],
         cur['baseline_days'], cur['spike_days'], now_iso()))
    await db.commit()
    return cur


async def save_sub(db, owner, tenant_id, subscription_id, enabled, fixed_limit):
    limit = float(fixed_limit) if fixed_limit not in (None, '') else None
    if limit is not None and limit <= 0:
        limit = None
    await db.execute(
        """INSERT INTO cost_alert_subs(owner_id,tenant_id,subscription_id,enabled,fixed_limit) VALUES(?,?,?,?,?)
           ON CONFLICT(owner_id,tenant_id,subscription_id) DO UPDATE SET enabled=excluded.enabled, fixed_limit=excluded.fixed_limit""",
        (owner, tenant_id, subscription_id, 1 if enabled else 0, limit))
    await db.commit()


# ── The rule ───────────────────────────────────────────────────────────────

def limit_for(days, day, cfg, fixed=None):
    """The alert limit for `day` from a {YYYY-MM-DD: total} series. None if too little history."""
    d = date.fromisoformat(day)
    known = sorted(k for k in days if k < day)
    if not known:
        return None
    first = date.fromisoformat(known[0])
    base_from = max(first, d - timedelta(days=int(cfg['baseline_days'])))
    span = (d - base_from).days
    if span < MIN_HISTORY_DAYS and fixed is None:
        return None
    base = [days.get((base_from + timedelta(days=i)).isoformat(), 0.0) for i in range(span)]
    spike_from = max(first, d - timedelta(days=int(cfg['spike_days'])))
    spike = [days.get((spike_from + timedelta(days=i)).isoformat(), 0.0) for i in range((d - spike_from).days)]
    avg = sum(base) / len(base) if base else 0.0
    high = max(spike) if spike else 0.0
    by_avg = avg * (1 + float(cfg['avg_pct']) / 100)
    by_spike = high * (1 + float(cfg['spike_pct']) / 100)
    limit = fixed if fixed else max(by_avg, by_spike)
    return {'avg': round(avg, 2), 'max': round(high, 2), 'by_avg': round(by_avg, 2),
            'by_spike': round(by_spike, 2), 'limit': round(limit, 2), 'fixed': bool(fixed)}


# ── Reading Azure ──────────────────────────────────────────────────────────

def _day_of(value):
    s = str(value)
    if len(s) == 8 and s.isdigit():
        return f'{s[:4]}-{s[4:6]}-{s[6:8]}'
    return s[:10]


def _amount(r):
    for k in ('PreTaxCost', 'Cost', 'totalCost', 'CostUSD'):
        if r.get(k) is not None:
            try:
                return float(r[k])
            except (TypeError, ValueError):
                return 0.0
    return 0.0


async def sync_subscription(db, owner, tenant_id, tenant_name, sub_id, sub_name, token, today=None):
    from services.cost_client import query_daily_usage
    today = today or datetime.now(timezone.utc).date()
    async with db.execute('SELECT MAX(day) FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                          (owner, tenant_id, sub_id)) as cursor:
        last = (await cursor.fetchone())[0]
    full_from = today - timedelta(days=BASELINE_DAYS + CHECK_DAYS + 2)
    start = full_from
    if last:
        start = max(full_from, date.fromisoformat(last) - timedelta(days=REFETCH_DAYS))
    records = await query_daily_usage(token, sub_id, start.isoformat(), today.isoformat(),
                                      group_by=['ResourceId', 'ServiceName'], timeout=120)
    rows = {}
    for r in records:
        day = _day_of(r.get('UsageDate') or r.get('Date') or '')
        if not day or day < start.isoformat():
            continue
        rid = (r.get('ResourceId') or '').lower() or '(no resource)'
        key = (day, rid)
        amount, service, currency = rows.get(key, (0.0, r.get('ServiceName') or '', r.get('Currency') or ''))
        rows[key] = (amount + _amount(r), service or r.get('ServiceName') or '', currency or r.get('Currency') or '')
    await db.execute('DELETE FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND day>=?',
                     (owner, tenant_id, sub_id, start.isoformat()))
    for (day, rid), (amount, service, currency) in rows.items():
        await db.execute('INSERT INTO cost_daily(owner_id,tenant_id,subscription_id,day,resource_id,service,amount,currency) VALUES(?,?,?,?,?,?,?,?)',
                         (owner, tenant_id, sub_id, day, rid, service, round(amount, 4), currency))
    await db.execute('DELETE FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND day<?',
                     (owner, tenant_id, sub_id, (today - timedelta(days=KEEP_DAYS)).isoformat()))
    await _mark(db, owner, tenant_id, sub_id, tenant_name, sub_name, '')
    await db.commit()
    return len(rows)


async def _mark(db, owner, tenant_id, sub_id, tenant_name, sub_name, error):
    await db.execute(
        """INSERT INTO cost_sync(owner_id,tenant_id,subscription_id,tenant_name,subscription_name,synced_at,error) VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(owner_id,tenant_id,subscription_id) DO UPDATE SET tenant_name=excluded.tenant_name,
           subscription_name=excluded.subscription_name, synced_at=CASE WHEN excluded.error='' THEN excluded.synced_at ELSE cost_sync.synced_at END,
           error=excluded.error""",
        (owner, tenant_id, sub_id, tenant_name, sub_name, now_iso(), error[:400]))


async def sync_owner(db, owner, user, include_signed_in=False):
    """Read every reachable tenant / subscription of a workspace and store it, then check alerts."""
    from fastapi import HTTPException
    from routers.tenants import get_tenants
    from services.azure_mgmt import list_subscriptions
    from services.cost_client import friendly_error
    from services.token_resolver import resolve_tenant_token
    tenants = await get_tenants(user, db)
    summary = {'tenants': 0, 'subscriptions': 0, 'errors': []}
    for t in tenants:
        if t.source == 'delegated' and not include_signed_in:
            continue
        name = t.tenant_name or t.tenant_id
        try:
            token = await resolve_tenant_token(t.tenant_id, user, db)
            subs = [s for s in await list_subscriptions(token) if (s.get('state') or 'Enabled') != 'Disabled']
        except HTTPException as err:
            summary['errors'].append(f'{name}: {err.detail}')
            continue
        except Exception as err:  # noqa: BLE001
            summary['errors'].append(f'{name}: {friendly_error(err)}')
            continue
        summary['tenants'] += 1
        if include_signed_in or await _monthly_due(db, owner, t.tenant_id):
            # The monthly figures (All tenants, Azure billed on each bill) are
            # kept fresh at the same time, once a day.
            from routers.estate import refresh_tenant
            try:
                await asyncio.wait_for(refresh_tenant(db, owner, user, t), timeout=600)
            except Exception as err:  # noqa: BLE001
                summary['errors'].append(f'{name} (monthly): {friendly_error(err)}')
        for s in subs:
            sid = s.get('subscriptionId')
            sname = s.get('displayName') or sid
            try:
                await sync_subscription(db, owner, t.tenant_id, name, sid, sname, token)
                summary['subscriptions'] += 1
            except Exception as err:  # noqa: BLE001
                await _mark(db, owner, t.tenant_id, sid, name, sname, friendly_error(err))
                await db.commit()
                summary['errors'].append(f'{name} / {sname}: {friendly_error(err)}')
    summary['alerts'] = await check_owner(db, owner)
    return summary


MONTHLY_EVERY_HOURS = 20


async def _monthly_due(db, owner, tenant_id):
    async with db.execute('SELECT synced_at FROM billing_estate_sync WHERE owner_id=? AND tenant_id=?', (owner, tenant_id)) as cursor:
        row = await cursor.fetchone()
    if not row or not row['synced_at']:
        return True
    try:
        last = datetime.fromisoformat(row['synced_at'])
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last > timedelta(hours=MONTHLY_EVERY_HOURS)


# ── Checking and mailing ───────────────────────────────────────────────────

async def series(db, owner, tenant_id, sub_id):
    async with db.execute('SELECT day, SUM(amount) AS total, MAX(currency) AS currency FROM cost_daily '
                          'WHERE owner_id=? AND tenant_id=? AND subscription_id=? GROUP BY day',
                          (owner, tenant_id, sub_id)) as cursor:
        rows = await cursor.fetchall()
    return {r['day']: float(r['total'] or 0) for r in rows}, next((r['currency'] for r in rows if r['currency']), '')


async def top_resources(db, owner, tenant_id, sub_id, day, cfg, limit=8):
    """The resources that cost most on `day`, with their own usual daily cost."""
    d = date.fromisoformat(day)
    since = (d - timedelta(days=int(cfg['baseline_days']))).isoformat()
    async with db.execute('SELECT resource_id, service, amount FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND day=? ORDER BY amount DESC LIMIT ?',
                          (owner, tenant_id, sub_id, day, limit)) as cursor:
        today_rows = [dict(r) for r in await cursor.fetchall()]
    out = []
    for r in today_rows:
        async with db.execute('SELECT SUM(amount) FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND resource_id=? AND day>=? AND day<?',
                              (owner, tenant_id, sub_id, r['resource_id'], since, day)) as cursor:
            total = (await cursor.fetchone())[0] or 0
        usual = total / max(1, int(cfg['baseline_days']))
        out.append({'resource': r['resource_id'].rsplit('/', 1)[-1] or r['resource_id'], 'resource_id': r['resource_id'],
                    'service': r['service'], 'amount': round(r['amount'], 2), 'usual': round(usual, 2)})
    return out


async def overview(db, owner, today=None):
    """Every stored subscription with its limit and recent days, for the setup page."""
    cfg = await get_settings(db, owner)
    today = today or datetime.now(timezone.utc).date()
    async with db.execute('SELECT * FROM cost_sync WHERE owner_id=? ORDER BY tenant_name, subscription_name', (owner,)) as cursor:
        subs = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_id, subscription_id, enabled, fixed_limit FROM cost_alert_subs WHERE owner_id=?', (owner,)) as cursor:
        rules = {(r['tenant_id'], r['subscription_id']): dict(r) for r in await cursor.fetchall()}
    out = []
    for s in subs:
        days, currency = await series(db, owner, s['tenant_id'], s['subscription_id'])
        rule = rules.get((s['tenant_id'], s['subscription_id']), {'enabled': 1, 'fixed_limit': None})
        latest = max(days) if days else ''
        check_day = (today - timedelta(days=1)).isoformat()
        info = limit_for(days, check_day, cfg, rule['fixed_limit']) if days else None
        recent = [{'day': k, 'amount': round(days[k], 2)} for k in sorted(days)[-14:]]
        out.append({**s, 'currency': currency, 'enabled': bool(rule['enabled']), 'fixed_limit': rule['fixed_limit'],
                    'days_stored': len(days), 'latest_day': latest, 'latest_amount': round(days.get(latest, 0), 2),
                    'rule': info, 'recent': recent})
    return out


async def check_owner(db, owner, today=None, send=True):
    """Find new breaches for recent days, store them and mail one digest. Returns how many were new."""
    cfg = await get_settings(db, owner)
    if not cfg['enabled']:
        return 0
    today = today or datetime.now(timezone.utc).date()
    check = [(today - timedelta(days=i)).isoformat() for i in range(1, CHECK_DAYS + 1)]
    async with db.execute('SELECT tenant_id, subscription_id, tenant_name, subscription_name FROM cost_sync WHERE owner_id=?', (owner,)) as cursor:
        subs = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_id, subscription_id, enabled, fixed_limit FROM cost_alert_subs WHERE owner_id=?', (owner,)) as cursor:
        rules = {(r['tenant_id'], r['subscription_id']): dict(r) for r in await cursor.fetchall()}
    new = []
    for s in subs:
        rule = rules.get((s['tenant_id'], s['subscription_id']), {'enabled': 1, 'fixed_limit': None})
        if not rule['enabled']:
            continue
        days, currency = await series(db, owner, s['tenant_id'], s['subscription_id'])
        for day in check:
            if day not in days:
                continue
            info = limit_for(days, day, cfg, rule['fixed_limit'])
            if not info or info['limit'] <= 0 or days[day] <= info['limit']:
                continue
            async with db.execute('SELECT 1 FROM cost_alert_events WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND day=?',
                                  (owner, s['tenant_id'], s['subscription_id'], day)) as cursor:
                if await cursor.fetchone():
                    continue
            top = await top_resources(db, owner, s['tenant_id'], s['subscription_id'], day, cfg)
            cursor = await db.execute(
                """INSERT INTO cost_alert_events(owner_id,tenant_id,subscription_id,tenant_name,subscription_name,day,amount,threshold,
                   avg_daily,max_daily,currency,top,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (owner, s['tenant_id'], s['subscription_id'], s['tenant_name'], s['subscription_name'], day, round(days[day], 2),
                 info['limit'], info['avg'], info['max'], currency, json.dumps(top), now_iso()))
            new.append({**s, 'id': cursor.lastrowid, 'day': day, 'amount': round(days[day], 2), 'currency': currency,
                        'rule': info, 'top': top})
    await db.commit()
    if new and send:
        await mail_events(db, owner, cfg, new)
    return len(new)


def money(amount, currency):
    return f"{currency + ' ' if currency else ''}{amount:,.2f}"


def render(events, cfg):
    subject = (f"Azure cost alert: {events[0]['subscription_name']} {money(events[0]['amount'], events[0]['currency'])} on {events[0]['day']}"
               if len(events) == 1 else f'Azure cost alert: {len(events)} subscriptions over their daily limit')
    e = html.escape
    parts = ["<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#111'>",
             '<p>Daily Azure cost went above the alert limit.</p>']
    for ev in events:
        r = ev['rule']
        how = ('fixed limit set for this subscription' if r['fixed'] else
               f"higher of: {cfg['baseline_days']}-day average {money(r['avg'], ev['currency'])} + {cfg['avg_pct']:g}% = {money(r['by_avg'], ev['currency'])}, "
               f"or highest day in the last {cfg['spike_days']} days {money(r['max'], ev['currency'])} + {cfg['spike_pct']:g}% = {money(r['by_spike'], ev['currency'])}")
        over = ev['amount'] - r['limit']
        parts.append(
            "<table style='border-collapse:collapse;margin:14px 0;width:100%;max-width:720px'>"
            f"<tr><td colspan='4' style='background:#fff7ed;border:1px solid #fed7aa;padding:8px 10px'><b>{e(ev['tenant_name'])} / {e(ev['subscription_name'])}</b><br>"
            f"{e(ev['day'])}: <b style='color:#c2410c'>{e(money(ev['amount'], ev['currency']))}</b> against limit {e(money(r['limit'], ev['currency']))} "
            f"({e(money(over, ev['currency']))} over)<br><span style='color:#555;font-size:12px'>Limit = {e(how)}</span></td></tr>"
            "<tr style='background:#f8fafc'><th style='text-align:left;padding:6px 10px;border:1px solid #e5e7eb'>Resource</th>"
            "<th style='text-align:left;padding:6px 10px;border:1px solid #e5e7eb'>Service</th>"
            "<th style='text-align:right;padding:6px 10px;border:1px solid #e5e7eb'>That day</th>"
            "<th style='text-align:right;padding:6px 10px;border:1px solid #e5e7eb'>Usual per day</th></tr>")
        for t in ev['top']:
            parts.append(f"<tr><td style='padding:6px 10px;border:1px solid #e5e7eb'>{e(t['resource'])}</td>"
                         f"<td style='padding:6px 10px;border:1px solid #e5e7eb'>{e(t['service'] or '')}</td>"
                         f"<td style='padding:6px 10px;border:1px solid #e5e7eb;text-align:right'>{e(money(t['amount'], ev['currency']))}</td>"
                         f"<td style='padding:6px 10px;border:1px solid #e5e7eb;text-align:right'>{e(money(t['usual'], ev['currency']))}</td></tr>")
        parts.append('</table>')
    parts.append("<p style='color:#555;font-size:12px'>Recent days are still being filled in by Azure, so amounts can rise a little. "
                 'Change limits and recipients in Cloudledger: Cost alerts.</p></div>')
    return subject, ''.join(parts)


def _send(sender, recipients, subject, body):
    from azure.communication.email import EmailClient
    client = EmailClient.from_connection_string(sender[0])
    poller = client.begin_send({'senderAddress': sender[1], 'recipients': {'to': [{'address': a} for a in recipients]},
                                'content': {'subject': subject, 'html': body}})
    return poller.result(timeout=60)


async def mail_events(db, owner, cfg, events):
    from services import workspace_config
    recipients = cfg['recipients']
    error = ''
    if not recipients:
        error = 'No recipients set in Cost alerts.'
    else:
        sender = await workspace_config.mail_sender(owner)
        if not sender:
            error = 'No mail sender (ACS) is connected for this workspace.'
        else:
            subject, body = render(events, cfg)
            try:
                await asyncio.to_thread(_send, sender, recipients, subject, body)
            except Exception as exc:  # noqa: BLE001
                error = f'ACS could not send the mail ({type(exc).__name__}).'
                log.warning('cost alert mail failed', extra={'owner': owner, 'error': type(exc).__name__})
    for ev in events:
        await db.execute('UPDATE cost_alert_events SET sent_to=?, sent_at=?, error=? WHERE id=?',
                         ('' if error else ', '.join(recipients), '' if error else now_iso(), error, ev['id']))
    await db.commit()
    return error


async def send_test(db, owner):
    from services import workspace_config
    cfg = await get_settings(db, owner)
    if not cfg['recipients']:
        return 'Add at least one mail address first.'
    sender = await workspace_config.mail_sender(owner)
    if not sender:
        return 'No mail sender (ACS) is connected for this workspace.'
    body = ("<div style='font-family:Segoe UI,Arial,sans-serif'><p>This is a test of Cloudledger cost alerts.</p>"
            f"<p>Alerts are sent when a day's cost goes above the higher of the {cfg['baseline_days']}-day average + {cfg['avg_pct']:g}% "
            f"and the highest day in the last {cfg['spike_days']} days + {cfg['spike_pct']:g}%.</p></div>")
    try:
        await asyncio.to_thread(_send, sender, cfg['recipients'], 'Cloudledger cost alerts: test mail', body)
    except Exception as exc:  # noqa: BLE001
        return f'ACS could not send the mail ({type(exc).__name__}).'
    return ''


# ── Background ─────────────────────────────────────────────────────────────

async def _owners(db):
    """Workspaces that have something readable without a person signed in."""
    from services import cost_reader, workspace_config
    owners = set()
    for table in ('service_principals', 'session_tokens', 'cost_reader_tenants'):
        async with db.execute(f'SELECT DISTINCT user_id FROM {table} WHERE user_id IS NOT NULL') as cursor:
            owners.update(r[0] for r in await cursor.fetchall())
    if cost_reader.preset():
        async with db.execute('SELECT id FROM users WHERE owner_id IS NULL') as cursor:
            for r in await cursor.fetchall():
                if await workspace_config.is_home(r[0]):
                    owners.add(r[0])
    return sorted(owners)


async def run_once(db_path=None):
    db = await aiosqlite.connect(db_path or db_module.DB_PATH)
    db.row_factory = aiosqlite.Row
    try:
        await ensure(db)
        for owner in await _owners(db):
            if owner in _running:
                continue
            _running.add(owner)
            try:
                user = {'account_id': owner, 'tenant_id': '', 'actor_id': owner}
                result = await asyncio.wait_for(sync_owner(db, owner, user), timeout=1800)
                log.info('cost sync done', extra={'owner': owner, 'subscriptions': result['subscriptions'], 'alerts': result['alerts']})
            except Exception:  # noqa: BLE001
                log.exception('cost sync failed', extra={'owner': owner})
            finally:
                _running.discard(owner)
    finally:
        await db.close()


async def run_forever(db_path=None):
    await asyncio.sleep(90)  # let the app finish starting
    while True:
        try:
            await run_once(db_path)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception('cost sync loop failed')
        await asyncio.sleep(max(1, int(settings.COST_SYNC_HOURS or 6)) * 3600)
