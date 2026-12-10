"""One customer's whole history in date order: bills, payments, extra charges, credit
notes, uploads, POs and services, notes, reminder mails, imported mails and CRM tickets.

Everything is read from this workspace's own tables (owner-scoped). Live Outlook
conversations are added by the browser from /mail-insights, which reads only the
signed-in person's mailbox.
"""

import json

from fastapi import APIRouter, Depends

from auth.dependencies import get_current_user
from core.db import get_db
from services import billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing timeline'])
KINDS = ('request', 'quote', 'bill', 'payment', 'extra', 'credit', 'document', 'service', 'note', 'reminder', 'mail', 'ticket')


async def rows(db, sql, args):
    async with db.execute(sql, args) as cursor:
        return [dict(r) for r in await cursor.fetchall()]


def at(value):
    """Sortable ISO timestamp from a date or 'YYYY-MM-DD HH:MM:SS'."""
    v = (value or '').strip().replace(' ', 'T')
    return v if len(v) > 10 else (f'{v}T00:00:00' if len(v) == 10 else '')


def event(kind, when, title, detail='', amount=None, currency='', ref=None, status='', by=''):
    return {'kind': kind, 'at': at(when), 'title': title, 'detail': detail, 'amount': amount, 'currency': currency or '', 'ref': ref or {}, 'status': status, 'by': by}


async def timeline(db, owner, customer_id):
    out = []
    a = (owner, customer_id)
    for r in await rows(db, "SELECT l.*, w.name AS workload FROM billing_ledger l LEFT JOIN billing_workloads w ON w.id=l.workload_id WHERE l.owner_id=? AND l.customer_id=?", a):
        sub = r['workload'] or 'Bill'
        out.append(event('bill', r['created_at'], f"Bill {r['invoice_number'] or ''} · {sub}".replace('  ', ' '), f"For {r['period']}" + (f" · distributor {r['distributor']}" if r['distributor'] else '') + (' · to check' if r['status'] == 'needs_review' else ''),
                         r['customer_amount'] if r['customer_amount'] is not None else r['distributor_amount'], r['currency'], {'type': 'entry', 'id': r['id'], 'period': r['period']}, r['status']))
        if r['received_amount'] not in (None, ''):
            out.append(event('payment', r['received_on'] or r['updated_at'], f"Payment received · {sub}", f"Against bill {r['invoice_number'] or r['period']}" + (f" · {r['payment_status']}" if r['payment_status'] else ''),
                             r['received_amount'], r['currency'], {'type': 'entry', 'id': r['id'], 'period': r['period']}))
    charges = {r['id']: r for r in await rows(db, 'SELECT * FROM billing_extra_charges WHERE owner_id=? AND customer_id=?', a)}
    for r in charges.values():
        out.append(event('extra', r['invoice_date'] or r['created_at'], f"Extra charge · {r['charge_type']}" + (f" · {r['description']}" if r['description'] else ''),
                         f"Invoice {r['invoice_number'] or '—'} for {r['period']}" + (f" · due {r['due_date']}" if r['due_date'] else ''), r['amount'], r['currency'], {'type': 'extra', 'id': r['id']}))
    if charges:
        marks = ','.join('?' * len(charges))
        for p in await rows(db, f'SELECT * FROM billing_extra_payments WHERE owner_id=? AND charge_id IN ({marks})', (owner, *charges)):
            c = charges[p['charge_id']]
            out.append(event('payment', p['received_on'], f"Payment received · {c['charge_type']}", ' · '.join(x for x in (p['mode'], p['reference'] and f"ref {p['reference']}", p['note']) if x),
                             p['amount'], c['currency'], {'type': 'extra', 'id': c['id']}))
    for r in await rows(db, 'SELECT * FROM billing_credit_notes WHERE owner_id=? AND customer_id=?', a):
        out.append(event('credit', r['cn_date'] or r['created_at'], f"Credit note {r['cn_number'] or ''}".strip(), f"{r['reason']}" + (f" · {r['distributor']}" if r['distributor'] else ''), r['amount'], r['currency'], {'type': 'cn', 'id': r['id']}))
    for r in await rows(db, 'SELECT id,kind,period,filename,status,invoice_number,currency,net_amount,uploaded_by,created_at FROM billing_documents WHERE owner_id=? AND customer_id=?', a):
        out.append(event('document', r['created_at'], f"Uploaded {r['filename']}", f"{r['kind'].replace('_', ' ')} for {r['period'] or '—'}" + (f" · invoice {r['invoice_number']}" if r['invoice_number'] else ''), r['net_amount'], r['currency'], {'type': 'document', 'id': r['id']}, r['status']))
    services = await rows(db, 'SELECT * FROM billing_services WHERE owner_id=? AND customer_id=?', a)
    for r in services:
        ref = {'type': 'service', 'id': r['id']}
        out.append(event('service', r['po_date'] or r['created_at'], f"{'PO ' + r['po_number'] if r['po_number'] else 'Service'} · {r['name']}", r['description'] or (f"BOQ {r['boq_ref']}" if r['boq_ref'] else ''), r['monthly_cost'], r['currency'], ref, r['status']))
        if r['activated_on']:
            out.append(event('service', r['activated_on'], f"Service started · {r['name']}", '', None, '', ref))
        if r['stopped_on']:
            out.append(event('service', r['stopped_on'], f"Service stopped · {r['name']}", '', None, '', ref))
    if services:
        names = {s['id']: s['name'] for s in services}
        marks = ','.join('?' * len(names))
        for n in await rows(db, f'SELECT * FROM billing_service_notes WHERE owner_id=? AND service_id IN ({marks})', (owner, *names)):
            out.append(event('note', n['created_at'], f"Note · {names[n['service_id']]}", n['body'], ref={'type': 'service', 'id': n['service_id']}, by=n['author']))
    for r in await rows(db, 'SELECT * FROM billing_quotes WHERE owner_id=? AND customer_id=?', a):
        out.append(event('quote', r['quote_date'] or r['created_at'], f"Quotation {r['number'] or ''} · {r['title']}".replace('  ', ' '), f"Status {r['status']}" + (f" · valid until {r['valid_until']}" if r['valid_until'] else ''),
                         r['amount'], r['currency'], {'type': 'quote', 'id': r['id']}, r['status']))
    for r in await rows(db, 'SELECT id,sent_to,subject,total_due,status,error,created_at FROM billing_reminders WHERE owner_id=? AND customer_id=?', a):
        out.append(event('reminder', r['created_at'], f"Payment reminder {'sent' if r['status'] == 'sent' else r['status']}", f"To {r['sent_to']} · {r['subject']}", r['total_due'], 'INR', {'type': 'reminder', 'id': r['id']}, r['status']))
    for r in await rows(db, "SELECT id,kind,status,title,detail,filename,mail_subject,mail_from,mail_date,web_link,fields FROM billing_mail_items WHERE owner_id=? AND customer_id=? AND status NOT IN ('removed','skipped')", a):
        stored = (json.loads(r['fields'] or '{}').get('stored') or []) if r['fields'] else []
        main = next((i for i, f in enumerate(stored) if f.get('name') != 'message.eml'), -1)
        out.append(event('mail', r['mail_date'], r['mail_subject'] or r['title'], f"From {r['mail_from']}" + (f" · {r['filename']}" if r['filename'] else '') + f" · {r['detail']}", None, '',
                         {'type': 'mail_item', 'id': r['id'], 'url': r['web_link'], 'file': main, 'name': stored[main]['name'] if main >= 0 else '', 'kind': r['kind']}, r['status']))
    for r in await rows(db, 'SELECT ticket_id,subject,status,priority,requester,opened_at,resolved_at,url FROM billing_crm_tickets WHERE owner_id=? AND customer_id=?', a):
        ref = {'type': 'ticket', 'id': r['ticket_id'], 'url': r['url']}
        out.append(event('ticket', r['opened_at'], f"Ticket #{r['ticket_id']} opened · {r['subject']}", ' · '.join(x for x in (r['requester'], r['priority'] and f"{r['priority']} priority", r['status']) if x), ref=ref, status=r['status']))
        if r['resolved_at']:
            out.append(event('ticket', r['resolved_at'], f"Ticket #{r['ticket_id']} resolved · {r['subject']}", '', ref=ref, status='resolved'))
    for r in await rows(db, 'SELECT * FROM billing_action_notes WHERE owner_id=? AND customer_id=?', a):
        out.append(event('request', r['requested_at'] or r['created_at'], f"{r['action']}{' · ' + r['target'] if r['target'] else ''}", r['text'], None, '',
                         {'type': 'request', 'id': r['id'], 'source': r['source'], 'source_key': r['source_key'], 'label': r['source_label'], 'url': r['source_link']}, r['status'], r['requested_by']))
    out = [e for e in out if e['at']]
    out.sort(key=lambda e: e['at'], reverse=True)
    return out


@router.get('/customers/{customer_id}/timeline')
async def customer_timeline(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    items = await timeline(db, owner, customer_id)
    counts = {k: sum(e['kind'] == k for e in items) for k in KINDS}
    return {'items': items, 'counts': counts}


@router.get('/customers/{customer_id}/approval-trail')
async def approval_trail(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    """Quote → go-ahead (PO / approval mail) → deployed, per service, with documents and gaps."""
    from services.billing_trail import customer_trail
    return await customer_trail(db, user['account_id'], customer_id)
