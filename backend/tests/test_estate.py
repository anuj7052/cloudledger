"""All tenants view: costs of every connected tenant stored per workspace and served from the database."""
import pytest
from fastapi import HTTPException

from models.schemas import TenantInfo
from routers import estate
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'tenant_id': 't1'}
OTHER = {'account_id': 2, 'user_id': 'two', 'tenant_id': 't9'}


@pytest.mark.asyncio
async def test_refresh_stores_every_tenant_and_subscription(db, monkeypatch):  # noqa: F811
    async def tenants(user, db):
        return [TenantInfo(tenant_id='t1', tenant_name='Foetron', source='delegated'), TenantInfo(tenant_id='t2', tenant_name='Client B', source='service_principal'),
                TenantInfo(tenant_id='t3', tenant_name='Broken', source='session_token')]

    async def token(tid, user, db):
        if tid == 't3':
            raise HTTPException(401, 'Token expired for Broken.')
        return f'tok-{tid}'

    async def subs(tok):
        return {'tok-t1': [{'subscriptionId': 's1', 'displayName': 'Prod'}, {'subscriptionId': 's2', 'displayName': 'Dev'}], 'tok-t2': [{'subscriptionId': 's3', 'displayName': 'B main'}]}[tok]

    async def costs(token, subscription_id, months, group_by):
        return [{'UsageDate': 20261101, 'ServiceName': 'Virtual Machines', 'PreTaxCost': 100.0, 'Currency': 'INR'},
                {'UsageDate': 20261101, 'ServiceName': 'Storage', 'PreTaxCost': 20.5, 'Currency': 'INR'},
                {'UsageDate': 20261201, 'ServiceName': 'Virtual Machines', 'PreTaxCost': 50.0, 'Currency': 'INR'}]
    monkeypatch.setattr(estate, 'get_tenants', tenants)
    monkeypatch.setattr(estate, 'resolve_tenant_token', token)
    monkeypatch.setattr(estate, 'list_subscriptions', subs)
    monkeypatch.setattr(estate, 'query_costs', costs)
    result = await estate.refresh(USER, db)
    assert [t.get('error', '') for t in result['tenants']][:2] == ['', ''] and 'expired' in result['tenants'][2]['error']
    got = await estate.costs(USER, db)
    assert len({(r['tenant_id'], r['subscription_id']) for r in got['rows']}) == 3
    assert round(sum(r['amount'] for r in got['rows'] if r['tenant_id'] == 't1'), 2) == 341.0
    assert {t['tenant_name']: t['error'] for t in got['tenants']}['Broken'].startswith('Token expired')
    # Refreshing again replaces, never doubles.
    await estate.refresh(USER, db)
    assert round(sum(r['amount'] for r in (await estate.costs(USER, db))['rows']), 2) == 511.5
    assert (await estate.costs(OTHER, db))['rows'] == []
