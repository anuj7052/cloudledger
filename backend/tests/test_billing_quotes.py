"""Quotations: create, expire by date, attach file, convert to PO; other workspaces see nothing."""
import io
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile

from routers import billing as customer_routes, billing_ledger as ledger_routes, billing_quotes as quotes, billing_timeline as timeline
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

USER = {'account_id': 1, 'user_id': 'one', 'actor_id': 1, 'email': 'a@b.c'}
OTHER = {'account_id': 2, 'user_id': 'two', 'actor_id': 2, 'email': 'x@y.z'}


@pytest.mark.asyncio
async def test_quote_lifecycle(db, monkeypatch):  # noqa: F811
    files = {}

    async def upload(owner, customer, period, kind, filename, content):
        path = quotes.blob.blob_path(owner, customer, period, kind, filename)
        files[path] = content
        return {'id': path}

    async def download(owner, customer, path):
        assert path.startswith(f'workspace-{owner}/customer-{customer}/')
        return files[path]
    monkeypatch.setattr(quotes.blob, 'upload', upload)
    monkeypatch.setattr(quotes.blob, 'download', download)
    c = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    work = await ledger_routes.create_workload(c['id'], ledger_routes.WorkloadInput(name='Prod'), USER, db)
    q = await quotes.create_quote(c['id'], quotes.QuoteInput(number='Q-1', title='Azure migration', amount='250000', quote_date=date(2026, 11, 1), valid_until=date(2099, 1, 1)), USER, db)
    old = await quotes.create_quote(c['id'], quotes.QuoteInput(title='Old offer', amount='1000', valid_until=date(2020, 1, 1)), USER, db)
    assert q['status'] == 'sent' and old['status'] == 'expired'
    listed = await quotes.list_quotes(c['id'], USER, db)
    assert listed['totals'] == {'sent': '250000.00', 'expired': '1000.00'}
    with_file = await quotes.upload_quote_file(q['id'], UploadFile(io.BytesIO(b'%PDF-q'), filename='Quote Q-1.pdf'), USER, db)
    assert with_file['has_file'] and with_file['file_name'] == 'Quote Q-1.pdf'
    assert (await quotes.download_quote_file(q['id'], USER, db)).body == b'%PDF-q'
    done = await quotes.convert_quote(q['id'], quotes.ConvertInput(workload_id=work['id'], po_number='PO-9', po_date=date(2026, 11, 20), monthly_cost='20000'), USER, db)
    assert done['quote']['status'] == 'accepted' and done['service']['po_number'] == 'PO-9' and done['service']['boq_ref'] == 'Quotation Q-1'
    with pytest.raises(HTTPException):
        await quotes.convert_quote(q['id'], quotes.ConvertInput(workload_id=work['id']), USER, db)
    events = (await timeline.customer_timeline(c['id'], USER, db))['items']
    assert any(e['kind'] == 'quote' and 'Azure migration' in e['title'] for e in events)
    for call in (quotes.list_quotes(c['id'], OTHER, db), quotes.update_quote(q['id'], quotes.QuoteInput(title='x'), OTHER, db), quotes.download_quote_file(q['id'], OTHER, db), quotes.delete_quote(q['id'], OTHER, db)):
        with pytest.raises(HTTPException) as err:
            await call
        assert err.value.status_code == 404
    await quotes.delete_quote(old['id'], USER, db)
    assert len((await quotes.list_quotes(c['id'], USER, db))['items']) == 1


@pytest.mark.asyncio
async def test_boq_section_and_saved_plans_for_boq_vs_actual(db, monkeypatch):  # noqa: F811
    files = {}

    async def upload(owner, customer, period, kind, filename, content):
        path = quotes.blob.blob_path(owner, customer, period, kind, filename)
        files[path] = content
        return {'id': path}

    async def download(owner, customer, path):
        return files[path]
    monkeypatch.setattr(quotes.blob, 'upload', upload)
    monkeypatch.setattr(quotes.blob, 'download', download)
    acme = await customer_routes.create_customer(customer_routes.CustomerInput(name='Acme Retail'), USER, db)
    other = await customer_routes.create_customer(customer_routes.CustomerInput(name='Beta Ltd'), USER, db)
    boq = await quotes.create_quote(acme['id'], quotes.QuoteInput(number='B-1', title='Landing zone', kind='boq'), USER, db)
    quote = await quotes.create_quote(other['id'], quotes.QuoteInput(number='Q-7', title='Backup', amount='12000'), USER, db)
    assert boq['kind'] == 'boq' and quote['kind'] == 'quotation'
    # an update that does not name the kind keeps it (status buttons send no kind)
    kept = await quotes.update_quote(boq['id'], quotes.QuoteInput(number='B-1', title='Landing zone', status='accepted'), USER, db)
    assert kept['kind'] == 'boq'
    csv = b'Service category,Service type,Custom name,Region,Description,Estimated monthly cost\nCompute,Virtual Machines,vm1,Central India,D4s,"INR 5,000.00"\nStorage,Managed Disks,disk1,Central India,P20,"INR 1,000.00"\n'
    await quotes.upload_quote_file(boq['id'], UploadFile(io.BytesIO(csv), filename='estimate.csv'), USER, db)
    await db.execute("INSERT INTO billing_azure_links(owner_id,tenant_id,subscription_id,customer_id) VALUES(1,'t1','s1',?)", (acme['id'],))
    await db.commit()

    plans = await quotes.list_plans('t1', USER, db)
    assert [p['id'] for p in plans['items']] == [boq['id'], quote['id']]   # linked customer first
    assert plans['items'][0]['linked'] and plans['items'][0]['estimate'] and not plans['items'][1]['linked']
    assert {c['name'] for c in plans['customers']} == {'Acme Retail', 'Beta Ltd'}

    lines = await quotes.quote_plan(boq['id'], USER, db)
    assert len(lines['items']) == 2 and lines['file_name'] == f"saved:{boq['id']}" and lines['name'].startswith('BOQ B-1')
    amount = await quotes.quote_plan(quote['id'], USER, db)
    assert amount['amount_only'] and amount['total_monthly'] == 12000
    assert (await quotes.list_plans('', OTHER, db))['items'] == []
    with pytest.raises(HTTPException):
        await quotes.quote_plan(boq['id'], OTHER, db)
