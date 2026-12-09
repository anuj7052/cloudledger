"""CRM (Freshsales + Freshdesk) for Azure Billing customers only.

Data is kept as a snapshot per customer in billing storage (Blob, or the app
disk as fallback) and brought up to date incrementally; screens read the
snapshot instead of calling the CRM every time.
"""
import asyncio
import logging
from typing import Literal

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException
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
    await crm.ensure()
    return {'freshsales': crm.fs_configured(), 'freshdesk': crm.fd_configured(),
            'message': '' if crm.fs_configured() else crm.missing_message('Freshsales'), 'vault': bool(crm.crm_vault.vault_url())}


@router.get('/customers/{customer_id}/crm')
async def customer_crm(customer_id: str, refresh: bool = False, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    await crm.ensure()
    if not crm.fs_configured():
        return {'configured': False, 'message': crm.missing_message('Freshsales')}
    if not customer.get('crm_account_id'):
        fs = crm.Freshsales()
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
    await crm.ensure()
    fs = crm.Freshsales()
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
    await crm.ensure()
    fs = crm.Freshsales()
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
    """The ticket must belong to this customer (it is in its synced ticket list)."""
    customer, snap = await linked_snapshot(db, owner, customer_id)
    if not any(str(t['id']) == str(ticket_id) for t in snap.get('tickets', [])):
        raise HTTPException(404, 'That ticket is not one of this customer\'s tickets.')
    return customer, snap


async def store_ticket(owner, customer, snap, ticket):
    snap['tickets'] = [t for t in snap['tickets'] if str(t['id']) != str(ticket['id'])]
    snap['tickets'].insert(0, {k: v for k, v in ticket.items() if k not in ('conversations', 'description', 'tags', 'cc_emails')})
    await crm.write_snapshot(owner, customer['id'], snap)


async def with_fd(fn):
    await crm.ensure()
    fd = crm.Freshdesk()
    try:
        return await fn(fd)
    finally:
        await fd.close()


@router.get('/customers/{customer_id}/crm/tickets/{ticket_id}')
async def ticket(customer_id: str, ticket_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    customer, snap = await own_ticket(db, owner, customer_id, ticket_id)
    detail = await with_fd(lambda fd: fd.ticket(ticket_id))
    await store_ticket(owner, customer, snap, detail)
    return detail


@router.post('/customers/{customer_id}/crm/tickets/{ticket_id}/reply')
async def reply(customer_id: str, ticket_id: int, body: MessageInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await own_ticket(db, owner, customer_id, ticket_id)
    await with_fd(lambda fd: fd.reply(ticket_id, body.body))
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(ticket_id), 'reply', {}, {'customer_id': customer_id, 'chars': len(body.body)})
    await db.commit()
    return await ticket(customer_id, ticket_id, user, db)


@router.post('/customers/{customer_id}/crm/tickets/{ticket_id}/note')
async def note(customer_id: str, ticket_id: int, body: MessageInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await own_ticket(db, owner, customer_id, ticket_id)
    await with_fd(lambda fd: fd.note(ticket_id, body.body, body.private))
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
    updated = await with_fd(lambda fd: fd.update(ticket_id, changes))
    await store_ticket(owner, customer, snap, updated)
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
    created = await with_fd(lambda fd: fd.create(body.email.lower(), body.subject.strip(), body.description, body.priority, body.status, company))
    await store_ticket(owner, customer, snap, created)
    await ledger.audit(db, owner, user['user_id'], 'crm_ticket', str(created['id']), 'create', {}, {'customer_id': customer_id, 'subject': body.subject[:200]})
    await db.commit()
    return created


# ----------------------------------------------------- background sync

async def sync_all(db_path, owner=None, full=False):
    """Incremental sync of every linked billing customer (all workspaces, or one)."""
    await crm.ensure()
    if not crm.fs_configured():
        return 0
    done = 0
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        sql, args = "SELECT * FROM billing_customers WHERE crm_account_id<>''", ()
        if owner is not None:
            sql, args = sql + ' AND owner_id=?', (owner,)
        async with db.execute(sql, args) as cursor:
            customers = [dict(r) for r in await cursor.fetchall()]
        for customer in customers:
            try:
                data = await crm.sync(customer['owner_id'], customer, full=full)
                await save_contacts(db, customer['owner_id'], customer['id'], data)
                await db.commit()
                done += 1
            except Exception:
                log.exception('crm sync failed', extra={'customer': customer['id']})
            await asyncio.sleep(1)
    return done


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
