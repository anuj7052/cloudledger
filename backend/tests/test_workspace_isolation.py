"""A workspace that registers uses only its own storage / CRM / OCR / mail; nothing of Foetron's."""
import pytest

from routers import billing_reminders, billing_workspace as routes
from services import billing_blob as blob, billing_crm as crm, secret_box, workspace_config as wc
from tests.test_billing_ledger import db  # noqa: F401  (fixture)

FOETRON = '99602a89-c774-49bf-9da7-88879da51dc6'
OTHER_ADMIN = {'account_id': 2, 'user_id': 'two', 'actor_id': 2, 'can_administer': True}
SAS = 'https://acmefiles.blob.core.windows.net/billing?sv=2024-11-04&ss=b&sp=rwdlc&se=2027-12-31T00:00:00Z&sig=SECRETSIG123'


@pytest.fixture
def shared(monkeypatch, db):  # noqa: F811
    """App settings as in production: Foetron's resources configured, workspace 1 in Foetron's tenant."""
    monkeypatch.setattr(wc.settings, 'ENVIRONMENT', 'production')
    monkeypatch.setattr(wc.settings, 'HOME_TENANT_IDS', FOETRON)
    monkeypatch.setattr(wc.settings, 'ADMIN_EMAILS', '')
    for name, value in {'BILLING_BLOB_ACCOUNT': 'cloudledgerbilling9f0625', 'BILLING_BLOB_CONTAINER': 'billing-documents',
                        'FRESHSALES_API_KEY': 'foetron-fs', 'FRESHDESK_API_KEY': 'foetron-fd', 'FRESHSALES_VAULT_URL': '',
                        'BILLING_OCR_ENDPOINT': 'https://foetron.cognitiveservices.azure.com', 'BILLING_OCR_KEY': 'foetron-ocr',
                        'ACS_CONNECTION_STRING': 'endpoint=https://foetron.communication.azure.com/;accesskey=x', 'ACS_SENDER': 'billing@foetron.com',
                        'BILLING_PO_SHAREPOINT_SITE': 'https://foetron.sharepoint.com/sites/PO', 'BILLING_TEST_MAIL_TO': 'test@foetron.com'}.items():
        monkeypatch.setattr(wc.settings, name, value)
    crm._vault_keys.clear()
    wc.forget()
    yield db
    wc.forget()


async def set_tenant(db, owner, tenant, role='user'):  # noqa: F811
    await db.execute('UPDATE users SET azure_tenant_id=?, role=? WHERE id=?', (tenant, role, owner))
    await db.commit()
    wc.forget()


def test_secrets_are_bound_to_their_workspace():
    sealed = secret_box.seal(2, 'top-secret')
    assert 'top-secret' not in sealed and secret_box.open_(2, sealed) == 'top-secret'
    assert secret_box.open_(1, sealed) is None and secret_box.open_(2, 'garbage') is None


@pytest.mark.asyncio
async def test_new_workspace_gets_nothing_of_foetrons(shared):
    db = shared
    await set_tenant(db, 1, FOETRON)
    await set_tenant(db, 2, '11111111-2222-3333-4444-555555555555')
    assert await wc.is_home(1) and not await wc.is_home(2)
    # Foetron's workspace keeps the shared setup.
    assert (await blob.target(1)).shared and (await crm.creds(1)).fs_ok
    assert await wc.ocr(1) and await wc.mail_sender(1) and await wc.po_site(1)
    # Anyone else: no storage, no CRM, no OCR, no sender, no PO site, no test-inbox redirect.
    with pytest.raises(blob.HTTPException) as err:
        await blob.target(2)
    assert err.value.status_code == 409
    with pytest.raises(blob.HTTPException):
        await blob.upload(2, 'c1', 'crm', 'snapshot', 'crm.json.gz', b'x')
    c = await crm.creds(2)
    assert not c.fs_ok and not c.fd_ok and 'Settings' in c.fs_message and c.fs_key == '' and c.fd_key == ''
    with pytest.raises(crm.HTTPException):
        crm.Freshsales(c)
    assert await wc.ocr(2) is None and await wc.mail_sender(2) is None and await wc.po_site(2) == ''
    assert await billing_reminders.test_to(2) == '' and await billing_reminders.test_to(1) == 'test@foetron.com'
    view = await wc.public(2)
    assert not view['home'] and {view[k]['source'] for k in ('storage', 'freshsales', 'freshdesk', 'ocr', 'mail', 'po_site')} == {'none'}


@pytest.mark.asyncio
async def test_platform_admin_counts_as_home(shared):
    await set_tenant(shared, 2, 'some-other-tenant', role='admin')
    assert await wc.is_home(2)


@pytest.mark.asyncio
async def test_own_connections_are_used_encrypted_and_never_returned(shared, monkeypatch):
    db = shared
    await set_tenant(db, 1, FOETRON)
    await set_tenant(db, 2, 'other-tenant')
    checked = []

    async def ok_storage(cfg):
        checked.append(cfg['account'])

    async def ok_fs(domain, key):
        checked.append(domain)
    monkeypatch.setattr(wc, 'check_storage', ok_storage)
    monkeypatch.setattr(wc, 'check_freshsales', ok_fs)
    view = await routes.save('storage', routes.ConnectionInput(url=SAS), OTHER_ADMIN, db)
    view = await routes.save('freshsales', routes.ConnectionInput(domain='acme.freshsales.io', key='acme-own-key-123'), OTHER_ADMIN, db)
    assert checked == ['acmefiles', 'acme.freshsales.io']
    assert view['storage'] == {'source': 'own', 'account': 'acmefiles', 'container': 'billing', 'expires': '2027-12-31T00:00:00Z'}
    assert 'SECRETSIG123' not in str(view) and 'acme-own-key-123' not in str(view)
    async with db.execute('SELECT sealed FROM billing_workspace_settings WHERE owner_id=2') as cur:
        sealed = (await cur.fetchone())[0]
    assert 'SECRETSIG123' not in sealed and 'acme-own-key-123' not in sealed
    async with db.execute("SELECT before_json, after_json FROM billing_changes WHERE owner_id=2 AND entity_type='connection'") as cur:
        audit = str([tuple(r) for r in await cur.fetchall()])
    assert 'acmefiles' in audit and 'SECRETSIG123' not in audit and 'acme-own-key-123' not in audit
    t = await blob.target(2)
    assert (t.base, t.shared) == ('https://acmefiles.blob.core.windows.net/billing', False) and 'sig=SECRETSIG123' in t.sas
    c = await crm.creds(2)
    assert (c.fs_domain, c.fs_key, c.shared) == ('acme.freshsales.io', 'acme-own-key-123', False) and not c.fd_ok
    # Workspace 1 is untouched by workspace 2's settings.
    assert (await blob.target(1)).shared and (await crm.creds(1)).fs_key == 'foetron-fs'
    await routes.remove('storage', OTHER_ADMIN, db)
    with pytest.raises(blob.HTTPException):
        await blob.target(2)


def test_only_azure_and_freshworks_hosts_are_accepted():
    for bad in ('https://evil.com/billing?sig=x&sp=rwd', 'http://acme.blob.core.windows.net/c?sig=x&sp=rwd',
                'https://acme.blob.core.windows.net.evil.com/c?sig=x&sp=rwd', 'https://acme.blob.core.windows.net/c?sp=rwd',
                'https://acme.blob.core.windows.net/c?sig=x&sp=r', 'https://user:pw@acme.blob.core.windows.net/c?sig=x&sp=rwd'):
        with pytest.raises(wc.HTTPException):
            wc.parse_storage(bad)
    for bad in ('evil.com', 'acme.freshsales.io.evil.com', '169.254.169.254', 'localhost'):
        with pytest.raises(wc.HTTPException):
            wc.parse_domain(bad, 'freshsales')
        with pytest.raises(wc.HTTPException):
            wc.parse_domain(bad, 'freshdesk')
    assert wc.parse_domain('https://Acme.freshdesk.com/', 'freshdesk') == 'acme.freshdesk.com'
    with pytest.raises(wc.HTTPException):
        wc.parse_ocr_endpoint('https://evil.com')
    with pytest.raises(wc.HTTPException):
        wc.parse_acs('endpoint=https://evil.com/;accesskey=x', 'a@b.com')
    with pytest.raises(wc.HTTPException):
        wc.parse_site('https://evil.com/sites/x')
    assert crm.fs_api('acme.myfreshworks.com') == 'https://acme.myfreshworks.com/crm/sales/api'


def test_every_billing_table_belongs_to_a_workspace():
    """A billing table without owner_id would be shared by every workspace."""
    import re as _re
    from services.billing_schema import SCHEMAS
    shared = {'billing_distributors_default'}
    missing = [name for name, sql in SCHEMAS.items() if name not in shared and not _re.search(r'\bowner_id\b', sql)]
    assert missing == [], f'Tables without owner_id: {missing}'
