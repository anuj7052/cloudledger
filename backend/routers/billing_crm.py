"""CRM (Freshsales + Freshdesk) for Azure Billing customers only.

Data is kept as a snapshot per customer in billing storage (Blob, or the app
disk as fallback) and brought up to date incrementally; screens read the
snapshot instead of calling the CRM every time.
"""
import asyncio
import json
import logging
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Literal

import aiosqlite

from core.db import open_db as db_open
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.config import settings
from core.db import get_db
from services import billing_crm as crm, billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing CRM'])
log = logging.getLogger('app')
FILLABLE = tuple(crm.FIELD_SOURCES)


class LinkInput(BaseModel):
    account_id: str = Field(pattern=r'^\d{1,20}$')


class ApplyInput(BaseModel):
    fields: list[str] = Field(default_factory=list, max_length=len(FILLABLE))


class MessageInput(BaseModel):
    body: str = Field(min_length=1, max_length=10000, pattern=r'\S')
    private: bool = True


class TicketUpdate(BaseModel):
    status: Literal[2, 3, 4, 5] | None = None
    priority: Literal[1, 2, 3, 4] | None = None


class TicketCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
    subject: str = Field(min_length=1, max_length=255, pattern=r'\S')
    description: str = Field(min_length=1, max_length=10000, pattern=r'\S')
    priority: Literal[1, 2, 3, 4] = 2
    status: Literal[2, 3, 4, 5] = 2


async def save_contacts(db, owner, customer_id, data):
    await db.execute('DELETE FROM billing_crm_contacts WHERE owner_id=? AND customer_id=?', (owner, customer_id))
    for c in data['contacts']:
        for email in c['emails']:
            await db.execute('INSERT INTO billing_crm_contacts(owner_id,customer_id,email,name,domain) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING',
                             (owner, customer_id, email[:254], c['name'][:200], crm.domain_of(email)))
    await db.execute('UPDATE billing_customers SET crm_name=?, crm_domains=? WHERE owner_id=? AND id=?', (data['account']['name'][:200], ','.join(data['domains'])[:1000], owner, customer_id))
    await index_tickets(db, owner, customer_id, data)


TICKET_COLUMNS = ('subject', 'status', 'status_code', 'priority', 'priority_code', 'type', 'requester', 'opened_at', 'resolved_at', 'first_response_at', 'updated_at', 'url',
                  'agent', 'tags', 'company')


def _ticket_values(owner, customer_id, t, stamp):
    row = {**t, 'opened_at': t.get('opened_at') or t.get('created_at') or '', 'tags': json.dumps([str(x)[:80] for x in (t.get('tags') or [])][:20])}
    return (owner, customer_id, int(t['id']), *[row.get(c) if c.endswith('_code') else str(row.get(c) or '')[:2000] for c in TICKET_COLUMNS], stamp)


# Insert or replace one ticket, in SQL both SQLite and Postgres accept.
TICKET_UPSERT = f"INSERT INTO billing_crm_tickets(owner_id,customer_id,ticket_id,{','.join(TICKET_COLUMNS)},synced_at) VALUES"
TICKET_ON_CONFLICT = ("ON CONFLICT(owner_id,customer_id,ticket_id) DO UPDATE SET "
                      + ','.join(f'{c}=excluded.{c}' for c in (*TICKET_COLUMNS, 'synced_at')))


def tags_of(row):
    try:
        return [x for x in json.loads(row.get('tags') or '[]') if isinstance(x, str) and x.strip()]
    except (TypeError, ValueError):
        return []


async def index_tickets(db, owner, customer_id, data):
    """Copy the snapshot's tickets into billing_crm_tickets (only when the snapshot changed)."""
    stamp = data.get('tickets_synced_at') or data.get('synced_at') or ''
    async with db.execute('SELECT synced_at FROM billing_crm_tickets WHERE owner_id=? AND customer_id=? LIMIT 1', (owner, customer_id)) as cursor:
        row = await cursor.fetchone()
    if row and row[0] == stamp and stamp:
        return
    await db.execute('DELETE FROM billing_crm_tickets WHERE owner_id=? AND customer_id=?', (owner, customer_id))
    marks = ','.join('?' * (len(TICKET_COLUMNS) + 4))
    await db.executemany(f"{TICKET_UPSERT}({marks}) {TICKET_ON_CONFLICT}",
                         [_ticket_values(owner, customer_id, t, stamp) for t in data.get('tickets') or []])
    for t in data.get('tickets') or []:
        await ticket_requests(db, owner, customer_id, t, t.get('subject') or '')


async def ticket_requests(db, owner, customer_id, t, text):
    """Requests in a ticket ("please resize the VM") become notes on the customer."""
    from services.billing_actions import find, save
    found = find(text)
    if found:
        await save(db, owner, customer_id, 'ticket', t['id'], found, f"Ticket #{t['id']} · {t.get('subject') or ''}", t.get('url') or '',
                   t.get('requester') or '', t.get('opened_at') or t.get('created_at') or '')


async def fill(db, owner, user, customer, data, fields, only_empty):
    updates = {}
    for field, change in crm.proposed(customer, data).items():
        if field in fields and (not only_empty or not (customer.get(field) or '').strip()):
            updates[field] = change['crm']
    if updates:
        await db.execute(f"UPDATE billing_customers SET {','.join(f + '=?' for f in updates)} WHERE owner_id=? AND id=?", (*updates.values(), owner, customer['id']))
        await ledger.audit(db, owner, user['user_id'], 'customer', customer['id'], 'update', {f: customer.get(f) for f in updates}, {**updates, 'source': 'crm'})
    return updates


@router.get('/crm/status')
async def status(user=Depends(get_current_user)):
    c = await crm.creds(user['account_id'])
    return {'freshsales': c.fs_ok, 'freshdesk': c.fd_ok, 'message': c.fs_message, 'freshdesk_message': c.fd_message, 'shared': c.shared}


@router.get('/customers/{customer_id}/crm')
async def customer_crm(customer_id: str, refresh: bool = False, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    c = await crm.creds(owner)
    if not c.fs_ok:
        return {'configured': False, 'message': c.fs_message}
    if not customer.get('crm_account_id'):
        fs = crm.Freshsales(c)
        try:
            return {'configured': True, 'linked': False, 'candidates': await crm.candidates(fs, customer)}
        finally:
            await fs.close()
    data = await crm.profile(owner, customer, refresh)
    await save_contacts(db, owner, customer_id, data)
    await db.commit()
    return {'configured': True, 'linked': True, **data, 'proposed': crm.proposed(customer, data)}


@router.get('/crm/search')
async def search(q: str, user=Depends(require_workspace_admin)):
    fs = crm.Freshsales(await crm.creds(user['account_id']))
    try:
        return {'items': await fs.search_accounts(q[:100])}
    finally:
        await fs.close()


async def link_account(db, owner, user, customer, account_id):
    before = {'crm_account_id': customer.get('crm_account_id') or ''}
    customer = {**customer, 'crm_account_id': account_id}
    data = await crm.sync(owner, customer, full=True)
    await db.execute('UPDATE billing_customers SET crm_account_id=? WHERE owner_id=? AND id=?', (account_id, owner, customer['id']))
    await save_contacts(db, owner, customer['id'], data)
    filled = await fill(db, owner, user, customer, data, FILLABLE, only_empty=True)
    await ledger.audit(db, owner, user['user_id'], 'customer', customer['id'], 'crm_link', before, {'crm_account_id': account_id, 'crm_name': data['account']['name']})
    return data, filled


@router.post('/customers/{customer_id}/crm/link')
async def link(customer_id: str, body: LinkInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    data, filled = await link_account(db, owner, user, customer, body.account_id)
    await db.commit()
    return {'linked': True, 'account': data['account'], 'filled': filled}


@router.delete('/customers/{customer_id}/crm/link')
async def unlink(customer_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    await db.execute("UPDATE billing_customers SET crm_account_id='', crm_name='', crm_domains='' WHERE owner_id=? AND id=?", (owner, customer_id))
    await db.execute('DELETE FROM billing_crm_contacts WHERE owner_id=? AND customer_id=?', (owner, customer_id))
    await ledger.audit(db, owner, user['user_id'], 'customer', customer_id, 'crm_unlink', {'crm_account_id': customer.get('crm_account_id')}, {})
    await db.commit()
    return {'linked': False}


@router.post('/customers/{customer_id}/crm/apply')
async def apply(customer_id: str, body: ApplyInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    if not customer.get('crm_account_id'):
        raise HTTPException(409, 'Link this customer to a Freshsales account first.')
    fields = [f for f in body.fields if f in FILLABLE]
    data = await crm.profile(owner, customer)
    updated = await fill(db, owner, user, customer, data, fields, only_empty=False)
    await db.commit()
    return {'updated': updated}


@router.post('/crm/link-all')
async def link_all(user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Link unlinked billing customers whose Freshsales account is a clear match (domain or exact name)."""
    owner = user['account_id']
    async with db.execute("SELECT * FROM billing_customers WHERE owner_id=? AND crm_account_id='' ORDER BY name", (owner,)) as cursor:
        todo = [dict(r) for r in await cursor.fetchall()]
    linked, unsure = [], []
    fs = crm.Freshsales(await crm.creds(owner))
    try:
        for customer in todo[:40]:
            found = await crm.candidates(fs, customer)
            sure = [c for c in found if c['score'] >= 95]
            if len(sure) == 1:
                await link_account(db, owner, user, customer, sure[0]['id'])
                await db.commit()
                linked.append({'customer': customer['name'], 'account': sure[0]['name']})
            else:
                unsure.append(customer['name'])
    finally:
        await fs.close()
    return {'linked': linked, 'needs_choice': unsure, 'remaining': max(0, len(todo) - 40)}


# ------------------------------------------------------------------ tickets

async def linked_snapshot(db, owner, customer_id):
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    if not customer.get('crm_account_id'):
        raise HTTPException(409, 'Link this customer to its Freshsales account first.')
    return customer, await crm.profile(owner, customer)


async def own_ticket(db, owner, customer_id, ticket_id):
    """The ticket must be in this workspace's ticket list, under this customer or
    (UNLINKED) under no customer. The saved list decides, so a ticket still opens when
    the customer's CRM snapshot cannot be read."""
    unlinked = customer_id == UNLINKED
    async with db.execute('SELECT * FROM billing_crm_tickets WHERE owner_id=? AND customer_id=? AND ticket_id=?',
                          (owner, '' if unlinked else customer_id, int(ticket_id))) as cursor:
        row = await cursor.fetchone()
    known = [{**dict(row), 'id': row['ticket_id'], 'tags': tags_of(dict(row))}] if row else []
    if unlinked:
        if not row:
            raise HTTPException(404, 'That ticket is not in this workspace\'s ticket list. Sync the tickets and try again.')
        return {'id': '', 'name': UNLINKED_NAME}, {'tickets': known, 'unlinked': True}
    if row:
        customer = await ledger.get_entity(db, owner, 'customer', customer_id)
        snap = await crm.read_snapshot(owner, customer_id)
        if not snap:
            return customer, {'tickets': known, 'unsaved': True}
        if not any(str(t['id']) == str(ticket_id) for t in snap.get('tickets', [])):
            snap['tickets'] = [*snap.get('tickets', []), *known]
        return customer, snap
    customer, snap = await linked_snapshot(db, owner, customer_id)
    if not any(str(t['id']) == str(ticket_id) for t in snap.get('tickets', [])):
        raise HTTPException(404, 'That ticket is not one of this customer\'s tickets.')
    return customer, snap


async def store_ticket(owner, customer, snap, ticket, db=None):
    before = next((t for t in snap['tickets'] if str(t['id']) == str(ticket['id'])), {})
    row = {k: v for k, v in ticket.items() if k not in ('conversations', 'description', 'tags', 'cc_emails')}
    # Freshdesk returns no stats on update: keep the known times; a ticket resolved here counts from now.
    for key in ('resolved_at', 'first_response_at', 'opened_at'):
        row[key] = row.get(key) or before.get(key) or ''
    if row.get('status_code') in (4, 5) and not row['resolved_at']:
        row['resolved_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    if row.get('status_code') not in (4, 5):
        row['resolved_at'] = ''
    # One ticket's answer carries no agent or company name: keep the known ones.
    for key in ('agent', 'company'):
        row[key] = row.get(key) or before.get(key) or ''
    if 'tags' in ticket or 'tags' in before:
        row['tags'] = ticket.get('tags') if ticket.get('tags') is not None else before.get('tags')
    snap['tickets'] = [t for t in snap['tickets'] if str(t['id']) != str(ticket['id'])]
    snap['tickets'].insert(0, row)
    if not (snap.get('unlinked') or snap.get('unsaved')):  # only a full snapshot is written back
        await crm.write_snapshot(owner, customer['id'], snap)
    if db is not None:
        stamp = snap.get('tickets_synced_at') or snap.get('synced_at') or ''
        marks = ','.join('?' * (len(TICKET_COLUMNS) + 4))
        await db.execute(f"{TICKET_UPSERT}({marks}) {TICKET_ON_CONFLICT}",
                         _ticket_values(owner, customer['id'], row, stamp))


async def with_fd(owner, fn):
    fd = crm.Freshdesk(await crm.creds(owner))
    try:
        return await fn(fd)
    finally:
        await fd.close()


@router.get('/customers/{customer_id}/crm/tickets/{ticket_id}')
async def ticket(customer_id: str, ticket_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    customer, snap = await own_ticket(db, owner, customer_id, ticket_id)
    detail = await with_fd(owner, lambda fd: fd.ticket(ticket_id))
    await store_ticket(owner, customer, snap, detail, db)
    # The customer's own words only: the description and their replies, not our notes.
    words = [detail.get('subject') or '', detail.get('description') or ''] + [c.get('body') or '' for c in detail.get('conversations') or [] if c.get('incoming') and not c.get('private')]
    if customer['id']:
        await ticket_requests(db, owner, customer_id, detail, '\n'.join(words))
    await db.commit()
    return detail


@router.post('/customers/{customer_id}/crm/tickets/{ticket_id}/reply')
async def reply(customer_id: str, ticket_id: int, body: MessageInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await own_ticket(db, owner, customer_id, ticket_id)
    await with_fd(owner, lambda fd: fd.reply(ticket_id, body.body))
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(ticket_id), 'reply', {}, {'customer_id': customer_id, 'chars': len(body.body)})
    await db.commit()
    return await ticket(customer_id, ticket_id, user, db)


@router.post('/customers/{customer_id}/crm/tickets/{ticket_id}/note')
async def note(customer_id: str, ticket_id: int, body: MessageInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await own_ticket(db, owner, customer_id, ticket_id)
    await with_fd(owner, lambda fd: fd.note(ticket_id, body.body, body.private))
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(ticket_id), 'note', {}, {'customer_id': customer_id, 'private': body.private})
    await db.commit()
    return await ticket(customer_id, ticket_id, user, db)


@router.patch('/customers/{customer_id}/crm/tickets/{ticket_id}')
async def update_ticket(customer_id: str, ticket_id: int, body: TicketUpdate, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    customer, snap = await own_ticket(db, owner, customer_id, ticket_id)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, 'Choose a status or priority to change.')
    before = next(t for t in snap['tickets'] if str(t['id']) == str(ticket_id))
    updated = await with_fd(owner, lambda fd: fd.update(ticket_id, changes))
    await store_ticket(owner, customer, snap, updated, db)
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(ticket_id), 'update', {k: before.get(k + '_code') for k in changes}, {**changes, 'customer_id': customer_id})
    await db.commit()
    return updated


@router.post('/customers/{customer_id}/crm/tickets', status_code=201)
async def create_ticket(customer_id: str, body: TicketCreate, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    customer, snap = await linked_snapshot(db, owner, customer_id)
    allowed = {e for c in snap.get('contacts', []) for e in c.get('emails', [])} | {(customer.get('contact_email') or '').lower()}
    if body.email.lower() not in allowed:
        raise HTTPException(422, 'Raise the ticket for one of this customer\'s contacts.')
    company = (snap.get('company_ids') or [None])[0]
    created = await with_fd(owner, lambda fd: fd.create(body.email.lower(), body.subject.strip(), body.description, body.priority, body.status, company))
    await store_ticket(owner, customer, snap, created, db)
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(created['id']), 'create', {}, {'customer_id': customer_id, 'subject': body.subject[:200]})
    await db.commit()
    return created


# ----------------------------------------------------- background sync

IST = timedelta(hours=5, minutes=30)


def _local(stamp):
    """Freshdesk UTC time -> India date/time (months and days follow IST)."""
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(timezone.utc).replace(tzinfo=None) + IST
    except ValueError:
        return None


def _hours(a, b):
    return round((b - a).total_seconds() / 3600, 1) if a and b and b >= a else None


def _avg(values):
    return round(sum(values) / len(values), 1) if values else None


def _median(values):
    return round(statistics.median(values), 1) if values else None


def _months(start, end):
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f'{y}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


NO_TYPE = 'No type'
UNASSIGNED = 'Unassigned'


# A suggested area for each ticket, from words in its type, tags and subject. Checked in
# order; the first area with a match wins. A suggestion only: it never changes Freshdesk.
SUGGEST_RULES = (
    ('Microsoft 365', ('microsoft 365', 'office 365', 'o365', 'm365', 'outlook', 'exchange', 'mailbox', 'teams', 'sharepoint',
                       'onedrive', 'intune', 'office license', 'licence', 'license', 'shared mailbox', 'distribution list', 'mfa')),
    ('Azure', ('azure', 'virtual machine', ' vm', 'vm ', 'subscription', 'resource group', 'storage account', 'blob', 'aks', 'kubernetes',
               'app service', 'web app', 'function app', 'sql database', 'sql server', 'vnet', 'vpn gateway', 'firewall', 'load balancer',
               'backup vault', 'recovery services', 'site recovery', 'asr', 'key vault', 'avd', 'virtual desktop', 'entra', 'azure ad', 'cosmos')),
    ('AWS', ('aws', 'amazon web services', 'ec2', ' s3', 'route 53', 'cloudfront')),
    ('Google Workspace', ('google workspace', 'g suite', 'gsuite', 'gmail')),
    ('Billing', ('invoice', 'billing', 'payment', 'credit note', 'quotation', 'renewal', 'purchase order')),
)
OTHER = 'Other'


def suggest_of(row, tags=None):
    text = ' ' + ' '.join([row.get('type') or '', ' '.join(tags if tags is not None else tags_of(row)), row.get('subject') or '']).lower() + ' '
    for area, words in SUGGEST_RULES:
        if any(w in text for w in words):
            return area
    return OTHER


def type_of(row):
    """The Freshdesk ticket Type (e.g. Azure, O365, M365), or 'No type'."""
    return (row.get('type') or '').strip() or NO_TYPE


def ticket_report(rows, names, start, end, today=None, keep_all=False):
    """Created / resolved counts and times for [start, end] (IST dates), plus open now."""
    today = today or (datetime.now(timezone.utc).replace(tzinfo=None) + IST).date()
    months = {m: {'month': m, 'created': 0, 'resolved': 0} for m in _months(start, end)}
    per_customer, per_priority, per_type = {}, {}, {}
    created = resolved = open_now = open_in_range = within_24h = 0
    resolution, first_response, listed = [], [], []
    for r in rows:
        opened, done, first = _local(r['opened_at']), _local(r['resolved_at']), _local(r['first_response_at'])
        is_open = r['status_code'] not in (4, 5)
        c = per_customer.setdefault(r['customer_id'], {'customer_id': r['customer_id'], 'name': names.get(r['customer_id'], ''), 'created': 0, 'resolved': 0, 'open_now': 0, 'hours': []})
        p = per_priority.setdefault(r['priority'] or 'None', {'priority': r['priority'] or 'None', 'code': r['priority_code'] or 0, 'created': 0, 'resolved': 0, 'open_now': 0})
        y = per_type.setdefault(type_of(r), {'type': type_of(r), 'created': 0, 'resolved': 0, 'open_now': 0})
        if is_open:
            open_now += 1
            c['open_now'] += 1
            p['open_now'] += 1
            y['open_now'] += 1
        made_in = opened is not None and start <= opened.date() <= end
        done_in = not is_open and done is not None and start <= done.date() <= end
        if made_in:
            created += 1
            c['created'] += 1
            p['created'] += 1
            y['created'] += 1
            months[opened.strftime('%Y-%m')]['created'] += 1
            open_in_range += is_open
            if (h := _hours(opened, first)) is not None:
                first_response.append(h)
        if done_in:
            resolved += 1
            c['resolved'] += 1
            p['resolved'] += 1
            y['resolved'] += 1
            months[done.strftime('%Y-%m')]['resolved'] += 1
            if (h := _hours(opened, done)) is not None:
                resolution.append(h)
                c['hours'].append(h)
                within_24h += h <= 24
        if made_in or done_in or is_open:
            age = (today - opened.date()).days if opened and is_open else None
            listed.append({'id': r['ticket_id'], 'customer_id': r['customer_id'], 'customer': (r.get('company') or names.get('', '')) if not r['customer_id'] else names.get(r['customer_id'], ''), 'company': r.get('company') or '', 'subject': r['subject'],
                           'status': r['status'], 'status_code': r['status_code'], 'priority': r['priority'], 'priority_code': r['priority_code'], 'type': type_of(r),
                           'requester': r['requester'], 'agent': r.get('agent') or '', 'tags': tags_of(r), 'suggested': suggest_of(r), 'opened_at': r['opened_at'], 'resolved_at': r['resolved_at'] if not is_open else '',
                           'resolution_hours': _hours(opened, done) if not is_open else None, 'open_days': age, 'url': r['url'],
                           'in_range': made_in or done_in})
    customers = [{**{k: v for k, v in c.items() if k != 'hours'}, 'avg_resolution_hours': _avg(c['hours'])}
                 for c in per_customer.values() if c['created'] or c['resolved'] or c['open_now']]
    customers.sort(key=lambda c: (-c['created'], -c['resolved'], -c['open_now'], c['name']))
    listed.sort(key=lambda t: t['opened_at'], reverse=True)
    extra = {'all_tickets': listed} if keep_all else {}
    return {**extra,'start': start.isoformat(), 'end': end.isoformat(),
            'totals': {'created': created, 'resolved': resolved, 'open_now': open_now, 'open_from_range': open_in_range,
                       'avg_resolution_hours': _avg(resolution), 'median_resolution_hours': _median(resolution),
                       'avg_first_response_hours': _avg(first_response),
                       'resolved_within_24h_pct': round(100 * within_24h / len(resolution)) if resolution else None,
                       'resolution_rate_pct': round(100 * resolved / created) if created else None},
            'months': list(months.values()), 'customers': customers,
            'priorities': sorted(per_priority.values(), key=lambda p: -(p['code'] or 0)),
            'types': sorted((t for t in per_type.values() if t['created'] or t['resolved'] or t['open_now']), key=lambda t: (t['type'] == NO_TYPE, -t['created'], -t['open_now'], t['type'])),
            'tickets': listed[:2000], 'tickets_total': len(listed)}


@router.get('/crm/tickets/report')
async def tickets_report(start: date, end: date, customer_id: str = '', ticket_type: str = Query('', alias='type', max_length=120),
                         requester: str = Query('', max_length=200), agent: str = Query('', max_length=200), tag: str = Query('', max_length=120),
                         suggested: str = Query('', max_length=60),
                         user=Depends(get_current_user), db=Depends(get_db)):
    """Ticket counts for a period: created, resolved, open now, resolution times; by month, customer and priority."""
    if end < start:
        raise HTTPException(422, 'The end date is before the start date.')
    if (end - start).days > 366 * 10:
        raise HTTPException(422, 'Choose a period of at most 10 years.')
    owner = user['account_id']
    args = [owner]
    sql = 'SELECT * FROM billing_crm_tickets WHERE owner_id=?'
    if customer_id == UNLINKED:
        sql += " AND customer_id=''"
    elif customer_id:
        await ledger.get_entity(db, owner, 'customer', customer_id)
        sql, args = sql + ' AND customer_id=?', args + [customer_id]
    async with db.execute(sql, args) as cursor:
        found = [dict(r) for r in await cursor.fetchall()]
    # One row per ticket: a customer's copy wins over the not-linked one.
    by_id = {}
    for r in sorted(found, key=lambda r: r['customer_id'] != ''):
        by_id.setdefault(r['ticket_id'], r)
    rows = list(by_id.values())
    async with db.execute("SELECT id, name, crm_account_id FROM billing_customers WHERE owner_id=?", (owner,)) as cursor:
        customers = [dict(r) for r in await cursor.fetchall()]
    async with db.execute('SELECT customer_id, MAX(synced_at) AS synced FROM billing_crm_tickets WHERE owner_id=? GROUP BY customer_id', (owner,)) as cursor:
        synced = {r[0]: r[1] for r in await cursor.fetchall()}
    names = {c['id']: c['name'] for c in customers}
    names[''] = UNLINKED_NAME
    # Every type in the chosen period (for the filter), then the report for the chosen type only.
    base = ticket_report(rows, names, start, end, keep_all=True)
    all_types = [t['type'] for t in base['types']]
    # Requesters, agents and tags of the tickets in this period, busiest first, for the filters.
    def options(values):
        count = {}
        for v in values:
            if v:
                count[v] = count.get(v, 0) + 1
        return [{'value': k, 'count': n} for k, n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0].lower()))][:300]
    in_period = base.pop('all_tickets')
    if ticket_type:
        rows = [r for r in rows if type_of(r) == ticket_type]
    if requester:
        rows = [r for r in rows if (r.get('requester') or '') == requester]
    if agent:
        rows = [r for r in rows if (r.get('agent') or '') == (agent if agent != UNASSIGNED else '')]
    if tag:
        rows = [r for r in rows if tag in tags_of(r)]
    if suggested:
        rows = [r for r in rows if suggest_of(r) == suggested]
    report = ticket_report(rows, names, start, end)
    report['type_options'] = all_types
    report['requester_options'] = options(t['requester'] for t in in_period)
    report['agent_options'] = options(t['agent'] or UNASSIGNED for t in in_period)
    report['tag_options'] = options(x for t in in_period for x in t['tags'])
    report['suggested_options'] = options(t['suggested'] for t in in_period)
    report.update({'type': ticket_type, 'requester': requester, 'agent': agent, 'tag': tag, 'suggested': suggested})
    linked = [c for c in customers if c['crm_account_id'] and (not customer_id or c['id'] == customer_id)]
    async with db.execute('SELECT COUNT(DISTINCT ticket_id) FROM billing_crm_tickets WHERE owner_id=?', (owner,)) as cursor:
        stored = (await cursor.fetchone())[0]
    async with db.execute('SELECT synced_until, complete, error FROM billing_crm_ticket_sync WHERE owner_id=?', (owner,)) as cursor:
        ws = await cursor.fetchone()
    report['sync'] = {'linked': len(linked), 'with_tickets': sum(1 for c in linked if c['id'] in synced),
                      'last_synced': max(synced.values(), default=''), 'running': owner in _manual or owner in _ws_running,
                      'stored': stored, 'all_read': bool(ws and ws[1]), 'read_until': ws[0] if ws else '', 'error': ws[2] if ws else ''}
    return report


async def sync_all(db_path, owner=None, full=False):
    """Incremental sync of every linked billing customer (all workspaces, or one),
    each with its own workspace's CRM keys; workspaces without keys are skipped."""
    done = 0
    async with db_open(db_path) as db:
        sql, args = "SELECT * FROM billing_customers WHERE crm_account_id<>''", ()
        if owner is not None:
            sql, args = sql + ' AND owner_id=?', (owner,)
        async with db.execute(sql, args) as cursor:
            customers = [dict(r) for r in await cursor.fetchall()]
        ready = {}
        for customer in customers:
            if customer['owner_id'] not in ready:
                ready[customer['owner_id']] = (await crm.creds(customer['owner_id'])).fs_ok
            if not ready[customer['owner_id']]:
                continue
            try:
                data = await crm.sync(customer['owner_id'], customer, full=full)
                await save_contacts(db, customer['owner_id'], customer['id'], data)
                await db.commit()
                done += 1
            except Exception:
                log.exception('crm sync failed', extra={'customer': customer['id']})
            await asyncio.sleep(1)
        owners = [owner] if owner is not None else sorted(ready)
        for o in owners:
            try:
                await sync_workspace_tickets(db, o)
            except Exception:
                log.exception('workspace ticket sync failed', extra={'owner': o})
    return done


UNLINKED = '__unlinked__'
UNLINKED_NAME = 'Not linked to a customer'
_ws_running = set()


async def sync_workspace_tickets(db, owner):
    """Every Freshdesk ticket of the workspace, not only linked customers'.

    Tickets of a company linked to a billing customer are kept by that customer's sync;
    all others are stored under customer '' (not linked). The first read walks the whole
    history oldest-first and saves its place after every page, so a stop resumes; after
    that only changed tickets are read."""
    if owner in _ws_running:
        return 0
    c = await crm.creds(owner)
    if not c.fd_ok:
        return 0
    _ws_running.add(owner)
    try:
        async with db.execute('SELECT synced_until FROM billing_crm_ticket_sync WHERE owner_id=?', (owner,)) as cursor:
            row = await cursor.fetchone()
        since = crm._minus(row[0], 10) if row and row[0] else None
        linked = {}
        async with db.execute("SELECT id FROM billing_customers WHERE owner_id=? AND crm_account_id<>''", (owner,)) as cursor:
            for (cid,) in await cursor.fetchall():
                try:
                    snap = await crm.read_snapshot(owner, cid)
                except Exception:  # noqa: BLE001
                    snap = None
                for company in (snap or {}).get('company_ids') or []:
                    linked[company] = cid
        fd = crm.Freshdesk(c)
        count = 0
        try:
            agents, companies = await fd.agents(), await fd.companies()
            stamp = crm._now()
            marks = ','.join('?' * (len(TICKET_COLUMNS) + 4))
            async for rows in fd.walk({}, since):
                keep, moved = [], []
                for t in rows:
                    t['agent'] = agents.get(t.get('responder_id'), '') if t.get('responder_id') else ''
                    t['company'] = companies.get(t.get('company_id'), '')
                    (moved if t.get('company_id') in linked else keep).append(t)
                if moved:
                    await db.executemany("DELETE FROM billing_crm_tickets WHERE owner_id=? AND customer_id='' AND ticket_id=?",
                                         [(owner, int(t['id'])) for t in moved])
                await db.executemany(f"{TICKET_UPSERT}({marks}) {TICKET_ON_CONFLICT}",
                                     [_ticket_values(owner, '', t, stamp) for t in keep])
                last = max((t.get('updated_at') or '' for t in rows), default='')
                await db.execute('INSERT INTO billing_crm_ticket_sync(owner_id,synced_until,synced_at,error) VALUES(?,?,?,?) '
                                 "ON CONFLICT(owner_id) DO UPDATE SET synced_until=CASE WHEN excluded.synced_until > billing_crm_ticket_sync.synced_until THEN excluded.synced_until ELSE billing_crm_ticket_sync.synced_until END, synced_at=excluded.synced_at, error=''",
                                 (owner, last, crm._now(), ''))
                await db.commit()
                count += len(rows)
            await db.execute('INSERT INTO billing_crm_ticket_sync(owner_id,synced_at,complete) VALUES(?,?,1) '
                             'ON CONFLICT(owner_id) DO UPDATE SET synced_at=excluded.synced_at, complete=1', (owner, crm._now()))
            await db.commit()
        except HTTPException as e:
            await db.execute('INSERT INTO billing_crm_ticket_sync(owner_id,error) VALUES(?,?) ON CONFLICT(owner_id) DO UPDATE SET error=excluded.error',
                             (owner, str(e.detail)[:300]))
            await db.commit()
        finally:
            await fd.close()
        return count
    finally:
        _ws_running.discard(owner)


_manual = set()


@router.post('/crm/sync-all', status_code=202)
async def sync_now(full: bool = False, user=Depends(require_workspace_admin)):
    """Start a sync of all linked customers of this workspace in the background."""
    owner = user['account_id']
    if owner in _manual:
        return {'started': False, 'message': 'A CRM sync is already running.'}
    _manual.add(owner)

    async def go():
        try:
            await sync_all(settings.DB_PATH, owner, full)
        finally:
            _manual.discard(owner)
    asyncio.create_task(go())
    return {'started': True}


async def run_forever(db_path):
    await asyncio.sleep(90)
    while True:
        try:
            count = await sync_all(db_path)
            if count:
                log.info('crm sync finished', extra={'customers': count})
        except Exception:
            log.exception('crm background sync failed')
        await asyncio.sleep(max(10, settings.CRM_SYNC_MINUTES) * 60)
