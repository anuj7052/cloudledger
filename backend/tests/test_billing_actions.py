"""Customer requests in mail and tickets become notes; approve / reject / remove of mailed files."""
import json

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_actions as routes, billing_mail_import as mail_routes
from services import billing_ledger as ledger
from services.billing_actions import find, save
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {**USER, 'account_id': 2}


def test_finds_requests_and_skips_chatter():
    found = find("Hi team,\nPlease upgrade the VM vm-app-01 to 8 cores by Friday.\nAlso kindly renew the M365 licences.\nThanks for the quick help!\n\nOn Mon, 1 Dec 2026 at 10:00, Anuj <a@x.com> wrote:\n> please delete the old disk")
    assert [(f['action'], f['target']) for f in found] == [('Upgrade', 'VM'), ('Update', 'licences')]
    assert find('Thanks, the server is fine now.') == []
    assert find('We had a meeting about the plan.') == []
    assert find('Can you resize the database to S3?')[0]['action'] == 'Resize'


@pytest.mark.asyncio
async def test_notes_are_per_workspace_and_stored_once(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    found = find('Please add 2 more users to the subscription.')
    assert await save(db, 1, c['id'], 'mail', 'm1', found, 'Mail · users', by='ravi') == 1
    assert await save(db, 1, c['id'], 'mail', 'm1', found) == 0
    await db.commit()
    data = await routes.list_notes(c['id'], USER, db)
    assert data['open'] == 1 and data['items'][0]['requested_by'] == 'ravi'
    with pytest.raises(HTTPException):
        await routes.list_notes(c['id'], OTHER, db)
    with pytest.raises(HTTPException):
        await routes.set_status(data['items'][0]['id'], routes.StatusInput(status='done'), OTHER, db)
    done = await routes.set_status(data['items'][0]['id'], routes.StatusInput(status='done'), USER, db)
    assert done['status'] == 'done' and done['done_by'] == 'a@b.c'
    await routes.add_note(c['id'], routes.NoteInput(text='Call about RI renewal'), USER, db)
    assert len((await routes.list_notes(c['id'], USER, db))['items']) == 2


@pytest.mark.asyncio
async def test_approve_files_bill_reject_takes_it_out_remove_deletes_file(db, monkeypatch):  # noqa: F811
    deleted = []

    async def fake_delete(owner, customer, path):
        deleted.append(path)
    monkeypatch.setattr(mail_routes.blob, 'delete', fake_delete)
    from services import billing_mail_import as importer

    async def fake_download(owner, customer, path):
        return b'%PDF-1.4 invoice'

    async def fake_read(kind, content, ext, filename='', ocr=None, known=None):
        return 'Invoice INV-9', {'invoice_number': 'INV-9', 'net_amount': '100'}
    monkeypatch.setattr(importer.blob, 'download', fake_download)
    monkeypatch.setattr(importer, 'read_document', fake_read)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    stored = [{'name': 'inv.pdf', 'path': f'workspace-1/customer-{c["id"]}/mail/x/inv.pdf'}, {'name': 'message.eml', 'path': f'workspace-1/customer-{c["id"]}/mail/x/message.eml'}]
    for item, doc in (('i1', 'd1'), ('i2', 'd2')):
        await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                         "VALUES(?,1,?,'customer','2026-11','inv.pdf',?,'azure-blob','p','','mail-import','{}','',?,'INR','100')", (doc, c['id'], doc, f'INV-{doc}'))
        await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,fields,created) VALUES(?,1,?,'a','invoice','review',?,'Bill','','inv.pdf',?,?)",
                         (item, item, c['id'], json.dumps({'stored': stored}), json.dumps([{'type': 'document', 'id': doc}])))
    await db.commit()
    await mail_routes.approve('i1', USER, db)
    # Approving files it under Bills & uploads; only a person confirms amounts.
    filed = json.loads((await ledger.one(db, "SELECT created FROM billing_mail_items WHERE id='i1'", ()))['created'])
    doc = next(x['id'] for x in filed if x['type'] == 'document')
    assert (await ledger.one(db, 'SELECT status,net_amount FROM billing_documents WHERE id=?', (doc,))) == {'status': 'needs_review', 'net_amount': None}
    await mail_routes.undo('i1', USER, db)
    assert await ledger.one(db, 'SELECT id FROM billing_documents WHERE id=?', (doc,)) is None
    with pytest.raises(HTTPException):
        await mail_routes.remove('i2', OTHER, db)
    await mail_routes.remove('i2', USER, db)
    assert await ledger.one(db, "SELECT id FROM billing_documents WHERE id='d2'", ()) is None
    assert deleted == [stored[0]['path']]  # the mail itself is kept
    assert all(i['id'] != 'i2' for i in (await mail_routes.list_items('', '', USER, db))['items'])


@pytest.mark.asyncio
async def test_approve_as_chosen_type(db, monkeypatch):  # noqa: F811
    from services import billing_mail_import as importer
    files, deleted = {}, []

    async def fake_download(owner, customer, path):
        assert path.startswith(f'workspace-{owner}/customer-{customer}/')
        return files.get(path, b'%PDF-1.4 PO 3800003584')

    async def fake_upload(owner, customer, period, kind, filename, content):
        path = f'workspace-{owner}/customer-{customer}/{period}/{kind}/{filename}'
        files[path] = content
        return {'id': path, 'stored': 'azure_blob'}

    async def fake_delete(owner, customer, path):
        deleted.append(path)

    async def fake_read(kind, content, ext, filename='', ocr=None, known=None):
        return 'PO 3800003584', ({'po_number': '3800003584'} if kind == 'po' else {'quote_number': 'Q-9', 'net_amount': '1195'})
    for mod in (importer.blob, mail_routes.blob):
        monkeypatch.setattr(mod, 'download', fake_download)
        monkeypatch.setattr(mod, 'upload', fake_upload)
        monkeypatch.setattr(mod, 'delete', fake_delete)
    monkeypatch.setattr(importer, 'read_document', fake_read)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Bellsonica'), USER, db)
    w = await __import__('routers.billing_ledger', fromlist=['x']).create_workload(c['id'], __import__('routers.billing_ledger', fromlist=['x']).WorkloadInput(name='Prod'), USER, db)
    await db.execute("INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,period,currency,status,amount_basis,updated_by) VALUES('e1',1,?,?,'2026-11','INR','needs_review','unspecified','mail-import')", (c['id'], w['id']))
    mine = f'workspace-1/customer-{c["id"]}/mail/x/po.pdf'
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,fields,created) VALUES('i1',1,'m1','a','invoice','review',?,'Bill','','po.pdf','PO for VM','Mahesh','2026-04-22',?,?)",
                     (c['id'], json.dumps({'stored': [{'name': 'po.pdf', 'path': mine}], 'entry_id': 'e1'}), json.dumps([{'type': 'entry', 'id': 'e1'}])))
    lost = 'workspace-1/customer-unassigned/mail/y/quote.pdf'
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,fields,created) VALUES('i2',1,'m2','b','quote','unmatched','','Quote','','quote.pdf','Disk quote','Anuj','2026-06-11',?,'[]')",
                     (json.dumps({'stored': [{'name': 'quote.pdf', 'path': lost}]}),))
    await db.commit()
    out = await mail_routes.file_item('i1', mail_routes.FileInput(kind='po'), USER, db)
    assert out['kind'] == 'po' and out['status'] == 'approved'
    assert await ledger.one(db, "SELECT id FROM billing_ledger WHERE id='e1'", ()) is None  # the old mail entry, untouched by people, is gone
    assert (await ledger.one(db, "SELECT po_number FROM billing_services WHERE customer_id=?", (c['id'],)))['po_number'] == '3800003584'
    with pytest.raises(HTTPException):
        await mail_routes.file_item('i2', mail_routes.FileInput(kind='quote'), USER, db)  # no customer chosen
    out = await mail_routes.file_item('i2', mail_routes.FileInput(kind='quote', customer_id=c['id']), USER, db)
    quote = await ledger.one(db, "SELECT number,file_path FROM billing_quotes WHERE customer_id=?", (c['id'],))
    assert quote['number'] == 'Q-9' and quote['file_path'].startswith(f'workspace-1/customer-{c["id"]}/')
    assert out['status'] == 'approved' and deleted == [lost]
    with pytest.raises(HTTPException):
        await mail_routes.file_item('i1', mail_routes.FileInput(kind='invoice'), OTHER, db)


@pytest.mark.asyncio
async def test_mailed_bill_never_touches_monthly_billing(db, monkeypatch):  # noqa: F811
    from services import billing_mail_import as importer

    async def fake_download(owner, customer, path):
        return b'%PDF-1.4 invoice'

    async def fake_read(kind, content, ext, filename='', ocr=None, known=None):
        return 'Invoice INV-7 total 5000', {'invoice_number': 'INV-7', 'net_amount': '5000', 'currency': 'INR'}
    monkeypatch.setattr(importer.blob, 'download', fake_download)
    monkeypatch.setattr(importer, 'read_document', fake_read)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    path = f'workspace-1/customer-{c["id"]}/mail/x/inv.pdf'
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,fields,created) VALUES('i9',1,'m9','a','document','review',?,'Doc','','inv.pdf','Invoice','Redington','2026-11-02',?,'[]')",
                     (c['id'], json.dumps({'stored': [{'name': 'inv.pdf', 'path': path}]})))
    await db.commit()
    out = await mail_routes.file_item('i9', mail_routes.FileInput(kind='invoice'), USER, db)
    assert out['status'] == 'approved'
    assert await ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=1', ()) is None
    doc = await ledger.one(db, 'SELECT * FROM billing_documents WHERE owner_id=1 AND customer_id=?', (c['id'],))
    assert doc['status'] == 'needs_review' and doc['net_amount'] is None and doc['invoice_number'] == ''
    assert json.loads(doc['extraction'])['suggestions']['net_amount'] == '5000'
    item = await ledger.one(db, "SELECT * FROM billing_mail_items WHERE id='i9'", ())
    assert (await importer.reread(db, 1, item))['result'] == 'updated'
    assert await ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=1', ()) is None
    assert (await ledger.one(db, 'SELECT net_amount FROM billing_documents WHERE id=?', (doc['id'],)))['net_amount'] is None


@pytest.mark.asyncio
async def test_remove_entries_mail_import_made(db):  # noqa: F811
    from routers import billing_ledger as lr
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    w = await lr.create_workload(c['id'], lr.WorkloadInput(name='Prod'), USER, db)
    for key, by in (('auto', 'mail-import'), ('edited', 'person')):
        await db.execute("INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,period,currency,status,amount_basis,updated_by) VALUES(?,1,?,?,'2026-10','INR','needs_review','net',?)", (key, c['id'], w['id'], by))
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,fields,created) VALUES('i1',1,'m','a','invoice','approved',?,'Bill','','x.pdf',?,?)",
                     (c['id'], json.dumps({'entry_id': 'auto', 'stored': []}), json.dumps([{'type': 'entry', 'id': 'auto'}, {'type': 'document', 'id': 'd'}])))
    await db.commit()
    assert [e['id'] for e in (await mail_routes.made_entries(USER, db))['items']] == ['auto']
    assert (await mail_routes.made_entries(OTHER, db))['items'] == []
    assert (await mail_routes.remove_made_entries(OTHER, db))['removed'] == 0
    assert (await mail_routes.remove_made_entries(USER, db))['removed'] == 1
    left = [r['id'] async for r in await db.execute('SELECT id FROM billing_ledger WHERE owner_id=1')]
    assert left == ['edited']
    item = await ledger.one(db, "SELECT created,fields FROM billing_mail_items WHERE id='i1'", ())
    assert json.loads(item['created']) == [{'type': 'document', 'id': 'd'}] and 'entry_id' not in json.loads(item['fields'])


@pytest.mark.asyncio
async def test_rejected_can_be_filed_and_filed_can_be_rejected(db, monkeypatch):  # noqa: F811
    from services import billing_mail_import as importer

    async def fake_download(owner, customer, path):
        return b'%PDF-1.4 quote'

    async def fake_read(kind, content, ext, filename='', ocr=None, known=None):
        return 'Quote Q-5', {'quote_number': 'Q-5'}
    monkeypatch.setattr(importer.blob, 'download', fake_download)
    monkeypatch.setattr(importer, 'read_document', fake_read)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    stored = json.dumps({'stored': [{'name': 'q.pdf', 'path': f'workspace-1/customer-{c["id"]}/mail/x/q.pdf'}]})
    for key, status in (('r1', 'undone'), ('s1', 'saved')):
        await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,fields,created) VALUES(?,1,?,'a','document',?,?,'Doc','','q.pdf','Quote','Ravi','2026-11-01',?,'[]')",
                         (key, key, status, c['id'], stored))
    await db.commit()
    out = await mail_routes.file_item('r1', mail_routes.FileInput(kind='quote'), USER, db)
    assert out['status'] == 'approved' and out['kind'] == 'quote'
    assert (await ledger.one(db, 'SELECT number FROM billing_quotes WHERE customer_id=?', (c['id'],)))['number'] == 'Q-5'
    assert (await mail_routes.undo('s1', USER, db))['item']['status'] == 'undone'
    await mail_routes.undo('r1', USER, db)
    assert await ledger.one(db, 'SELECT id FROM billing_quotes WHERE customer_id=?', (c['id'],)) is None


@pytest.mark.asyncio
async def test_approve_filed_item_again_changes_nothing(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,fields,created) VALUES('k1',1,'m','a','po','approved',?,'PO','','po.pdf','{}',?)",
                     (c['id'], json.dumps([{'type': 'service', 'id': 's-x'}])))
    await db.commit()
    out = await mail_routes.file_item('k1', mail_routes.FileInput(kind='po'), USER, db)
    assert out['status'] == 'approved' and out['created'] == [{'type': 'service', 'id': 's-x'}]


@pytest.mark.asyncio
async def test_deleting_a_filed_record_puts_mail_back_in_rejected(db, monkeypatch):  # noqa: F811
    from routers import billing as bills, billing_quotes as quotes

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(bills.blob, 'delete', nothing)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                     "VALUES('d1',1,?,'customer','2026-11','inv.pdf','x','azure-blob','p','','mail-import','{}','','','',NULL)", (c['id'],))
    await db.execute("INSERT INTO billing_quotes(id,owner_id,customer_id,number,created_by) VALUES('q1',1,?,'Q-1','mail-import')", (c['id'],))
    for key, made in (('b1', [{'type': 'document', 'id': 'd1'}]), ('b2', [{'type': 'customer', 'id': 'cx'}, {'type': 'quote', 'id': 'q1'}])):
        await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,fields,created) VALUES(?,1,?,'a','invoice','approved',?,'x','','f.pdf','{}',?)",
                         (key, key, c['id'], json.dumps(made)))
    await db.commit()
    await bills.delete_document('d1', USER, db)
    await quotes.delete_quote('q1', USER, db)
    for key in ('b1', 'b2'):
        row = await ledger.one(db, 'SELECT status,created,detail FROM billing_mail_items WHERE id=?', (key,))
        assert row['status'] == 'undone' and row['created'] == '[]' and 'Back in Rejected' in row['detail']


@pytest.mark.asyncio
async def test_read_bill_again_only_changes_suggestions(db, monkeypatch):  # noqa: F811
    from routers import billing as bills

    async def fake_download(owner, customer, path):
        return b'%PDF'

    async def fake_extract(content, ext, ocr=None, thorough=False):
        assert thorough
        return {'method': 'ocr', 'suggestions': {'invoice_number': 'INV-5', 'net_amount': '100.00', 'tax_amount': '18.00', 'total_amount': '118.00'}}, 'Read.'
    monkeypatch.setattr(bills.blob, 'download', fake_download)
    monkeypatch.setattr(bills.invoices, 'extract_invoice', fake_extract)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                     "VALUES('d1',1,?,'customer','2026-11','inv.pdf','x','azure-blob','p','','one','{}','','','',NULL)", (c['id'],))
    await db.commit()
    out = await bills.read_document_again('d1', USER, db)
    assert out['extraction']['suggestions']['tax_amount'] == '18.00' and out['net_amount'] is None
    with pytest.raises(HTTPException):
        await bills.read_document_again('d1', OTHER, db)


@pytest.mark.asyncio
async def test_quote_linked_to_po_on_create(db):  # noqa: F811
    from routers import billing_quotes as quotes, billing_ledger as lr, billing_services as svc
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    other = await customer_routes.create_customer(customer_routes.CustomerInput(name='Beta'), USER, db)
    w = await lr.create_workload(c['id'], lr.WorkloadInput(name='Prod'), USER, db)
    s = await svc.create_service(c['id'], svc.ServiceInput(workload_id=w['id'], name='VM'), USER, db)
    q = await quotes.create_quote(c['id'], quotes.QuoteInput(title='VM quote', service_id=s['id']), USER, db)
    assert q['service_id'] == s['id']
    with pytest.raises(HTTPException):
        await quotes.create_quote(other['id'], quotes.QuoteInput(title='x', service_id=s['id']), USER, db)


@pytest.mark.asyncio
async def test_inbox_archive_deleted_undo_and_delete_forever(db, monkeypatch):  # noqa: F811
    deleted = []

    async def fake_delete(owner, customer, path):
        deleted.append(path)
    monkeypatch.setattr(mail_routes.blob, 'delete', fake_delete)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    stored = [{'name': 'q.pdf', 'path': f'workspace-1/customer-{c["id"]}/mail/x/q.pdf'}, {'name': 'message.eml', 'path': f'workspace-1/customer-{c["id"]}/mail/x/message.eml'}]
    for item, status, created in (('n1', 'review', []), ('f1', 'approved', [{'type': 'quote', 'id': 'q1'}])):
        await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,filename,fields,created) VALUES(?,1,?,'a','quote',?,?,'q.pdf',?,?)",
                         (item, item, status, c['id'], json.dumps({'stored': stored}), json.dumps(created)))
    await db.commit()
    folder = lambda i: ledger.one(db, 'SELECT folder,folder_from,status FROM billing_mail_items WHERE id=?', (i,))  # noqa: E731
    with pytest.raises(HTTPException):  # another workspace cannot touch it
        await mail_routes.move_folder(mail_routes.FolderInput(ids=['n1'], folder='archive'), OTHER, db)
    await mail_routes.move_folder(mail_routes.FolderInput(ids=['n1', 'f1'], folder='archive'), USER, db)
    assert (await folder('n1'))['folder'] == 'archive'
    await mail_routes.move_folder(mail_routes.FolderInput(ids=['n1'], folder='deleted'), USER, db)
    assert await folder('n1') == {'folder': 'deleted', 'folder_from': 'archive', 'status': 'review'}
    await mail_routes.move_folder(mail_routes.FolderInput(ids=['n1'], folder='restore'), USER, db)  # undo: back where it was
    assert (await folder('n1'))['folder'] == 'archive'
    with pytest.raises(HTTPException):  # only from Deleted
        await mail_routes.purge('n1', USER, db)
    await mail_routes.move_folder(mail_routes.FolderInput(ids=['n1', 'f1'], folder='deleted'), USER, db)
    assert await mail_routes.purge('n1', USER, db) == {'deleted_files': 2, 'records_kept': 0}
    assert deleted == [s['path'] for s in stored]
    # A filed mail keeps its quotation and files; only the mail leaves the list.
    assert await mail_routes.purge('f1', USER, db) == {'deleted_files': 0, 'records_kept': 1}
    assert (await folder('f1'))['status'] == 'removed'
    assert not (await mail_routes.list_items('', '', USER, db))['items']
