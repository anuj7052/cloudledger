"""One distributor invoice for the whole tenant, three subscriptions billed: cost shared by what each was billed."""
from decimal import Decimal

import pytest

from routers import billing as customer_routes, billing_combined as combined, billing_ledger as routes
from services import billing_ledger as ledger
from services.billing_allocation import allocate
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}


def entry(i, sub, billed, cost=None, scope='subscription', period='2026-11'):
    return {'id': i, 'workload_id': sub, 'period': period, 'currency': 'INR', 'customer_amount': billed, 'distributor_amount': cost, 'cost_scope': scope, 'status': 'recorded'}


def test_rule():
    es = [entry('a', 's1', '100'), entry('b', 's2', '200'), entry('c', 's3', '300')]
    per, months = allocate(es, [{'period': '2026-11', 'currency': 'INR', 'lines': [{'type': 'Pay-as-you-go', 'amount': 0, 'distributor_amount': '480'}]}])
    assert [per[k]['cost'] for k in 'abc'] == [Decimal('80.00'), Decimal('160.00'), Decimal('240.00')]
    assert months[('2026-11', 'INR')]['unallocated'] == 0
    # Typed on one bill but marked "covers the whole tenant": same result.
    es[0]['distributor_amount'], es[0]['cost_scope'] = '480', 'tenant'
    per, _ = allocate(es, [])
    assert [per[k]['cost'] for k in 'abc'] == [Decimal('80.00'), Decimal('160.00'), Decimal('240.00')]
    # A split on the Tenant bill wins; a month with no bills keeps the cost unallocated.
    per, months = allocate([entry('a', 's1', '100'), entry('b', 's2', '200')], [
        {'period': '2026-11', 'currency': 'INR', 'lines': [{'type': 'Monthly RI', 'amount': 0, 'distributor_amount': '90', 'split': {'s1': '90'}}]},
        {'period': '2026-10', 'currency': 'INR', 'lines': [{'type': 'Pay-as-you-go', 'amount': 0, 'distributor_amount': '50'}]}])
    assert (per['a']['cost'], per['b']['cost']) == (Decimal('90.00'), Decimal('0'))
    assert months[('2026-10', 'INR')]['unallocated'] == Decimal('50')
    # Uneven shares still add up exactly.
    per, _ = allocate([entry('a', 's1', '1'), entry('b', 's2', '1'), entry('c', 's3', '1')], [{'period': '2026-11', 'currency': 'INR', 'lines': [{'type': 'Other', 'amount': 0, 'distributor_amount': '100'}]}])
    assert sum(per[k]['cost'] for k in 'abc') == Decimal('100')


@pytest.mark.asyncio
async def test_customer_ledger_profit_with_tenant_bill(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    subs = [await routes.create_workload(c['id'], routes.WorkloadInput(name=n), USER, db) for n in ('Prod', 'Dev', 'Test')]
    for w, billed in zip(subs, ('100', '200', '300')):
        await routes.create_entry(w['id'], routes.EntryInput(period='2026-11', currency='INR', customer_amount=billed, amount_basis='net'), USER, db)
    await combined.create_bill(c['id'], combined.BillInput(period='2026-11', currency='INR', amount_basis='net', distributor='Redington', lines=[combined.Line(type='Pay-as-you-go', distributor_amount='480')]), USER, db)
    data = await ledger.customer_ledger(db, 1, c['id'])
    month = data['months'][0]
    assert (month['customer_amount'], month['distributor_amount'], month['profit']) == ('600', '480.00', '120.00')
    shares = {e['workload']: e['allocated_cost'] for e in data['entries']}
    assert shares == {'Prod': '80.00', 'Dev': '160.00', 'Test': '240.00'}


@pytest.mark.asyncio
async def test_wrong_upload_can_be_deleted_only_by_its_workspace(db, monkeypatch):  # noqa: F811
    from fastapi import HTTPException
    from routers import billing as billing_routes
    deleted = []

    async def fake_delete(owner, customer, path):
        deleted.append(path)
    monkeypatch.setattr(billing_routes.blob, 'delete', fake_delete)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme'), USER, db)
    await db.execute("INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) "
                     "VALUES('d1',1,?,'customer','2026-11','wrong.pdf','x','azure-blob','workspace-1/customer-c/2026-11/customer/wrong.pdf','','one','{}','','INV-1','INR','10')", (c['id'],))
    await db.commit()
    with pytest.raises(HTTPException) as err:
        await billing_routes.delete_document('d1', {**USER, 'account_id': 2}, db)
    assert err.value.status_code == 404
    assert (await billing_routes.delete_document('d1', USER, db)) == {'deleted': True}
    assert deleted == ['workspace-1/customer-c/2026-11/customer/wrong.pdf']
    assert await ledger.one(db, "SELECT id FROM billing_documents WHERE id='d1'", ()) is None
