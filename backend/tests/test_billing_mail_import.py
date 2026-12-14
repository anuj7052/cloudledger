import json

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_ledger as ledger_routes, billing_mail_import as routes, billing_services as service_routes
from services import billing_mail_import as importer
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}


def msg(mid, subject, sender, date='2026-11-10', preview='', to='anuj@foetron.com'):
    return {'id': mid, 'subject': subject, 'bodyPreview': preview, 'receivedDateTime': f'{date}T09:00:00Z', 'webLink': f'https://outlook/{mid}',
            'from': {'emailAddress': {'name': sender.split('@')[0].title(), 'address': sender}}, 'toRecipients': [{'emailAddress': {'address': to}}]}


class FakeGraph:
    base = 'https://graph/me'

    def __init__(self, with_files, plain=(), files=None):
        self.with_files, self.plain, self.files = list(with_files), list(plain), files or {}

    async def mailbox(self):
        return 'anuj@foetron.com'

    async def messages(self, since, attachments_only):
        return self.with_files if attachments_only else self.with_files + self.plain

    async def attachments(self, mid):
        return [{'id': aid, 'name': name, 'size': len(data), 'isInline': False} for (m, aid), (name, data) in self.files.items() if m == mid]

    async def attachment(self, mid, aid):
        return self.files[(mid, aid)][1]

    async def eml(self, mid):
        return b'From: x\r\n\r\napproved'

    async def _get(self, url, params=None):
        mid = url.rsplit('/', 1)[-1]
        return next(m for m in self.with_files if m['id'] == mid)


@pytest.fixture
def store(monkeypatch):
    blobs = {}

    async def upload(owner, customer, period, kind, filename, content):
        path = importer.blob.blob_path(owner, customer, period, kind, filename)
        blobs[path] = content
        return {'id': path}

    async def delete(owner, customer, path):
        blobs.pop(path, None)

    monkeypatch.setattr(importer.blob, 'upload', upload)
    async def download(owner, customer, path):
        return blobs[path]
    monkeypatch.setattr(importer.blob, 'delete', delete)
    monkeypatch.setattr(importer.blob, 'download', download)
    return blobs


def reader(table):
    """Pretend file reading: text and fields per filename."""
    async def read_document(kind, content, extension, filename='', ocr=None, known=None):
        return table.get(filename, ('', {}))
    return read_document


def test_classify_and_match_helpers():
    assert importer.classify('PO_4500012345.pdf', '') == 'po'
    assert importer.classify('scan.pdf', 'BOQ for landing zone') == 'boq'
    assert importer.classify('INV-106.pdf', 'PO 77') == 'invoice'
    assert importer.classify('logo.png', 'hello') is None
    customers = [{'id': 'c1', 'name': 'Acme Retail Pvt Ltd', 'contact_email': 'ravi@acmeretail.in'}, {'id': 'c2', 'name': 'Zenith Labs', 'contact_email': ''}]
    assert importer.match_customer(customers, [], msg('m', 'x', 'meera@acmeretail.in'), '', 'foetron.com')[0]['id'] == 'c1'
    assert importer.match_customer(customers, [], msg('m', 'PO from Zenith Labs', 'colleague@foetron.com'), '', 'foetron.com')[0]['id'] == 'c2'
    assert importer.match_customer(customers, [{'customer_id': 'c2', 'po_number': 'PO-991'}], msg('m', 'fwd', 'x@foetron.com'), 'Ref PO-991', 'foetron.com')[0]['id'] == 'c2'
    assert importer.match_customer(customers, [], msg('m', 'hi', 'x@gmail.com'), '', 'foetron.com') == (None, '')
    assert importer.buyer_gstin('Supplier GSTIN 29ABCDE1234F1Z5\nBill To: Acme GSTIN: 27AAACA1234B1Z9') == '27AAACA1234B1Z9'


@pytest.mark.asyncio
async def test_run_creates_customer_po_boq_bill_and_approval_then_undo(db, store, monkeypatch):  # noqa: F811
    existing = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    work = await ledger_routes.create_workload(existing['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({
        'PO_4500012345.pdf': ('Purchase order', {'po_number': '4500012345', 'po_date': '2026-11-01', 'monthly_cost': '25000', 'name': 'Azure VMs', 'currency': 'INR'}),
        'BOQ v3.xlsx': ('BOQ v3 for PO 4500012345', {'boq_ref': 'BOQ v3'}),
        'Tax Invoice INV-106.pdf': ('Invoice date 05/11/2026', {'invoice_number': 'INV-106', 'net_amount': '25000.00', 'currency': 'INR'}),
        'Purchase Order 88.pdf': ('Bill To: Zenith Labs GSTIN 27AAACZ1234B1Z9', {'po_number': 'ZL-88', 'customer_name': 'Zenith Labs Pvt Ltd'}),
        'po.pdf': ('', {}),
    }))
    graph = FakeGraph(
        [msg('m1', 'PO for Azure', 'ravi@acmeretail.in'), msg('m2', 'Updated BOQ', 'ravi@acmeretail.in'), msg('m3', 'Invoice for Nov', 'anuj@foetron.com', to='ravi@acmeretail.in'),
         msg('m4', 'New order', 'buyer@zenithlabs.io'), msg('m5', 'PO', 'someone@gmail.com')],
        plain=[msg('m6', 'Approved - go ahead with 4500012345', 'ravi@acmeretail.in')],
        files={('m1', 'a1'): ('PO_4500012345.pdf', b'%PDF-po'), ('m2', 'a2'): ('BOQ v3.xlsx', b'boq'), ('m3', 'a3'): ('Tax Invoice INV-106.pdf', b'%PDF-inv'),
               ('m4', 'a4'): ('Purchase Order 88.pdf', b'%PDF-zl'), ('m5', 'a5'): ('po.pdf', b'%PDF-x')})
    await db.execute("INSERT INTO billing_mail_sync(owner_id,mailbox,auto_approve) VALUES(1,'anuj@foetron.com',0)")
    result = await importer.run(db, 1, graph)
    assert (result['review'], result['unmatched']) == (4, 1) and result['mailbox'] == 'anuj@foetron.com'

    # Nothing is filed before you approve: no PO, no bill.
    assert (await service_routes.list_services(existing['id'], USER, db))['items'] == []
    assert await importer.ledger.one(db, 'SELECT id FROM billing_documents WHERE owner_id=1', ()) is None

    zenith = next(c for c in (await customer_routes.customers(USER, db))['items'] if c['name'] == 'Zenith Labs Pvt Ltd')
    assert (zenith['contact_email'], zenith['gstin']) == ('buyer@zenithlabs.io', '27AAACZ1234B1Z9')

    listed = await routes.list_items('', '', USER, db)
    assert listed['counts'] == {'review': 4, 'unmatched': 1} and listed['sync']['mailbox'] == 'anuj@foetron.com'

    # Originals kept: every item has its attachment and the mail (.eml) in storage.
    bill = next(i for i in listed['items'] if i['kind'] == 'invoice')
    names = [f['name'] for f in bill['fields']['stored']]
    assert names == ['Tax Invoice INV-106.pdf', 'message.eml'] and all(f['path'] in store for f in bill['fields']['stored'])
    assert bill['fields']['stored'][0]['path'].startswith(f"workspace-1/customer-{existing['id']}/mail/2026-11-10-")
    unmatched = next(i for i in listed['items'] if i['status'] == 'unmatched')
    assert unmatched['fields']['stored'][0]['path'].startswith('workspace-1/customer-unassigned/mail/')

    # Approve: the PO goes to Services & POs, the BOQ joins it, the bill goes to Bills & uploads.
    for name in ('PO_4500012345.pdf', 'BOQ v3.xlsx', 'Tax Invoice INV-106.pdf'):
        item = next(i for i in listed['items'] if i['filename'] == name)
        assert (await routes.approve(item['id'], USER, db))['status'] == 'approved'
    services = (await service_routes.list_services(existing['id'], USER, db))['items']
    assert len(services) == 1
    po = services[0]
    assert (po['po_number'], po['monthly_cost'], po['workload_id'], po['boq_ref']) == ('4500012345', '25000', work['id'], 'BOQ v3')
    assert sorted(f['kind'] for f in po['files']) == ['boq', 'po']
    entries = (await ledger_routes.ledger.customer_ledger(db, 1, existing['id']))['entries']
    assert not any(e['invoice_number'] == 'INV-106' for e in entries)  # Monthly billing untouched
    doc = await importer.ledger.one(db, 'SELECT * FROM billing_documents WHERE owner_id=1 AND customer_id=?', (existing['id'],))
    assert (doc['invoice_number'], doc['net_amount'], doc['status'], doc['drive_id']) == ('', None, 'needs_review', 'azure-blob')
    assert json.loads(doc['extraction'])['suggestions']['invoice_number'] == 'INV-106'  # shown as a suggestion only

    # Second run: the approval mail now finds its PO and waits for you; nothing else is new.
    again = await importer.run(db, 1, graph)
    assert again['review'] == 1 and again['unmatched'] == 0
    approval = next(i for i in (await routes.list_items('review', '', USER, db))['items'] if i['kind'] == 'approval')
    assert (await routes.approve(approval['id'], USER, db))['status'] == 'approved'
    assert 'approval' in [f['kind'] for f in (await service_routes.list_services(existing['id'], USER, db))['items'][0]['files']]

    # Rejecting the new customer's PO removes the customer it made too.
    zl_item = next(i for i in listed['items'] if i['customer_id'] == zenith['id'])
    undone = await routes.undo(zl_item['id'], USER, db)
    assert 'customer' in undone['removed']
    assert not any(c['name'].startswith('Zenith') for c in (await customer_routes.customers(USER, db))['items'])

    # Unmatched PO from a gmail sender: user picks the customer.
    gm = next(i for i in listed['items'] if i['status'] == 'unmatched')
    status = await importer.assign(db, 1, graph, gm, dict(existing))
    assert status == 'review'
    item = (await routes.list_items('review', existing['id'], USER, db))['items']
    assert any(i['message_id'] == 'm5' for i in item)


@pytest.mark.asyncio
async def test_duplicate_bill_is_skipped(db, store, monkeypatch):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme', contact_email='r@acme.in'), USER, db)
    w = await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    await ledger_routes.create_entry(w['id'], ledger_routes.EntryInput(period='2026-10', currency='INR', invoice_number='INV-1', customer_amount='10'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({'invoice INV-1.pdf': ('', {'invoice_number': 'INV-1', 'net_amount': '10'})}))
    graph = FakeGraph([msg('m1', 'Invoice', 'r@acme.in')], files={('m1', 'a'): ('invoice INV-1.pdf', b'%PDF')})
    result = await importer.run(db, 1, graph)
    assert result['skipped'] == 1 and result['review'] == 0
    row = await importer.ledger.one(db, 'SELECT status, created FROM billing_mail_items WHERE owner_id=1', ())
    assert row['status'] == 'skipped' and json.loads(row['created']) == []


@pytest.mark.asyncio
async def test_mail_connects_and_disconnects_and_reads_only_the_connected_mailbox(db, monkeypatch):  # noqa: F811
    boxes = {'tok-anuj': 'anuj@foetron.com', 'tok-ravi': 'ravi@foetron.com'}
    runs = []

    class Graph:
        def __init__(self, token, mailbox=''):
            self.token = token

        async def mailbox(self):
            return boxes[self.token]

        async def close(self):
            pass

    async def fake_run(db, owner, graph, days=60, mailbox=''):
        runs.append(graph.token)
        return {'review': 0}
    monkeypatch.setattr(importer, 'GraphMail', Graph)
    monkeypatch.setattr(importer, 'run', fake_run)
    admin = {**USER, 'can_administer': True}
    assert not (await routes.mail_status(admin, db))['connected']
    with pytest.raises(HTTPException) as err:
        await routes.run_import(None, admin, db, 'tok-anuj')
    assert err.value.status_code == 409 and 'not connected' in err.value.detail
    state = await routes.connect_mail(admin, db, 'tok-anuj')
    assert state['connected'] and state['mailbox'] == 'anuj@foetron.com'
    await routes.run_import(None, admin, db, 'tok-anuj')
    with pytest.raises(HTTPException) as err:  # someone else's sign-in never reads their mail into this workspace
        await routes.run_import(None, admin, db, 'tok-ravi')
    assert 'anuj@foetron.com' in err.value.detail and runs == ['tok-anuj']
    state = await routes.disconnect_mail(admin, db)
    assert not state['connected'] and state['mailbox'] == ''
    with pytest.raises(HTTPException):
        await routes.run_import(None, admin, db, 'tok-anuj')
    async with db.execute("SELECT action FROM billing_changes WHERE owner_id=1 AND entity_type='mail_connection' ORDER BY created_at") as cur:
        assert [r[0] for r in await cur.fetchall()] == ['connect', 'disconnect']


@pytest.mark.asyncio
async def test_read_amounts_again_only_refreshes_suggestions(db, store, monkeypatch):  # noqa: F811
    from routers import billing_mail_import as mail_routes
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({'Invoice A-1.pdf': ('', {'invoice_number': 'A-1'}), 'Invoice B-2.pdf': ('', {'invoice_number': 'B-2'})}))
    graph = FakeGraph([msg('m1', 'Invoice', 'anuj@foetron.com', to='ravi@acmeretail.in'), msg('m2', 'Invoice', 'anuj@foetron.com', to='ravi@acmeretail.in')],
                      files={('m1', 'a1'): ('Invoice A-1.pdf', b'%PDF-a'), ('m2', 'a2'): ('Invoice B-2.pdf', b'%PDF-b')})
    await importer.run(db, 1, graph)
    items = {i['filename']: i for i in (await mail_routes.list_items('', '', USER, db))['items']}

    async def download(owner, folder, path):
        return store[path]
    monkeypatch.setattr(importer.blob, 'download', download)
    monkeypatch.setattr(importer, 'read_document', reader({'Invoice A-1.pdf': ('', {'invoice_number': 'A-1', 'net_amount': '1000.00', 'tax_amount': '180.00'}),
                                                             'Invoice B-2.pdf': ('', {'invoice_number': 'B-2'})}))
    one = await mail_routes.reread_item(items['Invoice A-1.pdf']['id'], USER, db)
    assert one['result'] == 'updated'
    doc = await ledger_routes.ledger.one(db, "SELECT net_amount, tax_amount, extraction FROM billing_documents WHERE filename='Invoice A-1.pdf'", ())
    assert (doc['net_amount'], doc['tax_amount']) == (None, None)  # amounts are entered by a person only
    assert json.loads(doc['extraction'])['suggestions']['net_amount'] == '1000.00'
    assert await ledger_routes.ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=1', ()) is None
    everything = await mail_routes.reread_all('', c['id'], USER, db)
    assert (await mail_routes.reread_all('', 'someone-else', USER, db))['counts'] == {}
    assert everything['counts'] == {'updated': 1, 'not_read': 1}


def test_eml_text_reads_body():
    raw = b'Subject: Invoice for Nov\r\nContent-Type: text/plain\r\n\r\nInvoice amount INR 1,18,000 due by 30 Nov.'
    assert importer.invoices.amounts(importer.eml_text(raw))['total_amount'] == '118000.00'


@pytest.mark.asyncio
async def test_sure_matches_file_automatically_quotes_and_other_documents_saved(db, store, monkeypatch):  # noqa: F811
    from routers import billing_mail_import as mail_routes
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({
        'Invoice A-1.pdf': ('', {'invoice_number': 'A-1', 'net_amount': '1000.00'}),
        'Invoice B-2.pdf': ('', {'invoice_number': 'B-2'}),
        'Quotation Q-77.pdf': ('', {'quote_number': 'Q-77', 'net_amount': '50000.00', 'valid_until': '2026-12-31'}),
    }))
    graph = FakeGraph([msg('m1', 'Invoice', 'anuj@foetron.com', to='ravi@acmeretail.in'), msg('m2', 'Invoice', 'anuj@foetron.com', to='ravi@acmeretail.in'),
                       msg('m3', 'Our proposal', 'anuj@foetron.com', to='ravi@acmeretail.in'), msg('m4', 'Network diagram', 'ravi@acmeretail.in'),
                       msg('m5', 'Hello', 'stranger@unknown.io')],
                      files={('m1', 'a1'): ('Invoice A-1.pdf', b'%PDF-a'), ('m2', 'a2'): ('Invoice B-2.pdf', b'%PDF-b'), ('m3', 'a3'): ('Quotation Q-77.pdf', b'%PDF-q'),
                             ('m4', 'a4'): ('Network diagram.docx', b'docx' * 100), ('m5', 'a5'): ('notes.docx', b'x' * 100)})
    result = await importer.run(db, 1, graph)
    assert (result['approved'], result['review'], result['saved']) == (3, 0, 1)
    items = {i['filename']: i for i in (await mail_routes.list_items('', '', USER, db))['items']}
    assert items['Invoice A-1.pdf']['status'] == 'approved' and items['Invoice B-2.pdf']['status'] == 'approved'  # filed in Bills & uploads only
    assert items['Network diagram.docx']['status'] == 'saved' and items['Network diagram.docx']['kind'] == 'document' and 'notes.docx' not in items
    assert await ledger_routes.ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=1', ()) is None  # Monthly billing untouched
    quote = await ledger_routes.ledger.one(db, 'SELECT * FROM billing_quotes WHERE owner_id=1', ())
    assert (quote['number'], quote['amount'], quote['status'], quote['valid_until'], quote['source']) == ('Q-77', '50000.00', 'sent', '2026-12-31', 'mail')
    assert any(p.endswith('Network-diagram.docx') or 'Network' in p for p in store)
    await mail_routes.undo(items['Quotation Q-77.pdf']['id'], USER, db)
    assert await ledger_routes.ledger.one(db, 'SELECT id FROM billing_quotes WHERE owner_id=1', ()) is None


@pytest.mark.asyncio
async def test_every_po_is_a_new_entry(db, store, monkeypatch):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail Pvt Ltd', contact_email='ravi@acmeretail.in'), USER, db)
    await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    monkeypatch.setattr(importer, 'read_document', reader({'PO 1001.pdf': ('PO 1001', {'po_number': '1001'}), 'PO 1002.pdf': ('PO 1002 replaces PO 1001', {'po_number': '1002'}),
                                                             'PO 1001 copy.pdf': ('PO 1001', {'po_number': '1001'})}))
    graph = FakeGraph([msg('m1', 'PO', 'ravi@acmeretail.in'), msg('m2', 'New PO, ref 1001', 'ravi@acmeretail.in'), msg('m3', 'PO again', 'ravi@acmeretail.in')],
                      files={('m1', 'a1'): ('PO 1001.pdf', b'%PDF-1'), ('m2', 'a2'): ('PO 1002.pdf', b'%PDF-2'), ('m3', 'a3'): ('PO 1001 copy.pdf', b'%PDF-3')})
    await importer.run(db, 1, graph)
    services = (await service_routes.list_services(c['id'], USER, db))['items']
    assert sorted(s['po_number'] for s in services) == ['1001', '1002']  # the resent 1001 joins its own PO
