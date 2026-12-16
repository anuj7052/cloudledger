import io
import json
import unicodedata
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from services import billing_blob as blob, billing_extra as extra, billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing ledger'])


class WorkloadInput(BaseModel):
    name: str = Field(min_length=1, max_length=300, pattern=r'\S')
    po_id: str = Field(default='', max_length=200)
    po_date: str = Field(default='', max_length=200)
    period_start: str = Field(default='', max_length=200)
    period_end: str = Field(default='', max_length=200)
    frequency: str = Field(default='', max_length=100)
    plan_name: str = Field(default='', max_length=200)
    requirement_id: str = Field(default='', max_length=200)
    distributor: str = Field(default='', max_length=200)
    notes: str = Field(default='', max_length=4000)
    owner: str = Field(default='', max_length=200)
    revision: int = Field(default=1, ge=1)


BILLING_TYPES = ('Azure usage', 'Monthly RI', 'One-time RI', 'Savings plan', 'Licence / subscription', 'Marketplace', 'Other')


class EntryInput(BaseModel):
    period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    invoice_number: str = Field(default='', max_length=200)
    customer_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    distributor_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    usage_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    payment_status: str = Field(default='', max_length=1000)
    notes: str = Field(default='', max_length=4000)
    amount_basis: Literal['unspecified', 'gross', 'net'] = 'unspecified'
    status: Literal['recorded', 'needs_review'] = 'recorded'
    distributor: str = Field(default='', max_length=120)
    distributor_invoice: str = Field(default='', max_length=200)
    billing_type: Literal[BILLING_TYPES] = 'Azure usage'
    received_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    received_on: str = Field(default='', pattern=r'^(\d{4}-\d{2}-\d{2})?$')
    # 'tenant': the distributor amount on this bill is for the whole tenant and is
    # shared across the customer's subscriptions billed that month.
    cost_scope: Literal['subscription', 'tenant'] = 'subscription'
    revision: int = Field(default=1, ge=1)


def money_text(value):
    return None if value is None else str(value)


def values(body, fields):
    data = body.model_dump()
    return [str(data[field]) if isinstance(data[field], Decimal) else data[field] for field in fields]


async def active_customer(db, owner, key):
    await ledger.get_entity(db, owner, 'customer', key)
    if await ledger.is_archived(db, owner, 'customer', key):
        raise HTTPException(409, 'Restore this customer before making changes.')


@router.post('/ledger/import')
async def import_csv(file: UploadFile = File(...), year: int = Form(..., ge=2000, le=2100), currency: str = Form('INR', pattern=r'^[A-Z]{3}$'), confirm: bool = Form(False), user=Depends(require_workspace_admin), db=Depends(get_db)):
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, 'The CSV must be smaller than 5 MB.')
    preview = ledger.parse_csv(content, year, currency)
    if not confirm:
        return preview
    prior = await ledger.one(db, 'SELECT id,summary FROM billing_imports WHERE owner_id=? AND source_hash=? AND billing_year=?', (user['account_id'], preview['source_hash'], year))
    if prior:
        return {**json.loads(prior['summary']), 'duplicate': True, 'import_id': prior['id']}
    if not await blob.available(user['account_id']):
        raise HTTPException(409, blob.NO_STORAGE)
    saved = await blob.upload(user['account_id'], 'ledger-imports', str(year), 'sources', preview['source_hash'] + '.csv', content)
    try:
        return await ledger.commit_import(db, user['account_id'], user['user_id'], preview, Path(file.filename or 'billing.csv').name, saved['id'])
    except Exception as exc:
        import aiosqlite
        if isinstance(exc, aiosqlite.IntegrityError) or getattr(exc, 'sqlstate', None) == '23505':
            raise HTTPException(409, 'Another import or edit created these records. Reload before retrying; existing records were not overwritten.') from None
        raise


@router.get('/customers/{customer_id}/ledger')
async def profile_ledger(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    await ledger.get_entity(db, user['account_id'], 'customer', customer_id)
    return await ledger.customer_ledger(db, user['account_id'], customer_id)


@router.get('/customers/{customer_id}/azure-billed')
async def azure_billed(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    """What Azure itself charged each of this customer's subscriptions, per month.

    Read from the stored monthly Azure cost (All tenants / cost alerts keep it
    fresh in the background), through the Azure mapping of subscriptions to the
    customer's subscriptions. No Azure call here, so it opens instantly. Only
    amounts read from Azure: nothing in billing is changed.
    """
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    sql = ('SELECT l.workload_id, c.period, c.currency, c.subscription_id, c.subscription_name, SUM(c.amount) AS amount, '
           'MAX(c.synced_at) AS synced_at FROM billing_azure_links l JOIN billing_estate_costs c ON c.owner_id=l.owner_id '
           'AND c.tenant_id=l.tenant_id AND c.subscription_id=l.subscription_id WHERE l.owner_id=? AND l.customer_id=? '
           "AND l.workload_id<>'' GROUP BY l.workload_id, c.period, c.currency, c.subscription_id, c.subscription_name")
    items = {}
    async with db.execute(sql, (owner, customer_id)) as cursor:
        for r in await cursor.fetchall():
            item = items.setdefault(f"{r['workload_id']}:{r['period']}", {'amounts': {}, 'subscriptions': [], 'synced_at': ''})
            currency = r['currency'] or ''
            item['amounts'][currency] = round(item['amounts'].get(currency, 0) + float(r['amount'] or 0), 2)
            if r['subscription_name'] not in item['subscriptions']:
                item['subscriptions'].append(r['subscription_name'] or r['subscription_id'])
            item['synced_at'] = max(item['synced_at'], r['synced_at'] or '')
    for item in items.values():
        item['amounts'] = [{'currency': c, 'amount': a} for c, a in item['amounts'].items()]
    async with db.execute("SELECT COUNT(*) FROM billing_azure_links WHERE owner_id=? AND customer_id=? AND workload_id<>''",
                          (owner, customer_id)) as cursor:
        linked = (await cursor.fetchone())[0]
    return {'items': items, 'linked': linked}


@router.post('/customers/{customer_id}/workloads', status_code=201)
async def create_workload(customer_id: str, body: WorkloadInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await active_customer(db, owner, customer_id)
    key = str(uuid.uuid4())
    await db.execute(f'INSERT INTO billing_workloads(id,owner_id,customer_id,{",".join(ledger.WORKLOAD_FIELDS)},owner) VALUES({",".join("?" for _ in range(14))})', (key, owner, customer_id, *values(body, ledger.WORKLOAD_FIELDS), body.owner.strip()))
    await ledger.audit(db, owner, user['user_id'], 'workload', key, 'create', {}, body.model_dump(mode='json'))
    await db.commit()
    return await ledger.get_entity(db, owner, 'workload', key)


@router.put('/workloads/{workload_id}')
async def update_workload(workload_id: str, body: WorkloadInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await ledger.get_entity(db, owner, 'workload', workload_id)
    await active_customer(db, owner, before['customer_id'])
    if await ledger.is_archived(db, owner, 'workload', workload_id):
        raise HTTPException(409, 'Restore this workload before editing.')
    if 'owner' not in body.model_fields_set:
        body = body.model_copy(update={'owner': before.get('owner') or ''})
    cursor = await db.execute(f'UPDATE billing_workloads SET {",".join(field+"=?" for field in ledger.WORKLOAD_FIELDS)},owner=?,revision=revision+1 WHERE id=? AND owner_id=? AND revision=?', (*values(body, ledger.WORKLOAD_FIELDS), body.owner.strip(), workload_id, owner, body.revision))
    if cursor.rowcount != 1:
        raise HTTPException(409, 'Workload changed elsewhere. Reload before saving.')
    await ledger.audit(db, owner, user['user_id'], 'workload', workload_id, 'update', before, body.model_dump(mode='json'))
    await db.commit()
    return await ledger.get_entity(db, owner, 'workload', workload_id)


@router.post('/workloads/{workload_id}/entries', status_code=201)
async def create_entry(workload_id: str, body: EntryInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    work = await ledger.get_entity(db, owner, 'workload', workload_id)
    await active_customer(db, owner, work['customer_id'])
    if await ledger.is_archived(db, owner, 'workload', workload_id):
        raise HTTPException(409, 'Restore this workload before adding a month.')
    # More than one bill per subscription per month is allowed (usage + RI, split invoices...).
    key = str(uuid.uuid4())
    await db.execute(f'INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,{",".join(ledger.ENTRY_FIELDS)},distributor,distributor_invoice,billing_type,received_amount,received_on,cost_scope,updated_by) VALUES({",".join("?" for _ in range(21))})', (key, owner, work['customer_id'], workload_id, *values(body, ledger.ENTRY_FIELDS), body.distributor.strip(), body.distributor_invoice.strip(), body.billing_type, money_text(body.received_amount), body.received_on, body.cost_scope, user['user_id']))
    await ledger.audit(db, owner, user['user_id'], 'entry', key, 'create', {}, body.model_dump(mode='json'))
    await db.commit()
    return await ledger.get_entity(db, owner, 'entry', key)


@router.put('/ledger/entries/{entry_id}')
async def update_entry(entry_id: str, body: EntryInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await ledger.get_entity(db, owner, 'entry', entry_id)
    await active_customer(db, owner, before['customer_id'])
    if await ledger.is_archived(db, owner, 'entry', entry_id) or await ledger.is_archived(db, owner, 'workload', before['workload_id']):
        raise HTTPException(409, 'Restore the entry and its workload before editing.')
    # Older screens send only some fields. Anything the caller did not send keeps
    # its stored value instead of silently resetting to the default.
    sent = body.model_fields_set
    keep = {f: before.get(f) for f in (*ledger.ENTRY_FIELDS, 'distributor', 'distributor_invoice', 'billing_type', 'received_amount', 'received_on', 'cost_scope') if f not in sent}
    body = body.model_copy(update={k: v for k, v in keep.items() if v is not None and k in EntryInput.model_fields})
    cursor = await db.execute(f'UPDATE billing_ledger SET {",".join(field+"=?" for field in ledger.ENTRY_FIELDS)},distributor=?,distributor_invoice=?,billing_type=?,received_amount=?,received_on=?,cost_scope=?,updated_by=?,updated_at=CURRENT_TIMESTAMP,revision=revision+1 WHERE id=? AND owner_id=? AND revision=?', (*values(body, ledger.ENTRY_FIELDS), str(body.distributor).strip(), str(body.distributor_invoice).strip(), body.billing_type, money_text(body.received_amount), body.received_on or '', body.cost_scope or 'subscription', user['user_id'], entry_id, owner, body.revision))
    if cursor.rowcount != 1:
        raise HTTPException(409, 'Entry changed elsewhere. Reload before saving to avoid losing another edit.')
    await ledger.audit(db, owner, user['user_id'], 'entry', entry_id, 'update', before, body.model_dump(mode='json'))
    await db.commit()
    return await ledger.get_entity(db, owner, 'entry', entry_id)


class EntryMetaInput(BaseModel):
    notes: str | None = Field(default=None, max_length=4000)
    proof_documents: list[str] | None = Field(default=None, max_length=20)


@router.patch('/ledger/entries/{entry_id}/meta')
async def update_entry_meta(entry_id: str, body: EntryMetaInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Remark and proof bills of one monthly entry. Amounts are never touched here."""
    owner = user['account_id']
    before = await ledger.get_entity(db, owner, 'entry', entry_id)
    await active_customer(db, owner, before['customer_id'])
    after = {}
    if body.notes is not None:
        after['notes'] = body.notes.strip()
    if body.proof_documents is not None:
        ids = list(dict.fromkeys(body.proof_documents))
        for doc in ids:
            row = await ledger.one(db, 'SELECT customer_id FROM billing_documents WHERE owner_id=? AND id=?', (owner, doc))
            if not row or row['customer_id'] != before['customer_id']:
                raise HTTPException(404, 'That bill was not found for this customer.')
        after['proof_documents'] = json.dumps(ids)
    if not after:
        return await ledger.get_entity(db, owner, 'entry', entry_id)
    await db.execute(f"UPDATE billing_ledger SET {','.join(k + '=?' for k in after)},updated_by=?,updated_at=CURRENT_TIMESTAMP,revision=revision+1 WHERE owner_id=? AND id=?",
                     (*after.values(), user['user_id'], owner, entry_id))
    await ledger.audit(db, owner, user['user_id'], 'entry', entry_id, 'update', {k: before.get(k) for k in after}, after)
    await db.commit()
    return await ledger.get_entity(db, owner, 'entry', entry_id)


BULK_HEADERS = ('Customer', 'Subscription', 'Owner')


def _bulk_rows(content: bytes):
    """Customer / Subscription / Owner rows from a CSV, headers matched loosely."""
    import csv
    text = content.decode('utf-8-sig', errors='replace')
    reader = csv.reader(io.StringIO(text))
    header = [cell.strip().lower() for cell in next(reader, [])]
    def find(*names):
        return next((i for i, cell in enumerate(header) if cell in names), None)
    col_c, col_s, col_o = find('customer', 'customer name', 'company', 'company name'), find('subscription', 'subscription name', 'workload'), find('owner', 'subscription owner', 'account manager')
    if col_c is None:
        raise HTTPException(422, 'The file needs a "Customer" column. Optional columns: "Subscription", "Owner".')
    rows = []
    for number, row in enumerate(reader, start=2):
        cell = lambda i: (row[i].strip() if i is not None and i < len(row) else '')  # noqa: E731
        if cell(col_c):
            rows.append({'row': number, 'customer': cell(col_c)[:150], 'subscription': cell(col_s)[:300], 'owner': cell(col_o)[:200]})
    if len(rows) > 5000:
        raise HTTPException(413, 'Import at most 5,000 rows at a time.')
    return rows


@router.post('/customers/bulk')
async def bulk_import_customers(file: UploadFile = File(...), user=Depends(require_workspace_admin), db=Depends(get_db)):
    """
    Create customers and subscriptions in bulk and set subscription owners.

    Existing names are matched case-insensitively and reused, so importing the
    same file twice changes nothing; a non-empty Owner updates the owner.
    """
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, 'The file is larger than 5 MB.')
    rows = _bulk_rows(content)
    owner = user['account_id']
    async with db.execute('SELECT id,name FROM billing_customers WHERE owner_id=?', (owner,)) as cursor:
        customers = {row[1].strip().lower(): row[0] for row in await cursor.fetchall()}
    async with db.execute('SELECT id,customer_id,name,owner FROM billing_workloads WHERE owner_id=?', (owner,)) as cursor:
        subs = {(row[1], row[2].strip().lower()): (row[0], row[3]) for row in await cursor.fetchall()}
    summary = {'rows': len(rows), 'customers_created': 0, 'subscriptions_created': 0, 'owners_updated': 0}
    for row in rows:
        key = row['customer'].lower()
        if key not in customers:
            customers[key] = str(uuid.uuid4())
            await db.execute('INSERT INTO billing_customers(id,owner_id,name) VALUES(?,?,?)', (customers[key], owner, row['customer']))
            await ledger.audit(db, owner, user['user_id'], 'customer', customers[key], 'create', {}, {'name': row['customer'], 'customer_id': customers[key], 'source': 'bulk import'})
            summary['customers_created'] += 1
        if not row['subscription']:
            continue
        sub_key = (customers[key], row['subscription'].lower())
        if sub_key not in subs:
            sub_id = str(uuid.uuid4())
            await db.execute('INSERT INTO billing_workloads(id,owner_id,customer_id,name,owner) VALUES(?,?,?,?,?)', (sub_id, owner, customers[key], row['subscription'], row['owner']))
            await ledger.audit(db, owner, user['user_id'], 'workload', sub_id, 'create', {}, {'name': row['subscription'], 'customer_id': customers[key], 'owner': row['owner'], 'source': 'bulk import'})
            subs[sub_key] = (sub_id, row['owner'])
            summary['subscriptions_created'] += 1
        elif row['owner'] and subs[sub_key][1] != row['owner']:
            await db.execute('UPDATE billing_workloads SET owner=?,revision=revision+1 WHERE id=? AND owner_id=?', (row['owner'], subs[sub_key][0], owner))
            subs[sub_key] = (subs[sub_key][0], row['owner'])
            summary['owners_updated'] += 1
    await ledger.audit(db, owner, user['user_id'], 'customer', 'bulk', 'import', {}, summary)
    await db.commit()
    return summary


@router.get('/customers-export.csv')
async def export_customers_csv(user=Depends(get_current_user), db=Depends(get_db)):
    """Customer / Subscription / Owner, one row per subscription — re-importable."""
    import csv
    from fastapi.responses import Response
    async with db.execute(
        "SELECT c.name, w.name, w.owner FROM billing_customers c LEFT JOIN billing_workloads w ON w.customer_id=c.id AND w.owner_id=c.owner_id "
        "WHERE c.owner_id=? ORDER BY c.name, w.name", (user['account_id'],),
    ) as cursor:
        rows = await cursor.fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(BULK_HEADERS)
    for customer, subscription, sub_owner in rows:
        # A leading =, +, - or @ would run as a formula in Excel.
        cells = [str(v or '') for v in (customer, subscription, sub_owner)]
        writer.writerow([("'" + v) if v and v[0] in '=+-@' else v for v in cells])
    return Response(out.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="customers.csv"'})


@router.get('/ledger-export.csv')
async def export_ledger_csv(customer_id: str = '', user=Depends(get_current_user), db=Depends(get_db)):
    """Monthly entries and extra charges with profit (negative = loss), one row each."""
    import csv
    from fastapi.responses import Response
    owner = user['account_id']
    where, args = ('AND l.customer_id=?', (owner, customer_id)) if customer_id else ('', (owner,))
    async with db.execute(
        "SELECT l.period, c.name, w.name || ' (' || l.billing_type || ')', l.invoice_number, l.customer_amount, l.distributor, l.distributor_invoice, l.distributor_amount, l.currency, l.amount_basis, l.received_amount, l.payment_status "
        "FROM billing_ledger l JOIN billing_customers c ON c.id=l.customer_id JOIN billing_workloads w ON w.id=l.workload_id "
        f"WHERE l.owner_id=? {where} AND NOT EXISTS (SELECT 1 FROM billing_archives a WHERE a.owner_id=l.owner_id AND a.entity_type='entry' AND a.entity_id=l.id)", args,
    ) as cursor:
        rows = [list(r) for r in await cursor.fetchall()]
    xwhere = 'AND x.customer_id=?' if customer_id else ''
    async with db.execute(
        "SELECT x.period, c.name, 'Extra: ' || x.charge_type || CASE WHEN x.description<>'' THEN ' - ' || x.description ELSE '' END, x.invoice_number, x.amount, x.distributor, x.distributor_invoice, x.distributor_amount, x.currency, x.amount_basis, "
        "(SELECT CASE WHEN COUNT(*) > 0 THEN SUM(CAST(p.amount AS DOUBLE PRECISION)) END FROM billing_extra_payments p WHERE p.owner_id=x.owner_id AND p.charge_id=x.id), '' "
        f"FROM billing_extra_charges x JOIN billing_customers c ON c.id=x.customer_id WHERE x.owner_id=? {xwhere}", args,
    ) as cursor:
        rows += [list(r) for r in await cursor.fetchall()]
    rows.sort(key=lambda r: (r[0], (r[1] or '').lower(), r[2] or ''))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['Month', 'Customer', 'Subscription', 'Invoice', 'Our billing', 'Distributor', 'Distributor invoice', 'Distributor amount', 'Profit / loss', 'Currency', 'Amounts', 'Amount received', 'Balance due', 'Payment remark'])
    safe = lambda v: ("'" + v) if v and v[0] in '=+@' else v
    for period, cust, sub, inv, billed, dist, dinv, damt, cur, basis, received, remark in rows:
        profit = '' if billed in (None, '') or damt in (None, '') else f'{Decimal(billed) - Decimal(damt):.2f}'
        money_ = lambda v: '' if v in (None, '') else f'{Decimal(v):.2f}'
        writer.writerow([period, safe(cust or ''), safe(sub or ''), safe(inv or ''), money_(billed), safe(dist or ''), safe(dinv or ''), money_(damt), profit, cur, 'tax included' if basis == 'gross' else 'before tax' if basis == 'net' else '',
                         money_(received), '' if billed in (None, '') or received in (None, '') else f'{Decimal(billed) - Decimal(received):.2f}', safe(remark or '')])
    return Response('\ufeff' + out.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="billing-entries.csv"'})


@router.get('/distributors')
async def list_distributors(user=Depends(get_current_user), db=Depends(get_db)):
    """Default distributors plus every name this workspace has used."""
    from services.billing_schema import DEFAULT_DISTRIBUTORS
    async with db.execute("SELECT DISTINCT distributor FROM billing_ledger WHERE owner_id=? AND distributor<>'' UNION SELECT DISTINCT distributor FROM billing_workloads WHERE owner_id=? AND distributor<>''", (user['account_id'], user['account_id'])) as cursor:
        used = [row[0] for row in await cursor.fetchall()]
    seen, names = set(), []
    for name in [*DEFAULT_DISTRIBUTORS, *sorted(used, key=str.lower)]:
        if name.strip().lower() not in seen:
            seen.add(name.strip().lower())
            names.append(name.strip())
    return {'distributors': names}


@router.post('/ledger/{kind}/{entity_id}/archive')
async def archive(kind: Literal['customer', 'workload', 'entry'], entity_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    before = await ledger.get_entity(db, user['account_id'], kind, entity_id)
    await db.execute('INSERT INTO billing_archives(owner_id,entity_type,entity_id,archived_by) VALUES(?,?,?,?) ON CONFLICT(owner_id,entity_type,entity_id) DO NOTHING', (user['account_id'], kind, entity_id, user['user_id']))
    await ledger.audit(db, user['account_id'], user['user_id'], kind, entity_id, 'archive', before, {'archived': True})
    await db.commit()
    return {'archived': True}


@router.delete('/ledger/{kind}/{entity_id}')
async def delete_permanently(kind: Literal['customer', 'workload', 'entry'], entity_id: str, confirm_name: str = '', user=Depends(require_workspace_admin), db=Depends(get_db)):
    """
    Permanently delete a customer, subscription or monthly entry.

    A customer must be confirmed by typing its exact name, and cannot be
    deleted while it has uploaded invoice documents — archive it instead, so
    stored originals are never left without a record.
    """
    owner = user['account_id']
    before = await ledger.get_entity(db, owner, kind, entity_id)
    if kind == 'customer':
        def norm(text):
            return ' '.join(unicodedata.normalize('NFKC', str(text or '')).split()).casefold()
        if norm(confirm_name) not in ('delete', norm(before['name'])):
            raise HTTPException(422, 'Type DELETE to confirm deletion.')
        if await ledger.one(db, 'SELECT id FROM billing_documents WHERE owner_id=? AND customer_id=?', (owner, entity_id)):
            raise HTTPException(409, 'This customer has uploaded invoices. Archive it instead so the original files stay on record.')
        async with db.execute('SELECT id FROM billing_ledger WHERE owner_id=? AND customer_id=?', (owner, entity_id)) as cursor:
            entry_ids = [row[0] for row in await cursor.fetchall()]
        async with db.execute('SELECT id FROM billing_workloads WHERE owner_id=? AND customer_id=?', (owner, entity_id)) as cursor:
            workload_ids = [row[0] for row in await cursor.fetchall()]
        await db.execute('DELETE FROM billing_extra_payments WHERE owner_id=? AND charge_id IN (SELECT id FROM billing_extra_charges WHERE owner_id=? AND customer_id=?)', (owner, owner, entity_id))
        await db.execute('DELETE FROM billing_extra_charges WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_combined_bills WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_credit_notes WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_quotes WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        if await ledger.one(db, 'SELECT id FROM billing_service_files WHERE owner_id=? AND customer_id=?', (owner, entity_id)):
            raise HTTPException(409, 'This customer has service documents. Delete them in Services & POs first, or archive the customer.')
        await db.execute('DELETE FROM billing_service_notes WHERE owner_id=? AND service_id IN (SELECT id FROM billing_services WHERE owner_id=? AND customer_id=?)', (owner, owner, entity_id))
        await db.execute('DELETE FROM billing_services WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_ledger WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_workloads WHERE owner_id=? AND customer_id=?', (owner, entity_id))
        await db.execute('DELETE FROM billing_customers WHERE owner_id=? AND id=?', (owner, entity_id))
        for kind_, ids in (('entry', entry_ids), ('workload', workload_ids), ('customer', [entity_id])):
            for key in ids:
                await db.execute('DELETE FROM billing_archives WHERE owner_id=? AND entity_type=? AND entity_id=?', (owner, kind_, key))
        removed = {'entries': len(entry_ids), 'subscriptions': len(workload_ids)}
    elif kind == 'workload':
        if await ledger.one(db, 'SELECT f.id FROM billing_service_files f JOIN billing_services s ON s.id=f.service_id WHERE f.owner_id=? AND s.workload_id=?', (owner, entity_id)):
            raise HTTPException(409, 'This subscription has service documents. Delete them in Services & POs first.')
        await db.execute('DELETE FROM billing_service_notes WHERE owner_id=? AND service_id IN (SELECT id FROM billing_services WHERE owner_id=? AND workload_id=?)', (owner, owner, entity_id))
        await db.execute('DELETE FROM billing_services WHERE owner_id=? AND workload_id=?', (owner, entity_id))
        # Credit notes stay with the customer; they only lose the subscription tag.
        await db.execute("UPDATE billing_credit_notes SET workload_id='' WHERE owner_id=? AND workload_id=?", (owner, entity_id))
        cursor = await db.execute('DELETE FROM billing_ledger WHERE owner_id=? AND workload_id=?', (owner, entity_id))
        removed = {'entries': cursor.rowcount}
        await db.execute('DELETE FROM billing_workloads WHERE owner_id=? AND id=?', (owner, entity_id))
        await db.execute("DELETE FROM billing_archives WHERE owner_id=? AND entity_type='workload' AND entity_id=?", (owner, entity_id))
    else:
        await db.execute('DELETE FROM billing_ledger WHERE owner_id=? AND id=?', (owner, entity_id))
        await db.execute("DELETE FROM billing_archives WHERE owner_id=? AND entity_type='entry' AND entity_id=?", (owner, entity_id))
        removed = {'entries': 1}
    await ledger.audit(db, owner, user['user_id'], kind, entity_id, 'delete', before, removed)
    await db.commit()
    return {'deleted': True, **removed}


@router.post('/ledger/{kind}/{entity_id}/restore')
async def restore(kind: Literal['customer', 'workload', 'entry'], entity_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    await ledger.get_entity(db, user['account_id'], kind, entity_id)
    await db.execute('DELETE FROM billing_archives WHERE owner_id=? AND entity_type=? AND entity_id=?', (user['account_id'], kind, entity_id))
    await ledger.audit(db, user['account_id'], user['user_id'], kind, entity_id, 'restore', {'archived': True}, {'archived': False})
    await db.commit()
    return {'archived': False}


@router.get('/ledger/{kind}/{entity_id}/history')
async def history(kind: Literal['customer', 'workload', 'entry'], entity_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    await ledger.get_entity(db, user['account_id'], kind, entity_id)
    async with db.execute('SELECT * FROM billing_changes WHERE owner_id=? AND entity_type=? AND entity_id=? ORDER BY created_at DESC LIMIT 100', (user['account_id'], kind, entity_id)) as cursor:
        return {'items': [dict(row) for row in await cursor.fetchall()]}


EXTRA_TYPES = ('Implementation', 'Migration', 'Consulting', 'Support', 'Licence', 'Training', 'Bandwidth', 'Other')


class ExtraChargeInput(BaseModel):
    period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    charge_type: Literal[EXTRA_TYPES] = 'Implementation'
    description: str = Field(default='', max_length=500)
    invoice_number: str = Field(default='', max_length=200)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    currency: str = Field(default='INR', pattern=r'^[A-Z]{3}$')
    amount_basis: Literal['gross', 'net'] = 'gross'
    distributor: str = Field(default='', max_length=120)
    distributor_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    distributor_invoice: str = Field(default='', max_length=200)
    notes: str = Field(default='', max_length=4000)
    invoice_date: date | None = None
    due_date: date | None = None
    # Optional: money already received when the charge is entered.
    received_amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    received_on: date | None = None
    payment_mode: Literal[extra.MODES] = 'Bank transfer'
    payment_reference: str = Field(default='', max_length=200)


class PaymentInput(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    received_on: date
    mode: Literal[extra.MODES] = 'Bank transfer'
    reference: str = Field(default='', max_length=200)
    note: str = Field(default='', max_length=1000)


EXTRA_FIELDS = ('period', 'charge_type', 'description', 'invoice_number', 'amount', 'currency', 'amount_basis', 'distributor', 'distributor_amount', 'distributor_invoice', 'notes', 'invoice_date', 'due_date')


def extra_output(row):
    return {k: row[k] for k in ('id', 'customer_id', 'period', 'charge_type', 'description', 'invoice_number', 'amount', 'currency', 'amount_basis', 'distributor', 'distributor_amount', 'distributor_invoice', 'notes', 'invoice_date', 'due_date', 'created_at')}


def extra_values(body):
    return {'period': body.period, 'charge_type': body.charge_type, 'description': body.description.strip(), 'invoice_number': body.invoice_number.strip(),
            'amount': str(body.amount), 'currency': body.currency, 'amount_basis': body.amount_basis, 'distributor': body.distributor.strip(),
            'distributor_amount': None if body.distributor_amount is None else str(body.distributor_amount), 'distributor_invoice': body.distributor_invoice.strip(),
            'notes': body.notes.strip(), 'invoice_date': body.invoice_date.isoformat() if body.invoice_date else '', 'due_date': body.due_date.isoformat() if body.due_date else ''}


async def extra_charge_for(db, owner, charge_id):
    async with db.execute('SELECT * FROM billing_extra_charges WHERE owner_id=? AND id=?', (owner, charge_id)) as cursor:
        row = await cursor.fetchone()
    if not row:
        raise HTTPException(404, 'Extra charge not found.')
    return extra_output(row)


async def extra_with_payments(db, owner, charge):
    return extra.with_payments(charge, (await extra.payments_for(db, owner, [charge['id']]))[charge['id']])


async def add_payment(db, owner, user, charge_id, amount, received_on, mode, reference, note=''):
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_extra_payments(id,owner_id,charge_id,amount,received_on,mode,reference,note,created_by) VALUES(?,?,?,?,?,?,?,?,?)',
                     (key, owner, charge_id, str(amount), received_on.isoformat(), mode, reference.strip(), note.strip(), user['user_id']))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'payment', {}, {'amount': str(amount), 'received_on': received_on.isoformat(), 'mode': mode, 'reference': reference.strip()})
    return key


@router.get('/customers/{customer_id}/extra-charges')
async def list_extra_charges(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    async with db.execute('SELECT * FROM billing_extra_charges WHERE owner_id=? AND customer_id=? ORDER BY period DESC, created_at DESC', (owner, customer_id)) as cursor:
        rows = [extra_output(r) for r in await cursor.fetchall()]
    pays = await extra.payments_for(db, owner, [r['id'] for r in rows])
    return {'items': [extra.with_payments(r, pays[r['id']]) for r in rows], 'types': list(EXTRA_TYPES), 'modes': list(extra.MODES)}


@router.post('/customers/{customer_id}/extra-charges', status_code=201)
async def create_extra_charge(customer_id: str, body: ExtraChargeInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await active_customer(db, owner, customer_id)
    if body.received_amount is not None and body.received_amount > body.amount:
        raise HTTPException(422, 'The amount received is more than the charge.')
    key = str(uuid.uuid4())
    values = extra_values(body)
    cols = list(values)
    await db.execute(f"INSERT INTO billing_extra_charges(id,owner_id,customer_id,{','.join(cols)},created_by) VALUES(?,?,?,{','.join('?' * len(cols))},?)",
                     (key, owner, customer_id, *values.values(), user['user_id']))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', key, 'create', {}, body.model_dump(mode='json'))
    if body.received_amount is not None:
        await add_payment(db, owner, user, key, body.received_amount, body.received_on or date.today(), body.payment_mode, body.payment_reference)
    await db.commit()
    return await extra_with_payments(db, owner, await extra_charge_for(db, owner, key))


@router.get('/extra-charges/{charge_id}')
async def get_extra_charge(charge_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    """One extra charge as an invoice: the customer it is billed to, its payments and its history."""
    owner = user['account_id']
    charge = await extra_with_payments(db, owner, await extra_charge_for(db, owner, charge_id))
    customer = await ledger.get_entity(db, owner, 'customer', charge['customer_id'])
    async with db.execute("SELECT action, before_json, after_json, actor, created_at FROM billing_changes WHERE owner_id=? AND entity_type='extra_charge' AND entity_id=? ORDER BY created_at DESC LIMIT 50", (owner, charge_id)) as cursor:
        history = [dict(r) for r in await cursor.fetchall()]
    keep = ('id', 'name', 'company', 'contact_email', 'phone', 'billing_address', 'gstin', 'payment_terms')
    return {**charge, 'customer': {k: customer.get(k, '') for k in keep}, 'history': history, 'modes': list(extra.MODES), 'types': list(EXTRA_TYPES)}


@router.put('/extra-charges/{charge_id}')
async def update_extra_charge(charge_id: str, body: ExtraChargeInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await extra_with_payments(db, owner, await extra_charge_for(db, owner, charge_id))
    if before['received_amount'] is not None and body.amount < Decimal(before['received_amount']) - Decimal('0.005'):
        raise HTTPException(422, f"{before['currency']} {before['received_amount']} is already received; the amount can't be less.")
    values = extra_values(body)
    await db.execute(f"UPDATE billing_extra_charges SET {','.join(f'{k}=?' for k in values)} WHERE owner_id=? AND id=?", (*values.values(), owner, charge_id))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'update', {k: before[k] for k in values}, values)
    await db.commit()
    return await get_extra_charge(charge_id, user, db)


@router.post('/extra-charges/{charge_id}/payments', status_code=201)
async def record_payment(charge_id: str, body: PaymentInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    charge = await extra_with_payments(db, owner, await extra_charge_for(db, owner, charge_id))
    if body.amount > Decimal(charge['balance']) + Decimal('0.005'):
        raise HTTPException(422, f"Only {charge['currency']} {charge['balance']} is still due on this charge.")
    await add_payment(db, owner, user, charge_id, body.amount, body.received_on, body.mode, body.reference, body.note)
    await db.commit()
    return await get_extra_charge(charge_id, user, db)


@router.put('/extra-charges/{charge_id}/payments/{payment_id}')
async def update_payment(charge_id: str, payment_id: str, body: PaymentInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    charge = await extra_with_payments(db, owner, await extra_charge_for(db, owner, charge_id))
    row = await ledger.one(db, 'SELECT * FROM billing_extra_payments WHERE owner_id=? AND charge_id=? AND id=?', (owner, charge_id, payment_id))
    if not row:
        raise HTTPException(404, 'Payment not found.')
    room = Decimal(charge['balance']) + Decimal(row['amount'])
    if body.amount > room + Decimal('0.005'):
        raise HTTPException(422, f"At most {charge['currency']} {room:.2f} can be received on this charge.")
    after = {'amount': str(body.amount), 'received_on': body.received_on.isoformat(), 'mode': body.mode, 'reference': body.reference.strip(), 'note': body.note.strip()}
    await db.execute('UPDATE billing_extra_payments SET amount=?,received_on=?,mode=?,reference=?,note=? WHERE owner_id=? AND id=?', (*after.values(), owner, payment_id))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'payment_update', {k: row[k] for k in after}, after)
    await db.commit()
    return await get_extra_charge(charge_id, user, db)


@router.delete('/extra-charges/{charge_id}/payments/{payment_id}')
async def delete_payment(charge_id: str, payment_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await extra_charge_for(db, owner, charge_id)
    row = await ledger.one(db, 'SELECT * FROM billing_extra_payments WHERE owner_id=? AND charge_id=? AND id=?', (owner, charge_id, payment_id))
    if not row:
        raise HTTPException(404, 'Payment not found.')
    await db.execute('DELETE FROM billing_extra_payments WHERE owner_id=? AND id=?', (owner, payment_id))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'payment_delete', {'amount': row['amount'], 'received_on': row['received_on'], 'reference': row['reference']}, {})
    await db.commit()
    return await get_extra_charge(charge_id, user, db)


@router.delete('/extra-charges/{charge_id}')
async def delete_extra_charge(charge_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    async with db.execute('SELECT * FROM billing_extra_charges WHERE owner_id=? AND id=?', (owner, charge_id)) as cursor:
        row = await cursor.fetchone()
    if not row:
        raise HTTPException(404, 'Extra charge not found.')
    await db.execute('DELETE FROM billing_extra_payments WHERE owner_id=? AND charge_id=?', (owner, charge_id))
    await db.execute('DELETE FROM billing_extra_charges WHERE owner_id=? AND id=?', (owner, charge_id))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'delete', extra_output(row), {})
    await db.commit()
    return {'deleted': True}


AUDIT_LABELS = {'customer': 'Customer', 'workload': 'Subscription', 'entry': 'Monthly entry', 'extra_charge': 'Extra charge', 'credit_note': 'Credit note (CN)',
                'combined_bill': 'Tenant bill', 'service': 'PO / service', 'service_file': 'PO / BOQ document', 'service_note': 'PO note', 'document': 'Bill / invoice upload', 'reminder': 'Payment reminder mail',
                'azure_link': 'Azure mapping', 'import': 'Import'}
SKIP = {'revision', 'updated_at', 'created_at', 'updated_by', 'owner_id', 'id', 'raw_cells', 'source_import_id', 'source_row'}


def _diff(before, after):
    out = []
    if not isinstance(before, dict) or not isinstance(after, dict):
        return out
    for key in sorted(set(before) | set(after)):
        if key in SKIP or key not in after:
            continue
        a, b = before.get(key), after.get(key)
        norm = lambda v: '' if v is None else (f'{Decimal(str(v)).normalize():f}' if isinstance(v, (int, float, Decimal)) or (isinstance(v, str) and v.replace('.', '', 1).isdigit()) else str(v))
        if norm(a) != norm(b):
            out.append({'field': key, 'old': '' if a is None else str(a)[:300], 'new': '' if b is None else str(b)[:300]})
    return out


async def _audit_rows(db, owner, start='', end='', user_filter='', kind='', action='', customer_id='', q='', limit=500):
    sql = ("SELECT c.*, u.name AS user_name, u.email AS user_email FROM billing_changes c "
           "LEFT JOIN users u ON u.azure_oid=c.actor WHERE c.owner_id=?")
    args = [owner]
    if start:
        sql += ' AND c.created_at>=?'; args.append(start)
    if end:
        sql += ' AND c.created_at<?'; args.append(end + ' 99')
    if kind:
        sql += ' AND c.entity_type=?'; args.append(kind)
    if action:
        sql += ' AND c.action=?'; args.append(action)
    sql += ' ORDER BY c.created_at DESC LIMIT ?'; args.append(min(limit, 5000))
    async with db.execute(sql, args) as cursor:
        raw = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT id,name FROM billing_customers WHERE owner_id=?', (owner,)) as cursor:
        customers = {r[0]: r[1] for r in await cursor.fetchall()}
    async with db.execute('SELECT id,name,customer_id FROM billing_workloads WHERE owner_id=?', (owner,)) as cursor:
        workloads = {r[0]: (r[1], r[2]) for r in await cursor.fetchall()}
    out = []
    for r in raw:
        before, after = json.loads(r['before_json'] or '{}'), json.loads(r['after_json'] or '{}')
        both = {**(before if isinstance(before, dict) else {}), **(after if isinstance(after, dict) else {})}
        cust = both.get('customer_id') or (r['entity_id'] if r['entity_type'] == 'customer' else '')
        wid = both.get('workload_id') or (r['entity_id'] if r['entity_type'] == 'workload' else '')
        if not cust and wid in workloads:
            cust = workloads[wid][1]
        name = both.get('name') or both.get('description') or both.get('filename') or both.get('invoice_number') or ''
        item = ' → '.join(x for x in [customers.get(cust, both.get('customer') or ''), workloads.get(wid, ('',))[0] if r['entity_type'] != 'workload' else '', both.get('period') or '', str(name) if r['entity_type'] not in ('customer', 'workload') else str(both.get('name') or '')] if x)
        row = {'id': r['id'], 'at': r['created_at'], 'user': r['user_name'] or r['user_email'] or r['actor'], 'email': r['user_email'] or '',
               'action': r['action'], 'type': AUDIT_LABELS.get(r['entity_type'], r['entity_type']), 'entity_type': r['entity_type'], 'entity_id': r['entity_id'],
               'customer_id': cust, 'item': item or r['entity_id'], 'changes': _diff(before, after) if r['action'] in ('update', 'map') else [],
               'reason': r.get('reason') or '', 'before': before, 'after': after}
        if customer_id and cust != customer_id:
            continue
        if user_filter and user_filter.lower() not in f"{row['user']} {row['email']}".lower():
            continue
        if q and q.lower() not in json.dumps([row['item'], row['reason'], row['changes'], row['user']]).lower():
            continue
        out.append(row)
    return out


@router.get('/audit')
async def audit_log(from_date: str = '', to_date: str = '', user_filter: str = '', kind: str = '', action: str = '', customer_id: str = '', q: str = '',
                    user=Depends(get_current_user), db=Depends(get_db)):
    rows = await _audit_rows(db, user['account_id'], from_date, to_date, user_filter, kind, action, customer_id, q)
    return {'items': rows, 'types': AUDIT_LABELS}


@router.get('/audit-export.csv')
async def audit_export(from_date: str = '', to_date: str = '', user_filter: str = '', kind: str = '', action: str = '', customer_id: str = '', q: str = '',
                       user=Depends(get_current_user), db=Depends(get_db)):
    import csv
    from fastapi.responses import Response
    rows = await _audit_rows(db, user['account_id'], from_date, to_date, user_filter, kind, action, customer_id, q, limit=5000)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['Date & time (UTC)', 'User', 'Email', 'Action', 'Type', 'Item', 'What changed', 'Reason'])
    safe = lambda v: ("'" + v) if v and v[0] in '=+-@' else v
    for r in rows:
        changed = '; '.join(f"{c['field']}: {c['old'] or '—'} -> {c['new'] or '—'}" for c in r['changes'])
        w.writerow([r['at'], safe(r['user']), r['email'], r['action'], r['type'], safe(r['item']), safe(changed), safe(r['reason'] or 'not recorded')])
    return Response('\ufeff' + out.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="billing-audit.csv"'})
