import json

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_ledger as routes
from services import billing_ledger as ledger
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {'account_id': 2, 'user_id': 'two', 'actor_id': 2, 'email': 'x@y.z'}


@pytest.mark.asyncio
async def test_remark_and_proof_bill_without_touching_amounts(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    other = await customer_routes.create_customer(customer_routes.CustomerInput(name='Beta'), USER, db)
    w = await routes.create_workload(c['id'], routes.WorkloadInput(name='Prod'), USER, db)
    e = await routes.create_entry(w['id'], routes.EntryInput(period='2026-10', currency='INR', invoice_number='INV-1', customer_amount='100', distributor_amount='80'), USER, db)
    for key, cust in (('d1', c['id']), ('d2', other['id'])):
        await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                         "VALUES(?,1,?,'customer','2026-10','inv.pdf',?,'azure-blob','p','','one','{}','','INV-1','INR','100')", (key, cust, key))
    await db.commit()
    out = await routes.update_entry_meta(e['id'], routes.EntryMetaInput(notes='  Paid by cheque  ', proof_documents=['d1', 'd1']), USER, db)
    assert out['notes'] == 'Paid by cheque' and json.loads(out['proof_documents']) == ['d1']
    assert (out['customer_amount'], out['distributor_amount']) == ('100', '80')
    with pytest.raises(HTTPException):  # another customer's bill
        await routes.update_entry_meta(e['id'], routes.EntryMetaInput(proof_documents=['d2']), USER, db)
    with pytest.raises(HTTPException):  # another workspace
        await routes.update_entry_meta(e['id'], routes.EntryMetaInput(notes='x'), OTHER, db)
    data = await ledger.customer_ledger(db, 1, c['id'])
    assert data['entries'][0]['proof_documents'] == ['d1'] and [d['id'] for d in data['documents']] == ['d1']
    await db.execute("DELETE FROM billing_documents WHERE id='d1'")
    assert (await ledger.customer_ledger(db, 1, c['id']))['entries'][0]['proof_documents'] == []
