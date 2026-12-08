import pytest

from routers import billing as customer_routes, billing_crm as routes
from services import billing_crm as crm, billing_mail_import as importer
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
ACCOUNT = {'id': '77', 'name': 'Acme Retail Pvt Ltd', 'website': 'https://www.acmeretail.in', 'phone': '+91 22 5555 0000', 'address': '1 MG Road, Mumbai, Maharashtra, 400001, India',
           'domains': ['acmeretail.com'], 'owner': 'Priya Shah', 'url': 'https://x/accounts/77'}
CONTACTS = [{'id': '1', 'name': 'Ravi Kumar', 'email': 'ravi@acmeretail.in', 'emails': ['ravi@acmeretail.in', 'ravi.k@acmeretail.com'], 'phone': '98200 00000', 'job_title': 'IT Head'}]
DEALS = [{'id': '9', 'name': 'Azure landing zone', 'amount': 1200000, 'stage': 'Won', 'created_at': '2026-08-01'}]


SINCE_SEEN = []


class FakeFS:
    def __init__(self):
        pass

    async def close(self):
        pass

    async def search_accounts(self, term):
        return [{'id': '77', 'name': 'Acme Retail Pvt Ltd', 'website': 'acmeretail.in'}, {'id': '78', 'name': 'Acme Foods', 'website': ''}] if 'acme' in term else []

    async def account(self, account_id, since=None):
        SINCE_SEEN.append(since)
        if since:  # incremental: only one new deal changed
            return dict(ACCOUNT), [], [{'id': '10', 'name': 'Defender', 'amount': 5000, 'stage': 'New', 'created_at': '2026-12-01'}]
        return dict(ACCOUNT), [dict(c) for c in CONTACTS], list(DEALS)


class FakeFD:
    calls = []
    tickets_store = {5: {'id': 5, 'subject': 'VM down', 'status': 'Open', 'status_code': 2, 'priority': 'High', 'priority_code': 3, 'created_at': '2026-11-02', 'updated_at': '2026-11-02T10:00:00Z'}}

    def __init__(self):
        pass

    async def close(self):
        pass

    async def companies_for(self, domains):
        FakeFD.calls.append(('companies', tuple(domains)))
        return [900]

    async def tickets(self, company_ids, emails, since=None):
        FakeFD.calls.append(('tickets', tuple(company_ids), since))
        return [dict(t) for t in FakeFD.tickets_store.values()] if not since else []

    async def ticket(self, ticket_id):
        return {**FakeFD.tickets_store[int(ticket_id)], 'description': 'Prod VM is down', 'conversations': [{'id': 1, 'body': 'Looking into it', 'from': 'agent@foetron.com', 'private': False, 'incoming': False, 'created_at': '2026-11-02T11:00:00Z'}]}

    async def reply(self, ticket_id, body):
        FakeFD.calls.append(('reply', ticket_id, body))

    async def note(self, ticket_id, body, private=True):
        FakeFD.calls.append(('note', ticket_id, private))

    async def update(self, ticket_id, changes):
        FakeFD.calls.append(('update', ticket_id, changes))
        t = FakeFD.tickets_store[int(ticket_id)]
        t.update(status='Resolved', status_code=changes.get('status', t['status_code']))
        return dict(t)

    async def create(self, email, subject, description, priority, status, company_id=None):
        FakeFD.calls.append(('create', email, company_id))
        t = {'id': 6, 'subject': subject, 'status': 'Open', 'status_code': status, 'priority': 'Medium', 'priority_code': priority, 'created_at': '2026-12-08', 'updated_at': '2026-12-08T09:00:00Z'}
        FakeFD.tickets_store[6] = t
        return dict(t)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(crm.settings, 'FRESHSALES_VAULT_URL', '')
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', 'test')
    monkeypatch.setattr(crm.settings, 'FRESHDESK_API_KEY', 'test')
    monkeypatch.setattr(crm, 'Freshsales', FakeFS)
    monkeypatch.setattr(crm, 'Freshdesk', FakeFD)
    FakeFD.calls.clear()
    SINCE_SEEN.clear()
    files = {}

    async def upload(owner, customer, period, kind, filename, content):
        path = crm.blob.blob_path(owner, customer, period, kind, filename)
        files[path] = content
        return {'id': path}

    async def download(owner, customer, path):
        if path not in files:
            raise crm.HTTPException(404, 'missing')
        return files[path]
    monkeypatch.setattr(crm.blob, 'upload', upload)
    monkeypatch.setattr(crm.blob, 'download', download)
    return files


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
    assert view['mode'] == 'full' and SINCE_SEEN == [None]  # read from the stored snapshot, no second fetch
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
    crm._vault_keys.clear()
    monkeypatch.setattr(crm.settings, 'FRESHSALES_API_KEY', '@Microsoft.KeyVault(VaultName=v;SecretName=freshsales-api-key)')
    monkeypatch.setattr(crm.settings, 'FRESHDESK_API_KEY', '@Microsoft.KeyVault(VaultName=v;SecretName=freshdesk-api-key)')
    assert not crm.fs_configured() and not crm.fd_configured()
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    view = await routes.customer_crm(c['id'], False, USER, db)
    assert view == {'configured': False, 'message': crm.VAULT_DENIED.format(name='Freshsales (freshsales-api-key)')}
    assert not crm.fd_configured() and crm.missing_message('Freshdesk').startswith('The app cannot read the Freshdesk')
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


@pytest.mark.asyncio
async def test_snapshot_is_stored_then_synced_incrementally(db, fake):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    await routes.link(c['id'], routes.LinkInput(account_id='77'), USER, db)
    path = crm.blob.blob_path(1, c['id'], 'crm', 'snapshot', 'crm.json.gz')
    assert path in fake
    first = await crm.read_snapshot(1, c['id'])
    assert first['mode'] == 'full' and first['company_ids'] == [900]
    customer = await customer_routes.customer_for(db, 1, c['id'])
    second = await crm.sync(1, customer)
    assert second['mode'] == 'incremental' and SINCE_SEEN[-1] is not None
    assert [d['id'] for d in second['deals']] == ['10', '9'] and second['contacts'][0]['name'] == 'Ravi Kumar'
    assert ('companies', ('acmeretail.in', 'acmeretail.com')) in FakeFD.calls and sum(1 for x in FakeFD.calls if x[0] == 'companies') == 1


@pytest.mark.asyncio
async def test_ticket_open_reply_note_update_create_only_for_own_tickets(db, fake):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    await routes.link(c['id'], routes.LinkInput(account_id='77'), USER, db)
    detail = await routes.ticket(c['id'], 5, USER, db)
    assert detail['conversations'][0]['body'] == 'Looking into it'
    await routes.reply(c['id'], 5, routes.MessageInput(body='We restarted the VM.'), USER, db)
    await routes.note(c['id'], 5, routes.MessageInput(body='internal', private=True), USER, db)
    updated = await routes.update_ticket(c['id'], 5, routes.TicketUpdate(status=4), USER, db)
    assert updated['status'] == 'Resolved'
    assert ('reply', 5, 'We restarted the VM.') in FakeFD.calls and ('update', 5, {'status': 4}) in FakeFD.calls
    with pytest.raises(crm.HTTPException) as err:
        await routes.ticket(c['id'], 999, USER, db)
    assert err.value.status_code == 404
    with pytest.raises(crm.HTTPException) as err:
        await routes.create_ticket(c['id'], routes.TicketCreate(email='stranger@evil.com', subject='x', description='y'), USER, db)
    assert err.value.status_code == 422
    made = await routes.create_ticket(c['id'], routes.TicketCreate(email='ravi@acmeretail.in', subject='New VPN', description='Need site-to-site VPN'), USER, db)
    assert made['id'] == 6 and ('create', 'ravi@acmeretail.in', 900) in FakeFD.calls
    snap = await crm.read_snapshot(1, c['id'])
    assert snap['tickets'][0]['id'] == 6 and next(t for t in snap['tickets'] if t['id'] == 5)['status'] == 'Resolved'


def test_reply_text_is_escaped_not_html():
    assert crm.as_html('<script>x</script>\nthanks') == '&lt;script&gt;x&lt;/script&gt;<br>thanks'
