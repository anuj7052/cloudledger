"""Approval trail: for each thing set up for a customer, what was quoted, who said go
ahead (PO, approval mail or file) and when it went live, with the documents.

Built from this workspace's own records: Services & POs (with their PO / BOQ /
approval files), quotations, and approval / PO mails found by the mail import.
A step with no PO and no written approval, or one deployed before its PO, is
flagged so it can be chased.
"""
import json

from services import billing_ledger as ledger


async def _rows(db, sql, args):
    async with db.execute(sql, args) as cursor:
        return [dict(r) for r in await cursor.fetchall()]


def _day(v):
    return (v or '')[:10]


def _money(v, cur):
    if v in (None, ''):
        return ''
    try:
        return f"{cur or 'INR'} {float(v):,.0f}"
    except ValueError:
        return str(v)


async def trail(db, owner, customer):
    a = (owner, customer)
    services = await _rows(db, 'SELECT s.*, w.name AS workload FROM billing_services s LEFT JOIN billing_workloads w ON w.owner_id=s.owner_id AND w.id=s.workload_id WHERE s.owner_id=? AND s.customer_id=?', a)
    files = await _rows(db, 'SELECT id,service_id,kind,filename,created_at FROM billing_service_files WHERE owner_id=? AND customer_id=? ORDER BY created_at', a)
    quotes = await _rows(db, "SELECT * FROM billing_quotes WHERE owner_id=? AND customer_id=? AND status<>'rejected'", a)
    mails = await _rows(db, "SELECT id,kind,status,mail_subject,mail_from,mail_date,web_link,fields,created FROM billing_mail_items WHERE owner_id=? AND customer_id=? AND kind IN ('approval','po','quote','boq') AND status IN ('review','approved','saved')", a)
    for m in mails:
        fields = json.loads(m.pop('fields') or '{}')
        created = json.loads(m.pop('created') or '[]')
        m['service_ids'] = {fields.get('service_id')} | {c['id'] for c in created if c.get('type') == 'service'}
        m['quote_ids'] = {c['id'] for c in created if c.get('type') == 'quote'}
    steps = []
    for s in services:
        own = [f for f in files if f['service_id'] == s['id']]
        linked = [q for q in quotes if q.get('service_id') == s['id']]
        mail = [m for m in mails if s['id'] in m['service_ids']]
        approvals = [m for m in mail if m['kind'] == 'approval']
        approval_files = [f for f in own if f['kind'] == 'approval']
        q = linked[0] if linked else None
        boq = next((f for f in own if f['kind'] == 'boq'), None)
        if q:
            quote = {'text': f"Quotation {q['number'] or ''} · {_money(q['amount'], q['currency'])}{' / month' if q['amount'] else ''}".replace('  ', ' ').strip(' ·'), 'date': _day(q['quote_date']), 'quote_id': q['id']}
        elif boq or s['boq_ref']:
            quote = {'text': f"BOQ {s['boq_ref'] or boq['filename']}" + (f" · {_money(s['monthly_cost'], s['currency'])} / month" if s['monthly_cost'] else ''), 'date': _day(boq['created_at']) if boq else ''}
        elif s['monthly_cost']:
            quote = {'text': f"{_money(s['monthly_cost'], s['currency'])} / month (no quotation on file)", 'date': ''}
        else:
            quote = None
        approval_bits = []
        go_ahead = ''
        if approvals:
            first = min(approvals, key=lambda m: m['mail_date'] or '9')
            go_ahead = _day(first['mail_date'])
            approval_bits.append(f"Approval mail from {first['mail_from']}, {go_ahead}: “{first['mail_subject']}”")
        if s['po_number']:
            approval_bits.append(f"PO {s['po_number']}" + (f" dated {_day(s['po_date'])}" if s['po_date'] else ''))
            go_ahead = go_ahead or _day(s['po_date'])
        if approval_files and not approvals:
            approval_bits.append(f"Approval document {approval_files[0]['filename']}")
            go_ahead = go_ahead or _day(approval_files[0]['created_at'])
        warns = []
        if not approval_bits:
            warns.append('No written approval or PO found')
        if s['activated_on'] and s['po_date'] and _day(s['po_date']) > _day(s['activated_on']):
            warns.append(f"Started {_day(s['activated_on'])}, before the PO date {_day(s['po_date'])}")
        if s['activated_on'] and go_ahead and not s['po_date'] and go_ahead > _day(s['activated_on']):
            warns.append(f"Started {_day(s['activated_on'])}, before the go-ahead")
        if not quote:
            warns.append('No quotation or BOQ on file')
        links = [{'type': 'service_file', 'id': f['id'], 'name': f['filename'], 'kind': f['kind']} for f in own]
        links += [{'type': 'mail', 'url': m['web_link'], 'name': f"{m['kind'].upper() if m['kind'] in ('po', 'boq') else m['kind'].title()} mail · {_day(m['mail_date'])}"} for m in mail if m['web_link']]
        links += [{'type': 'quote', 'id': x['id'], 'name': x['file_name']} for x in linked if x.get('file_path')]
        date = go_ahead or _day(s['activated_on']) or _day(s['created_at'])
        steps.append({'kind': 'service', 'service_id': s['id'], 'date': date, 'period': date[:7], 'title': s['name'], 'workload': s['workload'] or '',
                      'quote': quote, 'approval': '; '.join(approval_bits) or 'No written approval or PO found',
                      'deployed': ' · '.join(x for x in (f"Started {_day(s['activated_on'])}" if s['activated_on'] else 'Not started yet',
                                                          f"stopped {_day(s['stopped_on'])}" if s['stopped_on'] else '') if x),
                      'monthly': s['monthly_cost'], 'currency': s['currency'], 'status': s['status'], 'warn': warns, 'links': links})
    for q in quotes:
        if q.get('service_id'):
            continue
        mail = [m for m in mails if q['id'] in m['quote_ids']]
        waiting = q['status'] in ('draft', 'sent', 'received')
        steps.append({'kind': 'quote', 'quote_id': q['id'], 'date': _day(q['quote_date'] or q['created_at']), 'period': _day(q['quote_date'] or q['created_at'])[:7],
                      'title': q['title'], 'workload': '',
                      'quote': {'text': f"Quotation {q['number'] or ''} · {_money(q['amount'], q['currency'])}".replace('  ', ' ').strip(' ·'), 'date': _day(q['quote_date']), 'quote_id': q['id']},
                      'approval': 'Accepted — no PO made yet' if q['status'] == 'accepted' else 'Expired without a go-ahead' if q['status'] == 'expired' else 'Waiting for the customer’s go-ahead',
                      'deployed': 'Not set up yet', 'monthly': q['amount'], 'currency': q['currency'], 'status': q['status'],
                      'warn': ['Accepted but no PO / service yet'] if q['status'] == 'accepted' else (['Valid until ' + _day(q['valid_until'])] if waiting and q['valid_until'] else []),
                      'links': ([{'type': 'quote', 'id': q['id'], 'name': q['file_name']}] if q.get('file_path') else []) + [{'type': 'mail', 'url': m['web_link'], 'name': f"Quotation mail · {_day(m['mail_date'])}"} for m in mail if m['web_link']]})
    steps = [s for s in steps if s['date']]
    steps.sort(key=lambda s: s['date'])
    for n, s in enumerate(steps, 1):
        s['n'] = n
    return steps


async def customer_trail(db, owner, customer):
    await ledger.get_entity(db, owner, 'customer', customer)
    steps = await trail(db, owner, customer)
    return {'steps': steps, 'open': sum(1 for s in steps if s['warn'])}
