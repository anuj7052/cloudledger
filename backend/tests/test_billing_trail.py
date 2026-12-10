"""Approval trail: quote → go-ahead → deployed, with gaps flagged, per workspace."""
import json

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_ledger as ledger_routes, billing_quotes as quote_routes, billing_services as service_routes, billing_timeline as routes
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {**USER, 'account_id': 2}


@pytest.mark.asyncio
async def test_trail(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Bellsonica'), USER, db)
    w = await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    vm = await service_routes.create_service(c['id'], service_routes.ServiceInput(workload_id=w['id'], name='Production VM', po_number='3800003584', po_date='2026-04-22', activated_on='2026-04-23', monthly_cost='37095'), USER, db)
    disk = await service_routes.create_service(c['id'], service_routes.ServiceInput(workload_id=w['id'], name='Managed disk', activated_on='2026-06-11', boq_ref='Disk BOQ'), USER, db)
    vpn = await service_routes.create_service(c['id'], service_routes.ServiceInput(workload_id=w['id'], name='VPN Gateway', activated_on='2026-06-19', monthly_cost='14670'), USER, db)
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,web_link,fields,created) "
                     "VALUES('m1',1,'msg','','approval','approved',?,'Approval','','x.eml','Re: VPN','Mahesh','2026-06-19','https://outlook/x',?,'[]')", (c['id'], json.dumps({'service_id': vpn['id']})))
    await quote_routes.create_quote(c['id'], quote_routes.QuoteInput(title='16 vCPU upgrade', number='Q-7', quote_date='2026-07-14', amount='117970', status='sent'), USER, db)
    await db.commit()
    data = await routes.approval_trail(c['id'], USER, db)
    by = {s['title']: s for s in data['steps']}
    assert [s['title'] for s in data['steps']] == ['Production VM', 'Managed disk', 'VPN Gateway', '16 vCPU upgrade']
    assert by['Production VM']['approval'] == 'PO 3800003584 dated 2026-04-22' and not by['Production VM']['warn']
    assert by['Managed disk']['warn'] == ['No written approval or PO found']
    assert 'Mahesh' in by['VPN Gateway']['approval'] and by['VPN Gateway']['date'] == '2026-06-19'
    assert by['VPN Gateway']['links'][0]['url'] == 'https://outlook/x'
    assert by['16 vCPU upgrade']['approval'] == 'Waiting for the customer’s go-ahead'
    assert data['open'] == 1
    with pytest.raises(HTTPException):
        await routes.approval_trail(c['id'], OTHER, db)
