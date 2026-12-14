"""Mail auto-import: run it, list what it did, approve, assign or undo."""
import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Literal

import aiosqlite
from urllib.parse import quote as _quote

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.config import settings
from core.db import get_db
from services.billing_files import file_response
from services import billing_blob as blob, billing_ledger as ledger, billing_mail_import as importer, workspace_config

router = APIRouter(prefix='/api/billing', tags=['Azure Billing mail import'])
log = logging.getLogger('app')
_running = set()


class RunInput(BaseModel):
    days: int = Field(default=60, ge=1, le=365)


class AssignInput(BaseModel):
    customer_id: str = Field(min_length=1, max_length=64)


def shaped(row):
    out = dict(row)
    out['fields'] = json.loads(out.get('fields') or '{}')
    out['created'] = json.loads(out.get('created') or '[]')
    return out


async def item_for(db, owner, item_id):
    row = await ledger.one(db, 'SELECT * FROM billing_mail_items WHERE owner_id=? AND id=?', (owner, item_id))
    if not row:
        raise HTTPException(404, 'Import item not found.')
    return row


@router.get('/mail-import')
async def list_items(status: str = '', customer_id: str = '', user=Depends(get_current_user), db=Depends(get_db)):
    owner = user['account_id']
    sql, args = 'SELECT i.*, c.name AS customer_name FROM billing_mail_items i LEFT JOIN billing_customers c ON c.owner_id=i.owner_id AND c.id=i.customer_id WHERE i.owner_id=?', [owner]
    if status:
        sql += ' AND i.status=?'
        args.append(status)
    else:
        sql += " AND i.status NOT IN ('skipped','removed')"
    if customer_id:
        sql += ' AND i.customer_id=?'
        args.append(customer_id)
    async with db.execute(sql + ' ORDER BY i.mail_date DESC, i.created_at DESC LIMIT 300', args) as cursor:
        items = [shaped(r) for r in await cursor.fetchall()]
    sync = await ledger.one(db, 'SELECT * FROM billing_mail_sync WHERE owner_id=?', (owner,)) or {}
    async with db.execute('SELECT status, COUNT(*) AS n FROM billing_mail_items WHERE owner_id=? GROUP BY status', (owner,)) as cursor:
        counts = {r['status']: r['n'] for r in await cursor.fetchall()}
    return {'items': items, 'counts': counts, 'sync': await sync_state(db, owner)}


async def sync_state(db, owner):
    sync = await ledger.one(db, 'SELECT * FROM billing_mail_sync WHERE owner_id=?', (owner,)) or {}
    connected = bool(sync.get('connected')) and bool(sync.get('mailbox'))
    return {'connected': connected, 'mailbox': sync.get('mailbox', '') if connected else '', 'connected_by': sync.get('connected_by', '') if connected else '',
            'connected_at': sync.get('connected_at', '') if connected else '', 'last_run': sync.get('last_run', ''),
            'last_result': json.loads(sync.get('last_result') or '{}'), 'auto_approve': bool(sync.get('auto_approve', 1)), 'background': background_enabled() and connected and await workspace_config.is_home(owner)}


@router.get('/mail-import/status')
async def mail_status(user=Depends(get_current_user), db=Depends(get_db)):
    return await sync_state(db, user['account_id'])


async def connected_graph(db, owner, mail_token):
    """The signed-in person's mail, only when it is the mailbox this workspace connected."""
    if not mail_token:
        raise HTTPException(403, 'Connect Outlook to import from mail.')
    state = await sync_state(db, owner)
    if not state['connected']:
        raise HTTPException(409, 'Mail is not connected for this workspace. Click Connect my mail first.')
    graph = importer.GraphMail(mail_token)
    try:
        me = (await graph.mailbox()).lower()
    except Exception:
        await graph.close()
        raise
    if me != state['mailbox'].lower():
        await graph.close()
        raise HTTPException(409, f"Mail import is connected to {state['mailbox']}. Only that mailbox is read; to use yours, disconnect it and connect your mail.")
    return graph


@router.post('/mail-import/connect')
async def connect_mail(user=Depends(require_workspace_admin), db=Depends(get_db), mail_token: str = Header(default='', alias='X-Billing-Mail-Token')):
    """Start importing from the signed-in person's mailbox (their own Microsoft consent)."""
    if not mail_token:
        raise HTTPException(403, 'Allow Outlook access in the Microsoft window, then retry.')
    owner = user['account_id']
    graph = importer.GraphMail(mail_token)
    try:
        mailbox = (await graph.mailbox()).strip()
    finally:
        await graph.close()
    if not mailbox:
        raise HTTPException(422, 'Microsoft did not return a mailbox for this sign-in.')
    before = await sync_state(db, owner)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    who = user.get('email') or user['user_id']
    # Another mailbox starts its own history: its first run looks back 60 days.
    reset = '' if before['mailbox'].lower() != mailbox.lower() else None
    await db.execute('INSERT INTO billing_mail_sync(owner_id,mailbox,connected,connected_by,connected_at) VALUES(?,?,1,?,?) '
                     'ON CONFLICT(owner_id) DO UPDATE SET mailbox=excluded.mailbox,connected=1,connected_by=excluded.connected_by,connected_at=excluded.connected_at'
                     + (",last_run=''" if reset == '' else ''), (owner, mailbox[:254], who[:254], now))
    await ledger.audit(db, owner, user['user_id'], 'mail_connection', 'outlook', 'connect', {'mailbox': before['mailbox']}, {'mailbox': mailbox})
    await db.commit()
    return await sync_state(db, owner)


@router.post('/mail-import/disconnect')
async def disconnect_mail(user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Stop reading mail. Items already imported (and their saved files) stay until you undo them."""
    owner = user['account_id']
    before = await sync_state(db, owner)
    await db.execute("UPDATE billing_mail_sync SET connected=0 WHERE owner_id=?", (owner,))
    await ledger.audit(db, owner, user['user_id'], 'mail_connection', 'outlook', 'disconnect', {'mailbox': before['mailbox']}, {})
    await db.commit()
    return await sync_state(db, owner)


@router.post('/mail-import/run')
async def run_import(body: RunInput | None = None, user=Depends(require_workspace_admin), db=Depends(get_db), mail_token: str = Header(default='', alias='X-Billing-Mail-Token')):
    owner = user['account_id']
    if owner in _running:
        raise HTTPException(409, 'A mail import is already running. It will finish on its own.')
    graph = await connected_graph(db, owner, mail_token)
    _running.add(owner)
    try:
        return await importer.run(db, owner, graph, (body or RunInput()).days)
    finally:
        _running.discard(owner)
        await graph.close()


@router.get('/mail-import/{item_id}/files/{index}')
async def item_file(item_id: str, index: int, user=Depends(get_current_user), db=Depends(get_db), inline: bool = False):
    """The archived original mail (.eml) or attachment of an imported item.
    inline=1 serves PDFs and images with their real type for the preview; any
    other type is still sent as a download, so nothing can run in the page."""
    owner = user['account_id']
    item = shaped(await item_for(db, owner, item_id))
    files = item['fields'].get('stored') or []
    if not 0 <= index < len(files):
        raise HTTPException(404, 'File not found.')
    path = files[index]['path']
    folder = path.split('/')[1].removeprefix('customer-') if path.count('/') >= 2 else ''
    content = await blob.download(owner, folder, path)
    return file_response(content, files[index]['name'], inline)


class AutoInput(BaseModel):
    auto_approve: bool


@router.put('/mail-import/settings')
async def mail_settings(body: AutoInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """File sure matches automatically (on) or keep everything for review (off)."""
    owner = user['account_id']
    await db.execute('INSERT INTO billing_mail_sync(owner_id,mailbox,connected,auto_approve) VALUES(?,?,0,?) ON CONFLICT(owner_id) DO UPDATE SET auto_approve=excluded.auto_approve',
                     (owner, '', int(body.auto_approve)))
    await ledger.audit(db, owner, user['user_id'], 'mail_connection', str(owner), 'settings', {}, {'auto_approve': body.auto_approve})
    await db.commit()
    return await sync_state(db, owner)


REREAD_BATCH = 25


@router.post('/mail-import/{item_id}/reread')
async def reread_item(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Read an imported bill's amounts again from its archived file (only while it is "to check")."""
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    out = await importer.reread(db, owner, item, await workspace_config.ocr(owner))
    await db.commit()
    return {**out, 'item': shaped(await item_for(db, owner, item_id))}


@router.post('/mail-import/reread-all')
async def reread_all(after: str = '', customer_id: str = '', user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Re-read every imported bill still "to check", a batch at a time. Pass the returned
    `next` as `after` to continue; `next` is empty when all are done."""
    owner = user['account_id']
    async with db.execute("SELECT * FROM billing_mail_items WHERE owner_id=? AND kind='invoice' AND status IN ('review','approved') AND id>? AND (?='' OR customer_id=?) ORDER BY id LIMIT ?", (owner, after, customer_id, customer_id, REREAD_BATCH + 1)) as cursor:
        items = await cursor.fetchall()
    more = len(items) > REREAD_BATCH
    items = items[:REREAD_BATCH]
    ocr = await workspace_config.ocr(owner)
    counts = {}
    for item in items:
        try:
            result = (await importer.reread(db, owner, item, ocr))['result']
        except Exception:
            log.exception('Re-reading mail item failed')
            result = 'failed'
        counts[result] = counts.get(result, 0) + 1
        await db.commit()
    await ledger.audit(db, owner, user['user_id'], 'mail_item', 'reread', 'reread', {}, counts)
    await db.commit()
    return {'counts': counts, 'next': items[-1]['id'] if more and items else ''}


@router.post('/mail-import/{item_id}/approve')
async def approve(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if item['status'] != 'review':
        raise HTTPException(409, 'Only items waiting for review can be approved.')
    if item['kind'] not in importer.FILE_AS:
        # An approval mail is already kept with its PO; approving just confirms it.
        await db.execute("UPDATE billing_mail_items SET status='approved',reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?", (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
        await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'approve', {'status': 'review'}, {'status': 'approved'})
        await db.commit()
        return shaped(await item_for(db, owner, item_id))
    return await file_item(item_id, FileInput(kind=item['kind']), user, db)


class FolderInput(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    folder: Literal['inbox', 'archive', 'deleted', 'restore']


@router.post('/mail-import/folder')
async def move_folder(body: FolderInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Inbox -> Archive (kept, out of the way) -> Deleted (can be undone). Only the mail
    moves: bills, POs and quotations already filed from it stay where they are."""
    owner, moved = user['account_id'], 0
    for item_id in dict.fromkeys(body.ids):
        item = await item_for(db, owner, item_id)
        if item['status'] in ('removed', 'skipped'):
            continue
        current = item['folder'] or 'inbox'
        if body.folder == 'deleted':
            target, came_from = 'deleted', current if current != 'deleted' else (item['folder_from'] or 'inbox')
        elif body.folder == 'restore':
            target, came_from = (item['folder_from'] or 'inbox') if current == 'deleted' else current, ''
        else:
            target, came_from = body.folder, ''
        if target == current and body.folder != 'deleted':
            continue
        await db.execute('UPDATE billing_mail_items SET folder=?,folder_from=? WHERE owner_id=? AND id=?', (target, came_from, owner, item_id))
        await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'move', {'folder': current}, {'folder': target})
        moved += 1
    await db.commit()
    return {'moved': moved}


@router.post('/mail-import/{item_id}/purge')
async def purge(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Delete forever, from the Deleted folder only. The saved copy of the mail and its
    files are deleted unless a filed bill / PO / quotation still uses them, which stay."""
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if (item['folder'] or 'inbox') != 'deleted':
        raise HTTPException(409, 'Move it to Deleted first.')
    filed = json.loads(item['created'] or '[]')
    deleted = 0
    if not filed:
        for f in json.loads(item['fields'] or '{}').get('stored') or []:
            if not f.get('path'):
                continue
            folder = f['path'].split('/')[1].removeprefix('customer-') if f['path'].count('/') >= 2 else ''
            try:
                await blob.delete(owner, folder, f['path'])
                deleted += 1
            except HTTPException as exc:
                if exc.status_code not in (404, 409):
                    raise
    # The row stays (hidden) so the same mail is not imported again on the next check.
    await db.execute("UPDATE billing_mail_items SET status='removed',folder='purged',fields='{}',reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?", (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
    await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'purge', {'status': item['status'], 'filename': item['filename']}, {'status': 'removed', 'files_deleted': deleted, 'records_kept': len(filed)})
    await db.commit()
    return {'deleted_files': deleted, 'records_kept': len(filed)}


@router.post('/mail-import/{item_id}/remove')
async def remove(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Not needed: take back what the item created (bill, PO, quote...), delete the
    saved attachment and hide the item. The original mail itself is kept."""
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    removed = await importer.undo(db, owner, item) if item['status'] in ('review', 'approved') else []
    for f in json.loads(item['fields'] or '{}').get('stored') or []:
        if f.get('name') == 'message.eml' or not f.get('path'):
            continue
        folder = f['path'].split('/')[1].removeprefix('customer-') if f['path'].count('/') >= 2 else ''
        try:
            await blob.delete(owner, folder, f['path'])
        except HTTPException as exc:
            if exc.status_code not in (404, 409):
                raise
    await db.execute("UPDATE billing_mail_items SET status='removed',created='[]',reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?", (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
    await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'remove', {'status': item['status'], 'filename': item['filename']}, {'status': 'removed', 'removed': removed})
    await db.commit()
    return {'removed': removed}


class FileInput(BaseModel):
    kind: str = Field(pattern=r'^(invoice|po|boq|quote|document)$')
    customer_id: str = Field(default='', max_length=64)


FILING: dict[str, asyncio.Lock] = {}


@router.post('/mail-import/{item_id}/file')
async def file_item(item_id: str, body: FileInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    # One filing at a time per item: a double click must not file the same mail twice.
    lock = FILING.setdefault(f"{user['account_id']}:{item_id}", asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, 'This file is already being filed. Wait a moment.')
    async with lock:
        try:
            return await _file_item(item_id, body, user, db)
        finally:
            FILING.pop(f"{user['account_id']}:{item_id}", None)


async def _file_item(item_id, body, user, db):
    """Approve as the chosen type: a bill goes to Bills, a PO / BOQ to Services & POs,
    a quotation to Quotations, anything else to the customer's files."""
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if item['status'] in ('removed', 'skipped'):
        raise HTTPException(409, 'This item was removed.')
    if item['kind'] not in importer.FILE_AS and body.kind == 'document' and body.customer_id in ('', item['customer_id']):
        # An approval mail stays with its PO: approving confirms it, nothing moves.
        return await approve(item_id, user, db) if item['status'] == 'review' else shaped(item)
    customer_id = body.customer_id or item['customer_id']
    if not customer_id:
        raise HTTPException(422, 'Choose the customer first.')
    customer = dict(await ledger.get_entity(db, owner, 'customer', customer_id))
    if body.kind == item['kind'] and customer_id == item['customer_id'] and item['status'] in ('approved', 'saved'):
        # Already filed in that place: approving again just confirms it; nothing is redone.
        await db.execute('UPDATE billing_mail_items SET reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?', (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
        await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'approve', {}, {'kind': body.kind, 'customer_id': customer_id})
        await db.commit()
        return shaped(await item_for(db, owner, item_id))
    await importer.file_as(db, owner, dict(item), body.kind, customer)
    item = await item_for(db, owner, item_id)
    await db.execute('UPDATE billing_mail_items SET reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?', (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
    await ledger.audit(db, owner, user['user_id'], 'mail_item', item_id, 'file', {'kind': item['kind'], 'status': item['status']}, {'kind': body.kind, 'customer_id': customer_id})
    await db.commit()
    return shaped(await item_for(db, owner, item_id))


MADE = ("SELECT l.id,l.customer_id,c.name AS customer_name,l.period,l.invoice_number,l.distributor_invoice,l.customer_amount,l.distributor_amount,l.status "
        "FROM billing_ledger l LEFT JOIN billing_customers c ON c.owner_id=l.owner_id AND c.id=l.customer_id WHERE l.owner_id=? AND l.updated_by=?")


@router.get('/mail-import/made-entries')
async def made_entries(user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Monthly billing entries that mail import made and no person has edited since."""
    async with db.execute(MADE + ' ORDER BY c.name,l.period', (user['account_id'], importer.ACTOR)) as cur:
        return {'items': [dict(r) for r in await cur.fetchall()]}


@router.post('/mail-import/made-entries/remove')
async def remove_made_entries(user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Take out of Monthly billing every entry mail import made that no person has
    edited. The bill files stay under Bills & uploads."""
    owner = user['account_id']
    async with db.execute(MADE, (owner, importer.ACTOR)) as cur:
        rows = [dict(r) for r in await cur.fetchall()]
    for r in rows:
        await db.execute('DELETE FROM billing_ledger WHERE owner_id=? AND id=? AND updated_by=?', (owner, r['id'], importer.ACTOR))
        await ledger.audit(db, owner, user['user_id'], 'entry', r['id'], 'delete', r, {'reason': 'made by mail import'})
    async with db.execute("SELECT id,fields,created FROM billing_mail_items WHERE owner_id=? AND created LIKE '%\"entry\"%'", (owner,)) as cur:
        for item in [dict(r) for r in await cur.fetchall()]:
            created = [c for c in json.loads(item['created'] or '[]') if c.get('type') != 'entry']
            fields = {k: v for k, v in json.loads(item['fields'] or '{}').items() if k != 'entry_id'}
            await db.execute('UPDATE billing_mail_items SET created=?,fields=? WHERE owner_id=? AND id=?', (json.dumps(created), json.dumps(fields), owner, item['id']))
    await db.commit()
    return {'removed': len(rows)}


@router.post('/mail-import/approve-all')
async def approve_all(user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    async with db.execute("SELECT id FROM billing_mail_items WHERE owner_id=? AND status='review'", (owner,)) as cursor:
        ids = [r[0] for r in await cursor.fetchall()]
    for key in ids:
        await approve(key, user, db)
    return {'approved': len(ids)}


@router.post('/mail-import/{item_id}/undo')
async def undo(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if item['status'] not in ('review', 'approved', 'saved'):
        raise HTTPException(409, 'Nothing to undo for this item.')
    removed = await importer.undo(db, owner, item)
    await db.execute("UPDATE billing_mail_items SET status='undone',created='[]',reviewed_by=?,reviewed_at=? WHERE owner_id=? AND id=?", (user.get('email') or user['user_id'], datetime.now(timezone.utc).isoformat(timespec='seconds'), owner, item_id))
    await db.commit()
    return {'removed': removed, 'item': shaped(await item_for(db, owner, item_id))}


@router.post('/mail-import/{item_id}/ignore')
async def ignore(item_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if item['status'] != 'unmatched':
        raise HTTPException(409, 'Undo the item instead.')
    await db.execute("UPDATE billing_mail_items SET status='ignored',reviewed_by=? WHERE owner_id=? AND id=?", (user.get('email') or user['user_id'], owner, item_id))
    await db.commit()
    return shaped(await item_for(db, owner, item_id))


@router.post('/mail-import/{item_id}/assign')
async def assign(item_id: str, body: AssignInput, user=Depends(require_workspace_admin), db=Depends(get_db), mail_token: str = Header(default='', alias='X-Billing-Mail-Token')):
    owner = user['account_id']
    item = await item_for(db, owner, item_id)
    if item['status'] not in ('unmatched', 'ignored'):
        raise HTTPException(409, 'This item was already imported. Undo it first to import it for another customer.')
    customer = await ledger.get_entity(db, owner, 'customer', body.customer_id)
    graph = await connected_graph(db, owner, mail_token)
    try:
        status = await importer.assign(db, owner, graph, item, dict(customer))
    finally:
        await graph.close()
    return {'status': status}


# ------------------------------------------------- optional background sync

def background_enabled():
    return bool(settings.BILLING_MAIL_APP_SYNC and settings.AZURE_CLIENT_ID and settings.AZURE_CLIENT_SECRET and settings.BILLING_MAIL_TENANT_ID)


async def sync_all(db_path):
    """Import for every workspace that connected a mailbox, using an app token."""
    token = await importer.app_token(settings.BILLING_MAIL_TENANT_ID, settings.AZURE_CLIENT_ID, settings.AZURE_CLIENT_SECRET)
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT owner_id, mailbox FROM billing_mail_sync WHERE mailbox<>'' AND connected=1") as cursor:
            boxes = [dict(r) for r in await cursor.fetchall()]
        for box in boxes:
            # The app token reads Foetron's tenant: only Foetron's own workspaces
            # are synced this way. Everyone else imports their mail when they
            # open the app (their own delegated sign-in).
            if box['owner_id'] in _running or not await workspace_config.is_home(box['owner_id']):
                continue
            _running.add(box['owner_id'])
            graph = importer.GraphMail(token, box['mailbox'])
            try:
                result = await importer.run(db, box['owner_id'], graph, mailbox=box['mailbox'])
                log.info('mail import finished', extra={'owner': box['owner_id'], 'review': result['review'], 'unmatched': result['unmatched']})
            except Exception:
                log.exception('mail import failed', extra={'owner': box['owner_id']})
            finally:
                _running.discard(box['owner_id'])
                await graph.close()


async def run_forever(db_path):
    """Every BILLING_MAIL_SYNC_MINUTES while the app runs. Off unless configured."""
    if not background_enabled():
        return
    await asyncio.sleep(60)
    while True:
        try:
            await sync_all(db_path)
        except Exception:
            log.exception('mail import background run failed')
        await asyncio.sleep(max(10, settings.BILLING_MAIL_SYNC_MINUTES) * 60)
