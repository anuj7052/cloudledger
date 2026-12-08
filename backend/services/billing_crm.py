"""Freshsales (accounts, contacts, deals) and Freshdesk (tickets) for billing customers only.

Read-only, on demand: nothing outside the Azure Billing customer list is
fetched or stored. A billing customer is linked to one Freshsales account
(found by email domain, then by name). Linking fills the customer's empty
profile fields and keeps the account's contact emails, which the mail
importer uses to recognise the customer's mail.

Keys come from settings (on App Service: Key Vault references to the same
secrets Customer360 Hub uses), never from code.
"""
import asyncio
import base64
import re
import time
from difflib import SequenceMatcher

import httpx
from fastapi import HTTPException

from core.config import settings
from services import crm_vault
from services.billing_mail import NOISE, PUBLIC_MAIL

CACHE_SECONDS = 600
_cache = {}
_lookups = {'at': 0.0, 'stages': {}}


VAULT_DENIED = ('The app cannot read the {name} key from Key Vault yet. An Azure admin must give the app '
                '"Key Vault Secrets User" on that secret, then restart the app.')


def key(value):
    """The key, or '' when unset. An App Service Key Vault reference that could not be
    resolved arrives as the literal "@Microsoft.KeyVault(...)" text; never send that."""
    value = (value or '').strip()
    return '' if value.startswith('@Microsoft.KeyVault') else value


def vault_pending(value):
    return (value or '').strip().startswith('@Microsoft.KeyVault')


def fs_key():
    return _vault_keys.get('freshsales') or key(settings.FRESHSALES_API_KEY)


def fd_key():
    return _vault_keys.get('freshdesk') or key(settings.FRESHDESK_API_KEY)


_vault_keys = {}


async def ensure():
    """Load the keys from Key Vault (FRESHSALES_VAULT_URL) when configured; cached hourly."""
    global _vault_keys
    _vault_keys = await crm_vault.load()


def missing_message(label):
    if crm_vault.vault_url() and crm_vault.error():
        return crm_vault.error()
    name = 'freshsales-api-key' if label == 'Freshsales' else 'freshdesk-api-key'
    if vault_pending(settings.FRESHSALES_API_KEY if label == 'Freshsales' else settings.FRESHDESK_API_KEY):
        return VAULT_DENIED.format(name=f'{label} ({name})')
    return f'{label} is not connected. Set FRESHSALES_VAULT_URL (Key Vault) in the app settings.'


def fs_configured():
    return bool(settings.FRESHSALES_DOMAIN and fs_key())


def fd_configured():
    return bool(settings.FRESHDESK_DOMAIN and fd_key())


def _host(domain):
    d = (domain or '').strip().rstrip('/')
    return d if d.startswith('http') else f'https://{d}'


def norm(name):
    return ' '.join(re.sub(r'[^a-z0-9& ]+', ' ', NOISE.sub(' ', (name or '').lower())).split())


def domain_of(text):
    text = (text or '').strip().lower()
    if '@' in text:
        text = text.split('@', 1)[1]
    text = re.sub(r'^https?://', '', text).split('/')[0]
    return text[4:] if text.startswith('www.') else text


class Freshsales:
    def __init__(self):
        if not fs_configured():
            raise HTTPException(503, missing_message('Freshsales'))
        self.base = f'{_host(settings.FRESHSALES_DOMAIN)}/api'
        self.client = httpx.AsyncClient(timeout=30, headers={'Authorization': f'Token token={fs_key()}', 'Content-Type': 'application/json'})

    async def close(self):
        await self.client.aclose()

    async def _call(self, method, path, **kw):
        if method not in ('GET', 'POST') or (method == 'POST' and not path.startswith('/filtered_search/')):
            raise RuntimeError('Freshsales access is read-only')
        for attempt in range(3):
            try:
                r = await self.client.request(method, self.base + path, **kw)
            except httpx.HTTPError:
                raise HTTPException(502, 'Freshsales could not be reached. Retry.') from None
            if r.status_code == 429 and attempt < 2:
                await asyncio.sleep(float(r.headers.get('Retry-After') or 2))
                continue
            if r.status_code == 401:
                raise HTTPException(502, 'Freshsales refused the API key. Check the freshsales-api-key secret in Key Vault.')
            if r.status_code == 403:
                raise HTTPException(502, 'Freshsales does not allow this API key to read that record.')
            if r.status_code == 404:
                raise HTTPException(404, 'That Freshsales account was not found.')
            if r.is_error:
                raise HTTPException(502, f'Freshsales request failed (HTTP {r.status_code}).')
            return r.json()
        raise HTTPException(429, 'Freshsales is busy. Retry in a minute.')

    async def search_accounts(self, term):
        term = (term or '').strip()
        if len(term) < 2:
            return []
        rows = await self._call('GET', '/search', params={'q': term[:100], 'include': 'sales_account'})
        return [{'id': str(r['id']), 'name': r.get('name') or '', 'website': r.get('website') or ''} for r in rows or [] if r.get('type') == 'sales_account']

    async def by_account(self, entity, account_id, include):
        data = await self._call('POST', f'/filtered_search/{entity}', params={'include': include},
                                json={'filter_rule': [{'attribute': 'sales_account_id', 'operator': 'is_in', 'value': [int(account_id)]}], 'page': 1, 'per_page': 100})
        return data

    async def stages(self):
        if time.monotonic() - _lookups['at'] > 3600:
            try:
                data = await self._call('GET', '/selector/deal_stages')
                _lookups['stages'] = {str(s['id']): s for s in data.get('deal_stages') or []}
                _lookups['at'] = time.monotonic()
            except HTTPException:
                pass
        return _lookups['stages']

    async def account(self, account_id):
        if not re.fullmatch(r'\d{1,20}', str(account_id or '')):
            raise HTTPException(422, 'Invalid Freshsales account.')
        data = await self._call('GET', f'/sales_accounts/{account_id}', params={'include': 'owner'})
        acct = data.get('sales_account') or {}
        owners = {str(u['id']): u for u in data.get('users') or []}
        contacts_data, deals_data, stages = await asyncio.gather(self.by_account('contact', account_id, 'sales_accounts'), self.by_account('deal', account_id, 'deal_stage,owner'), self.stages())
        users = {**owners, **{str(u['id']): u for u in deals_data.get('users') or []}}
        stage_names = {**stages, **{str(s['id']): s for s in deals_data.get('deal_stages') or []}}
        owner = owners.get(str(acct.get('owner_id'))) or {}
        contacts = [{
            'id': str(c['id']), 'name': (c.get('display_name') or f"{c.get('first_name') or ''} {c.get('last_name') or ''}").strip(),
            'email': (c.get('email') or '').lower(), 'emails': sorted({(e.get('value') or '').lower() for e in c.get('emails') or [] if e.get('value')} | ({c['email'].lower()} if c.get('email') else set())),
            'phone': c.get('mobile_number') or c.get('work_number') or '', 'job_title': c.get('job_title') or '', 'city': c.get('city') or '',
            'last_contacted': c.get('last_contacted') or '', 'linkedin': c.get('linkedin') or '',
        } for c in contacts_data.get('contacts') or []]
        deals = []
        for d in deals_data.get('deals') or []:
            stage = stage_names.get(str(d.get('deal_stage_id'))) or {}
            deals.append({'id': str(d['id']), 'name': d.get('name') or '', 'amount': d.get('amount'), 'stage': stage.get('name') or '',
                          'stage_type': (stage.get('forecast_type') or stage.get('choice_type') or '').lower(), 'probability': d.get('probability'),
                          'expected_close': d.get('expected_close') or '', 'created_at': (d.get('created_at') or '')[:10],
                          'owner': (users.get(str(d.get('owner_id'))) or {}).get('display_name') or '', 'url': f"{_host(settings.FRESHSALES_DOMAIN)}/deals/{d['id']}"})
        deals.sort(key=lambda d: d['created_at'], reverse=True)
        address = ', '.join(p for p in (acct.get('address'), acct.get('city'), acct.get('state'), acct.get('zipcode'), acct.get('country')) if p)
        account = {
            'id': str(acct.get('id') or account_id), 'name': acct.get('name') or '', 'website': acct.get('website') or '', 'phone': acct.get('phone') or '',
            'address': address, 'city': acct.get('city') or '', 'state': acct.get('state') or '', 'domains': [d for d in acct.get('domains') or [] if d],
            'owner': owner.get('display_name') or '', 'owner_email': owner.get('email') or '', 'employees': acct.get('number_of_employees'),
            'annual_revenue': acct.get('annual_revenue'), 'tier': acct.get('account_tier') or '', 'health_score': acct.get('health_score') or '',
            'open_deals_amount': acct.get('open_deals_amount'), 'open_deals_count': acct.get('open_deals_count'),
            'won_deals_amount': acct.get('won_deals_amount'), 'won_deals_count': acct.get('won_deals_count'),
            'last_contacted': acct.get('last_contacted') or '', 'renewal_date': acct.get('renewal_date') or '', 'description': (acct.get('description') or '')[:1000],
            'linkedin': acct.get('linkedin') or '', 'tags': acct.get('tags') or [], 'url': f"{_host(settings.FRESHSALES_DOMAIN)}/accounts/{acct.get('id') or account_id}",
        }
        return account, contacts, deals


async def tickets(domains, emails):
    """Freshdesk tickets for the account's domains (company) or contact emails. Returns (tickets, error)."""
    await ensure()
    if not fd_configured():
        return [], missing_message('Freshdesk')
    token = base64.b64encode(f'{fd_key()}:X'.encode()).decode()
    base = f'{_host(settings.FRESHDESK_DOMAIN)}/api/v2'
    out, seen = [], set()
    async with httpx.AsyncClient(timeout=30, headers={'Authorization': f'Basic {token}'}) as client:
        async def get(path, params=None):
            r = await client.get(base + path, params=params)
            if r.status_code == 429:
                await asyncio.sleep(min(float(r.headers.get('Retry-After') or 2), 10))
                r = await client.get(base + path, params=params)
            if r.status_code in (401, 403):
                raise PermissionError
            return r.json() if r.is_success else None
        try:
            company_ids = []
            for d in [d for d in domains if d and d not in PUBLIC_MAIL][:3]:
                found = await get('/search/companies', {'query': f"\"domain:'{d}'\""})
                company_ids += [c['id'] for c in (found or {}).get('results') or []]
            queries = [{'company_id': cid} for cid in dict.fromkeys(company_ids)] or [{'email': e} for e in emails[:5]]
            statuses = {2: 'Open', 3: 'Pending', 4: 'Resolved', 5: 'Closed'}
            priorities = {1: 'Low', 2: 'Medium', 3: 'High', 4: 'Urgent'}
            for q in queries:
                rows = await get('/tickets', {**q, 'updated_since': '2015-01-01T00:00:00Z', 'order_by': 'created_at', 'order_type': 'desc', 'per_page': 50, 'include': 'requester'})
                for t in rows or []:
                    if t['id'] in seen:
                        continue
                    seen.add(t['id'])
                    out.append({'id': t['id'], 'subject': t.get('subject') or '', 'status': statuses.get(t.get('status'), str(t.get('status'))), 'priority': priorities.get(t.get('priority'), ''),
                                'created_at': (t.get('created_at') or '')[:10], 'updated_at': (t.get('updated_at') or '')[:10],
                                'requester': ((t.get('requester') or {}).get('name') or (t.get('requester') or {}).get('email') or ''),
                                'url': f"{_host(settings.FRESHDESK_DOMAIN)}/a/tickets/{t['id']}"})
        except PermissionError:
            return [], 'Freshdesk refused the API key (access denied). Save a valid key in the freshdesk-api-key secret in Key Vault to see tickets.'
        except (httpx.HTTPError, ValueError):
            return [], 'Freshdesk could not be reached.'
    out.sort(key=lambda t: t['created_at'], reverse=True)
    return out[:100], ''


def score(customer, candidate):
    """0-100: how well a Freshsales account matches a billing customer."""
    email_domain = domain_of(customer.get('contact_email'))
    if email_domain and email_domain not in PUBLIC_MAIL and email_domain in {domain_of(candidate.get('website'))}:
        return 100
    a, b = norm(customer.get('name')), norm(candidate.get('name'))
    if not a or not b:
        return 0
    if a == b:
        return 98
    return round(SequenceMatcher(None, a, b).ratio() * 90)


async def candidates(fs, customer):
    terms = []
    d = domain_of(customer.get('contact_email'))
    if d and d not in PUBLIC_MAIL:
        terms.append(d)
    for name in (customer.get('name'), customer.get('company')):
        core = norm(name)
        if core and core not in terms:
            terms.append(core)
    found = {}
    for term in terms[:3]:
        for c in await fs.search_accounts(term):
            found.setdefault(c['id'], c)
    ranked = sorted(({**c, 'score': score(customer, c)} for c in found.values()), key=lambda c: -c['score'])
    return [c for c in ranked if c['score'] >= 40][:8]


async def profile(customer, refresh=False):
    """Linked account with contacts, deals and tickets (cached 10 minutes)."""
    account_id = customer.get('crm_account_id') or ''
    if not account_id:
        return None
    await ensure()
    hit = _cache.get(account_id)
    if hit and not refresh and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    fs = Freshsales()
    try:
        account, contacts, deals = await fs.account(account_id)
    finally:
        await fs.close()
    domains = list(dict.fromkeys([domain_of(account['website'])] + [domain_of(x) for x in account['domains']] + [domain_of(c['email']) for c in contacts if c['email']]))
    domains = [x for x in domains if x and x not in PUBLIC_MAIL]
    emails = [e for c in contacts for e in c['emails']]
    ticket_rows, ticket_error = await tickets(domains, emails)
    data = {'account': account, 'contacts': contacts, 'deals': deals, 'tickets': ticket_rows, 'tickets_error': ticket_error, 'domains': domains,
            'fetched_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    _cache[account_id] = (time.monotonic(), data)
    return data


FIELD_SOURCES = {
    'company': lambda p: p['account']['name'],
    'phone': lambda p: p['account']['phone'] or next((c['phone'] for c in p['contacts'] if c['phone']), ''),
    'billing_address': lambda p: p['account']['address'],
    'contact_email': lambda p: next((c['email'] for c in p['contacts'] if c['email']), ''),
    'account_manager': lambda p: p['account']['owner'],
}


def proposed(customer, data):
    """Customer fields the CRM can fill: {field: {current, crm}} where they differ."""
    out = {}
    for field, pick in FIELD_SOURCES.items():
        value = (pick(data) or '').strip()
        if value and value != (customer.get(field) or '').strip():
            out[field] = {'current': customer.get(field) or '', 'crm': value[:1000]}
    return out
