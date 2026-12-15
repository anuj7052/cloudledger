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


def preset() -> dict:
    """Approved customer tenants from COST_READER_TENANTS: {tenant_id: name}."""
    found = {}
    for part in (settings.COST_READER_TENANTS or '').replace(',', ';').split(';'):
        tenant, _, name = part.strip().partition('=')
        tenant = tenant.strip().lower()
        if GUID.match(tenant):
            found[tenant] = name.strip()[:120] or tenant
    return found if configured() else {}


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
