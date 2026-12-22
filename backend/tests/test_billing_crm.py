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
    def __init__(self, c=None):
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
    host = 'https://foetronsupport.freshdesk.com'
    tickets_store = {5: {'id': 5, 'subject': 'VM down', 'status': 'Open', 'status_code': 2, 'priority': 'High', 'priority_code': 3, 'created_at': '2026-11-02', 'updated_at': '2026-11-02T10:00:00Z'}}

    def __init__(self, c=None):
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


@pytest.mark.asyncio
async def test_ticket_history_loaded_once_then_only_changes(db, fake):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    await routes.link(c['id'], routes.LinkInput(account_id='77'), USER, db)
    snap = await crm.read_snapshot(1, c['id'])
    assert snap['ticket_version'] == crm.TICKET_VERSION and snap['tickets_synced_at']
    customer = await customer_routes.customer_for(db, 1, c['id'])
    FakeFD.calls.clear()
    # Even the daily full refresh of contacts/deals only asks Freshdesk for changed tickets.
    again = await crm.sync(1, customer, full=True)
    assert [x[2] for x in FakeFD.calls if x[0] == 'tickets'][0] is not None and 5 in [t['id'] for t in again['tickets']]
    # A snapshot from before (no ticket_version) refetches the whole history.
    old = {**again, 'ticket_version': 0}
    await crm.write_snapshot(1, c['id'], old)
    FakeFD.calls.clear()
    await crm.sync(1, customer)
    assert [x[2] for x in FakeFD.calls if x[0] == 'tickets'][0] is None
    async with db.execute('SELECT ticket_id, status_code FROM billing_crm_tickets WHERE owner_id=1') as cur:
        assert 5 in [r[0] for r in await cur.fetchall()]


def test_shape_ticket_keeps_resolved_and_first_response_times():
    t = crm.shape_ticket({'id': 1, 'status': 4, 'priority': 2, 'created_at': '2026-04-01T04:00:00Z',
                          'stats': {'resolved_at': '2026-04-02T04:00:00Z', 'first_responded_at': '2026-04-01T05:00:00Z'}})
    assert (t['opened_at'], t['resolved_at'], t['first_response_at']) == ('2026-04-01T04:00:00Z', '2026-04-02T04:00:00Z', '2026-04-01T05:00:00Z')
    closed = crm.shape_ticket({'id': 2, 'status': 5, 'stats': {'closed_at': '2026-05-01T00:00:00Z'}})
    assert closed['resolved_at'] == '2026-05-01T00:00:00Z'


def test_ticket_report_counts_by_month_customer_priority():
    from datetime import date
    def row(i, cid, status, opened, resolved='', first='', prio=('Low', 1)):
        return {'ticket_id': i, 'customer_id': cid, 'subject': f'T{i}', 'status': 'x', 'status_code': status, 'priority': prio[0], 'priority_code': prio[1],
                'requester': '', 'opened_at': opened, 'resolved_at': resolved, 'first_response_at': first, 'url': ''}
    rows = [
        row(1, 'a', 4, '2026-04-05T10:00:00Z', '2026-04-06T10:00:00Z', '2026-04-05T12:00:00Z'),   # 24h, Apr
        row(2, 'a', 5, '2026-03-30T10:00:00Z', '2026-04-01T10:00:00Z'),                           # opened before, resolved in range
        row(3, 'b', 2, '2026-05-10T10:00:00Z', prio=('Urgent', 4)),                                # open
        row(4, 'b', 4, '2026-05-31T20:00:00Z', '2026-06-02T20:00:00Z'),                            # IST: opened 1 Jun
        row(5, 'b', 2, '2025-01-01T10:00:00Z'),                                                    # old but still open
    ]
    r = routes.ticket_report(rows, {'a': 'Acme', 'b': 'Beta'}, date(2026, 4, 1), date(2026, 6, 30), today=date(2026, 7, 1))
    t = r['totals']
    assert (t['created'], t['resolved'], t['open_now'], t['open_from_range']) == (3, 3, 2, 1)
    assert t['avg_resolution_hours'] == 40.0 and t['resolved_within_24h_pct'] == 33 and t['avg_first_response_hours'] == 2.0
    assert [(m['month'], m['created'], m['resolved']) for m in r['months']] == [('2026-04', 1, 2), ('2026-05', 1, 0), ('2026-06', 1, 1)]
    assert [(c['name'], c['created'], c['resolved'], c['open_now']) for c in r['customers']] == [('Beta', 2, 1, 2), ('Acme', 1, 2, 0)]
    assert r['priorities'][0]['priority'] == 'Urgent'
    old = next(x for x in r['tickets'] if x['id'] == 5)
    assert old['open_days'] == 546 and old['in_range'] is False


def test_ticket_report_by_type():
    from datetime import date
    def row(i, kind, status=2):
        return {'ticket_id': i, 'customer_id': 'a', 'subject': f'T{i}', 'status': 'x', 'status_code': status, 'priority': 'Low', 'priority_code': 1, 'type': kind,
                'requester': '', 'opened_at': '2026-04-05T10:00:00Z', 'resolved_at': '', 'first_response_at': '', 'url': ''}
    rows = [row(1, 'Azure'), row(2, 'Azure'), row(3, 'O365'), row(4, ''), row(5, ' M365 ')]
    r = routes.ticket_report(rows, {'a': 'Acme'}, date(2026, 4, 1), date(2026, 4, 30), today=date(2026, 5, 1))
    assert [(t['type'], t['created'], t['open_now']) for t in r['types']] == [('Azure', 2, 2), ('M365', 1, 1), ('O365', 1, 1), ('No type', 1, 1)]
    assert {x['id']: x['type'] for x in r['tickets']}[4] == 'No type'
    only = routes.ticket_report([x for x in rows if routes.type_of(x) == 'Azure'], {'a': 'Acme'}, date(2026, 4, 1), date(2026, 4, 30))
    assert only['totals']['created'] == 2


def test_shape_ticket_keeps_tags_and_assigned_agent_id():
    t = crm.shape_ticket({'id': 3, 'status': 2, 'tags': ['azure', 'billing'], 'responder_id': 42})
    assert t['tags'] == ['azure', 'billing'] and t['responder_id'] == 42


@pytest.mark.asyncio
async def test_ticket_report_filters_by_requester_agent_and_tag(db):  # noqa: F811
    from datetime import date
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    rows = [
        {'id': 1, 'subject': 'VM down', 'status': 'Open', 'status_code': 2, 'requester': 'Ravi', 'agent': 'Anu', 'tags': ['azure', 'vm'], 'opened_at': '2026-04-05T10:00:00Z'},
        {'id': 2, 'subject': 'Invoice', 'status': 'Open', 'status_code': 2, 'requester': 'Meera', 'agent': '', 'tags': ['billing'], 'opened_at': '2026-04-06T10:00:00Z'},
        {'id': 3, 'subject': 'Disk', 'status': 'Open', 'status_code': 2, 'requester': 'Ravi', 'agent': 'Sam', 'tags': ['azure'], 'opened_at': '2026-04-07T10:00:00Z'},
    ]
    await routes.index_tickets(db, 1, c['id'], {'tickets': rows, 'tickets_synced_at': '2026-04-08T00:00:00Z'})
    await db.commit()
    start, end = date(2026, 4, 1), date(2026, 4, 30)

    async def report(**kw):
        args = {'customer_id': '', 'ticket_type': '', 'requester': '', 'agent': '', 'tag': '', 'suggested': '', **kw}
        return await routes.tickets_report(start, end, user=USER, db=db, **args)
    every = await report()
    assert every['requester_options'] == [{'value': 'Ravi', 'count': 2}, {'value': 'Meera', 'count': 1}]
    assert {o['value'] for o in every['agent_options']} == {'Anu', 'Sam', 'Unassigned'}
    assert every['tag_options'][0] == {'value': 'azure', 'count': 2}
    assert next(t for t in every['tickets'] if t['id'] == 1)['tags'] == ['azure', 'vm']
    assert [t['id'] for t in (await report(requester='Ravi'))['tickets']] == [3, 1]
    assert [t['id'] for t in (await report(agent='Unassigned'))['tickets']] == [2]
    assert [t['id'] for t in (await report(tag='azure', agent='Sam'))['tickets']] == [3]
    # the filter lists stay complete while a filter is on
    assert len((await report(tag='billing'))['tag_options']) == 3


class _WalkFD:
    """Freshdesk with 30,250 tickets, serving 300 pages per query like the real one."""
    def __init__(self, total=30250, step=1):
        from datetime import datetime, timedelta
        base = datetime(2026, 5, 1)
        self.tickets = [{'id': i, 'status': 2, 'priority': 1, 'subject': f'T{i}', 'company_id': 9 if i % 2 else 8,
                         'created_at': '2026-05-01T00:00:00Z', 'updated_at': (base + timedelta(seconds=i * step)).strftime('%Y-%m-%dT%H:%M:%SZ')}
                        for i in range(1, total + 1)]
        self.calls = 0

    async def call(self, method, path, params=None):
        self.calls += 1
        if path != '/tickets':
            return []
        assert params['page'] <= crm.MAX_TICKET_PAGES
        rows = [t for t in self.tickets if t['updated_at'] >= params['updated_since']]
        start = (params['page'] - 1) * 100
        return rows[start:start + 100]


@pytest.mark.asyncio
async def test_walk_reads_past_freshdesks_30000_ticket_limit():
    fd = crm.Freshdesk.__new__(crm.Freshdesk)
    fake_fd = _WalkFD()
    fd.call, fd.host = fake_fd.call, 'https://x.freshdesk.com'
    seen = set()
    async for rows in fd.walk({}):
        seen.update(t['id'] for t in rows)
    assert len(seen) == 30250


@pytest.mark.asyncio
async def test_workspace_read_stores_tickets_of_unlinked_companies(db, monkeypatch):  # noqa: F811
    from datetime import date
    fake_fd = _WalkFD(total=250, step=60)

    class FD:
        def __init__(self, c):
            self.host = 'https://x.freshdesk.com'
        call = fake_fd.call
        walk = crm.Freshdesk.walk

        async def agents(self):
            return {}

        async def companies(self):
            return {8: 'Zenith Labs', 9: 'Acme'}

        async def close(self):
            pass

    async def creds(owner):
        return crm.Creds(fd_domain='x.freshdesk.com', fd_key='k')
    monkeypatch.setattr(crm, 'creds', creds)
    monkeypatch.setattr(crm, 'Freshdesk', FD)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    await db.execute("UPDATE billing_customers SET crm_account_id='77' WHERE id=?", (c['id'],))
    await db.commit()

    async def snapshot(owner, cid):
        return {'company_ids': [9]}
    monkeypatch.setattr(crm, 'read_snapshot', snapshot)
    assert await routes.sync_workspace_tickets(db, 1) == 250
    async with db.execute("SELECT COUNT(*), MIN(company) FROM billing_crm_tickets WHERE owner_id=1 AND customer_id=''") as cur:
        n, company = await cur.fetchone()
    assert n == 125 and company == 'Zenith Labs'   # Acme's (company 9) are left to Acme's own sync
    report = await routes.tickets_report(date(2026, 4, 1), date(2026, 6, 30), customer_id=routes.UNLINKED, ticket_type='', requester='', agent='', tag='', suggested='', user=USER, db=db)
    assert report['totals']['created'] == 125 and report['tickets'][0]['customer'] == 'Zenith Labs'
    assert report['sync']['stored'] == 125 and report['sync']['all_read']
    # the next run reads only changes
    fake_fd.calls = 0
    await routes.sync_workspace_tickets(db, 1)
    assert fake_fd.calls == 1  # only the last 10 minutes are read again
    # A ticket of a company not linked to any customer opens, for this workspace only.
    ticket_id = report['tickets'][0]['id']

    async def one_ticket(self, tid):
        return {'id': tid, 'subject': 'Printer', 'status': 'Open', 'status_code': 2, 'description': 'Hello', 'conversations': []}
    FD.ticket = one_ticket
    assert (await routes.ticket(routes.UNLINKED, ticket_id, USER, db))['subject'] == 'Printer'
    async with db.execute("SELECT subject, company FROM billing_crm_tickets WHERE customer_id='' AND ticket_id=?", (ticket_id,)) as cur:
        assert tuple(await cur.fetchone()) == ('Printer', 'Zenith Labs')
    with pytest.raises(crm.HTTPException) as err:
        await routes.ticket(routes.UNLINKED, ticket_id, {**USER, 'account_id': 2}, db)
    assert err.value.status_code == 404


@pytest.mark.asyncio
async def test_ticket_opens_when_the_crm_snapshot_cannot_be_read(db, fake, monkeypatch):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    await routes.link(c['id'], routes.LinkInput(account_id='77'), USER, db)

    async def unreadable(owner, cid):
        return None
    written = []

    async def write(*a):
        written.append(a)
    monkeypatch.setattr(crm, 'read_snapshot', unreadable)
    monkeypatch.setattr(crm, 'write_snapshot', write)
    assert (await routes.ticket(c['id'], 5, USER, db))['id'] == 5
    assert written == []  # one ticket must not replace the customer's whole snapshot


def test_tickets_get_a_suggested_area():
    assert routes.suggest_of({'subject': 'Outlook not syncing shared mailbox'}) == 'Microsoft 365'
    assert routes.suggest_of({'subject': 'VM is not starting in production'}) == 'Azure'
    assert routes.suggest_of({'subject': 'Please share', 'tags': '["azure"]'}) == 'Azure'
    assert routes.suggest_of({'subject': 'Invoice for October'}) == 'Billing'
    assert routes.suggest_of({'subject': 'Hello'}) == 'Other'
