"""What each workspace connects for itself: storage, CRM, OCR, reminder mail, PO library.

Every workspace uses its own connections. The resources configured in the app
settings (Foetron's Blob account, Freshsales / Freshdesk keys in Key Vault,
Document Intelligence, the reminder sender, the SharePoint PO site and the
app-wide mailbox sync) are "shared" and only ever serve the home workspaces:
owners in HOME_TENANT_IDS (Foetron's Entra tenant) or platform admins
(ADMIN_EMAILS). Anyone else who registers gets nothing of those: no files in
Foetron's storage, no search of Foetron's CRM, no mail from Foetron's sender.

Secrets are saved encrypted (secret_box) and never returned to the browser.
"""
import json
import re
import time
from urllib.parse import parse_qs, urlparse

import aiosqlite
import httpx
from fastapi import HTTPException

from core import db as db_module
from core.config import settings
from services import secret_box

SECTIONS = ('storage', 'freshsales', 'freshdesk', 'ocr', 'mail', 'po_site')
SECRETS = {'storage': 'sas', 'freshsales': 'key', 'freshdesk': 'key', 'ocr': 'key', 'mail': 'connection_string'}
_cache: dict = {}
_home: dict = {}
TTL = 60


def _home_tenants():
    return {t.strip().lower() for t in (settings.HOME_TENANT_IDS or '').split(',') if t.strip()}


async def _connect():
    db = await aiosqlite.connect(db_module.DB_PATH)
    db.row_factory = aiosqlite.Row
    return db


async def is_home(owner) -> bool:
    """May this workspace use the shared (app settings) resources?"""
    owner = int(owner)
    tenants = _home_tenants()
    if not tenants and not settings.is_production:
        return True  # local development and tests: one workspace, the developer's
    hit = _home.get(owner)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    db = await _connect()
    try:
        async with db.execute('SELECT azure_tenant_id, role, email FROM users WHERE id=?', (owner,)) as cursor:
            row = await cursor.fetchone()
    finally:
        await db.close()
    if not row:
        home = False
    else:
        home = (row['azure_tenant_id'] or '').lower() in tenants or row['role'] == 'admin' \
            or (row['email'] or '').strip().lower() in settings.admin_emails_list
    _home[owner] = (time.time(), home)
    return home


async def get(owner) -> dict:
    """The workspace's own connections, decrypted. {} when none."""
    owner = int(owner)
    hit = _cache.get(owner)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    db = await _connect()
    try:
        async with db.execute('SELECT sealed FROM billing_workspace_settings WHERE owner_id=?', (owner,)) as cursor:
            row = await cursor.fetchone()
    finally:
        await db.close()
    data = {}
    if row:
        plain = secret_box.open_(owner, row['sealed'])
        data = json.loads(plain) if plain else {'_unreadable': True}
    _cache[owner] = (time.time(), data)
    return data


def forget(owner=None):
    if owner is None:
        _cache.clear()
        _home.clear()
    else:
        _cache.pop(int(owner), None)
        _home.pop(int(owner), None)


async def save(db, owner, section, value, actor):
    """Replace one section (value None removes it). Caller commits."""
    data = {k: v for k, v in (await get(owner)).items() if not k.startswith('_')}
    if value is None:
        data.pop(section, None)
    else:
        data[section] = value
    await db.execute('INSERT INTO billing_workspace_settings(owner_id, sealed, updated_by) VALUES(?,?,?) '
                     'ON CONFLICT(owner_id) DO UPDATE SET sealed=excluded.sealed, updated_by=excluded.updated_by, updated_at=CURRENT_TIMESTAMP',
                     (int(owner), secret_box.seal(owner, json.dumps(data)), str(actor)[:200]))
    forget(owner)


# ---- Validation: only Azure / Freshworks hosts are ever called -------------

def parse_storage(url):
    """A container SAS URL -> {account, container, sas}. Rejects anything that is not Azure Blob."""
    p = urlparse((url or '').strip())
    m = re.fullmatch(r'([a-z0-9]{3,24})\.blob\.core\.windows\.net', p.hostname or '')
    container = p.path.strip('/')
    if p.scheme != 'https' or not m or p.username or p.password or p.port or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]', container) or '--' in container:
        raise HTTPException(422, 'Paste a container SAS URL like https://ACCOUNT.blob.core.windows.net/CONTAINER?sv=…&sig=…')
    q = parse_qs(p.query)
    if not q.get('sig'):
        raise HTTPException(422, 'The URL has no SAS token (sig=…). Generate a SAS for the container and paste the full URL.')
    perms = (q.get('sp') or [''])[0]
    if not all(x in perms for x in 'rwd'):
        raise HTTPException(422, 'The SAS needs Read, Write and Delete permissions (Create and List are recommended).')
    return {'account': m.group(1), 'container': container, 'sas': p.query, 'expires': (q.get('se') or [''])[0][:25]}


def parse_domain(domain, kind):
    d = re.sub(r'^https?://', '', (domain or '').strip().lower()).strip('/')
    ok = r'[a-z0-9-]+\.(freshsales\.io|myfreshworks\.com)' if kind == 'freshsales' else r'[a-z0-9-]+\.(freshdesk\.com|myfreshworks\.com)'
    if not re.fullmatch(ok, d):
        raise HTTPException(422, 'Enter your Freshsales domain, e.g. yourcompany.freshsales.io' if kind == 'freshsales' else 'Enter your Freshdesk domain, e.g. yourcompany.freshdesk.com')
    return d


def parse_ocr_endpoint(url):
    p = urlparse((url or '').strip())
    if p.scheme != 'https' or p.username or p.password or p.query or p.fragment or p.path not in ('', '/') \
            or not (p.hostname or '').endswith(('.cognitiveservices.azure.com', '.api.cognitive.microsoft.com')):
        raise HTTPException(422, 'Enter the Document Intelligence endpoint, e.g. https://NAME.cognitiveservices.azure.com/')
    return f'https://{p.hostname}'


def parse_acs(connection_string, sender):
    parts = dict(x.split('=', 1) for x in (connection_string or '').strip().split(';') if '=' in x)
    host = urlparse(parts.get('endpoint', '')).hostname or ''
    if not host.endswith('.communication.azure.com') or not parts.get('accesskey'):
        raise HTTPException(422, 'Paste the Azure Communication Services connection string (endpoint=https://….communication.azure.com/;accesskey=…).')
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', (sender or '').strip()):
        raise HTTPException(422, 'Enter the sender address verified in your Communication Services email domain.')
    return connection_string.strip(), sender.strip()


def parse_site(url):
    p = urlparse((url or '').strip())
    if p.scheme != 'https' or not (p.hostname or '').endswith('.sharepoint.com') or p.username or p.password:
        raise HTTPException(422, 'Enter a SharePoint site URL, e.g. https://yourcompany.sharepoint.com/sites/Finance')
    return f'https://{p.hostname}{p.path.rstrip("/")}'


async def check_storage(cfg):
    """Write, read and delete a small test file with the SAS."""
    base = f"https://{cfg['account']}.blob.core.windows.net/{cfg['container']}/.cloudledger-connection-test"
    headers = {'x-ms-version': '2023-11-03'}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            put = await client.put(f"{base}?{cfg['sas']}", content=b'ok', headers={**headers, 'x-ms-blob-type': 'BlockBlob'})
            if put.status_code in (401, 403):
                raise HTTPException(422, 'Storage refused the SAS (expired, wrong permissions, or the storage firewall blocks this app).')
            if put.status_code == 404:
                raise HTTPException(422, 'That container does not exist in the storage account.')
            put.raise_for_status()
            (await client.get(f"{base}?{cfg['sas']}", headers=headers)).raise_for_status()
            await client.delete(f"{base}?{cfg['sas']}", headers=headers)
    except httpx.HTTPError:
        raise HTTPException(422, 'Could not reach the storage account with that SAS. Check the URL and the storage firewall.') from None


async def check_freshsales(domain, key):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f'https://{domain}/api/selector/owners', headers={'Authorization': f'Token token={key}'})
    except httpx.HTTPError:
        raise HTTPException(422, 'Could not reach that Freshsales domain.') from None
    if r.status_code in (401, 403):
        raise HTTPException(422, 'Freshsales refused that API key.')
    if r.is_error:
        raise HTTPException(422, f'Freshsales answered HTTP {r.status_code}. Check the domain.')


async def check_freshdesk(domain, key):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f'https://{domain}/api/v2/agents/me', auth=(key, 'X'))
    except httpx.HTTPError:
        raise HTTPException(422, 'Could not reach that Freshdesk domain.') from None
    if r.status_code == 401:
        raise HTTPException(422, 'Freshdesk refused that API key.')
    if r.status_code == 403:
        raise HTTPException(422, 'Freshdesk accepted the key but its agent has no access. Use the key of an active, full-time agent.')
    if r.is_error:
        raise HTTPException(422, f'Freshdesk answered HTTP {r.status_code}. Check the domain.')


async def check_ocr(endpoint, key):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(f'{endpoint}/documentintelligence/documentModels', params={'api-version': '2024-11-30'}, headers={'Ocp-Apim-Subscription-Key': key})
    except httpx.HTTPError:
        raise HTTPException(422, 'Could not reach that Document Intelligence endpoint.') from None
    if r.status_code in (401, 403):
        raise HTTPException(422, 'Document Intelligence refused that key.')
    if r.is_error:
        raise HTTPException(422, f'Document Intelligence answered HTTP {r.status_code}.')


# ---- What the rest of the app asks for --------------------------------------

async def ocr(owner):
    """(endpoint, key) to use for this workspace, or None."""
    own = (await get(owner)).get('ocr')
    if own:
        return own['endpoint'], own['key']
    if await is_home(owner) and settings.BILLING_OCR_ENDPOINT and settings.BILLING_OCR_KEY:
        return settings.BILLING_OCR_ENDPOINT, settings.BILLING_OCR_KEY
    return None


async def mail_sender(owner):
    """(connection string, sender) for reminder mails, or None."""
    own = (await get(owner)).get('mail')
    if own:
        return own['connection_string'], own['sender']
    if await is_home(owner) and settings.ACS_CONNECTION_STRING and settings.ACS_SENDER:
        return settings.ACS_CONNECTION_STRING, settings.ACS_SENDER
    return None


async def po_site(owner):
    own = (await get(owner)).get('po_site')
    if own:
        return own['url']
    if await is_home(owner):
        return settings.BILLING_PO_SHAREPOINT_SITE.strip()
    return ''


async def public(owner):
    """What the settings page shows: what is connected and where from. No secrets."""
    data = await get(owner)
    home = await is_home(owner)
    out = {'home': home, 'unreadable': bool(data.get('_unreadable'))}
    s = data.get('storage')
    out['storage'] = {'source': 'own', 'account': s['account'], 'container': s['container'], 'expires': s.get('expires', '')} if s else \
        {'source': 'shared' if home and settings.BILLING_BLOB_ACCOUNT else 'none'}
    for kind in ('freshsales', 'freshdesk'):
        v = data.get(kind)
        out[kind] = {'source': 'own', 'domain': v['domain']} if v else {'source': 'shared' if home else 'none'}
    v = data.get('ocr')
    out['ocr'] = {'source': 'own', 'endpoint': v['endpoint']} if v else {'source': 'shared' if home and settings.BILLING_OCR_KEY else 'none'}
    v = data.get('mail')
    out['mail'] = {'source': 'own', 'sender': v['sender']} if v else {'source': 'shared' if home and settings.ACS_CONNECTION_STRING else 'none'}
    v = data.get('po_site')
    out['po_site'] = {'source': 'own', 'url': v['url']} if v else {'source': 'shared' if home and settings.BILLING_PO_SHAREPOINT_SITE.strip() else 'none'}
    out['mail_app_sync'] = home and bool(settings.BILLING_MAIL_APP_SYNC)
    return out
