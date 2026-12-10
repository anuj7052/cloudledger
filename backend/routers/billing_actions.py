"""Customer requests found in mail and tickets (and ones you add yourself)."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.db import get_db
from services import billing_ledger as ledger

router = APIRouter(prefix='/api/billing', tags=['Azure Billing action notes'])


class NoteInput(BaseModel):
    text: str = Field(min_length=1, max_length=2000, pattern=r'\S')
    action: str = Field(default='', max_length=40)
    target: str = Field(default='', max_length=80)


class StatusInput(BaseModel):
    status: Literal['open', 'done', 'dismissed']


async def note_for(db, owner, note_id):
    row = await ledger.one(db, 'SELECT * FROM billing_action_notes WHERE owner_id=? AND id=?', (owner, note_id))
    if not row:
        raise HTTPException(404, 'Note not found.')
    return row


@router.get('/customers/{customer_id}/action-notes')
async def list_notes(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    async with db.execute("SELECT * FROM billing_action_notes WHERE owner_id=? AND customer_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, COALESCE(NULLIF(requested_at,''),created_at) DESC", (owner, customer_id)) as cursor:
        items = [dict(r) for r in await cursor.fetchall()]
    return {'items': items, 'open': sum(1 for i in items if i['status'] == 'open')}


@router.post('/customers/{customer_id}/action-notes', status_code=201)
async def add_note(customer_id: str, body: NoteInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    await ledger.get_entity(db, owner, 'customer', customer_id)
    from services.billing_actions import save
    import uuid
    key = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    await save(db, owner, customer_id, 'manual', key, [{'action': body.action.strip() or 'Note', 'target': body.target.strip(), 'text': body.text.strip()}], by=user.get('email') or '', when=now)
    await ledger.audit(db, owner, user['user_id'], 'action_note', key, 'create', {}, {'customer_id': customer_id, 'text': body.text.strip()[:200]})
    await db.commit()
    return {'ok': True}


@router.put('/action-notes/{note_id}')
async def set_status(note_id: str, body: StatusInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await note_for(db, owner, note_id)
    done = body.status != 'open'
    await db.execute('UPDATE billing_action_notes SET status=?,done_by=?,done_at=? WHERE owner_id=? AND id=?',
                     (body.status, (user.get('email') or user['user_id']) if done else '', datetime.now(timezone.utc).isoformat(timespec='seconds') if done else '', owner, note_id))
    await ledger.audit(db, owner, user['user_id'], 'action_note', note_id, 'update', {'status': before['status']}, {'status': body.status})
    await db.commit()
    return dict(await note_for(db, owner, note_id))


@router.delete('/action-notes/{note_id}')
async def delete_note(note_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    before = await note_for(db, owner, note_id)
    await db.execute('DELETE FROM billing_action_notes WHERE owner_id=? AND id=?', (owner, note_id))
    await ledger.audit(db, owner, user['user_id'], 'action_note', note_id, 'delete', {'text': before['text'][:200], 'status': before['status']}, {})
    await db.commit()
    return {'deleted': True}
