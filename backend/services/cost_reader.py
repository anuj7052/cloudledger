"""Sign in to customer tenants as Foetron's cost-reader app, with no secret.

The App Service's user-assigned managed identity is a federated credential on
the multi-tenant cost-reader app registration. To reach a customer tenant:

  1. ask the managed identity for a token for api://AzureADTokenExchange;
  2. hand that token to the customer tenant's token endpoint as the client
     assertion for the cost-reader app;
  3. use the returned token (management.azure.com) for Cost Management and
     Resource Graph reads. Access is read-only: the customer's admin consented
     and gave the app reader roles, nothing more.

It only works for tenants whose admin has approved the app. The two client ids
come from app settings (COST_READER_CLIENT_ID, COST_READER_MI_CLIENT_ID); they
are identifiers, not secrets, but they still live in the app settings rather
than in the code. Tokens are kept in memory only and never logged.

The managed identity is Foetron's own, so only home workspaces (Foetron's
tenant, platform admins) may connect tenants this way. Anyone else would be
borrowing Foetron's access to Foetron's customers.
"""
import asyncio
import os
import re
import time

import httpx

from core.config import settings

EXCHANGE = 'api://AzureADTokenExchange'
SCOPE = 'https://management.azure.com/.default'
GUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
_cache: dict = {}   # tenant -> (access_token, expires_at epoch)
_lock = asyncio.Lock()


class CostReaderError(Exception):
    """A plain-language reason the cost-reader sign-in did not work."""


def app_id() -> str:
    return (settings.COST_READER_CLIENT_ID or '').strip()


def identity_id() -> str:
    return (settings.COST_READER_MI_CLIENT_ID or '').strip()


def configured() -> bool:
    return bool(GUID.match(app_id()) and GUID.match(identity_id()))


def _listed() -> dict:
    """Tenants named in the COST_READER_TENANTS app setting: {tenant_id: name}."""
    found = {}
    for part in (settings.COST_READER_TENANTS or '').replace(',', ';').split(';'):
        tenant, _, name = part.strip().partition('=')
        tenant = tenant.strip().lower()
        if GUID.match(tenant):
            found[tenant] = name.strip()[:120] or tenant
    return found


def preset() -> dict:
    """Approved customer tenants, {tenant_id: name}: the app setting plus every tenant
    found in Key Vault whose admin approved the app (see discover)."""
    if not configured():
        return {}
    return {**_listed(), **_found['approved']}


# ── Discovery: tenants listed in Key Vault, checked against the approval ────

ANY_GUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.I)
_found = {'at': 0.0, 'approved': {}, 'waiting': {}, 'errors': [], 'names': {}, 'from_customers': 0, 'tried': {}}

# Customers' own mail domains point to their Microsoft tenant. Domains of
# personal mail services never do, so they are not looked up.
FREE_MAIL = {'gmail.com', 'googlemail.com', 'yahoo.com', 'yahoo.co.in', 'outlook.com', 'hotmail.com', 'live.com',
             'msn.com', 'icloud.com', 'me.com', 'aol.com', 'rediffmail.com', 'protonmail.com', 'proton.me',
             'zoho.com', 'zohomail.in', 'yandex.com', 'gmx.com', 'mail.com', 'foetron.com'}
DOMAIN = re.compile(r'^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$')
DOMAIN_TABLE = """CREATE TABLE IF NOT EXISTS cost_reader_domains (
    domain TEXT PRIMARY KEY, tenant_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL DEFAULT '')"""
DOMAIN_RECHECK_DAYS = 7
DOMAINS_PER_RUN = 300
RETRY_UNAPPROVED_SECONDS = 3600


def parse_tenants(text) -> dict:
    """Tenant ids (and names) in a secret's value: JSON (a list of ids or of
    {tenant_id, name} objects, or {id: name}) or lines like "id=Name" / "Name, id"."""
    import json
    found = {}

    def add(tenant, name=''):
        tenant = str(tenant or '').strip().lower()
        if GUID.match(tenant):
            name = str(name or '').strip()[:120]
            if name or tenant not in found:
                found[tenant] = name

    def walk(value):
        if isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, dict):
            tid = next((value[k] for k in ('tenant_id', 'tenantId', 'tenant', 'id') if k in value and isinstance(value[k], str)), '')
            if tid and GUID.match(tid.strip()):
                add(tid, next((value[k] for k in ('name', 'tenant_name', 'displayName', 'customer') if isinstance(value.get(k), str)), ''))
                return
            for k, v in value.items():
                if GUID.match(str(k).strip()):
                    add(k, v if isinstance(v, str) else '')
                elif isinstance(v, (list, dict)):
                    walk(v)
        elif isinstance(value, str):
            for part in re.split(r'[\n;]+', value):
                for m in ANY_GUID.finditer(part):
                    add(m.group(0), ANY_GUID.sub('', part).strip(' =:,|-\t"\''))
    text = (text or '').strip()
    try:
        walk(json.loads(text))
    except ValueError:
        walk(text)
    return found


async def _vault_listed() -> tuple:
    from services import crm_vault
    url = settings.COST_READER_VAULT_URL or settings.FRESHSALES_VAULT_URL
    values, tags, errors = await crm_vault.read_named(
        url, names=[settings.COST_READER_TENANTS_SECRET], prefix=settings.COST_READER_TENANT_PREFIX)
    if not settings.COST_READER_VAULT_URL:
        # Borrowing the CRM vault is a best effort: no list there is not a problem
        # worth showing. Warnings appear once a vault is set up for the list.
        errors = []
    found = {}
    for name, value in values.items():
        part = parse_tenants(value)
        tag = tags.get(name) or {}
        tag_tenant = (tag.get('tenant_id') or tag.get('tenantId') or '').strip().lower()
        if GUID.match(tag_tenant):
            part.setdefault(tag_tenant, '')
        if len(part) == 1 and tag.get('name'):
            part = {k: tag['name'][:120] for k in part}
        for k, v in part.items():
            if v or k not in found:
                found[k] = v
    return found, errors


async def _tenant_name(access_token, tenant_id) -> str:
    """The tenant's display name, read with its own token (ARM /tenants)."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get('https://management.azure.com/tenants', params={'api-version': '2022-12-01'},
                                 headers={'Authorization': f'Bearer {access_token}'})
        if r.is_error:
            return ''
        for t in r.json().get('value') or []:
            if (t.get('tenantId') or '').lower() == tenant_id:
                return (t.get('displayName') or '').strip()[:120]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return ''


def domain_of(value) -> str:
    value = (value or '').strip().lower()
    value = value.rsplit('@', 1)[-1] if '@' in value else value
    value = re.sub(r'^https?://', '', value).split('/')[0].removeprefix('www.')
    return value if DOMAIN.match(value) and value not in FREE_MAIL else ''


async def _lookup_domain(client, domain) -> str:
    """The Microsoft tenant a domain belongs to (Microsoft's public sign-in
    metadata; nothing but the domain is sent), or '' when it has none."""
    try:
        r = await client.get(f'https://login.microsoftonline.com/{domain}/v2.0/.well-known/openid-configuration')
        if r.status_code != 200:
            return ''
        m = ANY_GUID.search(r.json().get('issuer') or '')
        return m.group(0).lower() if m else ''
    except (httpx.HTTPError, ValueError):
        return None  # try again next run


async def _customer_tenants(db) -> dict:
    """{tenant_id: customer name} for the home workspaces' customers, found from
    their mail and CRM domains. Each domain is looked up once a week."""
    from datetime import datetime, timedelta, timezone
    from services import workspace_config
    await db.execute(DOMAIN_TABLE)
    homes = []
    async with db.execute('SELECT id FROM users WHERE owner_id IS NULL') as cursor:
        for r in await cursor.fetchall():
            if await workspace_config.is_home(r[0]):
                homes.append(r[0])
    names = {}
    for owner in homes:
        queries = (
            ('SELECT COALESCE(NULLIF(crm_name, \'\'), name), contact_email, crm_domains FROM billing_customers WHERE owner_id=?', True),
            ('SELECT c.name, d.domain, \'\' FROM billing_crm_contacts d JOIN billing_customers c ON c.id=d.customer_id AND c.owner_id=d.owner_id WHERE d.owner_id=?', False),
        )
        for sql, _ in queries:
            try:
                async with db.execute(sql, (owner,)) as cursor:
                    rows = await cursor.fetchall()
            except Exception:  # noqa: BLE001  (billing tables not created yet)
                rows = []
            for name, mail, extra in rows:
                for d in [mail, *(extra or '').split(',')]:
                    d = domain_of(d)
                    if d:
                        names.setdefault(d, (name or '').strip()[:120])
    if not names:
        return {}
    known = {}
    async with db.execute('SELECT domain, tenant_id, checked_at FROM cost_reader_domains') as cursor:
        for r in await cursor.fetchall():
            known[r[0]] = (r[1], r[2])
    stale = (datetime.now(timezone.utc) - timedelta(days=DOMAIN_RECHECK_DAYS)).isoformat()
    todo = [d for d in sorted(names) if d not in known or (known[d][1] or '') < stale][:DOMAINS_PER_RUN]
    if todo:
        gate = asyncio.Semaphore(8)
        async with httpx.AsyncClient(timeout=10) as client:
            async def one(d):
                async with gate:
                    return d, await _lookup_domain(client, d)
            stamp = datetime.now(timezone.utc).isoformat()
            for d, tenant in await asyncio.gather(*(one(d) for d in todo)):
                if tenant is None:
                    continue
                known[d] = (tenant, stamp)
                await db.execute(
                    'INSERT INTO cost_reader_domains(domain, tenant_id, name, checked_at) VALUES(?,?,?,?) '
                    'ON CONFLICT(domain) DO UPDATE SET tenant_id=excluded.tenant_id, name=excluded.name, checked_at=excluded.checked_at',
                    (d, tenant, names[d], stamp))
        await db.commit()
    found = {}
    for d, name in names.items():
        tenant = (known.get(d) or ('', ''))[0]
        if GUID.match(tenant or '') and tenant not in found:
            found[tenant] = name
    return found


async def discover(db=None) -> dict:
    """Find every customer tenant whose admin approved the app, with no list to keep:
    tenants named in Key Vault or COST_READER_TENANTS, plus the tenants behind the
    home workspace's customers' domains. Run before every background read, so a
    customer whose admin approves is read in the next 15-minute run."""
    if not configured():
        return {}
    candidates, errors = await _vault_listed()
    for tenant, name in _listed().items():
        candidates.setdefault(tenant, name if name != tenant else '')
    listed = set(candidates)
    from_customers = {}
    if db is not None:
        try:
            from_customers = await _customer_tenants(db)
        except Exception:  # noqa: BLE001
            errors.append("Customers' Microsoft tenants could not be looked up this time.")
    for tenant, name in from_customers.items():
        candidates.setdefault(tenant, name)
    approved, waiting = {}, {}
    now = time.time()
    for tenant, name in candidates.items():
        # A tenant that refused recently is asked again once an hour, not every run.
        if tenant not in _found['approved'] and now - _found['tried'].get(tenant, 0) < RETRY_UNAPPROVED_SECONDS:
            if tenant in _found['waiting']:
                waiting[tenant] = _found['waiting'][tenant]
            continue
        try:
            access = await token(tenant)
        except CostReaderError as exc:
            _found['tried'][tenant] = now
            if tenant in listed:
                waiting[tenant] = {'name': name or _found['names'].get(tenant, ''), 'reason': str(exc)}
            continue
        _found['tried'].pop(tenant, None)
        known = _found['names'].get(tenant)
        if not known:
            known = await _tenant_name(access, tenant) or name or tenant
        _found['names'][tenant] = known
        approved[tenant] = known
    _found.update(at=now, approved=approved, waiting=waiting, errors=errors, from_customers=len(from_customers))
    return approved


def discovery() -> dict:
    """What the last discovery found, for the Settings page (ids and names only)."""
    return {
        'checked_at': _found['at'],
        'approved': len(_found['approved']),
        'customer_tenants_checked': _found['from_customers'],
        'waiting': [{'tenant_id': k, **v} for k, v in sorted(_found['waiting'].items())],
        'errors': list(_found['errors']),
    }


def consent_url(tenant_id: str = 'organizations') -> str:
    """The link a customer's admin opens to approve the cost-reader app."""
    if not configured():
        return ''
    tenant = tenant_id if GUID.match(tenant_id or '') else 'organizations'
    return f'https://login.microsoftonline.com/{tenant}/adminconsent?client_id={app_id()}'


async def _assertion() -> str:
    """A managed-identity token for the federated exchange."""
    endpoint, header = os.getenv('IDENTITY_ENDPOINT'), os.getenv('IDENTITY_HEADER')
    if not (endpoint and header):
        raise CostReaderError('The cost-reader sign-in only works inside the App Service (no managed identity here).')
    params = {'resource': EXCHANGE, 'api-version': '2019-08-01', 'client_id': identity_id()}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(endpoint, headers={'X-IDENTITY-HEADER': header}, params=params)
        if r.is_error:
            # A system-assigned identity may not accept its own client_id here.
            # Entra still checks the token's subject against the federated
            # credential, so asking for the default identity cannot widen access.
            params.pop('client_id')
            r = await client.get(endpoint, headers={'X-IDENTITY-HEADER': header}, params=params)
    if r.is_error:
        raise CostReaderError('The app managed identity could not get a token for the cost-reader app.')
    return r.json()['access_token']


async def token(tenant_id: str) -> str:
    """A management token for a customer tenant, cached until 5 minutes before it ends."""
    if not configured():
        raise CostReaderError('The cost-reader app is not set up on this server.')
    if not GUID.match(tenant_id or ''):
        raise CostReaderError('Tenant ID must be a GUID.')
    tenant_id = tenant_id.lower()
    hit = _cache.get(tenant_id)
    if hit and hit[1] - 300 > time.time():
        return hit[0]
    async with _lock:
        hit = _cache.get(tenant_id)
        if hit and hit[1] - 300 > time.time():
            return hit[0]
        assertion = await _assertion()
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                f'https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token',
                data={'grant_type': 'client_credentials', 'client_id': app_id(), 'scope': SCOPE,
                      'client_assertion_type': 'urn:ietf:params:oauth:client-assertion-type:jwt-bearer',
                      'client_assertion': assertion})
        if r.is_error:
            raise CostReaderError(_reason(r))
        body = r.json()
        _cache[tenant_id] = (body['access_token'], time.time() + int(body.get('expires_in') or 3600))
        return body['access_token']


def _reason(response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    codes = body.get('error_codes') or []
    if 7000229 in codes or 65001 in codes or 700016 in codes:
        return "This customer's admin has not approved the cost-reader app yet. Send them the approval link."
    if 90002 in codes or 90072 in codes:
        return 'No tenant with that ID was found, or it does not accept this app.'
    return f"Microsoft refused the sign-in ({body.get('error') or response.status_code})."


def forget(tenant_id: str):
    _cache.pop((tenant_id or '').lower(), None)
