import pytest

from routers import billing as customer_routes, billing_crm as routes
from services import billing_crm as crm, billing_mail_import as importer
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
ACCOUNT = {'id': '77', 'name': 'Acme Retail Pvt Ltd', 'website': 'https://www.acmeretail.in', 'phone': '+91 22 5555 0000', 'address': '1 MG Road, Mumbai, Maharashtra, 400001, India',
           'domains': ['acmeretail.com'], 'owner': 'Priya Shah', 'url': 'https://x/accounts/77'}
CONTACTS = [{'id': '1', 'name': 'Ravi Kumar', 'email': 'ravi@acmeretail.in', 'emails': ['ravi@acmeretail.in', 'ravi.k@acmeretail.com'], 'phone': '98200 00000', 'job_title': 'IT Head'}]
DEALS = [{'id': '9', 'name': 'Azure landing zone', 'amount': 1200000, 'stage': 'Won', 'created_at': '2026-08-01'}]


class FakeFS:
    def __init__(self):
        pass

    async def close(self):
        pass

    async def search_accounts(self, term):
        return [{'id': '77', 'name': 'Acme Retail Pvt Ltd', 'website': 'acmeretail.in'}, {'id': '78', 'name': 'Acme Foods', 'website': ''}] if 'acme' in term else []

    async def account(self, account_id):
        return dict(ACCOUNT), [dict(c) for c in CONTACTS], list(DEALS)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(crm.settings, 'FRESHSALES_VAULT_URL', '')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', 'test')
    monkeypatch.setattr(crm, 'Freshsales', FakeFS)
    crm._cache.clear()

    async def tickets(domains, emails):
        return [{'id': 5, 'subject': 'VM down', 'status': 'Open', 'created_at': '2026-11-02'}], ''
    monkeypatch.setattr(crm, 'tickets', tickets)


def test_score_prefers_domain_then_exact_name():
    c = {'name': 'Acme Retail Pvt Ltd', 'contact_email': 'x@acmeretail.in'}
    assert crm.score(c, {'name': 'Something else', 'website': 'https://www.acmeretail.in/'}) == 100
    assert crm.score({'name': 'Acme Retail Private Limited'}, {'name': 'ACME Retail Pvt. Ltd.'}) == 98
    assert crm.score({'name': 'Acme Retail'}, {'name': 'Zenith Labs'}) < 40


@pytest.mark.asyncio
async def test_link_fills_empty_fields_keeps_typed_ones_and_feeds_mail_matching(db, fake):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail', phone='022 1111'), USER, db)
    unlinked = await routes.customer_crm(c['id'], False, USER, db)
    assert not unlinked['linked'] and unlinked['candidates'][0]['id'] == '77'

    result = await routes.link(c['id'], routes.LinkInput(account_id='77'), USER, db)
    assert result['filled'] == {'company': 'Acme Retail Pvt Ltd', 'billing_address': ACCOUNT['address'], 'contact_email': 'ravi@acmeretail.in', 'account_manager': 'Priya Shah'}

    view = await routes.customer_crm(c['id'], False, USER, db)
    assert view['linked'] and view['deals'][0]['name'] == 'Azure landing zone' and view['tickets'][0]['subject'] == 'VM down'
    assert view['proposed'] == {'phone': {'current': '022 1111', 'crm': '+91 22 5555 0000'}}
    await routes.apply(c['id'], routes.ApplyInput(fields=['phone']), USER, db)
    assert (await customer_routes.customer_for(db, 1, c['id']))['phone'] == '+91 22 5555 0000'

    customers, _, _ = await importer.load(db, 1)
    mine = next(x for x in customers if x['id'] == c['id'])
    assert 'ravi.k@acmeretail.com' in mine['crm_emails'] and {'acmeretail.in', 'acmeretail.com'} <= mine['crm_domains']
    message = {'subject': 'hello', 'from': {'emailAddress': {'address': 'new.person@acmeretail.com'}}}
    assert importer.match_customer(customers, [], message, '', 'foetron.com')[0]['id'] == c['id']

    await routes.unlink(c['id'], USER, db)
    assert not (await routes.customer_crm(c['id'], False, USER, db))['linked']


@pytest.mark.asyncio
async def test_link_all_only_links_clear_matches(db, fake):  # noqa: F811
    await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd'), USER, db)
    await customer_routes.create_customer(customer_routes.CustomerInput(name='Unknown Co'), USER, db)
    result = await routes.link_all(USER, db)
    assert [x['account'] for x in result['linked']] == ['Acme Retail Pvt Ltd'] and result['needs_choice'] == ['Unknown Co']


@pytest.mark.asyncio
async def test_unresolved_key_vault_reference_is_never_sent(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crm.settings, 'FRESHSALES_VAULT_URL', '')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', '@Microsoft.KeyVault(VaultName=v;SecretName=freshsales-api-key)')
    monkeypatch.setattr(crm.settings, 'FRESHDESK_API_KEY', '@Microsoft.KeyVault(VaultName=v;SecretName=freshdesk-api-key)')
    assert not crm.fs_configured() and not crm.fd_configured()
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    view = await routes.customer_crm(c['id'], False, USER, db)
    assert view == {'configured': False, 'message': crm.VAULT_DENIED.format(name='Freshsales (freshsales-api-key)')}
    assert (await crm.tickets(['acme.in'], []))[1].startswith('The app cannot read the Freshdesk')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', '  abc123  \n')
    assert crm.key(crm.settings.FRESHSALES_API_KEY) == 'abc123'


@pytest.mark.asyncio
async def test_keys_come_from_key_vault_and_denial_is_explained(monkeypatch):
    from services import crm_vault
    monkeypatch.setattr(crm.settings, 'FRESHSALES_VAULT_URL', 'https://ddprproof-65dgxisaj46js.vault.azure.net/')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', '')
    monkeypatch.setattr(crm.settings, 'FRESHDESK_API_KEY', '')
    asked = []

    async def token():
        return 'kv-token'

    async def secret(client, base, tok, name):
        asked.append((base, tok, name))
        if name == 'freshdesk-api-key':
            raise PermissionError('The app is not allowed to read the "freshdesk-api-key" secret.')
        return 'fs-from-vault'
    monkeypatch.setattr(crm_vault, '_token', token)
    monkeypatch.setattr(crm_vault, '_secret', secret)
    crm_vault._state.update(at=0.0, keys={}, error='')
    await crm.ensure()
    assert crm.fs_configured() and crm.fs_key() == 'fs-from-vault' and not crm.fd_configured()
    assert asked[0][:2] == ('https://ddprproof-65dgxisaj46js.vault.azure.net', 'kv-token')
    assert 'freshdesk-api-key' in crm.missing_message('Freshdesk')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_VAULT_URL', 'https://evil.example.com/')
    assert crm_vault.vault_url() == ''
    crm_vault._state.update(at=0.0, keys={}, error='')
    crm._vault_keys.clear()
