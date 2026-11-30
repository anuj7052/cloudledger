from datetime import date

import aiosqlite
import pytest
import pytest_asyncio
from fastapi import HTTPException

from core import db as db_module
from routers import billing as customer_routes, billing_credits as credits, billing_ledger as routes
from services.billing_dashboard import load

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1}


@pytest_asyncio.fixture
async def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'credits.db')
    monkeypatch.setattr(db_module, 'DB_PATH', path)
    await db_module.init_db()
    async with aiosqlite.connect(path) as conn:
        conn.row_factory = aiosqlite.Row
        await conn.execute("INSERT INTO users(id,azure_oid) VALUES(1,'one'),(2,'two')")
        await conn.commit()
        yield conn


async def _customer(db, name='Acme'):
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name=name), USER, db)
    w = await routes.create_workload(c['id'], routes.WorkloadInput(name='Prod', frequency='Monthly'), USER, db)
    await routes.create_entry(w['id'], routes.EntryInput(period='2026-05', currency='INR', customer_amount='1000', distributor_amount='800', received_amount='400', amount_basis='net', distributor='Redington', notes='PO pending'), USER, db)
    return c, w


@pytest.mark.asyncio
async def test_credit_note_lowers_cost_raises_profit_and_is_audited(db):
    c, w = await _customer(db)
    cn = await credits.create_credit_note(c['id'], credits.CreditNoteInput(period='2026-05', amount='150', distributor='Redington', cn_number='CN-7', reason='Rate correction', workload_id=w['id'], notes='Rate fixed by Redington'), USER, db)
    assert cn['amount'] == '150' and cn['notes'] == 'Rate fixed by Redington'
    report = await load(db, 1, date(2026, 5, 1), date(2026, 5, 31))
    row = report['customers'][0]
    assert row['distributor_amount'] == '650.00' and row['credit_amount'] == '150.00' and row['profit'] == '350.00'
    assert report['totals']['credit_amount'] == '150.00'
    assert [(d['name'], d['amount']) for d in report['distributors']] == [('Redington', '650.00')]

    updated = await credits.update_credit_note(cn['id'], credits.CreditNoteInput(period='2026-05', amount='200', reason='Other'), USER, db)
    assert updated['amount'] == '200' and updated['workload_id'] == ''
    audit = await routes.audit_log(kind='credit_note', user=USER, db=db)
    assert {r['action'] for r in audit['items']} >= {'create', 'update'}

    assert (await credits.delete_credit_note(cn['id'], USER, db))['deleted']
    assert (await credits.list_credit_notes(c['id'], USER, db))['items'] == []


@pytest.mark.asyncio
async def test_credit_note_rejects_other_customers_subscription_and_other_workspace(db):
    c, _ = await _customer(db)
    other, other_w = await _customer(db, 'Beta')
    with pytest.raises(HTTPException) as err:
        await credits.create_credit_note(c['id'], credits.CreditNoteInput(period='2026-05', amount='10', workload_id=other_w['id']), USER, db)
    assert err.value.status_code == 422
    cn = await credits.create_credit_note(c['id'], credits.CreditNoteInput(period='2026-05', amount='10'), USER, db)
    with pytest.raises(HTTPException):
        await credits.delete_credit_note(cn['id'], {'account_id': 2, 'user_id': 'two'}, db)


@pytest.mark.asyncio
async def test_extra_charge_notes_saved_and_editable(db):
    c, _ = await _customer(db)
    x = await routes.create_extra_charge(c['id'], routes.ExtraChargeInput(period='2026-05', amount='50', notes='Bandwidth spike'), USER, db)
    assert x['notes'] == 'Bandwidth spike'
    await credits.update_extra_charge_notes(x['id'], credits.NotesInput(notes='Approved by Ravi'), USER, db)
    assert (await routes.list_extra_charges(c['id'], USER, db))['items'][0]['notes'] == 'Approved by Ravi'


@pytest.mark.asyncio
async def test_crm_fields_survive_updates_that_do_not_send_them(db):
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Gamma', phone='+91 99', gstin='07AAA', status='prospect', account_manager='Meera'), USER, db)
    assert c['phone'] == '+91 99' and c['status'] == 'prospect'
    # The Add entry rename only sends the four original fields.
    renamed = await customer_routes.update_customer(c['id'], customer_routes.CustomerInput(name='Gamma Ltd', notes='hi'), USER, db)
    assert renamed['name'] == 'Gamma Ltd' and renamed['phone'] == '+91 99' and renamed['gstin'] == '07AAA' and renamed['account_manager'] == 'Meera'
    changed = await customer_routes.update_customer(c['id'], customer_routes.CustomerInput(name='Gamma Ltd', status='active', phone=''), USER, db)
    assert changed['status'] == 'active' and changed['phone'] == ''


@pytest.mark.asyncio
async def test_customer_summary_totals_dues_credits_and_trend(db):
    c, w = await _customer(db)
    await routes.create_entry(w['id'], routes.EntryInput(period='2026-06', currency='INR', customer_amount='500', distributor_amount='300', amount_basis='net'), USER, db)
    await routes.create_extra_charge(c['id'], routes.ExtraChargeInput(period='2026-06', amount='100', distributor_amount='20'), USER, db)
    await credits.create_credit_note(c['id'], credits.CreditNoteInput(period='2026-06', amount='50'), USER, db)
    empty = await customer_routes.create_customer(customer_routes.CustomerInput(name='Empty'), USER, db)
    items = {i['customer_id']: i for i in (await credits.customers_summary(USER, db))['items']}
    s = items[c['id']]
    assert s['billed'] == '1600.00' and s['distributor_cost'] == '1120.00' and s['credits'] == '50.00'
    assert s['net_cost'] == '1070.00' and s['profit'] == '530.00'
    assert s['received'] == '400.00' and s['due'] == '1100.00'
    assert s['subscriptions'] == 1 and s['credit_notes'] == 1 and s['last_period'] == '2026-06'
    assert [t['period'] for t in s['trend']] == ['2026-05', '2026-06'] and s['distributors'] == ['Redington']
    assert items[empty['id']]['billed'] is None and items[empty['id']]['profit'] is None


@pytest.mark.asyncio
async def test_deleting_customer_removes_its_credit_notes(db):
    c, w = await _customer(db)
    await credits.create_credit_note(c['id'], credits.CreditNoteInput(period='2026-05', amount='10', workload_id=w['id']), USER, db)
    await routes.delete_permanently('workload', w['id'], user=USER, db=db)
    assert (await credits.list_credit_notes(c['id'], USER, db))['items'][0]['workload_id'] == ''
    await routes.delete_permanently('customer', c['id'], confirm_name='DELETE', user=USER, db=db)
    async with db.execute('SELECT COUNT(*) FROM billing_credit_notes') as cursor:
        assert (await cursor.fetchone())[0] == 0


@pytest.mark.asyncio
async def test_two_bills_same_subscription_same_month(db):
    c, w = await _customer(db)
    second = await routes.create_entry(w['id'], routes.EntryInput(period='2026-05', currency='INR', invoice_number='INV-RI', customer_amount='300', distributor_amount='250', amount_basis='net', billing_type='Monthly RI'), USER, db)
    ledger_rows = [e for e in (await routes.profile_ledger(c['id'], USER, db))['entries'] if e['period'] == '2026-05']
    assert len(ledger_rows) == 2 and second['invoice_number'] == 'INV-RI'
    report = await load(db, 1, date(2026, 5, 1), date(2026, 5, 31))
    assert report['customers'][0]['customer_amount'] == '1300.00'
    # Moving an entry onto a month that already has one is allowed too.
    other = await routes.create_entry(w['id'], routes.EntryInput(period='2026-06', currency='INR', customer_amount='5'), USER, db)
    moved = await routes.update_entry(other['id'], routes.EntryInput(period='2026-05', currency='INR', customer_amount='5', revision=other['revision']), USER, db)
    assert moved['period'] == '2026-05'


@pytest.mark.asyncio
async def test_old_database_unique_rule_is_removed_without_losing_rows(tmp_path):
    from services.billing_schema import relax_ledger_unique_sqlite
    path = str(tmp_path / 'old.db')
    async with aiosqlite.connect(path) as conn:
        await conn.execute("CREATE TABLE billing_ledger (id TEXT PRIMARY KEY, owner_id INTEGER, workload_id TEXT, period TEXT, notes TEXT NOT NULL DEFAULT '', UNIQUE(owner_id,workload_id,period))")
        await conn.execute("ALTER TABLE billing_ledger ADD COLUMN distributor TEXT NOT NULL DEFAULT ''")
        await conn.executemany("INSERT INTO billing_ledger(id,owner_id,workload_id,period,notes,distributor) VALUES(?,?,?,?,?,?)", [(f'e{i}', 1, 'w', f'2026-0{i}', f'n{i}', 'Savex') for i in range(1, 6)])
        await conn.commit()
        assert await relax_ledger_unique_sqlite(conn, path)
        assert not await relax_ledger_unique_sqlite(conn, path)
        async with conn.execute('SELECT id,notes,distributor FROM billing_ledger ORDER BY id') as cur:
            assert [tuple(r) for r in await cur.fetchall()] == [(f'e{i}', f'n{i}', 'Savex') for i in range(1, 6)]
        await conn.execute("INSERT INTO billing_ledger(id,owner_id,workload_id,period) VALUES('dup',1,'w','2026-01')")
        await conn.commit()
    import os
    assert os.path.exists(path + '.before-multi-bill.bak')
