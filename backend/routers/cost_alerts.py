"""Cost alerts: daily cost per resource for every tenant, per-day limits and mail alerts.

GET  /api/cost-alerts                       setup, every subscription with its limit, recent alerts
PUT  /api/cost-alerts/settings              recipients, percentages, on/off
PUT  /api/cost-alerts/subscriptions/{t}/{s} alert on/off or a fixed limit for one subscription
POST /api/cost-alerts/refresh               read Azure now (includes your signed-in tenant), then check
POST /api/cost-alerts/test-mail             send a test mail to the recipients
"""
import asyncio
import logging
from typing import List, Optional

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.dependencies import get_current_user, require_workspace_admin
from core import db as db_module
from core.config import settings
from core.db import get_db
from services import cost_alerts, workspace_config

router = APIRouter(prefix='/api/cost-alerts', tags=['Cost alerts'])
log = logging.getLogger(__name__)


class SettingsBody(BaseModel):
    enabled: Optional[bool] = None
    new_services: Optional[bool] = None
    changes: Optional[bool] = None
    recipients: Optional[List[str]] = None
    avg_pct: Optional[float] = None
    spike_pct: Optional[float] = None
    baseline_days: Optional[int] = None
    spike_days: Optional[int] = None


class SubBody(BaseModel):
    enabled: bool = True
    fixed_limit: Optional[float] = None


@router.get('')
async def get_alerts(user=Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    owner = user['account_id']
    await cost_alerts.ensure(db)
    async with db.execute('SELECT id,tenant_id,subscription_id,tenant_name,subscription_name,day,amount,threshold,avg_daily,max_daily,'
                          'currency,top,sent_to,sent_at,error,created_at FROM cost_alert_events WHERE owner_id=? ORDER BY day DESC, id DESC LIMIT 100',
                          (owner,)) as cursor:
        events = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT id,tenant_id,subscription_id,tenant_name,subscription_name,resource_id,service,day,amount,currency,'
                          'sent_to,sent_at,error FROM cost_new_resources WHERE owner_id=? ORDER BY day DESC, id DESC LIMIT 100',
                          (owner,)) as cursor:
        new_services = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT id,tenant_id,subscription_id,tenant_name,subscription_name,at,day,kind,resource_id,resource_group,'
                          'summary,caller,sent_to,sent_at,error FROM cost_resource_changes WHERE owner_id=? ORDER BY at DESC, id DESC LIMIT 200',
                          (owner,)) as cursor:
        changes = [dict(r) for r in await cursor.fetchall()]
    return {
        'changes': changes,
        'new_services': new_services,
        'settings': await cost_alerts.get_settings(db, owner),
        'subscriptions': await cost_alerts.overview(db, owner),
        'events': events,
        'mail_ready': bool(await workspace_config.mail_sender(owner)),
        'running': owner in cost_alerts._running,
        'sync_minutes': max(5, int(settings.COST_SYNC_MINUTES or 15)),
    }


@router.get('/summary')
async def summary(user=Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    """Alerts in the last 7 days, for the dashboard. Stored data only."""
    from datetime import date, timedelta
    owner = user['account_id']
    await cost_alerts.ensure(db)
    since = (date.today() - timedelta(days=7)).isoformat()
    async with db.execute('SELECT tenant_name, subscription_name, day, amount, threshold, currency FROM cost_alert_events '
                          'WHERE owner_id=? AND day>=? ORDER BY day DESC, amount DESC', (owner, since)) as cursor:
        spikes = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT tenant_name, subscription_name, resource_id, service, day, amount, currency FROM cost_new_resources '
                          'WHERE owner_id=? AND day>=? ORDER BY day DESC, amount DESC', (owner, since)) as cursor:
        fresh = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT COUNT(*) FROM cost_sync WHERE owner_id=?', (owner,)) as cursor:
        tracked = (await cursor.fetchone())[0]
    return {'spikes': spikes[:10], 'spike_count': len(spikes), 'new_services': fresh[:10], 'new_count': len(fresh), 'tracked': tracked}


@router.put('/settings', dependencies=[Depends(require_workspace_admin)])
async def put_settings(body: SettingsBody, user=Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    await cost_alerts.ensure(db)
    data = body.model_dump(exclude_none=True)
    if 'recipients' in data:
        bad = [r for r in data['recipients'] if r.strip() and not cost_alerts.EMAIL.match(r.strip())]
        if bad:
            raise HTTPException(422, f'Not a mail address: {bad[0]}')
    return await cost_alerts.save_settings(db, user['account_id'], data)


@router.put('/subscriptions/{tenant_id}/{subscription_id}', dependencies=[Depends(require_workspace_admin)])
async def put_subscription(tenant_id: str, subscription_id: str, body: SubBody,
                           user=Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    owner = user['account_id']
    await cost_alerts.ensure(db)
    async with db.execute('SELECT 1 FROM cost_sync WHERE owner_id=? AND tenant_id=? AND subscription_id=?',
                          (owner, tenant_id, subscription_id)) as cursor:
        if not await cursor.fetchone():
            raise HTTPException(404, 'This subscription has not been read yet.')
    await cost_alerts.save_sub(db, owner, tenant_id, subscription_id, body.enabled, body.fixed_limit)
    return {'ok': True}


async def _refresh(owner, user):
    from services.coverage import SERVED
    SERVED.set(None)  # not a page load: always read Azure, never saved figures
    db = await db_module.connect()
    try:
        await cost_alerts.ensure(db)
        await asyncio.wait_for(cost_alerts.sync_owner(db, owner, user, include_signed_in=True), timeout=1800)
    except Exception:  # noqa: BLE001
        log.exception('cost refresh failed', extra={'owner': owner})
    finally:
        cost_alerts._running.discard(owner)
        await db.close()


@router.post('/refresh', status_code=202, dependencies=[Depends(require_workspace_admin)])
async def refresh(user=Depends(get_current_user)):
    owner = user['account_id']
    if owner in cost_alerts._running:
        return {'started': False, 'running': True}
    cost_alerts._running.add(owner)
    asyncio.create_task(_refresh(owner, dict(user)))
    return {'started': True, 'running': True}


@router.post('/test-mail', dependencies=[Depends(require_workspace_admin)])
async def test_mail(user=Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)):
    await cost_alerts.ensure(db)
    error = await cost_alerts.send_test(db, user['account_id'])
    if error:
        raise HTTPException(400, error)
    return {'ok': True}
