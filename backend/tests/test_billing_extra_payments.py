"""Extra charges: payments received, what is due, opened like an invoice, counted in pending bills."""
from datetime import date

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_ledger as routes, billing_reminders as reminders
from services import billing_extra as extra
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {'account_id': 2, 'user_id': 'two', 'actor_id': 2, 'email': 'x@y.z'}


def test_state_follows_payments_and_due_date():
    today = date(2026, 12, 9)
    assert extra.state(1000, 0, '', today) == 'due'
    assert extra.state(1000, 0, '2026-12-01', today) == 'overdue'
    assert extra.state(1000, 400, '2026-12-31', today) == 'partly_paid'
    assert extra.state(1000, 400, '2026-12-01', today) == 'overdue'
    assert extra.state(1000, 1000, '2026-12-01', today) == 'paid'


@pytest.mark.asyncio
async def test_extra_charge_payments_invoice_view_and_pending(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail', contact_email='ap@acme.in'), USER, db)
    made = await routes.create_extra_charge(c['id'], routes.ExtraChargeInput(period='2026-11', charge_type='Migration', description='DC to Azure', invoice_number='EX-7',
                                                                            amount='50000', due_date=date(2099, 1, 1), received_amount='10000', received_on=date(2026, 11, 20),
                                                                            payment_reference='UTR123'), USER, db)
    assert (made['received_amount'], made['balance'], made['payment_state']) == ('10000.00', '40000.00', 'partly_paid')
    view = await routes.get_extra_charge(made['id'], USER, db)
    assert view['customer']['name'] == 'Acme Retail' and view['payments'][0]['reference'] == 'UTR123'
    # Pending bills list the balance of the extra charge.
    due = await reminders.pending(db, 1, c['id'])
    inv = due[0]['months'][0]['invoices'][0]
    assert inv['subscription'] == 'Extra · Migration · DC to Azure' and inv['due'] == '40000.00' and inv['extra_id'] == made['id']
    # More than the balance is refused; the rest pays it off.
    with pytest.raises(HTTPException):
        await routes.record_payment(made['id'], routes.PaymentInput(amount='40001', received_on=date(2026, 12, 1)), USER, db)
    paid = await routes.record_payment(made['id'], routes.PaymentInput(amount='40000', received_on=date(2026, 12, 1), mode='UPI'), USER, db)
    assert paid['payment_state'] == 'paid' and paid['balance'] == '0.00' and len(paid['payments']) == 2
    assert await reminders.pending(db, 1, c['id']) == []
    # Removing a payment brings the balance back; edits keep payments.
    back = await routes.delete_payment(made['id'], paid['payments'][1]['id'], USER, db)
    assert back['balance'] == '40000.00'
    edited = await routes.update_extra_charge(made['id'], routes.ExtraChargeInput(period='2026-11', charge_type='Migration', invoice_number='EX-7A', amount='45000', due_date=date(2099, 1, 1)), USER, db)
    assert edited['invoice_number'] == 'EX-7A' and edited['balance'] == '35000.00'
    fixed = await routes.update_payment(made['id'], edited['payments'][0]['id'], routes.PaymentInput(amount='12000', received_on=date(2026, 11, 21), reference='UTR999'), USER, db)
    assert fixed['received_amount'] == '12000.00' and fixed['balance'] == '33000.00' and fixed['payments'][0]['reference'] == 'UTR999'
    with pytest.raises(HTTPException):
        await routes.update_payment(made['id'], fixed['payments'][0]['id'], routes.PaymentInput(amount='45001', received_on=date(2026, 11, 21)), USER, db)
    with pytest.raises(HTTPException):
        await routes.update_extra_charge(made['id'], routes.ExtraChargeInput(period='2026-11', charge_type='Migration', amount='11000'), USER, db)
    with pytest.raises(HTTPException) as err:
        await routes.update_payment(made['id'], fixed['payments'][0]['id'], routes.PaymentInput(amount='1', received_on=date(2026, 11, 21)), OTHER, db)
    assert err.value.status_code == 404
    back = fixed
    listed = (await routes.list_extra_charges(c['id'], USER, db))['items'][0]
    assert listed['payment_status'] == 'Partly paid'
    # Another workspace sees nothing and cannot pay it.
    for call in (routes.get_extra_charge(made['id'], OTHER, db), routes.record_payment(made['id'], routes.PaymentInput(amount='1', received_on=date(2026, 12, 1)), OTHER, db),
                 routes.delete_payment(made['id'], back['payments'][0]['id'], OTHER, db)):
        with pytest.raises(HTTPException) as err:
            await call
        assert err.value.status_code == 404
    await routes.delete_extra_charge(made['id'], USER, db)
    async with db.execute('SELECT COUNT(*) FROM billing_extra_payments') as cur:
        assert (await cur.fetchone())[0] == 0
