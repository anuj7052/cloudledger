import pytest

from routers import billing as customer_routes, billing_ledger as ledger_routes, billing_links as routes, billing_services as services
from services.billing_links import similarity
from tests.test_billing_ledger import db  # noqa: F401

ADMIN = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'can_administer': True, 'name': 'Anuj'}


def test_fuzzy_ignores_company_suffixes():
    assert similarity('Zricks-Prod', 'Zricks.com Pvt Ltd') >= 0.6
    assert similarity('AVIS India Mobility - Azure Plan', 'AVIS INDIA MOBILITY SOLUTIONS') >= 0.8
    assert similarity('Contoso Dev', 'Ebix Cash Ltd.') < 0.6


@pytest.mark.asyncio
async def test_auto_map_writes_po_notes_and_manual_fix(db):  # noqa: F811
    zr = await customer_routes.create_customer(customer_routes.CustomerInput(name='Zricks.com Pvt Ltd'), ADMIN, db)
    eb = await customer_routes.create_customer(customer_routes.CustomerInput(name='Ebix Cash Ltd.'), ADMIN, db)
    wz = await ledger_routes.create_workload(zr['id'], ledger_routes.WorkloadInput(name='Azure Plan'), ADMIN, db)
    we = await ledger_routes.create_workload(eb['id'], ledger_routes.WorkloadInput(name='Azure Plan'), ADMIN, db)
    svc = await services.create_service(zr['id'], services.ServiceInput(workload_id=wz['id'], name='VM D4s', po_number='PO-9', boq_ref='BOQ 2', activated_on='2026-06-10', monthly_cost='5000'), ADMIN, db)
    out = await routes.suggest(routes.SuggestInput(tenant_id='t1', subscriptions=[{'id': 's1', 'name': 'Zricks Production'}, {'id': 's2', 'name': 'Random Lab'}]), ADMIN, db)
    first, second = out['items']
    assert first['customer_id'] == zr['id'] and first['workload_id'] == wz['id'] and first['method'] == 'auto'
    assert second['method'] == 'none'
    async with db.execute("SELECT note_date, body, color FROM cost_notes WHERE source='billing' AND subscription_id='s1'") as c:
        notes = await c.fetchall()
    assert len(notes) == 1 and notes[0][0] == '2026-06-10' and 'PO PO-9' in notes[0][1] and 'BOQ 2' in notes[0][1]
    # Wrong match corrected by the owner: notes move with the mapping.
    await routes.save_link(routes.LinkInput(tenant_id='t1', subscription_id='s1', customer_id=eb['id'], workload_id=we['id']), ADMIN, db)
    async with db.execute("SELECT COUNT(*) FROM cost_notes WHERE source='billing'") as c:
        assert (await c.fetchone())[0] == 0
    # Service deleted -> its notes go too
    await routes.save_link(routes.LinkInput(tenant_id='t1', subscription_id='s1', customer_id=zr['id'], workload_id=wz['id']), ADMIN, db)
    await services.delete_service(svc['id'], ADMIN, db)
    async with db.execute("SELECT COUNT(*) FROM cost_notes WHERE source='billing'") as c:
        assert (await c.fetchone())[0] == 0


def test_subscription_chosen_by_distinguishing_word():
    from services.billing_links import best_match
    customers = [{'id': 'm', 'name': 'Millennium Semiconductors India Pvt.Ltd'}, {'id': 'z', 'name': 'Zricks.com Pvt Ltd'}]
    workloads = [{'id': 'it', 'customer_id': 'm', 'name': 'Azure Subscription - IT Subscription'},
                 {'id': 'ai', 'customer_id': 'm', 'name': 'Azure Subscription - AI Subscription'},
                 {'id': 'sap', 'customer_id': 'm', 'name': 'Azure Subscription - SAP Subscription'}]
    for azure, want in [('Millennium Semiconductors - IT Subscription', 'it'), ('Millennium Semiconductors - AI Subscription', 'ai'), ('Millennium Semiconductors - SAP Subscription', 'sap')]:
        got = best_match(azure, customers, workloads)
        assert got['customer_id'] == 'm' and got['workload_id'] == want, (azure, got)
    assert best_match('Millennium Semiconductors - Dev', customers, workloads)['workload_id'] == ''


@pytest.mark.asyncio
async def test_azure_billed_per_subscription_and_month_from_store(db):  # noqa: F811
    cu = await customer_routes.create_customer(customer_routes.CustomerInput(name='Customer A'), ADMIN, db)
    other = await customer_routes.create_customer(customer_routes.CustomerInput(name='Customer B'), ADMIN, db)
    wl = await ledger_routes.create_workload(cu['id'], ledger_routes.WorkloadInput(name='AI'), ADMIN, db)
    wo = await ledger_routes.create_workload(other['id'], ledger_routes.WorkloadInput(name='Prod'), ADMIN, db)
    await routes.save_link(routes.LinkInput(tenant_id='t1', subscription_id='s1', customer_id=cu['id'], workload_id=wl['id']), ADMIN, db)
    await routes.save_link(routes.LinkInput(tenant_id='t1', subscription_id='s2', customer_id=other['id'], workload_id=wo['id']), ADMIN, db)
    for sub, period, service, amount in [('s1', '2026-11', 'VM', 700.5), ('s1', '2026-11', 'Storage', 300), ('s1', '2026-10', 'VM', 900), ('s2', '2026-11', 'VM', 50)]:
        await db.execute('INSERT INTO billing_estate_costs(owner_id,tenant_id,subscription_id,period,service,tenant_name,subscription_name,amount,currency,synced_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (1, 't1', sub, period, service, 'T', f'Azure {sub}', amount, 'INR', '2026-12-15T06:00:00+00:00'))
    await db.commit()
    out = await ledger_routes.azure_billed(cu['id'], ADMIN, db)
    assert out['linked'] == 1
    nov = out['items'][f"{wl['id']}:2026-11"]
    assert nov['amounts'] == [{'currency': 'INR', 'amount': 1000.5}] and nov['subscriptions'] == ['Azure s1']
    assert out['items'][f"{wl['id']}:2026-10"]['amounts'][0]['amount'] == 900
    assert not any(k.startswith(wo['id']) for k in out['items'])
