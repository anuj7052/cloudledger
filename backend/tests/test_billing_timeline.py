"""Customer timeline: everything about one customer, newest first, only this workspace's."""
from datetime import date

import pytest
from fastapi import HTTPException

from routers import billing as customer_routes, billing_ledger as routes, billing_timeline as timeline
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {'account_id': 2, 'user_id': 'two', 'actor_id': 2, 'email': 'x@y.z'}


@pytest.mark.asyncio
async def test_timeline_merges_everything_newest_first(db):  # noqa: F811
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    await routes.create_extra_charge(c['id'], routes.ExtraChargeInput(period='2026-10', charge_type='Migration', amount='5000', invoice_date=date(2026, 10, 2),
                                                                      received_amount='2000', received_on=date(2026, 10, 20), payment_reference='UTR1'), USER, db)
    await db.execute("INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,web_link,fields,created) "
                     "VALUES('m1',1,'msg','p','invoice','review',?,'Bill','Amount read','inv.pdf','Invoice Oct','ap@acme.in','2026-10-05T09:00:00Z','https://outlook/x','{}','[]')", (c['id'],))
    await db.execute("INSERT INTO billing_crm_tickets(owner_id,customer_id,ticket_id,subject,status,priority,requester,opened_at,resolved_at,url) "
                     "VALUES(1,?,'77','VM down','Resolved','High','Ravi','2026-10-10T08:00:00Z','2026-10-11T10:00:00Z','https://fd/77')", (c['id'],))
    await db.commit()
    got = await timeline.customer_timeline(c['id'], USER, db)
    titles = [e['title'] for e in got['items']]
    assert titles[0].startswith('Payment received · Migration') and got['items'][0]['detail'].endswith('ref UTR1')
    assert 'Ticket #77 resolved · VM down' in titles and 'Invoice Oct' in titles and titles[-1].startswith('Extra charge · Migration')
    assert [e['at'] for e in got['items']] == sorted((e['at'] for e in got['items']), reverse=True)
    assert got['counts']['ticket'] == 2 and got['counts']['payment'] == 1 and got['counts']['mail'] == 1
    with pytest.raises(HTTPException) as err:
        await timeline.customer_timeline(c['id'], OTHER, db)
    assert err.value.status_code == 404
