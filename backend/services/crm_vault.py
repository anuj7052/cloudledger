"""Read the Freshsales / Freshdesk keys from Azure Key Vault (same vault and
secret names as Customer360 Hub and the foetroncrm-sync function app).

In Azure the app's managed identity is used; in local development the
signed-in az CLI. Keys stay in memory only (refreshed hourly) and are never
logged or returned.
"""
import asyncio
import json
import os
import time
from urllib.parse import quote, urlparse

import httpx

from core.config import settings

API_VERSION = '7.4'
REFRESH_SECONDS = 3600
_state = {'at': 0.0, 'keys': {}, 'error': ''}
_lock = asyncio.Lock()


def vault_url(value=None):
    url = ((settings.FRESHSALES_VAULT_URL if value is None else value) or '').strip().rstrip('/')
    parsed = urlparse(url)
    if not url or parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.vault.azure.net'):
        return ''
    return f'https://{parsed.hostname}'


async def _token():
    endpoint, header = os.getenv('IDENTITY_ENDPOINT'), os.getenv('IDENTITY_HEADER')
    if endpoint and header:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(endpoint, params={'resource': 'https://vault.azure.net', 'api-version': '2019-08-01'}, headers={'X-IDENTITY-HEADER': header})
        if r.is_error:
            raise PermissionError('The app managed identity could not get a Key Vault token.')
        return r.json()['access_token']
    if settings.ENVIRONMENT != 'development':
        raise PermissionError('No managed identity is available to read Key Vault.')
    args = ['az', 'account', 'get-access-token', '--resource', 'https://vault.azure.net', '--output', 'json']
    if settings.KEYVAULT_TENANT_ID:
        args += ['--tenant', settings.KEYVAULT_TENANT_ID]
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 20)
    except TimeoutError:
        process.kill()
        await process.communicate()
        raise PermissionError('az CLI did not return a Key Vault token in time.') from None
    if process.returncode:
        raise PermissionError('Sign in with "az login" (Foetron tenant) to read Key Vault locally.')
    return json.loads(stdout)['accessToken']


async def _secret(client, base, token, name):
    r = await client.get(f'{base}/secrets/{quote(name, safe="")}', params={'api-version': API_VERSION}, headers={'Authorization': f'Bearer {token}'})
    if r.status_code in (401, 403):
        raise PermissionError(f'The app is not allowed to read the "{name}" secret. Give its identity "Key Vault Secrets User" on that secret.')
    if r.status_code == 404:
        raise LookupError(f'Key Vault has no secret named "{name}".')
    r.raise_for_status()
    return (r.json().get('value') or '').strip()


async def load(force=False):
    """{'freshsales': key, 'freshdesk': key} from Key Vault, or {} when no vault is configured."""
    base = vault_url()
    if not base:
        return {}
    if not force and _state['at'] and time.monotonic() - _state['at'] < (REFRESH_SECONDS if not _state['error'] else 60):
        return _state['keys']
    async with _lock:
        if not force and _state['at'] and time.monotonic() - _state['at'] < (REFRESH_SECONDS if not _state['error'] else 60):
            return _state['keys']
        keys, errors = {}, []
        try:
            token = await _token()
            async with httpx.AsyncClient(timeout=15) as client:
                for label, name in (('freshsales', settings.FRESHSALES_SECRET_NAME), ('freshdesk', settings.FRESHDESK_SECRET_NAME)):
                    if not name:
                        continue
                    try:
                        keys[label] = await _secret(client, base, token, name)
                    except (PermissionError, LookupError) as e:
                        errors.append(str(e))
        except (PermissionError, httpx.HTTPError, KeyError, ValueError, OSError) as e:
            errors.append(str(e) if isinstance(e, PermissionError) else 'Key Vault could not be reached.')
        _state.update(at=time.monotonic(), keys=keys, error=' '.join(errors))
        return keys


def error():
    return _state['error']


def expire():
    """Force a fresh read from Key Vault on the next call (e.g. after a refused key)."""
    _state['at'] = 0.0


async def read_named(url, names=(), prefix=''):
    """{secret name: value} for the named secrets and every secret starting with prefix.

    Returns (values, tags, errors). A secret the app may not read, or a vault it
    may not list, is an error in plain words; values are never logged.
    """
    base = vault_url(url)
    if not base:
        return {}, {}, []
    values, tags, errors = {}, {}, []
    try:
        token = await _token()
        async with httpx.AsyncClient(timeout=15) as client:
            wanted = [n for n in names if n]
            if prefix:
                listed, link = [], f'{base}/secrets'
                params = {'api-version': API_VERSION, 'maxresults': 25}
                for _ in range(40):
                    r = await client.get(link, params=params, headers={'Authorization': f'Bearer {token}'})
                    if r.status_code in (401, 403):
                        errors.append('The app may not list the secrets in Key Vault (needs "Key Vault Secrets User" on the vault).')
                        break
                    r.raise_for_status()
                    body = r.json()
                    listed += body.get('value') or []
                    link, params = body.get('nextLink'), None
                    if not link:
                        break
                for item in listed:
                    name = (item.get('id') or '').rstrip('/').split('/')[-1]
                    if name.startswith(prefix) and (item.get('attributes') or {}).get('enabled', True):
                        tags[name] = item.get('tags') or {}
                        if name not in wanted:
                            wanted.append(name)
            for name in wanted:
                try:
                    values[name] = await _secret(client, base, token, name)
                except LookupError:
                    if name in names:
                        continue  # the list secret is optional
                    errors.append(f'Key Vault has no secret named "{name}".')
                except PermissionError as e:
                    errors.append(str(e))
    except (PermissionError, httpx.HTTPError, KeyError, ValueError, OSError) as e:
        errors.append(str(e) if isinstance(e, PermissionError) else 'Key Vault could not be reached.')
    if any(n in values for n in names):
        # The list secret was read, so not being allowed to list the vault is fine.
        errors = [e for e in errors if 'list the secrets' not in e]
    return values, tags, errors
