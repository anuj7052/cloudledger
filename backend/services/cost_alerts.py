"""Daily cost per resource for every connected tenant, and per-day cost alerts by mail.

Storage
  cost_daily   one row per workspace / tenant / subscription / day / resource.
               The first read takes BASELINE + a few days; later reads only the
               last few days (Azure keeps updating recent days). Older than
               KEEP_DAYS is pruned.
  cost_sync    when each subscription was last read, and any error.

Alert rule, per subscription, for each recent day D (day-wise, last 2 months):
  daily amount  = the usual day over the BASELINE days before D (median, so a
                  few big days do not pull it up)
  spike days    = days of the month that were well above the daily amount
                  (x SPIKE_FACTOR) in the last 2 months, e.g. a licence billed
                  on the 1st. Matched by day of month; a month's last day
                  matches the last day of other months.
  limit for D   = spike amount on that day of month + spike_pct (default 10%)
                  if D is a spike day, else daily amount + avg_pct (default 25%).
                  e.g. usual day 1000 -> alert above 1250; the 1st was 2000 in
                  each of the last 2 months -> on the 1st alert above 2200.
  A fixed limit set for a subscription replaces this. One alert per
  subscription per day, never repeated.
New services: a resource that starts costing money on D (not seen in the
BASELINE days before, with at least MIN_HISTORY_DAYS of history) is mailed
once as a new service.
Every alert is also written as a note on the cost charts (cost_notes,
source 'alert'), and alerts show which billing customer the subscription is
mapped to.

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
FULL_EVERY_HOURS = 6    # the per-resource read runs at least this often even when totals look unchanged
MIN_HISTORY_DAYS = 14   # no alert until a subscription has this much history
SPIKE_FACTOR = 1.5      # a day this many times the usual day is a spike
NEW_MIN_AMOUNT = 1.0    # a new resource below this on its first day is not mailed
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
CHANGE_LOOKBACK_HOURS = 72  # the furthest back one run reads the Activity Log
MAX_CHANGES_MAILED = 40
DEFAULTS = {'enabled': 1, 'recipients': [], 'avg_pct': 25.0, 'spike_pct': 10.0, 'new_services': 1, 'changes': 1,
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
    'cost_new_resources': """CREATE TABLE IF NOT EXISTS cost_new_resources (
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL,
        subscription_id TEXT NOT NULL, tenant_name TEXT NOT NULL DEFAULT '', subscription_name TEXT NOT NULL DEFAULT '',
        resource_id TEXT NOT NULL, service TEXT NOT NULL DEFAULT '', day TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT '', sent_to TEXT NOT NULL DEFAULT '', sent_at TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT '',
        UNIQUE(owner_id, tenant_id, subscription_id, resource_id))""",
    # Resources created, changed or deleted, from each subscription's Activity Log.
    'cost_resource_changes': """CREATE TABLE IF NOT EXISTS cost_resource_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL,
        subscription_id TEXT NOT NULL, tenant_name TEXT NOT NULL DEFAULT '', subscription_name TEXT NOT NULL DEFAULT '',
        event_id TEXT NOT NULL, at TEXT NOT NULL DEFAULT '', day TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'changed',
        resource_id TEXT NOT NULL DEFAULT '', resource_group TEXT NOT NULL DEFAULT '', operation TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '', caller TEXT NOT NULL DEFAULT '', notified INTEGER NOT NULL DEFAULT 0,
        sent_to TEXT NOT NULL DEFAULT '', sent_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '', UNIQUE(owner_id, tenant_id, subscription_id, event_id))""",
}
INDEXES = ['CREATE INDEX IF NOT EXISTS idx_cost_daily_sub ON cost_daily(owner_id, tenant_id, subscription_id, day)',
           'CREATE INDEX IF NOT EXISTS idx_cost_changes_pending ON cost_resource_changes(owner_id, notified)',
           'CREATE INDEX IF NOT EXISTS idx_cost_changes_recent ON cost_resource_changes(owner_id, at)',
           'CREATE INDEX IF NOT EXISTS idx_cost_events_recent ON cost_alert_events(owner_id, day)',
           'CREATE INDEX IF NOT EXISTS idx_cost_new_recent ON cost_new_resources(owner_id, day)']
_running: set = set()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


async def ensure(db):
    for ddl in SCHEMAS.values():
        await db.execute(ddl)
    for ddl in INDEXES:
        await db.execute(ddl)
    from core.db import _add_missing_columns
    await _add_missing_columns(db, 'cost_alert_settings', {'new_services': 'INTEGER NOT NULL DEFAULT 1', 'changes': 'INTEGER NOT NULL DEFAULT 1'})
    await _add_missing_columns(db, 'cost_sync', {'changes_until': "TEXT NOT NULL DEFAULT ''", 'changes_error': "TEXT NOT NULL DEFAULT ''",
                                                 'probe': "TEXT NOT NULL DEFAULT ''", 'full_at': "TEXT NOT NULL DEFAULT ''"})
    try:  # alert notes used a colour the notes editor does not offer
        await db.execute("UPDATE cost_notes SET color='orange' WHERE source='alert' AND color='red'")
    except Exception:  # noqa: BLE001  (cost_notes may not exist yet in a fresh database)
        pass
    # An uncommitted write keeps the whole SQLite file locked: the background run
    # went on to wait for Azure like that, and pages failed with "database is locked".
    await db.commit()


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
    out = {k: (row[k] if k in row.keys() else DEFAULTS[k]) for k in DEFAULTS if k != 'recipients'}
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
    cur['new_services'] = 1 if cur['new_services'] else 0
    cur['changes'] = 1 if cur['changes'] else 0
    await db.execute(
        """INSERT INTO cost_alert_settings(owner_id,enabled,recipients,avg_pct,spike_pct,baseline_days,spike_days,new_services,changes,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET enabled=excluded.enabled, recipients=excluded.recipients,
           avg_pct=excluded.avg_pct, spike_pct=excluded.spike_pct, baseline_days=excluded.baseline_days,
           spike_days=excluded.spike_days, new_services=excluded.new_services, changes=excluded.changes, updated_at=excluded.updated_at""",
        (owner, cur['enabled'], json.dumps(cur['recipients']), cur['avg_pct'], cur['spike_pct'],
         cur['baseline_days'], cur['spike_days'], cur['new_services'], cur['changes'], now_iso()))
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

def _dom_key(d):
    """Day of month, with every month's last day sharing one key ('L')."""
    return 'L' if (d + timedelta(days=1)).month != d.month else d.day


def _median(values):
    v = sorted(values)
    if not v:
        return 0.0
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def limit_for(days, day, cfg, fixed=None):
    """The alert limit for `day` from a {YYYY-MM-DD: total} series. None if too little history.

    Day-wise: a day of the month that spiked in the last 2 months gets its own
    limit (spike + spike_pct); every other day gets daily amount + avg_pct.
    """
    d = date.fromisoformat(day)
    known = sorted(k for k in days if k < day)
    if not known:
        return None
    first = date.fromisoformat(known[0])
    # Reach at least back to the same day two calendar months ago, so the 1st
    # of this month sees the 1st of each of the last two months.
    y, m = (d.year, d.month - 2) if d.month > 2 else (d.year - 1, d.month + 10)
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    two_months = date(y, m, last if _dom_key(d) == 'L' else min(d.day, last))
    base_from = max(first, min(d - timedelta(days=int(cfg['baseline_days'])), two_months))
    span = (d - base_from).days
    if span < MIN_HISTORY_DAYS and not fixed:
        return None
    window = [(base_from + timedelta(days=i)) for i in range(span)]
    values = [days.get(x.isoformat(), 0.0) for x in window]
    normal = _median(values)
    normal_limit = normal * (1 + float(cfg['avg_pct']) / 100)
    # Spike calendar: day of month -> highest spike in the window.
    spikes = {}
    for x, v in zip(window, values):
        if v > 0 and v > normal * SPIKE_FACTOR:
            key = _dom_key(x)
            hit = spikes.setdefault(key, {'day_of_month': key, 'amount': 0.0, 'dates': []})
            hit['amount'] = max(hit['amount'], v)
            hit['dates'].append(x.isoformat())
    spike_list = []
    for hit in spikes.values():
        hit['amount'] = round(hit['amount'], 2)
        hit['limit'] = round(max(hit['amount'] * (1 + float(cfg['spike_pct']) / 100), normal_limit), 2)
        spike_list.append(hit)
    spike_list.sort(key=lambda h: 32 if h['day_of_month'] == 'L' else h['day_of_month'])
    today_spike = spikes.get(_dom_key(d))
    limit = today_spike['limit'] if today_spike else normal_limit
    if fixed:
        limit = float(fixed)
    return {'normal': round(normal, 2), 'normal_limit': round(normal_limit, 2), 'spike_days': spike_list,
            'spike_day': bool(today_spike), 'spike_amount': today_spike['amount'] if today_spike else 0.0,
            'limit': round(limit, 2), 'fixed': bool(fixed),
            # kept for the stored events and older screens
            'avg': round(normal, 2), 'max': today_spike['amount'] if today_spike else round(max(values) if values else 0, 2),
            'by_avg': round(normal_limit, 2), 'by_spike': today_spike['limit'] if today_spike else 0.0}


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


async def _probe(token, sub_id, start, today):
    """A short fingerprint of the daily totals Azure has published for the window."""
    from services.cost_client import query_daily_totals
    rows = await query_daily_totals(token, sub_id, start.isoformat(), today.isoformat())
    days = sorted((_day_of(r.get('UsageDate') or r.get('Date') or ''), round(_amount(r), 2)) for r in rows)
    return json.dumps(days, separators=(',', ':'))


async def sync_subscription(db, owner, tenant_id, tenant_name, sub_id, sub_name, token, today=None):
    """Store the daily cost per resource. Every run first asks Azure only for the
    daily totals (cheap); the per-resource read runs when they changed, or every
    FULL_EVERY_HOURS. That keeps the 15-minute beat without using up Azure's
    request limit, which would otherwise leave the pages on saved figures."""
    from services.cost_client import query_daily_usage
    today = today or datetime.now(timezone.utc).date()
    async with db.execute('SELECT MAX(day) FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                          (owner, tenant_id, sub_id)) as cursor:
        last = (await cursor.fetchone())[0]
    full_from = today - timedelta(days=BASELINE_DAYS + CHECK_DAYS + 2)
    start = full_from
    if last:
        start = max(full_from, date.fromisoformat(last) - timedelta(days=REFETCH_DAYS))
    probe = ''
    if last:
        async with db.execute('SELECT probe, full_at FROM cost_sync WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                              (owner, tenant_id, sub_id)) as cursor:
            row = await cursor.fetchone()
        try:
            probe = await _probe(token, sub_id, start, today)
        except Exception:  # noqa: BLE001  (fall through to the full read)
            probe = ''
        recent = bool(row and row[1]) and datetime.fromisoformat(row[1]) > datetime.now(timezone.utc) - timedelta(hours=FULL_EVERY_HOURS)
        if probe and row and row[0] == probe and recent:
            await _mark(db, owner, tenant_id, sub_id, tenant_name, sub_name, '')
            await db.commit()
            return 0  # Azure has published nothing new since the last read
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
    # In one batch, so other requests wait for the write lock as briefly as possible.
    await db.executemany('INSERT INTO cost_daily(owner_id,tenant_id,subscription_id,day,resource_id,service,amount,currency) VALUES(?,?,?,?,?,?,?,?)',
                         [(owner, tenant_id, sub_id, day, rid, service, round(amount, 4), currency)
                          for (day, rid), (amount, service, currency) in rows.items()])
    await db.execute('DELETE FROM cost_daily WHERE owner_id=? AND tenant_id=? AND subscription_id=? AND day<?',
                     (owner, tenant_id, sub_id, (today - timedelta(days=KEEP_DAYS)).isoformat()))
    await _mark(db, owner, tenant_id, sub_id, tenant_name, sub_name, '')
    await db.execute('UPDATE cost_sync SET probe=?, full_at=? WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                     (probe, now_iso(), owner, tenant_id, sub_id))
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
    watch = bool((await get_settings(db, owner)).get('changes', 1))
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
        try:
            # One slow tenant must not hold up the others in the same run.
            await asyncio.wait_for(_sync_tenant(db, owner, user, t, name, token, subs, watch, include_signed_in, summary),
                                   timeout=TENANT_TIMEOUT)
        except TimeoutError:
            # Drop the half-written subscription; those already saved stay.
            await db.rollback()
            summary['errors'].append(f'{name}: took longer than {TENANT_TIMEOUT // 60} minutes; the rest is read next run.')
    summary['alerts'] = await check_owner(db, owner)
    return summary


TENANT_TIMEOUT = 900


async def _sync_tenant(db, owner, user, t, name, token, subs, watch, include_signed_in, summary):
    from services.cost_client import friendly_error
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
            await db.commit()  # each subscription is saved as soon as it is read
            summary['subscriptions'] += 1
            if watch:
                await sync_changes(db, owner, t.tenant_id, name, sid, sname, token)
                await db.commit()
        except Exception as err:  # noqa: BLE001
            await db.rollback()  # never keep a half-replaced subscription
            await _mark(db, owner, t.tenant_id, sid, name, sname, friendly_error(err))
            await db.commit()
            summary['errors'].append(f'{name} / {sname}: {friendly_error(err)}')


# ── Resource changes (Activity Log) ─────────────────────────────────────────

# Writes that are bookkeeping rather than a change to a resource someone pays for.
CHANGE_SKIP = ('microsoft.resources/deployments', 'microsoft.authorization/', 'microsoft.resources/tags',
               'microsoft.insights/diagnosticsettings', 'microsoft.advisor/', 'microsoft.security/',
               'microsoft.policyinsights/', 'microsoft.resourcehealth/', 'microsoft.costmanagement/')
CHANGE_FIELDS = ['eventDataId', 'eventTimestamp', 'operationName', 'status', 'resourceId', 'resourceGroupName',
                 'caller', 'correlationId', 'properties']


def change_of(entry):
    """One Activity Log entry as a created / changed / deleted record, or None when it is not one."""
    from services.activity import caller_of, describe_operation
    op = entry.get('operationName')
    op = (op.get('value') if isinstance(op, dict) else op) or ''
    status = entry.get('status')
    status = (status.get('value') if isinstance(status, dict) else status) or ''
    verb = op.rsplit('/', 1)[-1].lower()
    rid = entry.get('resourceId') or ''
    if status.lower() != 'succeeded' or verb not in ('write', 'delete') or not rid:
        return None
    if any(op.lower().startswith(s) for s in CHANGE_SKIP):
        return None
    code = str((entry.get('properties') or {}).get('statusCode') or '').lower()
    kind = 'deleted' if verb == 'delete' else ('created' if code == 'created' else 'changed')
    at = entry.get('eventTimestamp') or ''
    return {'event_id': entry.get('eventDataId') or f"{entry.get('correlationId', '')}:{rid}", 'at': at[:19], 'day': at[:10],
            'kind': kind, 'resource_id': rid, 'resource_group': entry.get('resourceGroupName') or '', 'operation': op,
            'summary': describe_operation(op), 'caller': caller_of(entry)[:200], 'correlation': entry.get('correlationId') or ''}


def collapse(changes):
    """One record per resource and kind within one operation (a create also writes sub-resources)."""
    seen, out = {}, []
    for c in sorted(changes, key=lambda c: c['at']):
        key = (c['correlation'], c['resource_id'].lower(), c['kind'])
        if key in seen:
            continue
        seen[key] = True
        out.append(c)
    return out


async def sync_changes(db, owner, tenant_id, tenant_name, sub_id, sub_name, token, now=None):
    """Read the Activity Log since the last run and store resources created, changed or deleted.
    The first run only sets the starting point, so connecting a subscription does not mail its history."""
    from services.activity import fetch_activity
    now = now or datetime.now(timezone.utc)
    async with db.execute('SELECT changes_until FROM cost_sync WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                          (owner, tenant_id, sub_id)) as cursor:
        row = await cursor.fetchone()
    until = row[0] if row else ''
    stamp = now.isoformat(timespec='seconds')
    if not until:
        await db.execute("UPDATE cost_sync SET changes_until=?, changes_error='' WHERE owner_id=? AND tenant_id=? AND subscription_id=?",
                         (stamp, owner, tenant_id, sub_id))
        return 0
    start = max(datetime.fromisoformat(until) - timedelta(minutes=15), now - timedelta(hours=CHANGE_LOOKBACK_HOURS))
    try:
        entries = await fetch_activity(token, sub_id, start=start, end=now, select=CHANGE_FIELDS, max_entries=3000)
    except Exception as err:  # noqa: BLE001
        code = getattr(getattr(err, 'response', None), 'status_code', None)
        reason = ('Needs the Reader role (or Monitoring Reader) on this subscription to read the Activity Log.'
                  if code in (401, 403) else 'The Activity Log could not be read; it is retried on the next run.')
        await db.execute('UPDATE cost_sync SET changes_error=? WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                         (reason, owner, tenant_id, sub_id))
        return 0
    added = 0
    for c in collapse([c for c in (change_of(e) for e in entries) if c]):
        cursor = await db.execute(
            'INSERT INTO cost_resource_changes(owner_id,tenant_id,subscription_id,tenant_name,subscription_name,event_id,at,day,kind,'
            'resource_id,resource_group,operation,summary,caller,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) '
            'ON CONFLICT(owner_id,tenant_id,subscription_id,event_id) DO NOTHING',
            (owner, tenant_id, sub_id, tenant_name, sub_name, c['event_id'], c['at'], c['day'], c['kind'], c['resource_id'],
             c['resource_group'], c['operation'], c['summary'], c['caller'], now_iso()))
        added += cursor.rowcount == 1
    await db.execute("UPDATE cost_sync SET changes_until=?, changes_error='' WHERE owner_id=? AND tenant_id=? AND subscription_id=?",
                     (stamp, owner, tenant_id, sub_id))
    return added


MONTHLY_EVERY_HOURS = 4  # Azure refreshes cost figures a few times a day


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


async def billing_names(db, owner):
    """{(tenant, subscription): 'Customer · Subscription'} from the Azure mapping in billing."""
    out = {}
    try:
        async with db.execute(
                'SELECT l.tenant_id, l.subscription_id, c.name AS customer, w.name AS workload FROM billing_azure_links l '
                'LEFT JOIN billing_customers c ON c.id=l.customer_id AND c.owner_id=l.owner_id '
                'LEFT JOIN billing_workloads w ON w.id=l.workload_id AND w.owner_id=l.owner_id WHERE l.owner_id=?', (owner,)) as cursor:
            for r in await cursor.fetchall():
                out[(r['tenant_id'], r['subscription_id'])] = {
                    'customer_id': None, 'customer': r['customer'] or '', 'workload': r['workload'] or ''}
        async with db.execute('SELECT tenant_id, subscription_id, customer_id FROM billing_azure_links WHERE owner_id=?', (owner,)) as cursor:
            for r in await cursor.fetchall():
                if (r['tenant_id'], r['subscription_id']) in out:
                    out[(r['tenant_id'], r['subscription_id'])]['customer_id'] = r['customer_id']
    except Exception:  # noqa: BLE001  (billing tables absent in a bare database)
        return {}
    return out


async def overview(db, owner, today=None):
    """Every stored subscription with its limits, spike days and recent days, for the setup page."""
    cfg = await get_settings(db, owner)
    today = today or datetime.now(timezone.utc).date()
    async with db.execute('SELECT * FROM cost_sync WHERE owner_id=? ORDER BY tenant_name, subscription_name', (owner,)) as cursor:
        subs = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_id, subscription_id, enabled, fixed_limit FROM cost_alert_subs WHERE owner_id=?', (owner,)) as cursor:
        rules = {(r['tenant_id'], r['subscription_id']): dict(r) for r in await cursor.fetchall()}
    names = await billing_names(db, owner)
    async with db.execute('SELECT tenant_id, subscription_id, day FROM cost_alert_events WHERE owner_id=?', (owner,)) as cursor:
        alerted = {(r['tenant_id'], r['subscription_id'], r['day']) for r in await cursor.fetchall()}
    out = []
    for s in subs:
        days, currency = await series(db, owner, s['tenant_id'], s['subscription_id'])
        rule = rules.get((s['tenant_id'], s['subscription_id']), {'enabled': 1, 'fixed_limit': None})
        latest = max(days) if days else ''
        info = limit_for(days, today.isoformat(), cfg, rule['fixed_limit']) if days else None
        latest_info = limit_for(days, latest, cfg, rule['fixed_limit']) if latest else None
        recent = [{'day': k, 'amount': round(days[k], 2)} for k in sorted(days)[-14:]]
        # Last 60 days with each day's own limit, for the chart.
        history = []
        for k in sorted(days)[-60:]:
            lim = limit_for(days, k, cfg, rule['fixed_limit'])
            history.append({'day': k, 'amount': round(days[k], 2), 'limit': lim['limit'] if lim else None,
                            'spike_day': bool(lim and lim['spike_day']),
                            'alert': (s['tenant_id'], s['subscription_id'], k) in alerted})
        out.append({**s, 'currency': currency, 'enabled': bool(rule['enabled']), 'fixed_limit': rule['fixed_limit'],
                    'days_stored': len(days), 'latest_day': latest, 'latest_amount': round(days.get(latest, 0), 2),
                    'latest_limit': latest_info['limit'] if latest_info else None,
                    'rule': info, 'recent': recent, 'history': history, 'billing': names.get((s['tenant_id'], s['subscription_id']))})
    return out


async def _note(db, owner, tenant_id, sub_id, day, key, body, color):
    """An alert as a note on the cost charts, once."""
    try:
        async with db.execute("SELECT 1 FROM cost_notes WHERE owner_id=? AND source='alert' AND service_key=?", (owner, key)) as cursor:
            if await cursor.fetchone():
                return
        import uuid
        await db.execute(
            'INSERT INTO cost_notes(id,owner_id,tenant_id,subscription_id,note_date,body,color,author_id,author_name,source,service_key) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (str(uuid.uuid4()), owner, tenant_id, sub_id, day, body[:500], color, owner, 'Cost alerts', 'alert', key))
    except Exception:  # noqa: BLE001  (notes are a convenience; never block an alert)
        log.warning('cost alert note not written')


async def new_resources(db, owner, s, day, cfg, days):
    """Resources that started costing money on `day`."""
    known = sorted(k for k in days if k < day)
    if not known or (date.fromisoformat(day) - date.fromisoformat(known[0])).days < MIN_HISTORY_DAYS:
        return []
    since = (date.fromisoformat(day) - timedelta(days=int(cfg['baseline_days']))).isoformat()
    async with db.execute(
            'SELECT d.resource_id, d.service, d.amount FROM cost_daily d WHERE d.owner_id=? AND d.tenant_id=? AND d.subscription_id=? '
            'AND d.day=? AND d.amount>=? AND NOT EXISTS (SELECT 1 FROM cost_daily p WHERE p.owner_id=d.owner_id AND p.tenant_id=d.tenant_id '
            'AND p.subscription_id=d.subscription_id AND p.resource_id=d.resource_id AND p.day<? AND p.day>=?) ORDER BY d.amount DESC',
            (owner, s['tenant_id'], s['subscription_id'], day, NEW_MIN_AMOUNT, day, since)) as cursor:
        return [dict(r) for r in await cursor.fetchall()]


async def check_owner(db, owner, today=None, send=True):
    """Find new breaches and new services for recent days, store them and mail one digest.
    Returns how many were new."""
    cfg = await get_settings(db, owner)
    if not cfg['enabled']:
        return 0
    today = today or datetime.now(timezone.utc).date()
    check = [(today - timedelta(days=i)).isoformat() for i in range(1, CHECK_DAYS + 1)]
    async with db.execute('SELECT tenant_id, subscription_id, tenant_name, subscription_name FROM cost_sync WHERE owner_id=?', (owner,)) as cursor:
        subs = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_id, subscription_id, enabled, fixed_limit FROM cost_alert_subs WHERE owner_id=?', (owner,)) as cursor:
        rules = {(r['tenant_id'], r['subscription_id']): dict(r) for r in await cursor.fetchall()}
    names = await billing_names(db, owner)
    new, fresh = [], []
    for s in subs:
        rule = rules.get((s['tenant_id'], s['subscription_id']), {'enabled': 1, 'fixed_limit': None})
        if not rule['enabled']:
            continue
        s = {**s, 'billing': names.get((s['tenant_id'], s['subscription_id']))}
        days, currency = await series(db, owner, s['tenant_id'], s['subscription_id'])
        for day in check:
            if day not in days:
                continue
            if cfg.get('new_services', 1):
                for r in await new_resources(db, owner, s, day, cfg, days):
                    cursor = await db.execute(
                        'INSERT INTO cost_new_resources(owner_id,tenant_id,subscription_id,tenant_name,subscription_name,resource_id,service,day,'
                        'amount,currency,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id,tenant_id,subscription_id,resource_id) DO NOTHING RETURNING id',
                        (owner, s['tenant_id'], s['subscription_id'], s['tenant_name'], s['subscription_name'], r['resource_id'],
                         r['service'], day, round(r['amount'], 2), currency, now_iso()))
                    made = await cursor.fetchone()
                    if made:
                        name = r['resource_id'].rsplit('/', 1)[-1] or r['resource_id']
                        fresh.append({**s, 'id': made[0], 'day': day, 'resource': name, 'resource_id': r['resource_id'],
                                      'service': r['service'], 'amount': round(r['amount'], 2), 'currency': currency})
                        await _note(db, owner, s['tenant_id'], s['subscription_id'], day, f"new:{s['subscription_id']}:{r['resource_id']}",
                                    f"New service started: {name} ({r['service'] or 'Azure'}) {money(r['amount'], currency)} on its first day", 'blue')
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
                   avg_daily,max_daily,currency,top,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
                (owner, s['tenant_id'], s['subscription_id'], s['tenant_name'], s['subscription_name'], day, round(days[day], 2),
                 info['limit'], info['normal'], info['spike_amount'], currency, json.dumps(top), now_iso()))
            new.append({**s, 'id': (await cursor.fetchone())[0], 'day': day, 'amount': round(days[day], 2), 'currency': currency,
                        'rule': info, 'top': top})
            await _note(db, owner, s['tenant_id'], s['subscription_id'], day, f"spike:{s['subscription_id']}:{day}",
                        f"Cost alert: {money(days[day], currency)} against limit {money(info['limit'], currency)}"
                        + (f" (top: {top[0]['resource']})" if top else ''), 'orange')
    changes = []
    if cfg.get('changes', 1):
        async with db.execute('SELECT * FROM cost_resource_changes WHERE owner_id=? AND notified=0 ORDER BY at', (owner,)) as cursor:
            changes = [dict(r) for r in await cursor.fetchall()]
        for c in changes:
            c['billing'] = names.get((c['tenant_id'], c['subscription_id']))
            c['resource'] = c['resource_id'].rstrip('/').rsplit('/', 1)[-1]
            await _note(db, owner, c['tenant_id'], c['subscription_id'], c['day'], f"change:{c['subscription_id']}:{c['event_id']}",
                        f"Resource {c['kind']}: {c['resource']} ({c['summary']}) by {c['caller'] or 'unknown'}", 'pink')
    await db.commit()
    if (new or fresh or changes) and send:
        await mail_events(db, owner, cfg, new, fresh, changes)
    elif changes:  # nothing to send (mail off): don't hold them for ever
        await db.executemany('UPDATE cost_resource_changes SET notified=1 WHERE id=?', [(c['id'],) for c in changes])
        await db.commit()
    return len(new) + len(fresh) + len(changes)


def money(amount, currency):
    return f"{currency + ' ' if currency else ''}{amount:,.2f}"


def _who(ev):
    b = ev.get('billing') or {}
    who = ' · '.join(x for x in (b.get('customer'), b.get('workload')) if x)
    return f" (billing: {who})" if who else ''


def render(events, cfg, fresh=(), changes=()):
    fresh, changes = list(fresh or []), list(changes or [])
    if changes and not events and not fresh:
        kinds = {c['kind'] for c in changes}
        verb = ' / '.join(k for k in ('created', 'changed', 'deleted') if k in kinds)
        subject = f"Azure: {len(changes)} resource{'s' if len(changes) > 1 else ''} {verb}"
    elif events and not fresh and len(events) == 1 and not changes:
        subject = f"Azure cost alert: {events[0]['subscription_name']} {money(events[0]['amount'], events[0]['currency'])} on {events[0]['day']}"
    elif fresh and not events:
        subject = f"Azure: {len(fresh)} new service{'s' if len(fresh) > 1 else ''} started billing"
    else:
        subject = f"Azure cost alert: {len(events)} over the daily limit, {len(fresh)} new service{'s' if len(fresh) != 1 else ''}"
        if changes:
            subject += f", {len(changes)} resource change{'s' if len(changes) != 1 else ''}"
    e = html.escape
    cell = "padding:6px 10px;border:1px solid #e5e7eb"
    parts = ["<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#111'>"]
    if events:
        parts.append('<p>Daily Azure cost went above the alert limit.</p>')
    for ev in events:
        r = ev['rule']
        if r['fixed']:
            how = 'fixed limit set for this subscription'
        elif r['spike_day']:
            how = (f"this day of the month spiked in the last 2 months ({money(r['spike_amount'], ev['currency'])}), "
                   f"+ {cfg['spike_pct']:g}%")
        else:
            how = f"usual day {money(r['normal'], ev['currency'])} over the last {cfg['baseline_days']} days + {cfg['avg_pct']:g}%"
        over = ev['amount'] - r['limit']
        parts.append(
            "<table style='border-collapse:collapse;margin:14px 0;width:100%;max-width:720px'>"
            f"<tr><td colspan='4' style='background:#fff7ed;border:1px solid #fed7aa;padding:8px 10px'><b>{e(ev['tenant_name'])} / {e(ev['subscription_name'])}</b>{e(_who(ev))}<br>"
            f"{e(ev['day'])}: <b style='color:#c2410c'>{e(money(ev['amount'], ev['currency']))}</b> against limit {e(money(r['limit'], ev['currency']))} "
            f"({e(money(over, ev['currency']))} over)<br><span style='color:#555;font-size:12px'>Limit = {e(how)}</span></td></tr>"
            f"<tr style='background:#f8fafc'><th style='text-align:left;{cell}'>Resource</th><th style='text-align:left;{cell}'>Service</th>"
            f"<th style='text-align:right;{cell}'>That day</th><th style='text-align:right;{cell}'>Usual per day</th></tr>")
        for t in ev['top']:
            parts.append(f"<tr><td style='{cell}'>{e(t['resource'])}</td><td style='{cell}'>{e(t['service'] or '')}</td>"
                         f"<td style='{cell};text-align:right'>{e(money(t['amount'], ev['currency']))}</td>"
                         f"<td style='{cell};text-align:right'>{e(money(t['usual'], ev['currency']))}</td></tr>")
        parts.append('</table>')
    if fresh:
        parts.append("<p><b>New services started billing</b> (not seen in the last "
                     f"{cfg['baseline_days']} days):</p><table style='border-collapse:collapse;width:100%;max-width:720px'>"
                     f"<tr style='background:#f8fafc'><th style='text-align:left;{cell}'>Tenant / subscription</th>"
                     f"<th style='text-align:left;{cell}'>Resource</th><th style='text-align:left;{cell}'>Service</th>"
                     f"<th style='text-align:left;{cell}'>First day</th><th style='text-align:right;{cell}'>Cost that day</th></tr>")
        for f in fresh:
            parts.append(f"<tr><td style='{cell}'>{e(f['tenant_name'])} / {e(f['subscription_name'])}{e(_who(f))}</td>"
                         f"<td style='{cell}'>{e(f['resource'])}</td><td style='{cell}'>{e(f['service'] or '')}</td>"
                         f"<td style='{cell}'>{e(f['day'])}</td><td style='{cell};text-align:right'>{e(money(f['amount'], f['currency']))}</td></tr>")
        parts.append('</table>')
    if changes:
        colour = {'created': '#15803d', 'changed': '#1d4ed8', 'deleted': '#b91c1c'}
        parts.append("<p><b>Resources created, changed or deleted</b> (from the Azure Activity Log):</p>"
                     "<table style='border-collapse:collapse;width:100%;max-width:820px'>"
                     f"<tr style='background:#f8fafc'><th style='text-align:left;{cell}'>When (UTC)</th>"
                     f"<th style='text-align:left;{cell}'>What</th><th style='text-align:left;{cell}'>Resource</th>"
                     f"<th style='text-align:left;{cell}'>Tenant / subscription</th><th style='text-align:left;{cell}'>By</th></tr>")
        for c in changes[:MAX_CHANGES_MAILED]:
            parts.append(f"<tr><td style='{cell}'>{e(c['at'].replace('T', ' '))}</td>"
                         f"<td style='{cell}'><b style='color:{colour.get(c['kind'], '#111')}'>{e(c['kind'].title())}</b><br>"
                         f"<span style='color:#555;font-size:12px'>{e(c['summary'])}</span></td>"
                         f"<td style='{cell}'>{e(c['resource'])}<br><span style='color:#555;font-size:12px'>{e(c['resource_group'])}</span></td>"
                         f"<td style='{cell}'>{e(c['tenant_name'])} / {e(c['subscription_name'])}{e(_who(c))}</td>"
                         f"<td style='{cell}'>{e(c['caller'] or '')}</td></tr>")
        parts.append('</table>')
        if len(changes) > MAX_CHANGES_MAILED:
            parts.append(f"<p>And {len(changes) - MAX_CHANGES_MAILED} more; all are listed in Cloudledger: Cost alerts.</p>")
    parts.append("<p style='color:#555;font-size:12px'>Recent days are still being filled in by Azure, so amounts can rise a little. "
                 'Change limits and recipients in Cloudledger: Cost alerts.</p></div>')
    return subject, ''.join(parts)


def _send(sender, recipients, subject, body):
    from azure.communication.email import EmailClient
    client = EmailClient.from_connection_string(sender[0])
    poller = client.begin_send({'senderAddress': sender[1], 'recipients': {'to': [{'address': a} for a in recipients]},
                                'content': {'subject': subject, 'html': body}})
    return poller.result(timeout=60)


def mail_error(exc):
    """A plain reason for an ACS failure, without any key or connection detail."""
    name = type(exc).__name__
    if name == 'ClientAuthenticationError':
        return ('ACS refused the sign-in (ClientAuthenticationError): the access key in the mail connection is wrong or was '
                'rotated, or the ACS resource is in a disabled subscription.')
    if name in ('HttpResponseError', 'ResourceNotFoundError'):
        return f'ACS refused the mail ({name}): check the sender address is a verified domain of this ACS resource.'
    return f'ACS could not send the mail ({name}).'


async def mail_events(db, owner, cfg, events, fresh=(), changes=()):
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
            subject, body = render(events, cfg, fresh, changes)
            try:
                await asyncio.to_thread(_send, sender, recipients, subject, body)
            except Exception as exc:  # noqa: BLE001
                error = mail_error(exc)
                log.warning('cost alert mail failed', extra={'owner': owner, 'error': type(exc).__name__})
    stamp = ('' if error else ', '.join(recipients), '' if error else now_iso(), error)
    for ev in events:
        await db.execute('UPDATE cost_alert_events SET sent_to=?, sent_at=?, error=? WHERE id=?', (*stamp, ev['id']))
    for f in fresh or []:
        await db.execute('UPDATE cost_new_resources SET sent_to=?, sent_at=?, error=? WHERE id=?', (*stamp, f['id']))
    for c in changes or []:
        await db.execute('UPDATE cost_resource_changes SET notified=1, sent_to=?, sent_at=?, error=? WHERE id=?', (*stamp, c['id']))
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
            f"<p>Alerts are sent when a day's cost goes above the usual day + {cfg['avg_pct']:g}%, or on a day of the month that "
            f"spiked in the last 2 months, above that spike + {cfg['spike_pct']:g}%. New services are reported on their first day, and resources created, changed or deleted within a few hours.</p></div>")
    try:
        await asyncio.to_thread(_send, sender, cfg['recipients'], 'Cloudledger cost alerts: test mail', body)
    except Exception as exc:  # noqa: BLE001
        return mail_error(exc)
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
    from services import cost_reader
    db = await db_module.connect(db_path)
    try:
        await ensure(db)
        try:
            # Customers whose admin approved the cost-reader app since the last
            # run are picked up here and read in this same run.
            found = await cost_reader.discover(db)
            log.info('cost-reader tenants approved', extra={'tenants': len(found)})
        except Exception:  # noqa: BLE001
            await db.rollback()
            log.exception('cost-reader discovery failed')
        for owner in await _owners(db):
            if owner in _running:
                continue
            _running.add(owner)
            try:
                user = {'account_id': owner, 'tenant_id': '', 'actor_id': owner}
                result = await asyncio.wait_for(sync_owner(db, owner, user), timeout=3 * 3600)
                log.info('cost sync done', extra={'owner': owner, 'subscriptions': result['subscriptions'], 'alerts': result['alerts']})
            except Exception:  # noqa: BLE001
                log.exception('cost sync failed', extra={'owner': owner})
            finally:
                _running.discard(owner)
    finally:
        await db.close()


async def run_forever(db_path=None):
    await asyncio.sleep(90)  # let the app finish starting
    loop = asyncio.get_running_loop()
    while True:
        started = loop.time()
        try:
            await run_once(db_path)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception('cost sync loop failed')
        # Start every COST_SYNC_MINUTES from the start of the last run, not from its
        # end, so the reads stay on a steady 15-minute beat however long one takes.
        every = max(5, int(settings.COST_SYNC_MINUTES or 15)) * 60
        await asyncio.sleep(max(60, every - (loop.time() - started)))
