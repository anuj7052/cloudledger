"""Distributor credit notes, extra-charge notes, and the CRM customer summary.

A credit note (CN) is money the distributor gives back (rate correction, RI
refund, promo, short-billing...). It lowers what the customer cost us, so it
raises profit; it never changes what we billed the customer.
"""
import json
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from services import billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing credit notes'])

CN_REASONS = ('Rate correction', 'RI / savings plan refund', 'Promotion / incentive', 'Over-billing', 'Cancellation', 'Other')
ZERO = Decimal(0)


class CreditNoteInput(BaseModel):
    period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    currency: str = Field(default='INR', pattern=r'^[A-Z]{3}$')
    amount_basis: Literal['gross', 'net'] = 'net'
    distributor: str = Field(default='', max_length=120)
    cn_number: str = Field(default='', max_length=200)
    cn_date: str = Field(default='', pattern=r'^(\d{4}-\d{2}-\d{2})?$')
    workload_id: str = Field(default='', max_length=64)
    reason: Literal[CN_REASONS] = 'Other'
    notes: str = Field(default='', max_length=4000)


class NotesInput(BaseModel):
    notes: str = Field(default='', max_length=4000)


CN_FIELDS = ('id', 'customer_id', 'workload_id', 'period', 'distributor', 'cn_number', 'cn_date', 'amount', 'currency', 'amount_basis', 'reason', 'notes', 'created_by', 'created_at', 'updated_at')


def cn_output(row):
    return {k: row[k] for k in CN_FIELDS}


async def _active_customer(db, owner, customer_id):
    await ledger.get_entity(db, owner, 'customer', customer_id)
    if await ledger.is_archived(db, owner, 'customer', customer_id):
        raise HTTPException(409, 'Restore this customer before making changes.')


async def _check_workload(db, owner, customer_id, workload_id):
    if not workload_id:
        return
    async with db.execute('SELECT customer_id FROM billing_workloads WHERE owner_id=? AND id=?', (owner, workload_id)) as cursor:
        row = await cursor.fetchone()
    if not row or row['customer_id'] != customer_id:
        raise HTTPException(422, 'That subscription does not belong to this customer.')


async def _credit_note(db, owner, credit_id):
    async with db.execute('SELECT * FROM billing_credit_notes WHERE owner_id=? AND id=?', (owner, credit_id)) as cursor:
        row = await cursor.fetchone()
    if not row:
        raise HTTPException(404, 'Credit note not found.')
    return row


@router.get('/customers/{customer_id}/credit-notes')
async def list_credit_notes(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    async with db.execute('SELECT * FROM billing_credit_notes WHERE owner_id=? AND customer_id=? ORDER BY period DESC, created_at DESC', (owner, customer_id)) as cursor:
        return {'items': [cn_output(r) for r in await cursor.fetchall()], 'reasons': list(CN_REASONS)}


@router.post('/customers/{customer_id}/credit-notes', status_code=201)
async def create_credit_note(customer_id: str, body: CreditNoteInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await _active_customer(db, owner, customer_id)
    await _check_workload(db, owner, customer_id, body.workload_id)
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_credit_notes(id,owner_id,customer_id,workload_id,period,distributor,cn_number,cn_date,amount,currency,amount_basis,reason,notes,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (key, owner, customer_id, body.workload_id, body.period, body.distributor.strip(), body.cn_number.strip(), body.cn_date, str(body.amount), body.currency, body.amount_basis, body.reason, body.notes.strip(), user['user_id']))
    await ledger.audit(db, owner, user['user_id'], 'credit_note', key, 'create', {}, {**body.model_dump(mode='json'), 'customer_id': customer_id})
    await db.commit()
    return cn_output(await _credit_note(db, owner, key))


@router.put('/credit-notes/{credit_id}')
async def update_credit_note(credit_id: str, body: CreditNoteInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await _credit_note(db, owner, credit_id)
    await _active_customer(db, owner, before['customer_id'])
    await _check_workload(db, owner, before['customer_id'], body.workload_id)
    await db.execute('UPDATE billing_credit_notes SET workload_id=?,period=?,distributor=?,cn_number=?,cn_date=?,amount=?,currency=?,amount_basis=?,reason=?,notes=?,updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=?',
                     (body.workload_id, body.period, body.distributor.strip(), body.cn_number.strip(), body.cn_date, str(body.amount), body.currency, body.amount_basis, body.reason, body.notes.strip(), owner, credit_id))
    await ledger.audit(db, owner, user['user_id'], 'credit_note', credit_id, 'update', cn_output(before), body.model_dump(mode='json'))
    await db.commit()
    return cn_output(await _credit_note(db, owner, credit_id))


@router.delete('/credit-notes/{credit_id}')
async def delete_credit_note(credit_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    row = await _credit_note(db, owner, credit_id)
    await db.execute('DELETE FROM billing_credit_notes WHERE owner_id=? AND id=?', (owner, credit_id))
    await ledger.audit(db, owner, user['user_id'], 'credit_note', credit_id, 'delete', cn_output(row), {})
    await db.commit()
    return {'deleted': True}


@router.put('/extra-charges/{charge_id}/notes')
async def update_extra_charge_notes(charge_id: str, body: NotesInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    async with db.execute('SELECT id,notes FROM billing_extra_charges WHERE owner_id=? AND id=?', (owner, charge_id)) as cursor:
        row = await cursor.fetchone()
    if not row:
        raise HTTPException(404, 'Extra charge not found.')
    await db.execute('UPDATE billing_extra_charges SET notes=? WHERE owner_id=? AND id=?', (body.notes.strip(), owner, charge_id))
    await ledger.audit(db, owner, user['user_id'], 'extra_charge', charge_id, 'update', {'notes': row['notes']}, {'notes': body.notes.strip()})
    await db.commit()
    return {'id': charge_id, 'notes': body.notes.strip()}


def _dec(value):
    return Decimal(value) if value not in (None, '') else None


def _fmt(value):
    return f'{value:.2f}' if value is not None else None


@router.get('/customers-summary')
async def customers_summary(user=Depends(get_current_user), db=Depends(get_db)):
    """One row per customer for the CRM list: billed, cost, credits, profit, dues, activity.

    Totals use the customer's main currency (the one most of its rows use);
    rows in other currencies are counted in `other_currency_rows`, never mixed in.
    Archived entries and subscriptions are left out, matching the dashboard.
    """
    owner = user['account_id']
    archived = {}
    async with db.execute('SELECT entity_type,entity_id FROM billing_archives WHERE owner_id=?', (owner,)) as cursor:
        for r in await cursor.fetchall():
            archived.setdefault(r['entity_type'], set()).add(r['entity_id'])
    async with db.execute('SELECT id,customer_id FROM billing_workloads WHERE owner_id=?', (owner,)) as cursor:
        workloads = [dict(r) for r in await cursor.fetchall() if r['id'] not in archived.get('workload', set())]
    live_workloads = {w['id'] for w in workloads}

    rows = []  # (customer_id, period, currency, billed, cost, received, due, kind, stamp)
    async with db.execute('SELECT id,customer_id,workload_id,period,currency,customer_amount,distributor_amount,received_amount,status,distributor,created_at,updated_at FROM billing_ledger WHERE owner_id=?', (owner,)) as cursor:
        for r in await cursor.fetchall():
            if r['id'] in archived.get('entry', set()) or r['workload_id'] not in live_workloads:
                continue
            billed, cost, received = _dec(r['customer_amount']), _dec(r['distributor_amount']), _dec(r['received_amount'])
            due = None
            if billed is not None and r['status'] != 'needs_review':
                due = max(billed - (received or ZERO), ZERO)
            rows.append((r['customer_id'], r['period'], r['currency'], billed, cost, received, due, 'entry', r['updated_at'] or r['created_at'], r['distributor']))
    async with db.execute('SELECT customer_id,period,currency,amount,distributor_amount,distributor,created_at FROM billing_extra_charges WHERE owner_id=?', (owner,)) as cursor:
        for r in await cursor.fetchall():
            rows.append((r['customer_id'], r['period'], r['currency'], _dec(r['amount']), _dec(r['distributor_amount']), None, None, 'extra', r['created_at'], r['distributor']))
    async with db.execute('SELECT customer_id,period,currency,lines,received_amount,distributor,created_at FROM billing_combined_bills WHERE owner_id=?', (owner,)) as cursor:
        for r in await cursor.fetchall():
            lines = json.loads(r['lines'] or '[]')
            billed = sum((Decimal(str(l.get('amount') or 0)) for l in lines), ZERO)
            cost = sum((Decimal(str(l['distributor_amount'])) for l in lines if l.get('distributor_amount') not in (None, '')), ZERO) if any(l.get('distributor_amount') not in (None, '') for l in lines) else None
            received = _dec(r['received_amount'])
            rows.append((r['customer_id'], r['period'], r['currency'], billed, cost, received, max(billed - (received or ZERO), ZERO), 'bill', r['created_at'], r['distributor']))
    credits = []
    async with db.execute('SELECT customer_id,period,currency,amount,distributor,created_at,updated_at FROM billing_credit_notes WHERE owner_id=?', (owner,)) as cursor:
        credits = [dict(r) for r in await cursor.fetchall()]

    out = {}
    async with db.execute('SELECT id,name,status,created_at FROM billing_customers WHERE owner_id=?', (owner,)) as cursor:
        customers = [dict(r) for r in await cursor.fetchall()]
    for c in customers:
        mine = [r for r in rows if r[0] == c['id']]
        my_credits = [r for r in credits if r['customer_id'] == c['id']]
        counts = {}
        for r in mine:
            counts[r[2]] = counts.get(r[2], 0) + 1
        for r in my_credits:
            counts[r['currency']] = counts.get(r['currency'], 0) + 1
        currency = max(counts, key=counts.get) if counts else 'INR'
        billed = cost = received = due = credit = None
        months, distributors, last_activity = {}, {}, c['created_at']
        for (_, period, cur, b, k, rec, d, _kind, stamp, dist) in mine:
            if stamp and stamp > (last_activity or ''):
                last_activity = stamp
            if cur != currency:
                continue
            if b is not None:
                billed = (billed or ZERO) + b
                months[period] = months.get(period, ZERO) + b
            if k is not None:
                cost = (cost or ZERO) + k
            if rec is not None:
                received = (received or ZERO) + rec
            if d is not None:
                due = (due or ZERO) + d
            if dist:
                distributors[dist] = distributors.get(dist, 0) + 1
        for r in my_credits:
            stamp = r['updated_at'] or r['created_at']
            if stamp and stamp > (last_activity or ''):
                last_activity = stamp
            if r['currency'] == currency:
                credit = (credit or ZERO) + Decimal(r['amount'])
        net_cost = None if cost is None and credit is None else (cost or ZERO) - (credit or ZERO)
        periods = sorted({r[1] for r in mine})
        out[c['id']] = {
            'customer_id': c['id'], 'currency': currency,
            'subscriptions': sum(w['customer_id'] == c['id'] for w in workloads),
            'records': len(mine), 'credit_notes': len(my_credits),
            'billed': _fmt(billed), 'distributor_cost': _fmt(cost), 'credits': _fmt(credit), 'net_cost': _fmt(net_cost),
            'profit': _fmt(billed - net_cost) if billed is not None and net_cost is not None else None,
            'received': _fmt(received), 'due': _fmt(due),
            'first_period': periods[0] if periods else None, 'last_period': periods[-1] if periods else None,
            'trend': [{'period': p, 'billed': _fmt(months[p])} for p in sorted(months)[-12:]],
            'distributors': [k for k, _ in sorted(distributors.items(), key=lambda item: -item[1])],
            'last_activity': last_activity,
            'other_currency_rows': sum(n for cur, n in counts.items() if cur != currency),
        }
    return {'items': list(out.values())}
