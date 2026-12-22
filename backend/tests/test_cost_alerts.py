"""Per-day cost alerts: the limit, storing, alerting once, mail and the routes."""
from datetime import date, timedelta

import pytest

from services import cost_alerts, workspace_config
from tests.test_tenant_isolation import (  # noqa: F401  (fixtures)
    ALICE_OID, ALICE_TENANT, BOB_OID, BOB_TENANT, client, identity, isolated_db, two_customers,
)

CFG = dict(cost_alerts.DEFAULTS)


@pytest.fixture(autouse=True)
def no_azure_probe(monkeypatch):
    """Tests never reach Azure: the totals check fails, so a full read runs."""
    import services.cost_client as cc

    async def offline(*a, **k):
        raise RuntimeError('offline')
    monkeypatch.setattr(cc, 'query_daily_totals', offline)
TODAY = date(2026, 12, 15)


def flat(value, days=60, end=TODAY):
    return {(end - timedelta(days=i)).isoformat(): value for i in range(1, days + 1)}


def test_normal_day_limit_is_daily_amount_plus_25_percent():
    info = cost_alerts.limit_for(flat(1000), TODAY.isoformat(), CFG)
    assert info['normal'] == 1000 and info['limit'] == 1250 and not info['spike_day'] and info['spike_days'] == []


def test_same_day_spike_in_last_two_months_sets_that_days_limit():
    days = flat(1000, days=80)
    days['2026-11-01'] = 2000
    days['2026-10-01'] = 1800
    info = cost_alerts.limit_for(days, '2026-12-01', CFG)
    assert info['spike_day'] and info['spike_amount'] == 2000 and info['limit'] == 2200
    assert info['spike_days'] == [{'day_of_month': 1, 'amount': 2000.0, 'dates': ['2026-10-01', '2026-11-01'], 'limit': 2200.0}]
    # any other day keeps the normal limit
    assert cost_alerts.limit_for(days, '2026-12-02', CFG)['limit'] == 1250


def test_month_end_spikes_match_the_last_day_of_other_months():
    days = flat(1000, days=70, end=date(2026, 12, 31))
    days['2026-11-30'] = 3000
    info = cost_alerts.limit_for(days, '2026-12-31', CFG)
    assert info['spike_day'] and info['limit'] == 3300


def test_one_big_day_does_not_raise_the_daily_amount():
    days = flat(1000)
    days[(TODAY - timedelta(days=5)).isoformat()] = 9000
    assert cost_alerts.limit_for(days, TODAY.isoformat(), CFG)['normal'] == 1000


def test_too_little_history_gives_no_limit_unless_fixed():
    days = flat(1000, days=5)
    assert cost_alerts.limit_for(days, TODAY.isoformat(), CFG) is None
    assert cost_alerts.limit_for(days, TODAY.isoformat(), CFG, fixed=900)['limit'] == 900


def test_recipients_are_cleaned():
    assert cost_alerts.clean_recipients([' A@x.com', 'a@x.com', 'bad', '']) == ['a@x.com']


async def seed(db, owner, totals):
    await db.execute("INSERT INTO cost_sync(owner_id,tenant_id,subscription_id,tenant_name,subscription_name,synced_at) VALUES(?,?,?,?,?,?)",
                     (owner, 't1', 's1', 'Customer A', 'Prod', '2026-12-15T00:00:00+00:00'))
    for day, amount in totals.items():
        await db.execute("INSERT INTO cost_daily(owner_id,tenant_id,subscription_id,day,resource_id,service,amount,currency) VALUES(?,?,?,?,?,?,?,?)",
                         (owner, 't1', 's1', day, '/subscriptions/s1/resourcegroups/rg/providers/x/vm1', 'Virtual Machines', amount, 'INR'))
    await db.commit()


async def test_breach_alerts_once_and_mails(isolated_db, two_customers, monkeypatch):
    owner = two_customers['alice']['id']
    days = flat(1000, days=63)
    days[(TODAY - timedelta(days=1)).isoformat()] = 1300   # over 1250
    days[(TODAY - timedelta(days=3)).isoformat()] = 1100   # under 1250
    await seed(isolated_db, owner, days)
    await cost_alerts.save_settings(isolated_db, owner, {'recipients': ['ops@x.com']})
    sent = []

    async def sender(o):
        return ('conn', 'alerts@x.com')
    monkeypatch.setattr(workspace_config, 'mail_sender', sender)
    monkeypatch.setattr(cost_alerts, '_send', lambda s, to, subj, body: sent.append((to, subj, body)))

    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 1
    assert len(sent) == 1 and sent[0][0] == ['ops@x.com'] and '1,300.00' in sent[0][2] and 'vm1' in sent[0][2]
    # second run: same day is not alerted again
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 0
    assert len(sent) == 1
    async with isolated_db.execute('SELECT sent_to, error, threshold FROM cost_alert_events') as c:
        row = await c.fetchone()
    assert row['sent_to'] == 'ops@x.com' and row['error'] == '' and row['threshold'] == 1250


async def test_disabled_subscription_and_missing_recipients(isolated_db, two_customers, monkeypatch):
    owner = two_customers['alice']['id']
    days = flat(1000, days=63)
    days[(TODAY - timedelta(days=1)).isoformat()] = 5000
    await seed(isolated_db, owner, days)
    await cost_alerts.save_sub(isolated_db, owner, 't1', 's1', False, None)
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 0
    await cost_alerts.save_sub(isolated_db, owner, 't1', 's1', True, None)
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 1
    async with isolated_db.execute('SELECT error FROM cost_alert_events') as c:
        assert 'No recipients' in (await c.fetchone())['error']


async def test_sync_stores_daily_per_resource(isolated_db, two_customers, monkeypatch):
    owner = two_customers['alice']['id']
    calls = []

    async def fake_daily(token, sub, start, end, group_by=None, timeout=90, filters=None):
        calls.append((start, end, group_by))
        return [{'UsageDate': 20261214, 'ResourceId': '/SUBS/s1/VM1', 'ServiceName': 'VM', 'PreTaxCost': 10, 'Currency': 'INR'},
                {'UsageDate': 20261214, 'ResourceId': '/subs/s1/vm1', 'ServiceName': 'VM', 'PreTaxCost': 5, 'Currency': 'INR'},
                {'UsageDate': 20261213, 'ResourceId': '', 'ServiceName': 'Support', 'PreTaxCost': 2, 'Currency': 'INR'}]
    import services.cost_client as cc
    monkeypatch.setattr(cc, 'query_daily_usage', fake_daily)
    totals = [[{'UsageDate': 20261214, 'PreTaxCost': 15}]]

    async def fake_totals(token, sub, start, end):
        return totals[0]
    monkeypatch.setattr(cc, 'query_daily_totals', fake_totals)
    await cost_alerts.ensure(isolated_db)
    n = await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY)
    assert n == 2 and calls[0][2] == ['ResourceId', 'ServiceName']
    days, currency = await cost_alerts.series(isolated_db, owner, 't1', 's1')
    assert days == {'2026-12-14': 15.0, '2026-12-13': 2.0} and currency == 'INR'
    # next read only refetches the last few days
    await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY)
    assert calls[1][0] == '2026-12-10'
    # totals unchanged since that read: the per-resource query is skipped
    assert await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY) == 0
    assert len(calls) == 2
    # Azure published new figures: read again
    totals[0] = [{'UsageDate': 20261214, 'PreTaxCost': 18}]
    await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY)
    assert len(calls) == 3


def test_routes_are_per_workspace(client, two_customers, monkeypatch):
    client.act_as(identity(two_customers['alice'], ALICE_OID, ALICE_TENANT))
    r = client.put('/api/v1/cost-alerts/settings', json={'recipients': ['ops@x.com'], 'avg_pct': 30})
    assert r.status_code == 200 and r.json()['avg_pct'] == 30
    assert client.put('/api/v1/cost-alerts/settings', json={'recipients': ['nope']}).status_code == 422
    assert client.get('/api/v1/cost-alerts').json()['settings']['recipients'] == ['ops@x.com']
    assert client.put('/api/v1/cost-alerts/subscriptions/t1/s1', json={'enabled': False}).status_code == 404
    client.act_as(identity(two_customers['bob'], BOB_OID, BOB_TENANT))
    assert client.get('/api/v1/cost-alerts').json()['settings']['recipients'] == []


async def test_monthly_refresh_runs_once_a_day(isolated_db, two_customers):
    owner = two_customers['alice']['id']
    assert await cost_alerts._monthly_due(isolated_db, owner, 't1')
    await isolated_db.execute("INSERT INTO billing_estate_sync(owner_id,tenant_id,tenant_name,synced_at) VALUES(?,?,?,?)",
                              (owner, 't1', 'A', cost_alerts.now_iso()))
    assert not await cost_alerts._monthly_due(isolated_db, owner, 't1')



async def test_new_service_is_mailed_once_and_noted(isolated_db, two_customers, monkeypatch):
    owner = two_customers['alice']['id']
    await seed(isolated_db, owner, flat(1000, days=63))
    day = (TODAY - timedelta(days=1)).isoformat()
    await isolated_db.execute("INSERT INTO cost_daily(owner_id,tenant_id,subscription_id,day,resource_id,service,amount,currency) VALUES(?,?,?,?,?,?,?,?)",
                              (owner, 't1', 's1', day, '/subscriptions/s1/providers/x/new-sql', 'SQL Database', 40, 'INR'))
    await isolated_db.commit()
    await cost_alerts.save_settings(isolated_db, owner, {'recipients': ['ops@x.com']})
    sent = []

    async def sender(o):
        return ('conn', 'alerts@x.com')
    monkeypatch.setattr(workspace_config, 'mail_sender', sender)
    monkeypatch.setattr(cost_alerts, '_send', lambda s, to, subj, body: sent.append((subj, body)))
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 1
    assert 'new service' in sent[0][0] and 'new-sql' in sent[0][1]
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 0
    async with isolated_db.execute("SELECT body, color FROM cost_notes WHERE source='alert'") as c:
        notes = await c.fetchall()
    assert len(notes) == 1 and 'new-sql' in notes[0]['body'] and notes[0]['color'] == 'blue'


def test_auth_error_explains_without_secrets():
    class ClientAuthenticationError(Exception):
        pass
    msg = cost_alerts.mail_error(ClientAuthenticationError('endpoint=https://x;accesskey=SECRET'))
    assert 'disabled subscription' in msg and 'SECRET' not in msg


def _entry(op, rid, status='Succeeded', code='OK', at='2026-12-15T05:00:00Z', eid='e1', corr='c1', caller='ops@x.com'):
    return {'eventDataId': eid, 'eventTimestamp': at, 'operationName': {'value': op}, 'status': {'value': status},
            'resourceId': rid, 'resourceGroupName': 'rg1', 'caller': caller, 'correlationId': corr,
            'properties': {'statusCode': code}}


def test_activity_entries_become_created_changed_deleted():
    vm = '/subscriptions/s1/resourceGroups/rg1/providers/Microsoft.Compute/virtualMachines/vm1'
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/write', vm, code='Created'))['kind'] == 'created'
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/write', vm))['kind'] == 'changed'
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/delete', vm))['kind'] == 'deleted'
    # not changes: a started (not finished) write, a read, an action, a deployment record, a role assignment
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/write', vm, status='Started')) is None
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/read', vm)) is None
    assert cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/start/action', vm)) is None
    assert cost_alerts.change_of(_entry('Microsoft.Resources/deployments/write', vm)) is None
    assert cost_alerts.change_of(_entry('Microsoft.Authorization/roleAssignments/write', vm)) is None


def test_one_operation_on_one_resource_is_one_record():
    vm = '/subscriptions/s1/resourceGroups/rg1/providers/Microsoft.Compute/virtualMachines/vm1'
    rows = [cost_alerts.change_of(_entry('Microsoft.Compute/virtualMachines/write', vm, eid=f'e{i}')) for i in range(3)]
    assert len(cost_alerts.collapse(rows)) == 1


async def test_resource_changes_are_read_after_the_first_run_and_mailed_once(isolated_db, two_customers, monkeypatch):
    from datetime import datetime, timezone
    from services import activity
    owner = two_customers['alice']['id']
    await cost_alerts.ensure(isolated_db)
    await seed(isolated_db, owner, flat(1000, days=5))
    await cost_alerts.save_settings(isolated_db, owner, {'recipients': ['ops@x.com']})
    vm = '/subscriptions/s1/resourceGroups/rg1/providers/Microsoft.Compute/virtualMachines/vm-new'
    calls = []

    async def fake_fetch(token, sub, **kw):
        calls.append(kw)
        return [_entry('Microsoft.Compute/virtualMachines/write', vm, code='Created', eid='a'),
                _entry('Microsoft.Compute/virtualMachines/write', vm, code='Created', eid='b'),
                _entry('Microsoft.Sql/servers/databases/write', vm + 'db', eid='c', corr='c2')]
    monkeypatch.setattr(activity, 'fetch_activity', fake_fetch)
    t0 = datetime(2026, 12, 15, 0, tzinfo=timezone.utc)
    # first run: only sets the starting point, nothing read or mailed
    assert await cost_alerts.sync_changes(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', now=t0) == 0 and not calls
    assert await cost_alerts.sync_changes(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', now=t0 + timedelta(hours=6)) == 2
    assert calls[0]['start'] == t0 - timedelta(minutes=15)
    # read again (overlap): nothing new
    assert await cost_alerts.sync_changes(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', now=t0 + timedelta(hours=12)) == 0
    await isolated_db.commit()
    sent = []

    async def sender(o):
        return ('conn', 'alerts@x.com')
    monkeypatch.setattr(workspace_config, 'mail_sender', sender)
    monkeypatch.setattr(cost_alerts, '_send', lambda s, to, subj, body: sent.append((subj, body)))
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 2
    assert 'created / changed' in sent[0][0] and 'vm-new' in sent[0][1] and 'ops@x.com' in sent[0][1]
    assert await cost_alerts.check_owner(isolated_db, owner, today=TODAY) == 0
    async with isolated_db.execute("SELECT color FROM cost_notes WHERE source='alert'") as c:
        assert {r['color'] for r in await c.fetchall()} == {'pink'}


async def test_activity_log_without_permission_is_reported(isolated_db, two_customers, monkeypatch):
    import httpx
    from datetime import datetime, timezone
    from services import activity
    owner = two_customers['alice']['id']
    await cost_alerts.ensure(isolated_db)
    await seed(isolated_db, owner, flat(1000, days=5))
    req = httpx.Request('GET', 'https://management.azure.com/x')

    async def denied(*a, **kw):
        raise httpx.HTTPStatusError('no', request=req, response=httpx.Response(403, request=req))
    monkeypatch.setattr(activity, 'fetch_activity', denied)
    t0 = datetime(2026, 12, 15, tzinfo=timezone.utc)
    await cost_alerts.sync_changes(isolated_db, owner, 't1', 'A', 's1', 'Prod', 'tok', now=t0)
    await cost_alerts.sync_changes(isolated_db, owner, 't1', 'A', 's1', 'Prod', 'tok', now=t0 + timedelta(hours=6))
    async with isolated_db.execute('SELECT changes_error FROM cost_sync WHERE owner_id=?', (owner,)) as c:
        assert 'Reader' in (await c.fetchone())[0]


async def test_every_tenant_is_read_and_a_slow_one_does_not_block_the_rest(isolated_db, two_customers, monkeypatch):
    import asyncio
    from models.schemas import TenantInfo
    import routers.tenants as tenants_router
    import services.azure_mgmt as mgmt
    import services.token_resolver as resolver
    owner = two_customers['alice']['id']
    await cost_alerts.ensure(isolated_db)

    async def tenants(user, db):
        return [TenantInfo(tenant_id=t, tenant_name=t.upper(), source='cost_reader') for t in ('slow', 'fast1', 'fast2')]

    async def token(tenant, user, db):
        return f'tok-{tenant}'

    async def subs(tok):
        return [{'subscriptionId': f'{tok}-sub', 'displayName': 'Sub'}]
    read = []

    async def sync_sub(db, owner_, tenant, name, sid, sname, tok, today=None):
        if tenant == 'slow':
            await asyncio.sleep(5)
        read.append(tenant)
        return 1

    async def due(*a):
        return False
    monkeypatch.setattr(tenants_router, 'get_tenants', tenants)
    monkeypatch.setattr(resolver, 'resolve_tenant_token', token)
    monkeypatch.setattr(mgmt, 'list_subscriptions', subs)
    monkeypatch.setattr(cost_alerts, 'sync_subscription', sync_sub)
    monkeypatch.setattr(cost_alerts, '_monthly_due', due)
    monkeypatch.setattr(cost_alerts, 'TENANT_TIMEOUT', 0.2)
    await cost_alerts.save_settings(isolated_db, owner, {'changes': False})
    user = {'account_id': owner, 'tenant_id': '', 'actor_id': owner}
    result = await cost_alerts.sync_owner(isolated_db, owner, user)
    assert read == ['fast1', 'fast2'] and result['subscriptions'] == 2
    assert any(e.startswith('SLOW: took longer') for e in result['errors'])


@pytest.mark.asyncio
async def test_background_run_never_holds_the_database_while_waiting_for_azure(isolated_db, monkeypatch):  # noqa: F811
    """Pages failed with 'database is locked' every 15 minutes while the run waited on Azure."""
    import sqlite3
    from core import db as db_module
    from services import cost_reader
    seen = []

    def another_page_writes(where):
        con = sqlite3.connect(db_module.DB_PATH, timeout=0)
        try:
            con.execute('BEGIN IMMEDIATE')
            con.rollback()
            seen.append(where)
        finally:
            con.close()

    async def discover(db):
        another_page_writes('discovery')
        return {}

    async def sync_owner(db, owner, user, **k):
        another_page_writes('read')
        return {'subscriptions': 0, 'alerts': 0}

    async def owners(db):
        return [1]
    monkeypatch.setattr(cost_reader, 'discover', discover)
    monkeypatch.setattr(cost_alerts, 'sync_owner', sync_owner)
    monkeypatch.setattr(cost_alerts, '_owners', owners)
    await cost_alerts.run_once(db_module.DB_PATH)
    assert seen == ['discovery', 'read']
