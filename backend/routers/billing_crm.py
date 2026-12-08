"""CRM (Freshsales + Freshdesk) for Azure Billing customers only."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from services import billing_crm as crm, billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing CRM'])
FILLABLE = tuple(crm.FIELD_SOURCES)


class LinkInput(BaseModel):
    account_id: str = Field(pattern=r'^\d{1,20}$')


class ApplyInput(BaseModel):
    fields: list[str] = Field(default_factory=list, max_length=len(FILLABLE))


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
    return {'freshsales': crm.fs_configured(), 'freshdesk': crm.fd_configured(),
            'vault_pending': crm.vault_pending(crm.settings.FRESHSALES_API_KEY) or crm.vault_pending(crm.settings.FRESHDESK_API_KEY)}


@router.get('/customers/{customer_id}/crm')
async def customer_crm(customer_id: str, refresh: bool = False, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    customer = await ledger.get_entity(db, owner, 'customer', customer_id)
    if not crm.fs_configured():
        return {'configured': False, 'message': crm.VAULT_DENIED.format(name='Freshsales (freshsales-api-key)') if crm.vault_pending(crm.settings.FRESHSALES_API_KEY) else 'Freshsales is not connected.'}
    if not customer.get('crm_account_id'):
        fs = crm.Freshsales()
        try:
            return {'configured': True, 'linked': False, 'candidates': await crm.candidates(fs, customer)}
        finally:
            await fs.close()
    data = await crm.profile(customer, refresh)
    await save_contacts(db, owner, customer_id, data)
    await db.commit()
    return {'configured': True, 'linked': True, **data, 'proposed': crm.proposed(customer, data)}


@router.get('/crm/search')
async def search(q: str, user=Depends(require_workspace_admin)):
    fs = crm.Freshsales()
    try:
        return {'items': await fs.search_accounts(q[:100])}
    finally:
        await fs.close()


async def link_account(db, owner, user, customer, account_id):
    before = {'crm_account_id': customer.get('crm_account_id') or ''}
    customer = {**customer, 'crm_account_id': account_id}
    data = await crm.profile(customer, refresh=True)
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
    data = await crm.profile(customer)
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
