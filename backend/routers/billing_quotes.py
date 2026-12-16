"""Quotations for a customer: entered by hand or read from mail, with status, validity,
the quotation file, and a one-click move to a PO (service) once accepted.

All rows are scoped to the signed-in workspace (owner_id); files live in that
workspace's own billing storage."""
import hashlib
import re
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import quote as _quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from routers import billing_services
from services.billing_files import file_response
from services import billing_blob as blob, billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing quotations'])
STATUSES = ('draft', 'sent', 'received', 'accepted', 'rejected', 'expired')
MAX_FILE = 15 * 1024 * 1024
FIELDS = ('number', 'quote_date', 'valid_until', 'title', 'amount', 'currency', 'amount_basis', 'status', 'notes')


class QuoteInput(BaseModel):
    number: str = Field(default='', max_length=120)
    quote_date: date | None = None
    valid_until: date | None = None
    title: str = Field(min_length=1, max_length=200, pattern=r'\S')
    amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    currency: str = Field(default='INR', pattern=r'^[A-Z]{3}$')
    amount_basis: Literal['net', 'gross'] = 'net'
    status: Literal[STATUSES] = 'sent'
    notes: str = Field(default='', max_length=4000)
    service_id: str | None = Field(default=None, max_length=64)  # link to a PO / service; '' unlinks
    kind: Literal['quotation', 'boq'] | None = None  # None on an update keeps it


async def service_link(db, owner, customer_id, body, row):
    if body.service_id is None:
        return row
    if body.service_id:
        svc = await ledger.one(db, 'SELECT customer_id FROM billing_services WHERE owner_id=? AND id=?', (owner, body.service_id))
        if not svc or svc['customer_id'] != customer_id:
            raise HTTPException(404, 'That PO / service was not found for this customer.')
    return {**row, 'service_id': body.service_id}


class ConvertInput(BaseModel):
    workload_id: str = Field(min_length=1, max_length=64)
    po_number: str = Field(default='', max_length=200)
    po_date: date | None = None
    monthly_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)


def values(body):
    return {'number': body.number.strip(), 'quote_date': body.quote_date.isoformat() if body.quote_date else '', 'valid_until': body.valid_until.isoformat() if body.valid_until else '',
            'title': body.title.strip(), 'amount': None if body.amount is None else str(body.amount), 'currency': body.currency, 'amount_basis': body.amount_basis,
            'status': body.status, 'notes': body.notes.strip(), **({'kind': body.kind} if body.kind else {})}


def output(row, today=None):
    out = {k: row[k] for k in ('id', 'customer_id', *FIELDS, 'service_id', 'file_name', 'source', 'created_by', 'created_at', 'updated_at')}
    out['kind'] = row['kind'] if 'kind' in row.keys() and row['kind'] else 'quotation'
    out['has_file'] = bool(row['file_path'])
    # A quote still open past its validity shows as expired.
    if out['status'] in ('draft', 'sent', 'received') and out['valid_until'] and out['valid_until'] < (today or date.today()).isoformat():
        out['status'] = 'expired'
    return out


async def quote_for(db, owner, quote_id):
    row = await ledger.one(db, 'SELECT * FROM billing_quotes WHERE owner_id=? AND id=?', (owner, quote_id))
    if not row:
        raise HTTPException(404, 'Quotation not found.')
    return row


@router.get('/customers/{customer_id}/quotes')
async def list_quotes(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    async with db.execute("SELECT * FROM billing_quotes WHERE owner_id=? AND customer_id=? ORDER BY COALESCE(NULLIF(quote_date,''), created_at) DESC", (owner, customer_id)) as cursor:
        items = [output(r) for r in await cursor.fetchall()]
    totals = {}
    for q in items:
        if q['amount'] is not None and q['kind'] == 'quotation':
            t = totals.setdefault(q['status'], Decimal(0))
            totals[q['status']] = t + Decimal(q['amount'])
    return {'items': items, 'statuses': list(STATUSES), 'totals': {k: f'{v:.2f}' for k, v in totals.items()}}


@router.post('/customers/{customer_id}/quotes', status_code=201)
async def create_quote(customer_id: str, body: QuoteInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    key, row = str(uuid.uuid4()), await service_link(db, owner, customer_id, body, values(body))
    await db.execute(f"INSERT INTO billing_quotes(id,owner_id,customer_id,{','.join(row)},created_by) VALUES(?,?,?,{','.join('?' * len(row))},?)", (key, owner, customer_id, *row.values(), user['user_id']))
    await ledger.audit(db, owner, user['user_id'], 'quote', key, 'create', {}, row)
    await db.commit()
    return output(await quote_for(db, owner, key))


@router.put('/quotes/{quote_id}')
async def update_quote(quote_id: str, body: QuoteInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await quote_for(db, owner, quote_id)
    row = await service_link(db, owner, before['customer_id'], body, values(body))
    await db.execute(f"UPDATE billing_quotes SET {','.join(f'{k}=?' for k in row)},updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=?", (*row.values(), owner, quote_id))
    await ledger.audit(db, owner, user['user_id'], 'quote', quote_id, 'update', {k: before[k] for k in row}, row)
    await db.commit()
    return output(await quote_for(db, owner, quote_id))


@router.delete('/quotes/{quote_id}')
async def delete_quote(quote_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    row = await quote_for(db, owner, quote_id)
    await db.execute('DELETE FROM billing_quotes WHERE owner_id=? AND id=?', (owner, quote_id))
    from services.billing_mail_import import released
    await released(db, owner, 'quote', [quote_id])
    await ledger.audit(db, owner, user['user_id'], 'quote', quote_id, 'delete', output(row), {})
    await db.commit()
    return {'deleted': True}


@router.post('/quotes/{quote_id}/file')
async def upload_quote_file(quote_id: str, file: UploadFile = File(...), user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    row = await quote_for(db, owner, quote_id)
    content = await file.read(MAX_FILE + 1)
    if not content or len(content) > MAX_FILE:
        raise HTTPException(413, 'Upload a non-empty file up to 15 MB.')
    name = (file.filename or 'quotation').replace('\\', '/').rsplit('/', 1)[-1][:180]
    safe = re.sub(r'[^A-Za-z0-9_.-]+', '-', Path(name).stem).strip('-.')[:80] or 'quotation'
    folder = f"{date.today().isoformat()}-{hashlib.sha1(content).hexdigest()[:10]}"
    saved = await blob.upload(owner, row['customer_id'], 'quotes', folder, f"{safe}{Path(name).suffix.lower()[:10]}", content)
    await db.execute('UPDATE billing_quotes SET file_name=?,file_path=?,updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=?', (name, saved['id'], owner, quote_id))
    await ledger.audit(db, owner, user['user_id'], 'quote', quote_id, 'file', {'file_name': row['file_name']}, {'file_name': name})
    await db.commit()
    return output(await quote_for(db, owner, quote_id))


@router.get('/quotes/{quote_id}/file')
async def download_quote_file(quote_id: str, user=Depends(get_current_user), db=Depends(get_db), inline: bool = False):
    owner = user['account_id']
    row = await quote_for(db, owner, quote_id)
    if not row['file_path']:
        raise HTTPException(404, 'No file is attached to this quotation.')
    content = await blob.download(owner, row['customer_id'], row['file_path'])
    return file_response(content, row['file_name'] or 'quotation', inline)


@router.post('/quotes/{quote_id}/convert')
async def convert_quote(quote_id: str, body: ConvertInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Accepted quotation -> a PO / service on the chosen subscription, linked back to the quote."""
    owner = user['account_id']
    row = await quote_for(db, owner, quote_id)
    if row['service_id'] and await ledger.one(db, 'SELECT id FROM billing_services WHERE owner_id=? AND id=?', (owner, row['service_id'])):
        raise HTTPException(409, 'This quotation is already a PO.')
    service = await billing_services.create_service(row['customer_id'], billing_services.ServiceInput(
        workload_id=body.workload_id, name=row['title'], po_number=body.po_number.strip(), po_date=body.po_date.isoformat() if body.po_date else '',
        boq_ref=f"Quotation {row['number']}".strip() if row['number'] else '', monthly_cost=body.monthly_cost, currency=row['currency'], status='active',
        description=f"From quotation {row['number'] or row['title']}" + (f" ({row['currency']} {row['amount']})" if row['amount'] else '') + '.'), user, db)
    await db.execute("UPDATE billing_quotes SET status='accepted',service_id=?,updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=?", (service['id'], owner, quote_id))
    await ledger.audit(db, owner, user['user_id'], 'quote', quote_id, 'convert', {'status': row['status']}, {'status': 'accepted', 'service_id': service['id']})
    await db.commit()
    return {'quote': output(await quote_for(db, owner, quote_id)), 'service': service}


# ── Saved quotations and BOQs as a plan for BOQ vs Actual ──────────────────

def _is_estimate(name):
    from services.boq_parser import BOQ_EXTENSIONS
    return bool(name) and name.lower().endswith(BOQ_EXTENSIONS)


@router.get('/plans')
async def list_plans(tenant_id: str = '', user=Depends(get_current_user), db=Depends(get_db)):
    """Every saved quotation and BOQ of this workspace, with its customer; those of
    customers linked to the tenant (Azure links) are marked, so they come first."""
    owner = user['account_id']
    linked = set()
    if tenant_id:
        async with db.execute('SELECT DISTINCT customer_id FROM billing_azure_links WHERE owner_id=? AND tenant_id=?', (owner, tenant_id)) as cursor:
            linked = {r[0] for r in await cursor.fetchall()}
    async with db.execute(
            "SELECT q.*, c.name AS customer_name FROM billing_quotes q JOIN billing_customers c ON c.id=q.customer_id AND c.owner_id=q.owner_id "
            "WHERE q.owner_id=? ORDER BY COALESCE(NULLIF(q.quote_date,''), q.created_at) DESC", (owner,)) as cursor:
        rows = await cursor.fetchall()
    items = []
    for r in rows:
        q = output(r)
        q.update(customer_name=r['customer_name'], linked=r['customer_id'] in linked, estimate=_is_estimate(r['file_name']))
        items.append(q)
    items.sort(key=lambda q: not q['linked'])
    customers = sorted({(q['customer_id'], q['customer_name']) for q in items}, key=lambda c: c[1].lower())
    return {'items': items, 'customers': [{'id': i, 'name': n} for i, n in customers], 'linked_customers': sorted(linked)}


@router.get('/quotes/{quote_id}/plan')
async def quote_plan(quote_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    """A saved quotation / BOQ as an estimate the BOQ vs Actual page can compare:
    its Pricing Calculator file line by line, or else its amount as one monthly line."""
    from services.boq_parser import parse_boq_file
    owner = user['account_id']
    row = await quote_for(db, owner, quote_id)
    kind = 'BOQ' if (row['kind'] if 'kind' in row.keys() else '') == 'boq' else 'Quotation'
    label = f"{kind} {row['number']} · {row['title']}".replace('  ', ' ') if row['number'] else f"{kind} · {row['title']}"
    if row['file_path'] and _is_estimate(row['file_name']):
        try:
            content = await blob.download(owner, row['customer_id'], row['file_path'])
            plan = parse_boq_file(content, row['file_name'])
            return {**plan, 'name': label, 'file_name': f'saved:{quote_id}', 'saved_id': quote_id, 'source_file': row['file_name']}
        except ValueError:
            pass  # not a Pricing Calculator export: use the amount instead
    if row['amount'] in (None, ''):
        raise HTTPException(422, 'This one has no amount and no Pricing Calculator file (CSV or Excel) to compare. Add an amount or attach the estimate file.')
    amount = round(float(row['amount']), 2)
    item = {'service_category': kind, 'service_type': row['title'], 'custom_name': row['number'] or row['title'],
            'region': '', 'description': 'Amount taken as the monthly plan', 'monthly_cost': amount}
    return {'name': label, 'file_name': f'saved:{quote_id}', 'saved_id': quote_id, 'currency': row['currency'] or 'INR',
            'items': [item], 'items_total': amount, 'total_monthly': amount, 'amount_only': True}
