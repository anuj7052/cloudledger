"""Each workspace's own connections: storage, Freshsales, Freshdesk, OCR, reminder mail, PO library.

Admins of a workspace save them here. Every connection is tested before it is
saved, secrets are stored encrypted and are never sent back to the browser,
and the audit log records what changed (never the secret itself).
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from services import billing_ledger as ledger, workspace_config as wc

router = APIRouter(prefix='/api/billing', tags=['Azure Billing connections'])
Section = Literal['storage', 'freshsales', 'freshdesk', 'ocr', 'mail', 'po_site']


class ConnectionInput(BaseModel):
    url: str = Field(default='', max_length=2000)
    domain: str = Field(default='', max_length=200)
    key: str = Field(default='', max_length=500)
    endpoint: str = Field(default='', max_length=300)
    connection_string: str = Field(default='', max_length=1000)
    sender: str = Field(default='', max_length=254)


@router.get('/connections')
async def connections(user=Depends(get_current_user)):
    return {**await wc.public(user['account_id']), 'can_edit': bool(user.get('can_administer'))}


async def build(section, body):
    """Validate and test one section. Returns what is saved (secrets included)."""
    if section == 'storage':
        cfg = wc.parse_storage(body.url)
        await wc.check_storage(cfg)
        return cfg
    if section in ('freshsales', 'freshdesk'):
        domain = wc.parse_domain(body.domain, section)
        key = body.key.strip()
        if len(key) < 8:
            raise HTTPException(422, f'Paste the {section.title()} API key.')
        await (wc.check_freshsales if section == 'freshsales' else wc.check_freshdesk)(domain, key)
        return {'domain': domain, 'key': key}
    if section == 'ocr':
        endpoint = wc.parse_ocr_endpoint(body.endpoint)
        key = body.key.strip()
        if len(key) < 16:
            raise HTTPException(422, 'Paste the Document Intelligence key.')
        await wc.check_ocr(endpoint, key)
        return {'endpoint': endpoint, 'key': key}
    if section == 'mail':
        conn, sender = wc.parse_acs(body.connection_string, body.sender)
        return {'connection_string': conn, 'sender': sender}
    return {'url': wc.parse_site(body.url)}


def visible(section, cfg):
    """What the audit log may keep: never the secret."""
    secret = wc.SECRETS.get(section)
    return {k: v for k, v in (cfg or {}).items() if k != secret}


@router.put('/connections/{section}')
async def save(section: Section, body: ConnectionInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    cfg = await build(section, body)
    before = visible(section, (await wc.get(owner)).get(section))
    await wc.save(db, owner, section, cfg, user['user_id'])
    await ledger.audit(db, owner, user['user_id'], 'connection', section, 'update', before, visible(section, cfg))
    await db.commit()
    return await wc.public(owner)


@router.delete('/connections/{section}')
async def remove(section: Section, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = visible(section, (await wc.get(owner)).get(section))
    await wc.save(db, owner, section, None, user['user_id'])
    await ledger.audit(db, owner, user['user_id'], 'connection', section, 'delete', before, {})
    await db.commit()
    return await wc.public(owner)
