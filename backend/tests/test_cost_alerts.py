"""Per-day cost alerts: the limit, storing, alerting once, mail and the routes."""
from datetime import date, timedelta

import pytest

from services import cost_alerts, workspace_config
from tests.test_tenant_isolation import (  # noqa: F401  (fixtures)
    ALICE_OID, ALICE_TENANT, BOB_OID, BOB_TENANT, client, identity, isolated_db, two_customers,
)

CFG = dict(cost_alerts.DEFAULTS)
TODAY = date(2026, 12, 15)


def flat(value, days=60, end=TODAY):
    return {(end - timedelta(days=i)).isoformat(): value for i in range(1, days + 1)}


def test_limit_is_average_plus_25_percent():
    info = cost_alerts.limit_for(flat(1000), TODAY.isoformat(), CFG)
    assert info['avg'] == 1000 and info['by_avg'] == 1250 and info['limit'] == 1250


def test_spike_last_month_raises_the_limit_to_spike_plus_10_percent():
    days = flat(1000)
    days[(TODAY - timedelta(days=12)).isoformat()] = 2000
    info = cost_alerts.limit_for(days, TODAY.isoformat(), CFG)
    assert info['max'] == 2000 and info['limit'] == 2200


def test_spike_older_than_a_month_counts_only_in_the_average():
    days = flat(1000)
    days[(TODAY - timedelta(days=45)).isoformat()] = 2000
    info = cost_alerts.limit_for(days, TODAY.isoformat(), CFG)
    assert info['max'] == 1000 and info['limit'] == pytest.approx(1270.83, abs=0.01)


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
    days[(TODAY - timedelta(days=3)).isoformat()] = 1100   # under (and raises the spike limit to 1210, still below 1250)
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
    assert row['sent_to'] == 'ops@x.com' and row['error'] == '' and row['threshold'] == 1252.08  # (59 x 1000 + 1100) / 60 x 1.25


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
    n = await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY)
    assert n == 2 and calls[0][2] == ['ResourceId', 'ServiceName']
    days, currency = await cost_alerts.series(isolated_db, owner, 't1', 's1')
    assert days == {'2026-12-14': 15.0, '2026-12-13': 2.0} and currency == 'INR'
    # next read only refetches the last few days
    await cost_alerts.sync_subscription(isolated_db, owner, 't1', 'Customer A', 's1', 'Prod', 'tok', today=TODAY)
    assert calls[1][0] == '2026-12-10'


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
