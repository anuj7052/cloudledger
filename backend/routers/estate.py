"""All tenants, all subscriptions: monthly Azure cost for every tenant this workspace
has connected, stored in the database so the view opens instantly.

GET  /api/estate/costs     what is stored (no Azure call)
POST /api/estate/refresh   read Cost Management for every tenant / subscription and store it

Rows are keyed by owner_id (the workspace), and only tenants this workspace
registered (its own sign-in tenant, its service principals and pasted tokens)
are read, so one workspace never sees another's estate.
"""
import asyncio
from datetime import datetime, timezone

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from auth.dependencies import get_current_user
from core.db import get_db
from routers.tenants import get_tenants
from services.analysis import _parse_usage_date
from services.azure_mgmt import list_subscriptions
from services.cost_client import friendly_error, gather_by_subscription, query_costs
from services.token_resolver import resolve_tenant_token

router = APIRouter(prefix='/api/estate', tags=['All tenants'])
MONTHS = 12
_running: set = set()


def month_rows(records):
    """{(period, service): (amount, currency)} from Cost Management records."""
    out = {}
    for r in records:
        period = _parse_usage_date(r.get('BillingMonth') or r.get('UsageDate') or r.get('Date') or '19700101')
        service = r.get('ServiceName') or 'Other'
        amount, currency = out.get((period, service), (0.0, r.get('Currency') or ''))
        out[(period, service)] = (amount + float(r.get('PreTaxCost') or r.get('Cost') or 0), currency or r.get('Currency') or '')
    return out


async def refresh_tenant(db, owner, user, tenant):
    tid, name = tenant.tenant_id, tenant.tenant_name or tenant.tenant_id
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    try:
        token = await resolve_tenant_token(tid, user, db)
        subs = [s for s in await list_subscriptions(token) if (s.get('state') or 'Enabled') != 'Disabled']
    except HTTPException as err:
        error = str(err.detail)
        subs = None
    except Exception as err:  # Azure unreachable, token expired, ...
        error = friendly_error(err)
        subs = None
    if subs is None:
        await db.execute('INSERT INTO billing_estate_sync(owner_id,tenant_id,tenant_name,synced_at,error) VALUES(?,?,?,?,?) ON CONFLICT(owner_id,tenant_id) DO UPDATE SET tenant_name=excluded.tenant_name,error=excluded.error',
                         (owner, tid, name, now, error[:500]))
        await db.commit()
        return {'tenant_id': tid, 'error': error}
    names = {s.get('subscriptionId'): s.get('displayName') or s.get('subscriptionId') for s in subs}

    async def read(sub_id):
        records = await query_costs(token=token, subscription_id=sub_id, months=MONTHS, group_by=['ServiceName'])
        return [{**r, 'SubscriptionId': sub_id} for r in records]
    records, errors = await gather_by_subscription(list(names), read)
    by_sub = {}
    for r in records:
        by_sub.setdefault(r['SubscriptionId'], []).append(r)
    failed = {e.get('subscription_id') for e in errors}
    for sub_id, sub_name in names.items():
        if sub_id in failed:
            continue  # keep what was stored before
        await db.execute('DELETE FROM billing_estate_costs WHERE owner_id=? AND tenant_id=? AND subscription_id=?', (owner, tid, sub_id))
        for (period, service), (amount, currency) in month_rows(by_sub.get(sub_id, [])).items():
            await db.execute('INSERT INTO billing_estate_costs(owner_id,tenant_id,subscription_id,period,service,tenant_name,subscription_name,amount,currency,synced_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                             (owner, tid, sub_id, period, service, name, sub_name, round(amount, 4), currency, now))
    error = f'{len(failed)} of {len(names)} subscriptions could not be read.' if failed else ''
    await db.execute('INSERT INTO billing_estate_sync(owner_id,tenant_id,tenant_name,subscriptions,synced_at,error) VALUES(?,?,?,?,?,?) ON CONFLICT(owner_id,tenant_id) DO UPDATE SET tenant_name=excluded.tenant_name,subscriptions=excluded.subscriptions,synced_at=excluded.synced_at,error=excluded.error',
                     (owner, tid, name, len(names), now, error))
    await db.commit()
    return {'tenant_id': tid, 'subscriptions': len(names), 'error': error}


@router.post('/refresh')
async def refresh(current_user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    owner = current_user['account_id']
    if owner in _running:
        raise HTTPException(409, 'A refresh is already running. It finishes on its own.')
    _running.add(owner)
    try:
        tenants = await get_tenants(current_user, db)
        results = []
        for tenant in tenants:
            results.append(await asyncio.wait_for(refresh_tenant(db, owner, current_user, tenant), timeout=240))
        return {'tenants': results}
    except TimeoutError:
        raise HTTPException(504, 'Azure is slow to answer. What was read is saved; refresh again to continue.') from None
    finally:
        _running.discard(owner)


@router.get('/costs')
async def costs(current_user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    owner = current_user['account_id']
    async with db.execute('SELECT tenant_id,tenant_name,subscription_id,subscription_name,period,service,amount,currency FROM billing_estate_costs WHERE owner_id=? ORDER BY period', (owner,)) as cursor:
        rows = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_id,tenant_name,subscriptions,synced_at,error FROM billing_estate_sync WHERE owner_id=? ORDER BY tenant_name', (owner,)) as cursor:
        tenants = [dict(r) for r in await cursor.fetchall()]
    return {'rows': rows, 'tenants': tenants, 'running': owner in _running}
