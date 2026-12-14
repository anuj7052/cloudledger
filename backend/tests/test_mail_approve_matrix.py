"""Every way a mailed file can be approved: it must land, visibly, where the user chose."""
import pytest

from routers import billing as customer_routes, billing_ledger as ledger_routes, billing_mail_import as routes, billing_quotes as quote_routes, billing_services as service_routes
from services import billing_mail_import as importer
from tests.test_billing_ledger import db  # noqa: F401
from tests.test_billing_mail_import import USER, FakeGraph, msg, reader, store  # noqa: F401

KINDS = ('invoice', 'po', 'boq', 'quote', 'document')


async def where(db, cid):  # noqa: F811
    cust = await customer_routes.profile(cid, USER, db)
    services = (await service_routes.list_services(cid, USER, db))['items']
    return {'invoice': len(cust.get('documents') or []), 'po': sum(1 for s in services for f in s['files'] if f['kind'] == 'po'),
            'boq': sum(1 for s in services for f in s['files'] if f['kind'] == 'boq'), 'quote': len((await quote_routes.list_quotes(cid, USER, db))['items'])}


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('known', [True, False])
async def test_approve_lands_where_chosen(db, store, monkeypatch, kind, known):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    await routes.mail_settings(routes.AutoInput(auto_approve=False), USER, db) if hasattr(routes, 'AutoInput') else None
    monkeypatch.setattr(importer, 'read_document', reader({}))  # nothing readable: the worst case
    sender = 'ravi@acmeretail.in' if known else 'someone@gmail.com'
    graph = FakeGraph([msg('m1', 'Docs', sender)], files={('m1', 'a1'): ('scan 0042.pdf' if known else 'PO 0042.pdf', b'%PDF-1.4 x')})
    await importer.run(db, 1, graph)
    item = (await routes.list_items('', '', USER, db))['items'][0]
    before = await where(db, c['id'])
    out = await routes.file_item(item['id'], routes.FileInput(kind=kind, customer_id=c['id']), USER, db)
    assert out['status'] in ('approved', 'saved') and out['kind'] == kind and out['customer_id'] == c['id']
    after = await where(db, c['id'])
    if kind != 'document':
        assert after[kind] == before[kind] + 1, (kind, before, after)
    # Move it to every other type and back: each time exactly one copy, in the right place.
    for other in KINDS:
        out = await routes.file_item(item['id'], routes.FileInput(kind=other, customer_id=c['id']), USER, db)
        now = await where(db, c['id'])
        assert out['kind'] == other
        for k in ('invoice', 'po', 'boq', 'quote'):
            assert now[k] == (1 if k == other else 0), (other, now)
    # Reject, then approve again from Rejected.
    await routes.undo(item['id'], USER, db)
    assert all(v == 0 for v in (await where(db, c['id'])).values())
    out = await routes.file_item(item['id'], routes.FileInput(kind='invoice', customer_id=c['id']), USER, db)
    assert (await where(db, c['id']))['invoice'] == 1 and out['status'] == 'approved'


@pytest.mark.asyncio
async def test_failed_move_keeps_the_po_file(db, store, monkeypatch):  # noqa: F811
    """Moving a filed PO to a bill that already exists fails, and the PO must still have its file."""
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({'PO 9.pdf': ('', {'invoice_number': 'INV-1', 'po_number': '9'})}))
    await importer.run(db, 1, FakeGraph([msg('m1', 'PO', 'ravi@acmeretail.in')], files={('m1', 'a1'): ('PO 9.pdf', b'%PDF-po')}))
    item = (await routes.list_items('', '', USER, db))['items'][0]
    await routes.file_item(item['id'], routes.FileInput(kind='po', customer_id=c['id']), USER, db)
    await db.commit()
    await db.execute("INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,period,currency,invoice_number,updated_by) VALUES('e1',1,?,(SELECT id FROM billing_workloads LIMIT 1),'2026-11','INR','INV-1','me')", (c['id'],))
    await db.commit()
    files = [f for s in (await service_routes.list_services(c['id'], USER, db))['items'] for f in s['files']]
    paths = {f['id']: (await ledger_routes.ledger.one(db, 'SELECT item_id FROM billing_service_files WHERE id=?', (f['id'],)))['item_id'] for f in files}
    with pytest.raises(Exception):
        await routes.file_item(item['id'], routes.FileInput(kind='invoice', customer_id=c['id']), USER, db)
    await db.rollback()
    assert all(p in store for p in paths.values())  # nothing deleted from storage
    item = (await routes.list_items('', '', USER, db))['items'][0]
    assert item['status'] == 'approved' and item['kind'] == 'po'


def test_known_fields_skip_a_second_read():
    item = {'kind': 'invoice', 'fields': '{"invoice_number": "INV-7", "total_amount": "118", "stored": [], "document_id": "d1", "period": "2026-04"}'}
    assert importer.known_fields(item, 'invoice') == {'invoice_number': 'INV-7', 'total_amount': '118'}
    assert importer.known_fields(item, 'quote') == {'invoice_number': 'INV-7', 'total_amount': '118'}  # same reader
    assert importer.known_fields(item, 'po') is None  # another reader: read again
    assert importer.known_fields(item, 'document') is None
    assert importer.known_fields({'kind': 'po', 'fields': '{"stored": [], "attachment_id": "x"}'}, 'po') is None  # nothing read before


@pytest.mark.asyncio
async def test_approve_does_not_run_ocr_again(db, store, monkeypatch):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer.billing_po, 'extract_po', None)
    calls = []

    async def extract(content, extension, ocr):
        calls.append(1)
        return {'suggestions': {'invoice_number': 'INV-77', 'total_amount': '118.00'}}, None
    monkeypatch.setattr(importer.invoices, 'extract_invoice', extract)
    graph = FakeGraph([msg('m1', 'Invoice', 'ravi@acmeretail.in')], files={('m1', 'a1'): ('Invoice INV-77.pdf', b'%PDF-1.4 x')})
    await importer.run(db, 1, graph)
    item = (await routes.list_items('', '', USER, db))['items'][0]
    assert item['kind'] == 'invoice' and len(calls) == 1
    await routes.file_item(item['id'], routes.FileInput(kind='invoice', customer_id=c['id']), USER, db)
    assert len(calls) == 1  # approving reused what the import read
    assert (await where(db, c['id']))['invoice'] == 1
