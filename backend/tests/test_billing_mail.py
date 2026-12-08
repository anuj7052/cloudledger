import io

import httpx
import pytest
from fastapi import HTTPException

from services import billing_mail as mail

CUSTOMER = {'name': 'Acme Retail Pvt Ltd', 'contact_email': 'accounts@acmeretail.in'}
MSGS = [
    {'id': 'm1', 'subject': 'BOQ for Azure landing zone', 'bodyPreview': 'Attached BOQ, total Rs. 1,20,000', 'receivedDateTime': '2026-08-20T10:00:00Z', 'from': {'emailAddress': {'name': 'Ravi', 'address': 'ravi@acmeretail.in'}}, 'hasAttachments': True, 'webLink': 'https://outlook/m1'},
    {'id': 'm2', 'subject': 'Approved - please proceed with 2 additional VMs', 'bodyPreview': 'Go ahead and add two D4s v5', 'receivedDateTime': '2026-09-03T10:00:00Z', 'from': {'emailAddress': {'name': 'Meera'}}},
    {'id': 'old', 'subject': 'PO 4500012345', 'bodyPreview': '', 'receivedDateTime': '2020-01-01T10:00:00Z', 'from': {'emailAddress': {'name': 'x'}}},
]
ENTRIES = [
    {'period': '2026-08', 'customer_amount': '100000', 'status': 'recorded'},
    {'period': '2026-09', 'customer_amount': '125000', 'status': 'recorded'},
    {'period': '2026-10', 'customer_amount': '126000', 'status': 'recorded'},
    {'period': '2026-11', 'customer_amount': '60000', 'status': 'recorded'},
    {'period': '2026-11', 'customer_amount': '999999', 'status': 'needs_review'},
]


def test_search_terms_skip_company_noise_and_public_domains():
    assert mail.search_terms(CUSTOMER, [{'po_number': 'PO-4500012345', 'boq_ref': 'v3'}]) == ['Acme Retail', 'acmeretail.in', 'PO-4500012345']
    assert mail.search_terms({'name': 'Zed Ltd', 'contact_email': 'z@gmail.com'}, []) == ['Zed']


def test_tags_and_month_changes():
    shaped = [mail.shape(m) for m in MSGS]
    assert shaped[0]['tags'][:1] == ['boq'] and shaped[0]['amounts'] == ['120000']
    assert {'approval', 'increase'} <= set(shaped[1]['tags'])
    changes = mail.month_changes(ENTRIES)
    assert [(c['period'], c['pct']) for c in changes] == [('2026-09', 25.0), ('2026-11', -52.4)]


@pytest.mark.asyncio
async def test_insights_link_increase_to_mail_and_list_boq(monkeypatch):
    seen = []

    def respond(request):
        seen.append(request)
        assert request.headers['authorization'] == 'Bearer tok'
        return httpx.Response(200, json={'value': MSGS})
    real = httpx.AsyncClient
    monkeypatch.setattr(mail.httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(respond)))
    result = await mail.insights('tok', CUSTOMER, [], ENTRIES, '2025-01-01')
    assert [m['id'] for m in result['messages']] == ['m2', 'm1']  # old mail dropped, newest first, no duplicates
    up = next(s for s in result['suggestions'] if s['period'] == '2026-09')
    assert up['message_id'] == 'm2' and 'up 25.0%' in up['text']
    down = next(s for s in result['suggestions'] if s['period'] == '2026-11')
    assert down['message_id'] == '' and 'add the reason by hand' in down['text']
    boq = next(s for s in result['suggestions'] if s['kind'] == 'boq')
    assert 'BOQ shared on 20 Aug 2026 by Ravi' in boq['text'] and '1,20,000' in boq['text']
    assert len(seen) == 2 and result['counts']['boq'] == 1


@pytest.mark.asyncio
async def test_refused_mailbox_explains_admin_approval(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(mail.httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(403))))
    with pytest.raises(HTTPException) as err:
        await mail.insights('tok', CUSTOMER, [], [], '2025-01-01')
    assert err.value.status_code == 403 and 'Mail.Read' in err.value.detail
    with pytest.raises(HTTPException):
        await mail.insights('', CUSTOMER, [], [], '2025-01-01')


@pytest.mark.asyncio
async def test_attach_mail_to_po_as_approval(tmp_path, monkeypatch):
    import aiosqlite
    from core import db as db_module
    from routers import billing as customers, billing_ledger as routes, billing_services as services
    from services import billing_blob as blob

    path = str(tmp_path / 'm.db')
    monkeypatch.setattr(db_module, 'DB_PATH', path)
    monkeypatch.setattr(blob, 'upload', lambda *a: _saved(a))
    await db_module.init_db()
    real = httpx.AsyncClient

    def respond(request):
        if request.url.path.endswith('/$value'):
            return httpx.Response(200, content=b'MIME-Version: 1.0\r\nSubject: Approved\r\n\r\nGo ahead')
        return httpx.Response(200, json={'subject': 'Approved: 2 VMs', 'receivedDateTime': '2026-09-03T10:00:00Z'})
    monkeypatch.setattr(mail.httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(respond)))
    user = {'account_id': 1, 'user_id': 'one', 'actor_id': 1}
    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("INSERT INTO users(id,azure_oid) VALUES(1,'one')")
        c = await customers.create_customer(customers.CustomerInput(name='Acme'), user, db)
        w = await routes.create_workload(c['id'], routes.WorkloadInput(name='Prod', frequency='Monthly'), user, db)
        svc = await services.create_service(c['id'], services.ServiceInput(workload_id=w['id'], name='VMs'), user, db)
        f = await services.attach_mail(svc['id'], services.MailAttachInput(message_id='AAMkAGI2THVSAAA='), user, db, 'tok')
        assert f['kind'] == 'approval' and f['filename'] == '2026-09-03 Approved 2 VMs.eml'


async def _saved(args):
    return {'drive_id': 'azure-blob', 'id': f'workspace-1/x/{args[4]}', 'webUrl': ''}
