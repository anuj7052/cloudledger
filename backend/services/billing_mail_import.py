"""Automatic import of POs, BOQs, bills and approvals from Outlook mail.

Reads recent mail (with the signed-in user's token, or an app token for a
configured mailbox), and for each attachment that looks like a PO, BOQ or
invoice it:

1. works out the customer (sender / recipient domain, customer name, PO number),
   creating the customer when an outside company sends a PO or BOQ;
2. reads the file (embedded text or Azure OCR);
3. creates or updates the record: a PO / service with the file attached, a BOQ
   attached to its PO, or a bill marked "needs review";
4. writes a billing_mail_items row so it is never imported twice, and so the
   user can approve it, fix it in the normal screens, or undo it.

Approval mails that mention a known PO or BOQ number are saved to that PO as
an approval document. Nothing here is final: every change starts as "review".
"""
import asyncio
import json
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from services import billing_blob as blob, billing_invoices as invoices, billing_ledger as ledger, billing_po, workspace_config
from services.billing_links import sync_service_notes
from services.billing_mail import NOISE, PUBLIC_MAIL, TAGS
from services.billing_schema import DEFAULT_DISTRIBUTORS

GRAPH = "https://graph.microsoft.com/v1.0"
READABLE = {'.pdf', '.png', '.jpg', '.jpeg', '.xlsx', '.csv'}
MAX_FILE = 15 * 1024 * 1024
MAX_PER_RUN = 25
RUN_SECONDS = 150
ACTOR = 'mail-import'
GSTIN = re.compile(r'\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b')
BUYER_GSTIN = re.compile(r'(?:buyer|bill(?:ed)?\s*to|customer|ship\s*to|purchaser|client)[\s\S]{0,250}?(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])', re.I)


def buyer_gstin(text):
    """The customer's GSTIN only when it is labelled as the buyer's; a PO also carries the supplier's."""
    found = sorted(set(BUYER_GSTIN.findall(text or '')))
    return found[0] if len(found) == 1 else ''
KIND_WORDS = (  # letters-only edges, so PO_123.pdf and Invoice_7.pdf count
    ('invoice', re.compile(r'tax[\s_-]*invoice|(?<![a-z])invoice(?![a-z])|(?<![a-z])inv[\s_-]?\d', re.I)),
    ('boq', re.compile(r'(?<![a-z])BOQ(?![a-z])|bill[\s_-]*of[\s_-]*quantit', re.I)),
    ('quote', re.compile(r'quotation|(?<![a-z])quote(?![a-z])|(?<![a-z])QTN(?![a-z])|estimate|proposal|commercial[\s_-]*offer|pricing', re.I)),
    ('po', re.compile(r'purchase[\s_-]*order|(?<![a-z])P\.?O(?![a-z])(?!\.?\s*box)|work[\s_-]*order', re.I)),
)
LABELS = {'po': 'PO', 'boq': 'BOQ', 'invoice': 'Bill', 'approval': 'Approval', 'quote': 'Quotation', 'document': 'Document'}
# Any other file mailed to / from a known customer is kept as a document.
DOCUMENT_EXT = READABLE | {'.docx', '.doc', '.xls', '.pptx', '.txt', '.zip', '.msg', '.eml'}
# A customer matched this way is certain enough to file without asking.
SURE_MATCH = ('contact ', 'CRM contact ', 'mail domain ', 'reference ', 'your choice')
QUOTE_NO = re.compile(r'(?:quotation|quote|proposal|estimate|qtn|offer)\s*(?:number|no\.?|num|#|ref(?:erence)?|id)\s*[:#\-.]?\s*([A-Za-z0-9][A-Za-z0-9/\-_.]{1,40})', re.I)
VALID = re.compile(r'(?:valid\s*(?:till|until|upto|up\s*to|for)|validity)\s*[:\-]?\s*([0-9]{1,2}[\-/. ][A-Za-z0-9]{1,9}[\-/. ][0-9]{2,4}|[0-9]{4}-[0-9]{2}-[0-9]{2})', re.I)


# ---------------------------------------------------------------- Graph access

class GraphMail:
    """Read-only Outlook access. base is /me (delegated) or /users/{mailbox} (app)."""

    def __init__(self, token, mailbox=''):
        self.headers = {'Authorization': f'Bearer {token}'}
        self.base = f"{GRAPH}/users/{quote(mailbox, safe='@.')}" if mailbox else f'{GRAPH}/me'
        self.client = httpx.AsyncClient(timeout=40)

    async def close(self):
        await self.client.aclose()

    async def _get(self, url, params=None, raw=False):
        try:
            r = await self.client.get(url, params=params, headers=self.headers)
        except httpx.HTTPError:
            raise HTTPException(502, 'Outlook could not be reached. Retry.') from None
        if r.status_code in (401, 403):
            raise HTTPException(403, 'Outlook refused access. Connect Outlook again; your admin may need to approve mail access (Mail.Read) for this app.')
        if r.status_code == 429:
            raise HTTPException(429, 'Outlook is throttling requests. The import will continue next time.')
        if r.status_code == 404:
            raise HTTPException(404, 'That mail was not found.')
        if r.is_error:
            raise HTTPException(502, f'Outlook request failed (HTTP {r.status_code}).')
        return r.content if raw else r.json()

    async def mailbox(self):
        me = await self._get(self.base, {'$select': 'mail,userPrincipalName'})
        return (me.get('mail') or me.get('userPrincipalName') or '').lower()

    async def messages(self, since, attachments_only):
        flt = f'receivedDateTime ge {since}T00:00:00Z' + (' and hasAttachments eq true' if attachments_only else '')
        data = await self._get(f'{self.base}/messages', {'$filter': flt, '$orderby': 'receivedDateTime desc', '$top': '60',
                                                         '$select': 'id,subject,from,toRecipients,ccRecipients,receivedDateTime,bodyPreview,hasAttachments,webLink'})
        return data.get('value', [])

    async def attachments(self, message_id):
        data = await self._get(f'{self.base}/messages/{quote(message_id, safe="")}/attachments', {'$select': 'id,name,contentType,size,isInline'})
        return [a for a in data.get('value', []) if a.get('@odata.type', '#microsoft.graph.fileAttachment') == '#microsoft.graph.fileAttachment']

    async def attachment(self, message_id, attachment_id):
        return await self._get(f'{self.base}/messages/{quote(message_id, safe="")}/attachments/{quote(attachment_id, safe="")}/$value', raw=True)

    async def eml(self, message_id):
        return await self._get(f'{self.base}/messages/{quote(message_id, safe="")}/$value', raw=True)


async def app_token(tenant, client_id, secret):
    """Client-credentials token for background sync (needs Mail.Read application permission)."""
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token',
                              data={'grant_type': 'client_credentials', 'client_id': client_id, 'client_secret': secret, 'scope': 'https://graph.microsoft.com/.default'})
    if r.is_error:
        raise HTTPException(403, 'The app could not get a mail token. Check the app secret and the Mail.Read application permission.')
    return r.json()['access_token']


# ------------------------------------------------------------- classification

def domain_of(address):
    address = (address or '').lower().strip()
    return address.split('@', 1)[1] if '@' in address else ''


def addresses(message):
    out = [((message.get('from') or {}).get('emailAddress') or {})]
    for key in ('toRecipients', 'ccRecipients'):
        out += [(r.get('emailAddress') or {}) for r in message.get(key) or []]
    return [(a.get('address') or '').lower() for a in out if a.get('address')], [a.get('name') or '' for a in out]


def classify(filename, subject, text=''):
    """po / boq / invoice / None. The file name decides first, then the subject, then the text."""
    for source in (filename, subject, text[:3000]):
        for kind, rx in KIND_WORDS:
            if source and rx.search(source):
                return kind
    return None


def core_name(name):
    words = re.sub(r'[^A-Za-z0-9& ]+', ' ', NOISE.sub(' ', name or '')).split()
    return ' '.join(words).lower()


def match_customer(customers, services, message, text, internal):
    """(customer, how) for a mail, or (None, '')."""
    mails, names = addresses(message)
    outside = [d for d in {domain_of(a) for a in mails} if d and d != internal and d not in PUBLIC_MAIL]
    for c in customers:
        address = (c.get('contact_email') or '').lower()
        if address and address in mails:
            return c, f'contact {address}'
        hit = next((a for a in mails if a in c.get('crm_emails', ())), '')
        if hit:
            return c, f'CRM contact {hit}'
    for c in customers:
        own = {domain_of(c.get('contact_email'))} | set(c.get('crm_domains') or ())
        d = next((d for d in outside if d in own and d not in PUBLIC_MAIL), '')
        if d:
            return c, f'mail domain {d}'
    blob_text = f"{message.get('subject') or ''}\n{message.get('bodyPreview') or ''}\n{text[:20000]}"
    for s in services:
        for ref in (s.get('po_number'), s.get('boq_ref')):
            ref = (ref or '').strip()
            if len(ref) >= 4 and re.search(r'\d', ref) and re.search(r'(?<![A-Za-z0-9])' + re.escape(ref) + r'(?![A-Za-z0-9])', blob_text, re.I):
                return next((c for c in customers if c['id'] == s['customer_id']), None), f'reference {ref}'
    low = blob_text.lower() + ' ' + ' '.join(names).lower()
    best = None
    for c in customers:
        core = core_name(c.get('name'))
        if len(core) >= 4 and re.search(r'(?<![a-z0-9])' + re.escape(core) + r'(?![a-z0-9])', low):
            if not best or len(core) > len(core_name(best.get('name'))):
                best = c
    if best:
        return best, f"name “{best['name']}”"
    return None, ''


def new_customer_details(message, internal, fields, text):
    """Customer to create for a PO / BOQ from an outside company, or None."""
    sender = ((message.get('from') or {}).get('emailAddress') or {})
    address = (sender.get('address') or '').lower()
    domain = domain_of(address)
    if not domain or domain == internal or domain in PUBLIC_MAIL:
        return None
    own = internal.split('.')[0] if internal else ''
    name = ''
    for candidate in (fields.get('customer_name'), fields.get('vendor')):
        if candidate and (not own or own not in candidate.lower()) and len(candidate.strip()) >= 3:
            name = candidate.strip()[:150]
            break
    if not name:
        label = domain.split('.')[0]
        name = label.replace('-', ' ').title()
    return {'name': name, 'contact_email': address, 'company': name, 'gstin': buyer_gstin(text)}


def distributor_in(message, filename, known):
    mails, names = addresses(message)
    hay = ' '.join([filename or '', ' '.join(names), ' '.join(domain_of(a) for a in mails[:1])]).lower()
    return next((d for d in known if d and d.lower() in hay), '')


def period_from(text, mail_date):
    for label in (r'invoice\s*date', r'bill\s*date', r'\bdated', r'\bdate'):
        found = billing_po.parse_date(billing_po.first(label + r'\s*[:\-]?\s*' + billing_po.DATE, re.sub(r'[ \t]+', ' ', text or '')))
        if found:
            return found[:7]
    return (mail_date or date.today().isoformat())[:7]


def is_approval(message):
    text = f"{message.get('subject') or ''} {message.get('bodyPreview') or ''}"
    return bool(TAGS['approval'].search(text))


def safe_name(name):
    return re.sub(r'\s+', ' ', re.sub(r'[^A-Za-z0-9 ._()-]+', ' ', name or 'document')).strip()[:150] or 'document'


# ------------------------------------------------------------------ database

async def rows(db, sql, args):
    async with db.execute(sql, args) as cursor:
        return [dict(r) for r in await cursor.fetchall()]


async def load(db, owner):
    customers = await rows(db, "SELECT c.* FROM billing_customers c WHERE c.owner_id=? AND NOT EXISTS (SELECT 1 FROM billing_archives a WHERE a.owner_id=c.owner_id AND a.entity_type='customer' AND a.entity_id=c.id)", (owner,))
    contacts = await rows(db, 'SELECT customer_id, email, domain FROM billing_crm_contacts WHERE owner_id=?', (owner,))
    for c in customers:
        mine = [r for r in contacts if r['customer_id'] == c['id']]
        c['crm_emails'] = {r['email'] for r in mine}
        c['crm_domains'] = {r['domain'] for r in mine if r['domain']} | {d for d in (c.get('crm_domains') or '').split(',') if d}
    services = await rows(db, 'SELECT * FROM billing_services WHERE owner_id=?', (owner,))
    known = list(DEFAULT_DISTRIBUTORS) + [r['distributor'] for r in await rows(db, "SELECT DISTINCT distributor FROM billing_ledger WHERE owner_id=? AND distributor<>''", (owner,))]
    return customers, services, list(dict.fromkeys(known))


async def seen(db, owner, message_id, part_id):
    return bool(await ledger.one(db, 'SELECT id FROM billing_mail_items WHERE owner_id=? AND message_id=? AND part_id=?', (owner, message_id, part_id)))


async def record(db, owner, message, part_id, kind, status, customer_id, title, detail, filename='', fields=None, created=None):
    sender = ((message.get('from') or {}).get('emailAddress') or {})
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_mail_items(id,owner_id,message_id,part_id,kind,status,customer_id,title,detail,filename,mail_subject,mail_from,mail_date,web_link,fields,created) '
                     'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id,message_id,part_id) DO UPDATE SET kind=excluded.kind,status=excluded.status,customer_id=excluded.customer_id,'
                     'title=excluded.title,detail=excluded.detail,fields=excluded.fields,created=excluded.created',
                     (key, owner, message['id'], part_id, kind, status, customer_id or '', title[:300], detail[:2000], filename[:180], (message.get('subject') or '')[:300],
                      (sender.get('name') or sender.get('address') or '')[:200], (message.get('receivedDateTime') or '')[:10], (message.get('webLink') or '')[:1000],
                      json.dumps(fields or {}, default=str)[:20000], json.dumps(created or [])))
    return key


async def create_customer(db, owner, details, created):
    key = str(uuid.uuid4())
    note = 'Created automatically from mail. Check the name and details.'
    await db.execute('INSERT INTO billing_customers(id,owner_id,name,company,contact_email,notes,gstin,status) VALUES(?,?,?,?,?,?,?,?)',
                     (key, owner, details['name'], details.get('company', ''), details['contact_email'], note, details.get('gstin', ''), 'active'))
    await ledger.audit(db, owner, ACTOR, 'customer', key, 'create', {}, {**details, 'source': 'mail'})
    created.append({'type': 'customer', 'id': key})
    return {'id': key, **details}


async def enrich_customer(db, owner, customer, message, text, internal):
    """Fill empty contact email / GSTIN only; never overwrite what a person entered."""
    updates = {}
    if not customer.get('contact_email'):
        sender = (((message.get('from') or {}).get('emailAddress') or {}).get('address') or '').lower()
        if sender and domain_of(sender) not in (internal, '') and domain_of(sender) not in PUBLIC_MAIL:
            updates['contact_email'] = sender
    if not customer.get('gstin'):
        found = buyer_gstin(text)
        if found:
            updates['gstin'] = found
    if updates:
        await db.execute(f"UPDATE billing_customers SET {','.join(k + '=?' for k in updates)} WHERE owner_id=? AND id=?", (*updates.values(), owner, customer['id']))
        await ledger.audit(db, owner, ACTOR, 'customer', customer['id'], 'update', {k: customer.get(k) for k in updates}, {**updates, 'source': 'mail'})
        customer.update(updates)
    return updates


async def pick_workload(db, owner, customer_id, service, created):
    if service:
        return service['workload_id']
    works = await rows(db, "SELECT w.id,w.name FROM billing_workloads w WHERE w.owner_id=? AND w.customer_id=? AND NOT EXISTS (SELECT 1 FROM billing_archives a WHERE a.owner_id=w.owner_id AND a.entity_type='workload' AND a.entity_id=w.id) ORDER BY w.created_at", (owner, customer_id))
    if works:
        return works[0]['id']
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_workloads(id,owner_id,customer_id,name,notes) VALUES(?,?,?,?,?)', (key, owner, customer_id, 'Imported from mail', 'Created automatically from mail. Rename it to the real subscription.'))
    await ledger.audit(db, owner, ACTOR, 'workload', key, 'create', {}, {'name': 'Imported from mail', 'source': 'mail'})
    created.append({'type': 'workload', 'id': key})
    return key


def find_service(services, customer_id, fields, text):
    mine = [s for s in services if s['customer_id'] == customer_id]
    for ref_key in ('po_number', 'boq_ref'):
        ref = (fields.get(ref_key) or '').strip().lower()
        if ref:
            hit = next((s for s in mine if ref in ((s.get('po_number') or '').lower(), (s.get('boq_ref') or '').lower())), None)
            if hit:
                return hit
    for s in mine:
        for ref in (s.get('po_number'), s.get('boq_ref')):
            ref = (ref or '').strip()
            if len(ref) >= 4 and re.search(r'\d', ref) and re.search(r'(?<![A-Za-z0-9])' + re.escape(ref) + r'(?![A-Za-z0-9])', text or '', re.I):
                return s
    return None


async def attach(db, owner, service, kind, filename, content, created):
    extension = Path(filename).suffix.lower() or '.bin'
    existing = await ledger.one(db, 'SELECT id FROM billing_service_files WHERE owner_id=? AND service_id=? AND filename=? AND size=?', (owner, service['id'], filename, len(content)))
    if existing:
        return existing['id']
    key = str(uuid.uuid4())
    saved = await blob.upload(owner, service['customer_id'], 'services', f"service-{service['id']}", f'{key}-mail{extension}', content)
    await db.execute('INSERT INTO billing_service_files(id,owner_id,customer_id,service_id,kind,filename,item_id,size,uploaded_by) VALUES(?,?,?,?,?,?,?,?,?)',
                     (key, owner, service['customer_id'], service['id'], kind, filename, saved['id'], len(content), ACTOR))
    await ledger.audit(db, owner, ACTOR, 'service_file', key, 'create', {}, {'service_id': service['id'], 'kind': kind, 'filename': filename, 'source': 'mail'})
    created.append({'type': 'service_file', 'id': key})
    return key


async def note(db, owner, service_id, body, created):
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_service_notes(id,owner_id,service_id,body,author) VALUES(?,?,?,?,?)', (key, owner, service_id, body[:4000], 'Mail import'))
    created.append({'type': 'service_note', 'id': key})


def mail_line(message):
    sender = ((message.get('from') or {}).get('emailAddress') or {})
    return f"mail “{(message.get('subject') or '')[:120]}” from {sender.get('name') or sender.get('address') or 'unknown'} on {(message.get('receivedDateTime') or '')[:10]}"


# ------------------------------------------------------------ one document

async def read_document(kind, content, extension, filename='', ocr=None):
    """(text, fields) read from the file; never raises."""
    text = ''
    try:
        text = await asyncio.to_thread(invoices.read_text, content, extension)
    except Exception:
        text = ''
    fields = {}
    try:
        if kind in ('po', 'boq'):
            result = await asyncio.wait_for(billing_po.extract_po(content, extension, ocr), timeout=45)
            fields = dict(result.get('fields') or {})
        else:
            data, _ = await asyncio.wait_for(invoices.extract_invoice(content, extension, ocr), timeout=45)
            fields = dict(data.get('suggestions') or {})
            more, _ = billing_po.from_text(text)
            for k in ('total_amount', 'net_amount', 'currency'):
                if more.get(k) and not fields.get(k):
                    fields[k] = more[k]
    except Exception:
        pass
    if kind == 'quote':
        number = QUOTE_NO.search(text or '') or QUOTE_NO.search(filename or '')
        if number and re.search(r'\d', number[1]):
            fields['quote_number'] = number[1].rstrip('.-/')
        valid = billing_po.parse_date(VALID.search(text or '')[1]) if VALID.search(text or '') else None
        if valid:
            fields['valid_until'] = valid
    if kind == 'boq' and not fields.get('boq_ref'):
        stem = Path(filename).stem
        if stem:
            fields['boq_ref'] = stem[:120]
    return text, fields


async def apply(db, owner, message, kind, filename, content, text, fields, customer, how, state, created):
    """Create / update the record for one document. Returns (title, detail, fields), or None for a duplicate bill."""
    services = state['services']
    where = mail_line(message)
    if kind in ('po', 'boq'):
        service = find_service(services, customer['id'], fields, text)
        if service:
            await attach(db, owner, service, kind, filename, content, created)
            filled = {}
            for f in ('po_number', 'po_date', 'boq_ref', 'monthly_cost', 'activated_on'):
                if fields.get(f) and not service.get(f):
                    filled[f] = fields[f]
            if filled:
                before = dict(service)
                await db.execute(f"UPDATE billing_services SET {','.join(k + '=?' for k in filled)},updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=?", (*filled.values(), owner, service['id']))
                await ledger.audit(db, owner, ACTOR, 'service', service['id'], 'update', before, {**filled, 'source': 'mail'})
                service.update(filled)
                created.append({'type': 'service_fields', 'id': service['id'], 'fields': list(filled)})
            await note(db, owner, service['id'], f"{LABELS[kind]} {filename} saved from {where}.", created)
            detail = f"Attached to PO “{service['name']}”" + (f"; filled {', '.join(filled)}" if filled else '') + f' (matched by {how}).'
            return f"{LABELS[kind]} for {customer['name']}: {service['name']}", detail, {**fields, 'service_id': service['id']}
        workload_id = await pick_workload(db, owner, customer['id'], None, created)
        key = str(uuid.uuid4())
        name = (fields.get('name') or (f"Services under PO {fields['po_number']}" if fields.get('po_number') else '') or (message.get('subject') or filename))[:300]
        cost = fields.get('monthly_cost')
        values = {'workload_id': workload_id, 'name': name, 'po_number': (fields.get('po_number') or '')[:200], 'po_date': fields.get('po_date') or '',
                  'boq_ref': (fields.get('boq_ref') or '')[:300], 'activated_on': fields.get('activated_on') or '', 'stopped_on': '',
                  'monthly_cost': cost, 'currency': fields.get('currency') if re.fullmatch(r'[A-Z]{3}', fields.get('currency') or '') else 'INR',
                  'status': 'active' if kind == 'po' else 'planned', 'description': (fields.get('description') or '')[:4000]}
        cols = list(values)
        await db.execute(f"INSERT INTO billing_services(id,owner_id,customer_id,{','.join(cols)},created_by) VALUES(?,?,?,{','.join('?' for _ in cols)},?)", (key, owner, customer['id'], *values.values(), ACTOR))
        await ledger.audit(db, owner, ACTOR, 'service', key, 'create', {}, {**values, 'source': 'mail'})
        created.append({'type': 'service', 'id': key})
        service = await ledger.one(db, 'SELECT * FROM billing_services WHERE id=?', (key,))
        services.append(service)
        await attach(db, owner, service, kind, filename, content, created)
        await note(db, owner, key, f"Created automatically from {where}. Check every field.", created)
        try:
            await sync_service_notes(db, owner, service, {'user_id': ACTOR, 'email': 'Mail import', 'account_id': owner})
        except Exception:
            pass
        bits = [f"PO {values['po_number']}" if values['po_number'] else '', f"₹{cost}/month" if cost else '', f"dated {values['po_date']}" if values['po_date'] else '']
        detail = f"New {'PO' if kind == 'po' else 'planned service from BOQ'} “{name}”" + (f" ({', '.join(b for b in bits if b)})" if any(bits) else '') + f' (matched by {how}).'
        return f"{LABELS[kind]} for {customer['name']}: {name}", detail, {**fields, 'service_id': key}

    if kind == 'quote':
        number = (fields.get('quote_number') or '').strip()[:120]
        if number and await ledger.one(db, 'SELECT id FROM billing_quotes WHERE owner_id=? AND customer_id=? AND number=?', (owner, customer['id'], number)):
            return None
        amount = fields.get('net_amount') or fields.get('total_amount')
        sender = (((message.get('from') or {}).get('emailAddress') or {}).get('address') or '').lower()
        ours = state.get('internal') and domain_of(sender) == state['internal']
        stored = state.get('stored') or [{}]
        key = str(uuid.uuid4())
        row = {'customer_id': customer['id'], 'number': number, 'quote_date': (message.get('receivedDateTime') or '')[:10], 'valid_until': fields.get('valid_until') or '',
               'title': (re.sub(r'^(?:re|fw|fwd)\s*:\s*', '', message.get('subject') or '', flags=re.I) or Path(filename).stem)[:200], 'amount': amount,
               'currency': fields.get('currency') if re.fullmatch(r'[A-Z]{3}', fields.get('currency') or '') else 'INR', 'amount_basis': 'net' if fields.get('net_amount') else 'gross',
               'status': 'sent' if ours else 'received', 'notes': f'Imported from {where}.', 'file_name': filename[:180], 'file_path': stored[0].get('path', ''), 'source': 'mail'}
        await db.execute(f"INSERT INTO billing_quotes(id,owner_id,{','.join(row)},created_by) VALUES(?,?,{','.join('?' * len(row))},?)", (key, owner, *row.values(), ACTOR))
        await ledger.audit(db, owner, ACTOR, 'quote', key, 'create', {}, {**row, 'source': 'mail'})
        created.append({'type': 'quote', 'id': key})
        detail = f"Quotation {number or '(no number read)'}" + (f", {row['currency']} {amount}" if amount else ', amount not read') + f" ({'sent by you' if ours else 'received'}; matched by {how})."
        return f"Quotation for {customer['name']}: {row['title']}", detail, {**fields, 'quote_id': key}

    # Bill / invoice -> ledger entry marked "needs review".
    number = (fields.get('invoice_number') or '').strip()[:200]
    if number and await ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=? AND customer_id=? AND (invoice_number=? OR distributor_invoice=?)', (owner, customer['id'], number, number)):
        return None
    amount = fields.get('net_amount') or fields.get('total_amount')
    basis = 'net' if fields.get('net_amount') else ('gross' if amount else 'unspecified')
    distributor = distributor_in(message, filename, state['distributors'])
    service = find_service(services, customer['id'], fields, text)
    workload_id = await pick_workload(db, owner, customer['id'], service, created)
    period = period_from(text, (message.get('receivedDateTime') or '')[:10])
    currency = fields.get('currency') if re.fullmatch(r'[A-Z]{3}', fields.get('currency') or '') else 'INR'
    key = str(uuid.uuid4())
    entry = {'period': period, 'currency': currency, 'invoice_number': '' if distributor else number, 'customer_amount': None if distributor else amount,
             'distributor_amount': amount if distributor else None, 'usage_amount': None, 'payment_status': '', 'notes': f"Imported from {where}. File: {filename}.",
             'amount_basis': basis, 'status': 'needs_review'}
    await db.execute(f"INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,{','.join(entry)},distributor,distributor_invoice,updated_by) VALUES(?,?,?,?,{','.join('?' for _ in entry)},?,?,?)",
                     (key, owner, customer['id'], workload_id, *entry.values(), distributor, number if distributor else '', ACTOR))
    await ledger.audit(db, owner, ACTOR, 'entry', key, 'create', {}, {**entry, 'distributor': distributor, 'source': 'mail'})
    created.append({'type': 'entry', 'id': key})
    if service:
        await attach(db, owner, service, 'proof', filename, content, created)
    who = f"{distributor} bill" if distributor else 'Customer bill'
    detail = f"{who} {number or '(no number read)'} for {period}" + (f", amount {currency} {amount} ({basis})" if amount else ', amount not read') + f'. Marked “to check” (matched by {how}).'
    return f"{who} for {customer['name']} · {period}", detail, {**fields, 'entry_id': key, 'period': period, 'distributor': distributor}


# -------------------------------------------------------------------- runs

def _part(name):
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', name or 'file').strip('._')[:150] or 'file'


async def archive(owner, customer_id, graph, message, filename, content, state):
    """Keep the original mail (.eml) and the attachment in billing storage, under
    the customer (or "unassigned"). Returns [{name, path, size}]."""
    import hashlib
    folder = f"{(message.get('receivedDateTime') or '')[:10] or 'undated'}-{hashlib.sha1(message['id'].encode()).hexdigest()[:12]}"
    where = customer_id or 'unassigned'
    stored = []
    saved = await blob.upload(owner, where, 'mail', folder, _part(filename), content)
    stored.append({'name': filename, 'path': saved['id'], 'size': len(content), 'stored': saved.get('stored', '')})
    key = (message['id'], where)
    if key not in state.setdefault('eml_saved', {}):
        try:
            eml = await graph.eml(message['id'])
            saved_eml = await blob.upload(owner, where, 'mail', folder, 'message.eml', eml[:MAX_FILE])
            state['eml_saved'][key] = {'name': 'message.eml', 'path': saved_eml['id'], 'size': len(eml), 'stored': saved_eml.get('stored', '')}
        except HTTPException as err:
            if err.status_code in (403, 429):
                raise
            state['eml_saved'][key] = None
    if state['eml_saved'][key]:
        stored.append(state['eml_saved'][key])
    return stored


async def bill_document(db, owner, customer_id, fields, filename, content, path, created):
    """Show an imported bill under Bills & uploads (needs review), pointing at the archived file."""
    import hashlib
    kind = 'distributor' if fields.get('distributor') else 'customer'
    digest = hashlib.sha256(content).hexdigest()
    if await ledger.one(db, 'SELECT id FROM billing_documents WHERE owner_id=? AND customer_id=? AND kind=? AND sha256=?', (owner, customer_id, kind, digest)):
        return None
    key = str(uuid.uuid4())
    await db.execute('INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by,extraction,extraction_message,invoice_number,currency,net_amount) '
                     'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (key, owner, customer_id, kind, fields.get('period') or date.today().isoformat()[:7], filename[:180], digest, 'azure-blob', path, '', ACTOR,
                      json.dumps({'method': 'mail_import', 'suggestions': {k: fields.get(k) for k in ('invoice_number', 'net_amount', 'tax_amount', 'currency') if fields.get(k)}}),
                      'Imported from mail. Check the amounts.', (fields.get('invoice_number') or '')[:200], fields.get('currency') or '', fields.get('net_amount')))
    created.append({'type': 'document', 'id': key})
    return key


async def save_document(db, owner, graph, message, att, filename, internal, state, customer=None):
    """Keep any other file from / to a known customer in their storage, without review."""
    how = 'your choice'
    if customer is None:
        customer, how = match_customer(state['customers'], state['services'], message, '', internal)
    if customer is None or not how.startswith(SURE_MATCH):
        return None
    content = await graph.attachment(message['id'], att['id'])
    if not content or len(content) > MAX_FILE:
        return None
    stored = await archive(owner, customer['id'], graph, message, filename, content, state)
    await record(db, owner, message, att['id'], 'document', 'saved', customer['id'], f"Document for {customer['name']}: {filename}",
                 f"Saved in {customer['name']}'s storage (matched by {how}).", filename, {'stored': stored}, [])
    return 'saved'


async def process_attachment(db, owner, graph, message, att, internal, state, customer=None):
    """Import one attachment. Returns the item status written, or None if skipped."""
    filename = safe_name(att.get('name'))
    extension = Path(filename).suffix.lower()
    if att.get('isInline') or extension not in DOCUMENT_EXT or not (0 < int(att.get('size') or 0) <= MAX_FILE):
        return None
    if extension in ('.png', '.jpg', '.jpeg') and int(att.get('size') or 0) < 40_000:
        return None  # logos and signature images
    kind = classify(filename, message.get('subject') or '') if extension in READABLE else None
    if not kind:
        return await save_document(db, owner, graph, message, att, filename, internal, state, customer)
    content = await graph.attachment(message['id'], att['id'])
    if not content or len(content) > MAX_FILE:
        return None
    text, fields = await read_document(kind, content, extension, filename, state.get('ocr'))
    if kind == 'invoice' and not (fields.get('net_amount') or fields.get('total_amount')):
        # Nothing readable in the file: the mail itself often says "invoice amount INR 1,18,000".
        for k, v in invoices.amounts(f"{message.get('subject') or ''}\n{message.get('bodyPreview') or ''}").items():
            fields.setdefault(k, v)
    how = 'your choice'
    created = []
    if customer is None:
        customer, how = match_customer(state['customers'], state['services'], message, text, internal)
        if customer is None and kind in ('po', 'boq'):
            details = new_customer_details(message, internal, fields, text)
            if details:
                customer = await create_customer(db, owner, details, created)
                state['customers'].append(customer)
                how = 'new customer from sender'
    if customer is None:
        stored = await archive(owner, '', graph, message, filename, content, state)
        await record(db, owner, message, att['id'], kind, 'unmatched', '', f"{LABELS[kind]} {filename}: customer not found",
                     f"Could not tell which customer this {LABELS[kind]} belongs to. Choose the customer to import it.", filename, {'attachment_id': att['id'], 'stored': stored})
        return 'unmatched'
    stored = await archive(owner, customer['id'], graph, message, filename, content, state)
    state['stored'], state['internal'] = stored, internal
    await enrich_customer(db, owner, customer, message, text, internal)
    result = await apply(db, owner, message, kind, filename, content, text, fields, customer, how, state, created)
    if result is None:
        await record(db, owner, message, att['id'], kind, 'skipped', customer['id'], f'{LABELS[kind]} {filename}', 'Already recorded (same invoice number).', filename, {'stored': stored}, created)
        return 'skipped'
    title, detail, fields = result
    fields = {**fields, 'stored': stored}
    if kind == 'invoice':
        await bill_document(db, owner, customer['id'], fields, filename, content, stored[0]['path'], created)
    if any(c['type'] == 'customer' for c in created):
        detail = f"New customer “{customer['name']}” created. " + detail
    status = 'review'
    if state.get('auto_approve') and how.startswith(SURE_MATCH) and not any(c['type'] == 'customer' for c in created):
        entry = fields.get('entry_id')
        if kind != 'invoice' or (entry and (fields.get('net_amount') or fields.get('total_amount'))):
            if entry:
                await db.execute("UPDATE billing_ledger SET status='recorded',updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=? AND status='needs_review'", (owner, entry))
            status = 'approved'
            detail = detail.replace('Marked “to check”', 'Filed automatically') + ' Approved automatically.'
    await record(db, owner, message, att['id'], kind, status, customer['id'], title, detail, filename, fields, created)
    return status


async def process_approval(db, owner, graph, message, internal, state):
    text = f"{message.get('subject') or ''}\n{message.get('bodyPreview') or ''}"
    for s in state['services']:
        for ref in (s.get('po_number'), s.get('boq_ref')):
            ref = (ref or '').strip()
            if len(ref) >= 4 and re.search(r'\d', ref) and re.search(r'(?<![A-Za-z0-9])' + re.escape(ref) + r'(?![A-Za-z0-9])', text, re.I):
                content = await graph.eml(message['id'])
                subject = safe_name(message.get('subject') or 'approval')[:80]
                filename = f"{(message.get('receivedDateTime') or '')[:10]} {subject}.eml".strip()
                created = []
                await attach(db, owner, s, 'approval', filename, content[:MAX_FILE], created)
                await note(db, owner, s['id'], f'Approval saved from {mail_line(message)}.', created)
                customer = next((c for c in state['customers'] if c['id'] == s['customer_id']), {'name': ''})
                await record(db, owner, message, '', 'approval', 'review', s['customer_id'], f"Approval for {customer['name']}: {s['name']}",
                             f"Approval mail saved to PO “{s['name']}” (mentions {ref}).", filename, {'service_id': s['id']}, created)
                return 'review'
    return None


async def mail_requests(db, owner, message, internal, state):
    """A customer asking for a change ("please upgrade the VM") becomes a note on that customer."""
    from services.billing_actions import find, save
    sender = (((message.get('from') or {}).get('emailAddress') or {}).get('address') or '').lower()
    if not sender or (internal and domain_of(sender) == internal):
        return 0
    found = find(f"{message.get('subject') or ''}\n{message.get('bodyPreview') or ''}")
    if not found:
        return 0
    customer, how = match_customer(state['customers'], state['services'], message, '', internal)
    if customer is None or not how.startswith(SURE_MATCH):
        return 0
    who = ((message.get('from') or {}).get('emailAddress') or {}).get('name') or sender
    return await save(db, owner, customer['id'], 'mail', message['id'], found, f"Mail · {message.get('subject') or '(no subject)'}", message.get('webLink') or '', who, message.get('receivedDateTime') or '')


async def run(db, owner, graph, days=60, mailbox=''):
    """Import new mail since the last run (first run: the last `days` days)."""
    started = time.monotonic()
    sync = await ledger.one(db, 'SELECT * FROM billing_mail_sync WHERE owner_id=?', (owner,)) or {}
    mailbox = mailbox or sync.get('mailbox') or await graph.mailbox()
    internal = domain_of(mailbox)
    since = (date.today() - timedelta(days=max(1, min(int(days), 365)))).isoformat()
    if sync.get('last_run'):
        since = max(since, (datetime.fromisoformat(sync['last_run'][:10]) - timedelta(days=3)).date().isoformat())
    customers, services, distributors = await load(db, owner)
    state = {'customers': customers, 'services': services, 'distributors': distributors, 'ocr': await workspace_config.ocr(owner), 'auto_approve': bool(sync.get('auto_approve', 1))}
    counts = {'review': 0, 'approved': 0, 'saved': 0, 'unmatched': 0, 'skipped': 0, 'checked': 0}
    done = 0
    for message in await graph.messages(since, attachments_only=True):
        if done >= MAX_PER_RUN or time.monotonic() - started > RUN_SECONDS:
            break
        counts['checked'] += 1
        try:
            parts = await graph.attachments(message['id'])
        except HTTPException as err:
            if err.status_code in (403, 429):
                raise
            continue
        for att in parts:
            if await seen(db, owner, message['id'], att['id']):
                continue
            try:
                status = await process_attachment(db, owner, graph, message, att, internal, state)
            except HTTPException as err:
                if err.status_code in (403, 429):
                    raise
                status = None
            if status:
                counts[status] += 1
                done += 1
                await db.commit()
    for message in await graph.messages(since, attachments_only=False):
        if time.monotonic() - started > RUN_SECONDS:
            break
        counts['requests'] = counts.get('requests', 0) + await mail_requests(db, owner, message, internal, state)
        if not is_approval(message) or await seen(db, owner, message['id'], ''):
            continue
        try:
            status = await process_approval(db, owner, graph, message, internal, state)
        except HTTPException as err:
            if err.status_code in (403, 429):
                raise
            status = None
        if status:
            counts[status] += 1
            await db.commit()
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    await db.execute('INSERT INTO billing_mail_sync(owner_id,mailbox,last_run,last_result) VALUES(?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET mailbox=excluded.mailbox,last_run=excluded.last_run,last_result=excluded.last_result',
                     (owner, mailbox, now, json.dumps(counts)))
    await db.commit()
    return {'mailbox': mailbox, 'since': since, 'last_run': now, **counts}


async def assign(db, owner, graph, item, customer):
    """Import an 'unmatched' attachment for the customer the user picked."""
    internal = domain_of((await ledger.one(db, 'SELECT mailbox FROM billing_mail_sync WHERE owner_id=?', (owner,)) or {}).get('mailbox', ''))
    message = await graph._get(f"{graph.base}/messages/{quote(item['message_id'], safe='')}", {'$select': 'id,subject,from,toRecipients,ccRecipients,receivedDateTime,bodyPreview,webLink'})
    att = next((a for a in await graph.attachments(item['message_id']) if a['id'] == item['part_id']), None)
    if not att:
        raise HTTPException(404, 'That attachment is no longer in the mailbox.')
    customers, services, distributors = await load(db, owner)
    state = {'customers': customers, 'services': services, 'distributors': distributors, 'ocr': await workspace_config.ocr(owner)}
    await db.execute('DELETE FROM billing_mail_items WHERE owner_id=? AND id=?', (owner, item['id']))
    att = {**att, 'size': att.get('size') or 1}
    status = await process_attachment(db, owner, graph, message, {**att, 'isInline': False}, internal, state, customer=customer)
    await db.commit()
    if not status:
        raise HTTPException(422, 'This attachment could not be imported.')
    return status


FILE_AS = ('invoice', 'po', 'boq', 'quote', 'document')


async def file_as(db, owner, item, kind, customer):
    """File an imported attachment as the type the user chose (bill, PO, BOQ, quotation
    or plain document) for the given customer, from the copy kept in storage.
    Whatever the importer made before is taken back first. Returns the new status."""
    fields_before = json.loads(item.get('fields') or '{}')
    stored = fields_before.get('stored') or []
    file = next((f for f in stored if f.get('name') != 'message.eml' and f.get('path')), None)
    if not file:
        raise HTTPException(409, 'The saved copy of this file was not found, so it cannot be filed.')
    folder = file['path'].split('/')[1].removeprefix('customer-') if file['path'].count('/') >= 2 else ''
    content = await blob.download(owner, folder, file['path'])
    if item['status'] in ('review', 'approved'):
        # Keep the customer we are filing into, even if this import created it.
        keep = [c for c in json.loads(item.get('created') or '[]') if not (c.get('type') == 'customer' and c.get('id') == customer['id'])]
        await undo(db, owner, {**item, 'created': json.dumps(keep)})
    if folder != customer['id']:
        # Came in as "customer not found": move the copies into this customer's storage.
        moved = []
        for f in stored:
            old = f['path'].split('/')[1].removeprefix('customer-') if f['path'].count('/') >= 2 else ''
            data = content if f is file else await blob.download(owner, old, f['path'])
            saved = await blob.upload(owner, customer['id'], 'mail', f['path'].rsplit('/', 2)[-2] if f['path'].count('/') >= 3 else 'moved', f['path'].rsplit('/', 1)[-1], data)
            moved.append({**f, 'path': saved['id'], 'stored': saved.get('stored', '')})
            try:
                await blob.delete(owner, old, f['path'])
            except HTTPException:
                pass
        file = moved[stored.index(file)]
        stored = moved
    filename = file['name']
    message = {'id': item['message_id'], 'subject': item.get('mail_subject') or '', 'bodyPreview': '', 'webLink': item.get('web_link') or '',
               'receivedDateTime': item.get('mail_date') or '', 'from': {'emailAddress': {'name': item.get('mail_from') or '', 'address': ''}}}
    created = []
    if kind == 'document':
        title, detail, fields = f"Document for {customer['name']}: {filename}", f"Saved in {customer['name']}'s files (your choice).", {}
        status = 'saved'
    else:
        customers, services, distributors = await load(db, owner)
        mailbox = (await ledger.one(db, 'SELECT mailbox FROM billing_mail_sync WHERE owner_id=?', (owner,)) or {}).get('mailbox', '')
        state = {'customers': customers, 'services': services, 'distributors': distributors, 'stored': stored, 'internal': domain_of(mailbox)}
        text, fields = await read_document(kind, content, Path(filename).suffix.lower(), filename, await workspace_config.ocr(owner))
        if kind == 'invoice' and not (fields.get('net_amount') or fields.get('total_amount')):
            for k, v in invoices.amounts(item.get('mail_subject') or '').items():
                fields.setdefault(k, v)
        result = await apply(db, owner, message, kind, filename, content, text, fields, customer, 'your choice', state, created)
        if result is None:
            raise HTTPException(409, 'This is already recorded for that customer (same invoice or quotation number).')
        title, detail, fields = result
        if kind == 'invoice':
            await bill_document(db, owner, customer['id'], fields, filename, content, file['path'], created)
        if fields.get('entry_id'):
            await db.execute("UPDATE billing_ledger SET status='recorded',updated_at=CURRENT_TIMESTAMP WHERE owner_id=? AND id=? AND status='needs_review'", (owner, fields['entry_id']))
        detail = detail.replace('Marked “to check”', 'Filed')
        status = 'approved'
    await db.execute('UPDATE billing_mail_items SET kind=?,status=?,customer_id=?,title=?,detail=?,fields=?,created=? WHERE owner_id=? AND id=?',
                     (kind, status, customer['id'], title[:300], detail[:2000], json.dumps({**fields, 'stored': stored}, default=str)[:20000], json.dumps(created), owner, item['id']))
    for c in created:
        await ledger.audit(db, owner, ACTOR, c['type'] if c['type'] != 'service_fields' else 'service', c['id'], 'filed', {}, {'mail_item': item['id'], 'as': kind})
    return status


async def undo(db, owner, item):
    """Remove what the import created, newest first. Records a person has since
    edited are kept when deleting them would lose their work."""
    created = json.loads(item.get('created') or '[]')
    removed = []
    for c in reversed(created):
        kind, key = c['type'], c['id']
        if kind == 'service_file':
            row = await ledger.one(db, 'SELECT * FROM billing_service_files WHERE owner_id=? AND id=?', (owner, key))
            if row:
                await blob.delete(owner, row['customer_id'], row['item_id'])
                await db.execute('DELETE FROM billing_service_files WHERE owner_id=? AND id=?', (owner, key))
                removed.append(kind)
        elif kind == 'service_note':
            await db.execute('DELETE FROM billing_service_notes WHERE owner_id=? AND id=?', (owner, key))
        elif kind == 'service_fields':
            before = await ledger.one(db, "SELECT before_json FROM billing_changes WHERE owner_id=? AND entity_type='service' AND entity_id=? AND actor=? ORDER BY created_at DESC LIMIT 1", (owner, key, ACTOR))
            if before:
                old = json.loads(before['before_json'])
                fields = [f for f in c.get('fields', []) if f in old]
                if fields:
                    await db.execute(f"UPDATE billing_services SET {','.join(f + '=?' for f in fields)} WHERE owner_id=? AND id=?", (*[old[f] for f in fields], owner, key))
        elif kind == 'service':
            if await ledger.one(db, 'SELECT id FROM billing_service_files WHERE owner_id=? AND service_id=?', (owner, key)):
                continue  # someone attached more documents; keep the PO
            from services.billing_links import remove_service_notes
            await db.execute('DELETE FROM billing_service_notes WHERE owner_id=? AND service_id=?', (owner, key))
            await remove_service_notes(db, owner, key)
            await db.execute('DELETE FROM billing_services WHERE owner_id=? AND id=?', (owner, key))
            removed.append(kind)
        elif kind == 'quote':
            await db.execute("DELETE FROM billing_quotes WHERE owner_id=? AND id=? AND created_by=?", (owner, key, ACTOR))
            removed.append(kind)
        elif kind == 'entry':
            await db.execute('DELETE FROM billing_ledger WHERE owner_id=? AND id=?', (owner, key))
            removed.append(kind)
        elif kind == 'document':
            # Rejecting a mailed bill takes it out of Bills & uploads, also after it was approved.
            await db.execute("DELETE FROM billing_documents WHERE owner_id=? AND id=? AND (status='needs_review' OR uploaded_by=?)", (owner, key, ACTOR))
            removed.append(kind)
        elif kind == 'workload':
            if not await ledger.one(db, 'SELECT id FROM billing_ledger WHERE owner_id=? AND workload_id=? UNION SELECT id FROM billing_services WHERE owner_id=? AND workload_id=?', (owner, key, owner, key)):
                await db.execute('DELETE FROM billing_workloads WHERE owner_id=? AND id=?', (owner, key))
                removed.append(kind)
        elif kind == 'customer':
            if not await ledger.one(db, 'SELECT id FROM billing_workloads WHERE owner_id=? AND customer_id=?', (owner, key)):
                await db.execute('DELETE FROM billing_customers WHERE owner_id=? AND id=?', (owner, key))
                removed.append(kind)
        await ledger.audit(db, owner, ACTOR, kind if kind != 'service_fields' else 'service', key, 'undo', c, {'mail_item': item['id']})
    return removed


def eml_text(raw):
    """Subject and plain-text body of an archived .eml (for amounts written in the mail)."""
    import email
    from email import policy
    try:
        msg = email.message_from_bytes(raw, policy=policy.default)
        body = msg.get_body(preferencelist=('plain', 'html'))
        text = body.get_content() if body else ''
        if body is not None and body.get_content_type() == 'text/html':
            text = re.sub(r'<[^>]+>', ' ', text)
        return f"{msg.get('subject') or ''}\n{text[:20000]}"
    except Exception:
        return ''


async def reread(db, owner, item, ocr=None):
    """Read the amounts of an imported bill again from its archived file.

    Only bills still marked "to check" are changed; a bill someone has checked or
    edited keeps its values. Returns {'result': updated|unchanged|not_read|kept|no_file|not_bill, ...}."""
    fields = json.loads(item['fields'] or '{}')
    entry_id = fields.get('entry_id')
    if item['kind'] != 'invoice' or not entry_id:
        return {'result': 'not_bill'}
    stored = fields.get('stored') or []
    files = [f for f in stored if not f['path'].endswith('.eml')]
    if not files:
        return {'result': 'no_file'}
    entry = await ledger.one(db, 'SELECT * FROM billing_ledger WHERE owner_id=? AND id=?', (owner, entry_id))
    if not entry:
        return {'result': 'no_file'}
    if entry['status'] != 'needs_review':
        return {'result': 'kept'}

    def folder(path):
        return path.split('/')[1].removeprefix('customer-') if path.count('/') >= 2 else ''
    try:
        content = await blob.download(owner, folder(files[0]['path']), files[0]['path'])
    except HTTPException:
        return {'result': 'no_file'}
    filename = files[0]['name']
    _, found = await read_document('invoice', content, Path(filename).suffix.lower(), filename, ocr)
    if not (found.get('net_amount') or found.get('total_amount')):
        eml = next((f for f in stored if f['path'].endswith('.eml')), None)
        if eml:
            try:
                for k, v in invoices.amounts(eml_text(await blob.download(owner, folder(eml['path']), eml['path']))).items():
                    found.setdefault(k, v)
            except HTTPException:
                pass
    amount = found.get('net_amount') or found.get('total_amount')
    if not amount:
        return {'result': 'not_read'}
    basis = 'net' if found.get('net_amount') else 'gross'
    column = 'distributor_amount' if entry['distributor'] else 'customer_amount'
    currency = found.get('currency') if re.fullmatch(r'[A-Z]{3}', found.get('currency') or '') else entry['currency']
    number = (found.get('invoice_number') or '').strip()[:200]
    number_col = 'distributor_invoice' if entry['distributor'] else 'invoice_number'
    before = {column: entry[column], 'amount_basis': entry['amount_basis'], 'currency': entry['currency'], number_col: entry[number_col]}
    after = {column: amount, 'amount_basis': basis, 'currency': currency, number_col: entry[number_col] or number}
    same_amount = entry[column] not in (None, '') and Decimal(str(entry[column])) == Decimal(amount)
    if same_amount and all(after[k] == before[k] for k in after if k != column):
        return {'result': 'unchanged', 'amount': amount, 'basis': basis}
    await db.execute(f"UPDATE billing_ledger SET {column}=?,amount_basis=?,currency=?,{number_col}=?,updated_by=?,updated_at=CURRENT_TIMESTAMP,revision=revision+1 WHERE owner_id=? AND id=? AND status='needs_review'",
                     (amount, basis, currency, after[number_col], ACTOR, owner, entry_id))
    await ledger.audit(db, owner, ACTOR, 'entry', entry_id, 'update', before, {**after, 'source': 'mail re-read'})
    docs = [c['id'] for c in json.loads(item['created'] or '[]') if c.get('type') == 'document']
    for doc in docs:
        await db.execute("UPDATE billing_documents SET net_amount=?,tax_amount=?,currency=?,invoice_number=CASE WHEN invoice_number='' THEN ? ELSE invoice_number END WHERE owner_id=? AND id=? AND status<>'confirmed'",
                         (found.get('net_amount') or amount, found.get('tax_amount'), currency, number, owner, doc))
    who = f"{entry['distributor']} bill" if entry['distributor'] else 'Customer bill'
    detail = f"{who} {after[number_col] or '(no number read)'} for {entry['period']}, amount {currency} {amount} ({basis}). Amounts read again. Marked “to check”."
    new_fields = {**fields, **{k: v for k, v in found.items() if k in ('net_amount', 'tax_amount', 'total_amount', 'currency', 'invoice_number')}}
    await db.execute('UPDATE billing_mail_items SET detail=?,fields=? WHERE owner_id=? AND id=?', (detail[:2000], json.dumps(new_fields, default=str)[:20000], owner, item['id']))
    return {'result': 'updated', 'amount': amount, 'basis': basis, 'before': entry[column]}
