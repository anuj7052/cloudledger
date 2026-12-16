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
_found = {'at': 0.0, 'approved': {}, 'waiting': {}, 'errors': [], 'names': {}}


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


async def discover() -> dict:
    """Read the tenant list (app setting + Key Vault) and keep the tenants whose admin
    approved the app. Run before every background read, so a customer added to
    Key Vault (or one whose admin approves later) is read on the next run."""
    if not configured():
        return {}
    candidates, errors = await _vault_listed()
    for tenant, name in _listed().items():
        candidates.setdefault(tenant, name if name != tenant else '')
    approved, waiting = {}, {}
    for tenant, name in candidates.items():
        try:
            access = await token(tenant)
        except CostReaderError as exc:
            waiting[tenant] = {'name': name or _found['names'].get(tenant, ''), 'reason': str(exc)}
            continue
        if not name:
            name = _found['names'].get(tenant) or await _tenant_name(access, tenant)
        name = name or tenant
        _found['names'][tenant] = name
        approved[tenant] = name
    _found.update(at=time.time(), approved=approved, waiting=waiting, errors=errors)
    return approved


def discovery() -> dict:
    """What the last discovery found, for the Settings page (ids and names only)."""
    return {
        'checked_at': _found['at'],
        'approved': len(_found['approved']),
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
