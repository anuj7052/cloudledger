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
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    stored = [{'name': 'inv.pdf', 'path': f'workspace-1/customer-{c["id"]}/mail/x/inv.pdf'}, {'name': 'message.eml', 'path': f'workspace-1/customer-{c["id"]}/mail/x/message.eml'}]
    for item, doc in (('i1', 'd1'), ('i2', 'd2')):
        await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                         "VALUES(?,1,?,'customer','2026-11','inv.pdf',?,'azure-blob','p','','mail-import','{}','',?,'INR','100')", (doc, c['id'], doc, f'INV-{doc}'))
        await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,fields,created) VALUES(?,1,?,'a','invoice','review',?,'Bill','','inv.pdf',?,?)",
                         (item, item, c['id'], json.dumps({'stored': stored}), json.dumps([{'type': 'document', 'id': doc}])))
    await db.commit()
    await mail_routes.approve('i1', USER, db)
    assert (await ledger.one(db, "SELECT status FROM billing_documents WHERE id='d1'", ()))['status'] == 'confirmed'
    await mail_routes.undo('i1', USER, db)
    assert await ledger.one(db, "SELECT id FROM billing_documents WHERE id='d1'", ()) is None
    with pytest.raises(HTTPException):
        await mail_routes.remove('i2', OTHER, db)
    await mail_routes.remove('i2', USER, db)
    assert await ledger.one(db, "SELECT id FROM billing_documents WHERE id='d2'", ()) is None
    assert deleted == [stored[0]['path']]  # the mail itself is kept
    assert all(i['id'] != 'i2' for i in (await mail_routes.list_items('', '', USER, db))['items'])
