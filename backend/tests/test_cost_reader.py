"""Customer tenants through the cost-reader app (managed identity, federated, no secret)."""
import pytest

from core.config import settings
from services import cost_reader, workspace_config
from services.token_resolver import resolve_tenant_token
from tests.test_tenant_isolation import (  # noqa: F401  (fixtures)
    ALICE_OID, BOB_OID, BOB_TENANT, ALICE_TENANT, client, identity, isolated_db, two_customers,
)

APP = '11111111-2222-4333-8444-555555555555'
MI = '66666666-7777-4888-9999-aaaaaaaaaaaa'
CUSTOMER = 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff'


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.is_error = status >= 400

    def json(self):
        return self._body


class FakeClient:
    """Records every call; the identity endpoint and the token endpoint answer."""
    calls = []
    token_status, token_body = 200, {'access_token': 'customer-token', 'expires_in': 3600}

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None, params=None):
        FakeClient.calls.append(('get', url, params))
        return FakeResponse(200, {'access_token': 'mi-assertion'})

    async def post(self, url, data=None):
        FakeClient.calls.append(('post', url, data))
        return FakeResponse(FakeClient.token_status, FakeClient.token_body)


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.setattr(settings, 'COST_READER_CLIENT_ID', APP)
    monkeypatch.setattr(settings, 'COST_READER_MI_CLIENT_ID', MI)
    monkeypatch.setenv('IDENTITY_ENDPOINT', 'http://identity.local/msi/token')
    monkeypatch.setenv('IDENTITY_HEADER', 'header-value')
    monkeypatch.setattr(cost_reader.httpx, 'AsyncClient', FakeClient)
    FakeClient.calls = []
    FakeClient.token_status, FakeClient.token_body = 200, {'access_token': 'customer-token', 'expires_in': 3600}
    cost_reader._cache.clear()
    cost_reader._found.update(at=0.0, approved={}, waiting={}, errors=[], names={})
    yield
    cost_reader._cache.clear()
    cost_reader._found.update(at=0.0, approved={}, waiting={}, errors=[], names={})


async def test_token_uses_the_managed_identity_as_assertion(reader):
    assert await cost_reader.token(CUSTOMER.upper()) == 'customer-token'
    (_, _, mi_params), (_, url, data) = FakeClient.calls
    assert mi_params['resource'] == 'api://AzureADTokenExchange' and mi_params['client_id'] == MI
    assert url == f'https://login.microsoftonline.com/{CUSTOMER}/oauth2/v2.0/token'
    assert data['client_id'] == APP and data['client_assertion'] == 'mi-assertion'
    assert data['scope'] == 'https://management.azure.com/.default'
    assert 'client_secret' not in data
    # cached: no second round trip
    assert await cost_reader.token(CUSTOMER) == 'customer-token'
    assert len(FakeClient.calls) == 2


async def test_not_approved_gives_a_plain_reason(reader):
    FakeClient.token_status, FakeClient.token_body = 400, {'error': 'invalid_client', 'error_codes': [7000229]}
    with pytest.raises(cost_reader.CostReaderError, match='not approved'):
        await cost_reader.token(CUSTOMER)


async def test_not_configured_or_outside_azure(monkeypatch):
    monkeypatch.setattr(settings, 'COST_READER_CLIENT_ID', '')
    assert not cost_reader.configured() and cost_reader.consent_url() == ''
    with pytest.raises(cost_reader.CostReaderError):
        await cost_reader.token(CUSTOMER)
    monkeypatch.setattr(settings, 'COST_READER_CLIENT_ID', APP)
    monkeypatch.setattr(settings, 'COST_READER_MI_CLIENT_ID', MI)
    monkeypatch.delenv('IDENTITY_ENDPOINT', raising=False)
    cost_reader._cache.clear()
    with pytest.raises(cost_reader.CostReaderError, match='App Service'):
        await cost_reader.token(CUSTOMER)


def test_connect_lists_and_removes(client, two_customers, reader, monkeypatch):
    async def subs(token):
        assert token == 'customer-token'
        return [{'subscriptionId': 's1'}, {'subscriptionId': 's2'}, {'subscriptionId': 's3'}]
    import routers.tenants as tenants_router
    monkeypatch.setattr(tenants_router, 'list_subscriptions', subs)
    client.act_as(identity(two_customers['alice'], ALICE_OID, ALICE_TENANT))

    status = client.get('/api/v1/tenants/cost-reader').json()
    assert status['configured'] and status['allowed'] and status['app_id'] == APP

    r = client.post('/api/v1/tenants/cost-reader', json={'tenant_id': CUSTOMER, 'tenant_name': 'Customer A'})
    assert r.status_code == 201, r.text
    assert r.json()['subscription_count'] == 3 and r.json()['source'] == 'cost_reader'

    listed = {t['tenant_id']: t['source'] for t in client.get('/api/v1/tenants').json()}
    assert listed[CUSTOMER] == 'cost_reader'

    assert client.delete(f'/api/v1/tenants/{CUSTOMER}').status_code == 204
    assert CUSTOMER not in {t['tenant_id'] for t in client.get('/api/v1/tenants').json()}


def test_bad_tenant_id_is_refused(client, two_customers, reader):
    client.act_as(identity(two_customers['alice'], ALICE_OID, ALICE_TENANT))
    assert client.post('/api/v1/tenants/cost-reader', json={'tenant_id': 'not-a-guid'}).status_code == 422
    assert FakeClient.calls == []


def test_other_workspaces_cannot_use_foetrons_identity(client, two_customers, reader, monkeypatch):
    async def not_home(owner):
        return False
    monkeypatch.setattr(workspace_config, 'is_home', not_home)
    client.act_as(identity(two_customers['bob'], BOB_OID, BOB_TENANT))
    assert client.get('/api/v1/tenants/cost-reader').json() == {
        'configured': True, 'allowed': False, 'app_id': '', 'consent_url': '', 'discovery': None}
    r = client.post('/api/v1/tenants/cost-reader', json={'tenant_id': CUSTOMER})
    assert r.status_code == 403
    assert FakeClient.calls == []


async def test_resolver_uses_cost_reader_only_for_home(isolated_db, two_customers, reader, monkeypatch):
    alice = two_customers['alice']
    await isolated_db.execute(
        'INSERT INTO cost_reader_tenants (user_id, tenant_id, tenant_name) VALUES (?, ?, ?)',
        (alice['id'], CUSTOMER, 'Customer A'))
    await isolated_db.commit()
    user = identity(alice, ALICE_OID, ALICE_TENANT)
    assert await resolve_tenant_token(CUSTOMER, user, isolated_db) == 'customer-token'

    async def not_home(owner):
        return False
    monkeypatch.setattr(workspace_config, 'is_home', not_home)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await resolve_tenant_token(CUSTOMER, user, isolated_db)
    assert exc.value.status_code == 403

    # Bob has no row: no access at all
    bob = identity(two_customers['bob'], BOB_OID, BOB_TENANT)
    with pytest.raises(HTTPException) as exc:
        await resolve_tenant_token(CUSTOMER, bob, isolated_db)
    assert exc.value.status_code == 403


async def test_system_identity_retry_without_client_id(reader, monkeypatch):
    seen = []

    async def get(self, url, headers=None, params=None):
        seen.append(dict(params))
        return FakeResponse(400 if 'client_id' in params else 200, {'access_token': 'mi-assertion'})
    monkeypatch.setattr(FakeClient, 'get', get)
    assert await cost_reader.token(CUSTOMER) == 'customer-token'
    assert 'client_id' in seen[0] and 'client_id' not in seen[1]


def test_approved_customers_show_without_adding(client, two_customers, reader, monkeypatch):
    monkeypatch.setattr(settings, 'COST_READER_TENANTS', f'{CUSTOMER.upper()}=Customer A; junk=Nope')
    client.act_as(identity(two_customers['alice'], ALICE_OID, ALICE_TENANT))
    listed = {t['tenant_id']: t for t in client.get('/api/v1/tenants').json()}
    assert listed[CUSTOMER]['tenant_name'] == 'Customer A' and listed[CUSTOMER]['managed'] is True
    assert 'junk' not in listed

    async def not_home(owner):
        return False
    monkeypatch.setattr(workspace_config, 'is_home', not_home)
    client.act_as(identity(two_customers['bob'], BOB_OID, BOB_TENANT))
    assert CUSTOMER not in {t['tenant_id'] for t in client.get('/api/v1/tenants').json()}


async def test_resolver_accepts_approved_customer_for_home(isolated_db, two_customers, reader, monkeypatch):
    monkeypatch.setattr(settings, 'COST_READER_TENANTS', f'{CUSTOMER}=Customer A')
    user = identity(two_customers['alice'], ALICE_OID, ALICE_TENANT)
    assert await resolve_tenant_token(CUSTOMER, user, isolated_db) == 'customer-token'

    async def not_home(owner):
        return False
    monkeypatch.setattr(workspace_config, 'is_home', not_home)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await resolve_tenant_token(CUSTOMER, user, isolated_db)
    assert exc.value.status_code == 403


OTHER = 'cccccccc-dddd-4eee-8fff-000000000000'
WAITING = 'dddddddd-eeee-4fff-8000-111111111111'


def test_parse_tenants_reads_every_shape():
    assert cost_reader.parse_tenants(f'{CUSTOMER.upper()}=Customer A; Other Ltd, {OTHER}') == {
        CUSTOMER: 'Customer A', OTHER: 'Other Ltd'}
    assert cost_reader.parse_tenants(f'[{{"tenant_id": "{CUSTOMER}", "name": "A"}}, "{OTHER}"]') == {CUSTOMER: 'A', OTHER: ''}
    assert cost_reader.parse_tenants(f'{{"{CUSTOMER}": "A"}}') == {CUSTOMER: 'A'}
    assert cost_reader.parse_tenants(f'{{"tenants": [{{"tenantId": "{OTHER}", "displayName": "B"}}]}}') == {OTHER: 'B'}
    assert cost_reader.parse_tenants('no ids here') == {}


async def test_discover_reads_key_vault_and_keeps_only_approved(reader, monkeypatch):
    from services import crm_vault
    monkeypatch.setattr(settings, 'COST_READER_TENANTS', f'{CUSTOMER}=Customer A')
    asked = {}

    async def read_named(url, names=(), prefix=''):
        asked.update(names=list(names), prefix=prefix)
        return ({'cost-reader-tenants': f'{OTHER}', 'cost-reader-tenant-x': WAITING},
                {'cost-reader-tenant-x': {'name': 'Waiting Co'}}, [])
    monkeypatch.setattr(crm_vault, 'read_named', read_named)

    async def token(tenant):
        if tenant == WAITING:
            raise cost_reader.CostReaderError("This customer's admin has not approved the cost-reader app yet.")
        return f'tok-{tenant}'
    monkeypatch.setattr(cost_reader, 'token', token)

    async def name(access, tenant):
        return 'Other Ltd' if tenant == OTHER else ''
    monkeypatch.setattr(cost_reader, '_tenant_name', name)

    approved = await cost_reader.discover()
    assert asked == {'names': ['cost-reader-tenants'], 'prefix': 'cost-reader-tenant-'}
    assert approved == {CUSTOMER: 'Customer A', OTHER: 'Other Ltd'}
    assert cost_reader.preset() == {CUSTOMER: 'Customer A', OTHER: 'Other Ltd'}
    info = cost_reader.discovery()
    assert info['approved'] == 2 and [w['tenant_id'] for w in info['waiting']] == [WAITING]
    assert info['waiting'][0]['name'] == 'Waiting Co' and 'not approved' in info['waiting'][0]['reason']


async def test_vault_list_needs_permission_says_so(monkeypatch):
    from services import crm_vault

    async def tok():
        return 'vault-token'
    monkeypatch.setattr(crm_vault, '_token', tok)

    class Denied(FakeClient):
        async def get(self, url, headers=None, params=None):
            return FakeResponse(403, {})
    monkeypatch.setattr(crm_vault.httpx, 'AsyncClient', Denied)
    values, tags, errors = await crm_vault.read_named('https://kv.vault.azure.net', names=['cost-reader-tenants'], prefix='p-')
    assert values == {} and len(errors) == 2 and 'list' in errors[0]
    assert await crm_vault.read_named('https://evil.example.com', names=['x']) == ({}, {}, [])


async def test_customers_domains_find_their_tenants(isolated_db, two_customers, reader, monkeypatch):
    from services import crm_vault
    alice = two_customers['alice']['id']
    async with isolated_db.execute("SELECT name FROM sqlite_master WHERE name='billing_customers'") as cur:
        assert await cur.fetchone(), 'init_db creates the billing tables'
    await isolated_db.execute("INSERT INTO billing_customers(id, owner_id, name, contact_email) VALUES('c1', ?, 'Customer A', 'it@customer-a.com')", (alice,))
    await isolated_db.execute("INSERT INTO billing_customers(id, owner_id, name, contact_email) VALUES('c2', ?, 'Other Ltd', 'boss@gmail.com')", (alice,))
    await isolated_db.execute("INSERT INTO billing_customers(id, owner_id, name, contact_email, crm_domains) VALUES('c3', ?, 'Waiting Co', '', 'waiting.co')", (alice,))
    await isolated_db.commit()

    async def no_vault(url, names=(), prefix=''):
        return {}, {}, []
    monkeypatch.setattr(crm_vault, 'read_named', no_vault)
    looked = []

    async def lookup(client, domain):
        looked.append(domain)
        return {'customer-a.com': CUSTOMER, 'waiting.co': WAITING}.get(domain, '')
    monkeypatch.setattr(cost_reader, '_lookup_domain', lookup)
    tried = []

    async def token(tenant):
        tried.append(tenant)
        if tenant == WAITING:
            raise cost_reader.CostReaderError('not approved')
        return 'tok'
    monkeypatch.setattr(cost_reader, 'token', token)

    async def name(access, tenant):
        return 'Customer A (Azure)'
    monkeypatch.setattr(cost_reader, '_tenant_name', name)

    assert await cost_reader.discover(isolated_db) == {CUSTOMER: 'Customer A (Azure)'}
    assert sorted(looked) == ['customer-a.com', 'waiting.co']   # gmail is never looked up
    assert cost_reader.discovery()['waiting'] == []              # unlisted, unapproved: not shown
    # next run: domains are not looked up again and the refusing tenant waits an hour
    looked.clear(); tried.clear()
    assert await cost_reader.discover(isolated_db) == {CUSTOMER: 'Customer A (Azure)'}
    assert looked == [] and tried == [CUSTOMER]


def test_domain_of():
    assert cost_reader.domain_of('IT@Customer-A.com') == 'customer-a.com'
    assert cost_reader.domain_of('https://www.example.in/about') == 'example.in'
    assert cost_reader.domain_of('x@gmail.com') == '' and cost_reader.domain_of('nonsense') == ''
