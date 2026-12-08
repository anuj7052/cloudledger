"""Outlook mail insights for a customer, read with the signed-in user's own token.

Searches the user's mailbox for the customer's name, email domain and PO / BOQ
numbers, tags each message (BOQ, PO, approval, increase, reduction, invoice),
and lines the messages up against month-to-month bill changes to suggest notes
such as "Oct 2026 bill up 18%: mail on 3 Oct says 2 VMs were added". Nothing
is stored here; the user chooses which suggestions become notes or attachments.
"""
import asyncio
import re
from datetime import date, datetime
from urllib.parse import quote

import httpx
from fastapi import HTTPException

GRAPH = "https://graph.microsoft.com/v1.0"
PUBLIC_MAIL = {'gmail.com', 'yahoo.com', 'outlook.com', 'hotmail.com', 'live.com', 'rediffmail.com', 'icloud.com', 'yahoo.co.in'}
NOISE = re.compile(r'\b(pvt|private|ltd|limited|llp|inc|corp|corporation|company|co|the|india|technologies|technology|solutions|services|systems|group)\b\.?', re.I)
TAGS = {
    'boq': re.compile(r'\bBOQ\b|bill of quantit|pricing calculator|\bestimate\b|\bquotation\b|\bproposal\b', re.I),
    'po': re.compile(r'\bP\.?O\.?\b(?!\s*box)|purchase order', re.I),
    'approval': re.compile(r'approv|go[\s-]?ahead|please proceed|confirmed|sign[\s-]?off|\bagreed\b|\bapproved\b', re.I),
    'increase': re.compile(r'increas|spike|higher|additional|\badded\b|\badd\b|scale[\s-]?up|upgrad|new (?:vm|server|service|subscription|resource)|extra|provision', re.I),
    'reduction': re.compile(r'decreas|reduc|\bstop(?:ped)?\b|dealloc|shut ?down|decommission|delet|remov|downgrad|scale[\s-]?down', re.I),
    'invoice': re.compile(r'invoice|\bbill(?:ing)?\b|payment|remittance|\bTDS\b|outstanding|credit note', re.I),
}
LABEL = {'boq': 'BOQ', 'po': 'PO', 'approval': 'Approval', 'increase': 'Increase', 'reduction': 'Reduction', 'invoice': 'Invoice / payment'}
MONEY = re.compile(r'(?:INR|Rs\.?|₹)\s*([0-9][0-9,]*(?:\.\d{1,2})?)', re.I)


def search_terms(customer, services):
    terms = []
    core = NOISE.sub(' ', customer.get('name') or '')
    core = re.sub(r'[^A-Za-z0-9& ]+', ' ', core).split()
    if core:
        terms.append(' '.join(core[:2]))
    email = (customer.get('contact_email') or '').lower()
    domain = email.split('@', 1)[1] if '@' in email else ''
    if domain and domain not in PUBLIC_MAIL:
        terms.append(domain)
    for d in (customer.get('crm_domains') or '').split(','):
        d = d.strip().lower()
        if d and d not in PUBLIC_MAIL and d not in terms:
            terms.append(d)
    for s in services:
        for ref in (s.get('po_number'), s.get('boq_ref')):
            ref = (ref or '').strip()
            if len(ref) >= 4 and re.search(r'\d', ref) and ref not in terms:
                terms.append(ref)
    return terms[:6]


def tag(message):
    text = f"{message.get('subject') or ''} {message.get('bodyPreview') or ''}"
    return [k for k, rx in TAGS.items() if rx.search(text)]


def shape(m):
    sender = ((m.get('from') or {}).get('emailAddress') or {})
    text = f"{m.get('subject') or ''} {m.get('bodyPreview') or ''}"
    return {
        'id': m.get('id'), 'subject': (m.get('subject') or '(no subject)')[:300], 'from': sender.get('name') or sender.get('address') or '',
        'from_address': sender.get('address') or '', 'date': (m.get('receivedDateTime') or '')[:10], 'preview': (m.get('bodyPreview') or '')[:400],
        'has_attachments': bool(m.get('hasAttachments')), 'web_link': m.get('webLink') or '', 'tags': tag(m),
        'amounts': [a.replace(',', '') for a in MONEY.findall(text)][:3],
    }


async def fetch(token, terms, since):
    headers = {'Authorization': f'Bearer {token}'}
    select = 'id,subject,from,receivedDateTime,bodyPreview,hasAttachments,webLink'
    async with httpx.AsyncClient(timeout=30) as client:
        async def one(term):
            q = term.replace('"', '')
            try:
                r = await client.get(f'{GRAPH}/me/messages', params={'$search': f'"{q}"', '$top': '40', '$select': select}, headers=headers)
            except httpx.HTTPError:
                raise HTTPException(502, 'Outlook could not be reached. Retry.') from None
            if r.status_code in (401, 403):
                raise HTTPException(403, 'Outlook refused access. Connect Outlook again; your admin may need to approve mail access (Mail.Read) for this app.')
            if r.status_code == 429:
                raise HTTPException(429, 'Outlook is throttling requests. Wait a minute and retry.')
            if r.is_error:
                raise HTTPException(502, f'Outlook search failed (HTTP {r.status_code}).')
            return r.json().get('value', [])
        results = await asyncio.gather(*(one(t) for t in terms))
    seen, out = set(), []
    for batch, term in zip(results, terms):
        for m in batch:
            if m.get('id') in seen or (m.get('receivedDateTime') or '')[:10] < since:
                continue
            seen.add(m.get('id'))
            item = shape(m)
            item['matched'] = term
            out.append(item)
    out.sort(key=lambda m: m['date'], reverse=True)
    return out[:80]


def month_changes(entries):
    """Month-over-month billed change (recorded, non-archived bills)."""
    totals = {}
    for e in entries:
        if e.get('archived') or e.get('workload_archived') or e.get('status') == 'needs_review' or e.get('customer_amount') in (None, ''):
            continue
        totals[e['period']] = totals.get(e['period'], 0.0) + float(e['customer_amount'])
    months = sorted(totals)
    changes = []
    for prev, cur in zip(months, months[1:]):
        a, b = totals[prev], totals[cur]
        if a > 0 and abs(b - a) >= max(0.1 * a, 1000):
            changes.append({'period': cur, 'previous': prev, 'before': round(a, 2), 'after': round(b, 2), 'pct': round((b - a) / a * 100, 1)})
    return changes


def inr(value):
    """Indian digit grouping: 1,20,000."""
    n = f'{abs(round(float(value))):d}'
    head, tail = n[:-3], n[-3:]
    while len(head) > 2:
        tail = f'{head[-2:]},{tail}'
        head = head[:-2]
    return ('-' if float(value) < 0 else '') + (f'{head},{tail}' if head else tail)


def _month_name(period):
    return date(int(period[:4]), int(period[5:7]), 1).strftime('%b %Y')


def _day(d):
    try:
        return datetime.strptime(d, '%Y-%m-%d').strftime('%d %b %Y').lstrip('0')
    except ValueError:
        return d


def suggestions(messages, changes):
    out = []
    for c in changes:
        up = c['pct'] > 0
        start = f"{c['previous']}-01"
        end = f"{c['period']}-31"
        wanted = ('increase', 'boq', 'approval', 'po') if up else ('reduction', 'approval')
        related = [m for m in messages if start <= m['date'] <= end and any(t in m['tags'] for t in wanted)]
        head = f"{_month_name(c['period'])} bill {'up' if up else 'down'} {abs(c['pct'])}% (₹{inr(c['before'])} → ₹{inr(c['after'])})"
        if related:
            m = related[0]
            out.append({'kind': 'increase' if up else 'reduction', 'period': c['period'], 'date': m['date'], 'message_id': m['id'],
                        'title': head, 'text': f"{head}. Likely reason: mail on {_day(m['date'])} from {m['from']} — “{m['subject']}”.", 'evidence': len(related)})
        else:
            out.append({'kind': 'increase' if up else 'reduction', 'period': c['period'], 'date': '', 'message_id': '',
                        'title': head, 'text': f"{head}. No related mail found between {_month_name(c['previous'])} and {_month_name(c['period'])}; add the reason by hand.", 'evidence': 0})
    for kind, verb in (('boq', 'BOQ shared'), ('po', 'PO shared'), ('approval', 'Approval given')):
        for m in [m for m in messages if kind in m['tags']][:4]:
            out.append({'kind': kind, 'period': m['date'][:7], 'date': m['date'], 'message_id': m['id'], 'title': f"{verb} on {_day(m['date'])}",
                        'text': f"{verb} on {_day(m['date'])} by {m['from']}: “{m['subject']}”" + (f" (mentions ₹{inr(m['amounts'][0])})" if m['amounts'] else '') + '.', 'evidence': 1})
    return out


async def insights(token, customer, services, entries, since):
    if not token:
        raise HTTPException(403, 'Connect Outlook to read related mail.')
    terms = search_terms(customer, services)
    if not terms:
        raise HTTPException(422, "Add the customer's name or contact email to search mail.")
    messages = await fetch(token, terms, since)
    changes = month_changes(entries)
    return {'terms': terms, 'messages': messages, 'changes': changes, 'suggestions': suggestions(messages, changes),
            'counts': {k: sum(k in m['tags'] for m in messages) for k in TAGS}, 'labels': LABEL}


async def message_file(token, message_id):
    """The original mail as an .eml file, for attaching to a PO as approval."""
    if not token:
        raise HTTPException(403, 'Connect Outlook to attach mail.')
    if not re.fullmatch(r'[A-Za-z0-9_\-=+/]{10,400}', message_id or ''):
        raise HTTPException(422, 'Invalid message.')
    headers = {'Authorization': f'Bearer {token}'}
    async with httpx.AsyncClient(timeout=60) as client:
        try:
            meta = await client.get(f'{GRAPH}/me/messages/{quote(message_id, safe="")}', params={'$select': 'subject,receivedDateTime'}, headers=headers)
            raw = await client.get(f'{GRAPH}/me/messages/{quote(message_id, safe="")}/$value', headers=headers)
        except httpx.HTTPError:
            raise HTTPException(502, 'Outlook could not be reached. Retry.') from None
    if meta.status_code in (401, 403) or raw.status_code in (401, 403):
        raise HTTPException(403, 'Outlook refused access to this mail.')
    if meta.is_error or raw.is_error:
        raise HTTPException(404, 'That mail was not found.')
    subject = re.sub(r'\s+', ' ', re.sub(r'[^A-Za-z0-9 ._-]+', ' ', meta.json().get('subject') or 'mail')).strip()[:80] or 'mail'
    return f"{(meta.json().get('receivedDateTime') or '')[:10]} {subject}.eml".strip(), raw.content
