"""Payments against extra charges: what was received, what is still due, and when.

An extra charge is billed once (amount). Payments are recorded as they come in
(part payments are fine). Its state follows from those:
  paid         received >= amount
  partly_paid  something received, balance left
  overdue      nothing / not all received and the due date has passed
  due          otherwise
"""
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)
CENT = Decimal('0.005')
MODES = ('Bank transfer', 'UPI', 'Cheque', 'Cash', 'Card', 'Adjusted', 'Other')
LABELS = {'paid': 'Paid', 'partly_paid': 'Partly paid', 'overdue': 'Overdue', 'due': 'Due'}


def state(amount, received, due_date='', today=None):
    amount, received = Decimal(str(amount or 0)), Decimal(str(received or 0))
    balance = amount - received
    if balance <= CENT:
        return 'paid'
    overdue = bool(due_date) and due_date < (today or date.today()).isoformat()
    if overdue:
        return 'overdue'
    return 'partly_paid' if received > CENT else 'due'


async def payments_for(db, owner, charge_ids):
    """{charge_id: [payment, ...]} oldest first."""
    ids = list(charge_ids)
    out = {i: [] for i in ids}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ','.join('?' * len(chunk))
        async with db.execute(f'SELECT * FROM billing_extra_payments WHERE owner_id=? AND charge_id IN ({marks}) ORDER BY received_on, created_at', (owner, *chunk)) as cursor:
            for r in await cursor.fetchall():
                out[r['charge_id']].append({k: r[k] for k in ('id', 'charge_id', 'amount', 'received_on', 'mode', 'reference', 'note', 'created_by', 'created_at')})
    return out


def with_payments(charge, payments, today=None):
    received = sum((Decimal(p['amount']) for p in payments), ZERO)
    amount = Decimal(str(charge['amount']))
    st = state(amount, received, charge.get('due_date') or '', today)
    return {**charge, 'payments': payments, 'received_amount': f'{received:.2f}' if payments else None, 'balance': f'{max(amount - received, ZERO):.2f}',
            'last_received_on': payments[-1]['received_on'] if payments else '', 'payment_state': st, 'payment_status': LABELS[st]}
