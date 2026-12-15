"""Freshsales (accounts, contacts, deals) and Freshdesk (tickets) for billing customers only.

Read-only, on demand: nothing outside the Azure Billing customer list is
fetched or stored. A billing customer is linked to one Freshsales account
(found by email domain, then by name). Linking fills the customer's empty
profile fields and keeps the account's contact emails, which the mail
importer uses to recognise the customer's mail.

Each workspace uses its own Freshsales / Freshdesk (domain + key saved encrypted
in workspace_config). Foetron's keys from Key Vault serve only the home
workspaces (workspace_config.is_home): nobody else can search or read
Foetron's CRM. Keys never come from code.
"""
import asyncio
import base64
import re
import time
from difflib import SequenceMatcher

import httpx
from fastapi import HTTPException

from core.config import settings
from services import billing_blob as blob, crm_vault, workspace_config
from services.billing_mail import NOISE, PUBLIC_MAIL

_lookups = {}  # Freshsales domain -> {'at', 'stages'}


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


OWN_MISSING = '{label} is not connected for this workspace. Add your {label} domain and API key in Azure Billing → Settings → Connections.'


class Creds:
    """The Freshsales / Freshdesk a workspace may use: its own, or (home only) the shared keys."""
    def __init__(self, fs_domain='', fs_key='', fd_domain='', fd_key='', shared=False, fs_message='', fd_message=''):
        self.fs_domain, self.fs_key, self.fd_domain, self.fd_key = fs_domain, fs_key, fd_domain, fd_key
        self.shared, self.fs_message, self.fd_message = shared, fs_message, fd_message

    @property
    def fs_ok(self):
        return bool(self.fs_domain and self.fs_key)

    @property
    def fd_ok(self):
        return bool(self.fd_domain and self.fd_key)


async def creds(owner):
    own = await workspace_config.get(owner)
    home = await workspace_config.is_home(owner)
    c = Creds(shared=home)
    if home and not (own.get('freshsales') and own.get('freshdesk')):
        await ensure()
    if own.get('freshsales'):
        c.fs_domain, c.fs_key = own['freshsales']['domain'], own['freshsales']['key']
    elif home and fs_configured():
        c.fs_domain, c.fs_key = settings.FRESHSALES_DOMAIN, fs_key()
    else:
        c.fs_message = missing_message('Freshsales') if home else OWN_MISSING.format(label='Freshsales')
    if own.get('freshdesk'):
        c.fd_domain, c.fd_key = own['freshdesk']['domain'], own['freshdesk']['key']
    elif home and fd_configured():
        c.fd_domain, c.fd_key = settings.FRESHDESK_DOMAIN, fd_key()
    else:
        c.fd_message = missing_message('Freshdesk') if home else OWN_MISSING.format(label='Freshdesk')
    c.shared = home and not own.get('freshsales')
    return c


def fs_api(domain):
    """New Freshworks accounts (*.myfreshworks.com) serve the CRM API under /crm/sales/api."""
    host = _host(domain)
    return f'{host}/crm/sales/api' if host.endswith('.myfreshworks.com') else f'{host}/api'


def fs_web(domain):
    host = _host(domain)
    return f'{host}/crm/sales' if host.endswith('.myfreshworks.com') else host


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
    def __init__(self, c: Creds):
        if not c.fs_ok:
            raise HTTPException(503, c.fs_message or OWN_MISSING.format(label='Freshsales'))
        self.c = c
        self.base = fs_api(c.fs_domain)
        self.web = fs_web(c.fs_domain)
        self.client = httpx.AsyncClient(timeout=30, headers={'Authorization': f'Token token={c.fs_key}', 'Content-Type': 'application/json'})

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
                if self.c.shared:
                    crm_vault.expire()
                raise HTTPException(502, 'Freshsales refused the API key. ' + ('Check the freshsales-api-key secret in Key Vault.' if self.c.shared else 'Update it in Settings → Connections.'))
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

    async def by_account(self, entity, account_id, include, since=None):
        """Records of one account; with since (ISO UTC), only those changed after it. Up to 500."""
        rules = [{'attribute': 'sales_account_id', 'operator': 'is_in', 'value': [int(account_id)]}]
        if since:
            rules.append({'attribute': 'updated_at', 'operator': 'is_after', 'value': since})
        merged = {}
        for page in range(1, 6):
            data = await self._call('POST', f'/filtered_search/{entity}', params={'include': include}, json={'filter_rule': rules, 'page': page, 'per_page': 100})
            for key, value in data.items():
                if isinstance(value, list):
                    merged.setdefault(key, []).extend(value)
            total = int((data.get('meta') or {}).get('total') or 0)
            if page * 100 >= total:
                break
        return merged

    async def stages(self):
        cache = _lookups.setdefault(self.base, {'at': 0.0, 'stages': {}})
        if time.monotonic() - cache['at'] > 3600:
            try:
                data = await self._call('GET', '/selector/deal_stages')
                cache['stages'] = {str(s['id']): s for s in data.get('deal_stages') or []}
                cache['at'] = time.monotonic()
            except HTTPException:
                pass
        return cache['stages']

    async def account(self, account_id, since=None):
        """(account, contacts, deals). With since, contacts/deals are only the ones changed after it."""
        if not re.fullmatch(r'\d{1,20}', str(account_id or '')):
            raise HTTPException(422, 'Invalid Freshsales account.')
        data = await self._call('GET', f'/sales_accounts/{account_id}', params={'include': 'owner'})
        acct = data.get('sales_account') or {}
        owners = {str(u['id']): u for u in data.get('users') or []}
        contacts_data, deals_data, stages = await asyncio.gather(self.by_account('contact', account_id, 'sales_accounts', since), self.by_account('deal', account_id, 'deal_stage,owner', since), self.stages())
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
                          'owner': (users.get(str(d.get('owner_id'))) or {}).get('display_name') or '', 'url': f"{self.web}/deals/{d['id']}"})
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
            'linkedin': acct.get('linkedin') or '', 'tags': acct.get('tags') or [], 'updated_at': acct.get('updated_at') or '', 'url': f"{self.web}/accounts/{acct.get('id') or account_id}",
        }
        return account, contacts, deals


STATUS = {2: 'Open', 3: 'Pending', 4: 'Resolved', 5: 'Closed'}
PRIORITY = {1: 'Low', 2: 'Medium', 3: 'High', 4: 'Urgent'}
FD_DENIED = ('Freshdesk refused the API key: the key is valid but its Freshdesk user has no access (deactivated, '
             'or not a full agent). Save the API key of an active agent in the freshdesk-api-key secret in Key Vault.')


def files_of(item):
    return [{'name': (a.get('name') or 'file')[:200], 'size': a.get('size') or 0, 'type': a.get('content_type') or '', 'url': a.get('attachment_url') or ''}
            for a in (item.get('attachments') or [])[:20] if (a.get('attachment_url') or '').startswith('https://')]


def shape_conversation(c):
    return {'id': c['id'], 'body': (c.get('body_text') or '')[:20000], 'from': c.get('from_email') or '', 'to': c.get('to_emails') or [], 'cc': c.get('cc_emails') or [],
            'private': bool(c.get('private')), 'incoming': bool(c.get('incoming')), 'created_at': c.get('created_at') or '', 'source': c.get('source'), 'attachments': files_of(c)}


def shape_ticket(t, host=''):
    requester = t.get('requester') or {}
    stats = t.get('stats') or {}
    return {'id': t['id'], 'subject': t.get('subject') or '', 'status': STATUS.get(t.get('status'), str(t.get('status'))), 'status_code': t.get('status'),
            'priority': PRIORITY.get(t.get('priority'), ''), 'priority_code': t.get('priority'), 'type': t.get('type') or '',
            'created_at': (t.get('created_at') or '')[:10], 'updated_at': t.get('updated_at') or '', 'due_by': (t.get('due_by') or '')[:10],
            'requester': requester.get('name') or requester.get('email') or '', 'requester_email': requester.get('email') or '',
            'company_id': t.get('company_id'), 'url': f"{host or _host(settings.FRESHDESK_DOMAIN)}/a/tickets/{t['id']}",
            'opened_at': t.get('created_at') or '', 'resolved_at': stats.get('resolved_at') or stats.get('closed_at') or '',
            'first_response_at': stats.get('first_responded_at') or '',
            'tags': [str(x)[:80] for x in (t.get('tags') or [])][:20], 'responder_id': t.get('responder_id')}


MAX_TICKET_PAGES = 300
MAX_TICKETS = 50000
# Bump when the stored ticket shape changes: the next sync refetches the full history.
TICKET_VERSION = 3  # 3: tags and the assigned agent


class Freshdesk:
    """Freshdesk v2. Reads for sync; writes only for actions a user clicks in the app."""

    def __init__(self, c: Creds):
        if not c.fd_ok:
            raise HTTPException(503, c.fd_message or OWN_MISSING.format(label='Freshdesk'))
        self.c = c
        token = base64.b64encode(f'{c.fd_key}:X'.encode()).decode()
        self.host = _host(c.fd_domain)
        self.base = f'{self.host}/api/v2'
        self.client = httpx.AsyncClient(timeout=30, headers={'Authorization': f'Basic {token}', 'Content-Type': 'application/json'})

    async def close(self):
        await self.client.aclose()

    async def call(self, method, path, **kw):
        for attempt in range(2):
            try:
                r = await self.client.request(method, self.base + path, **kw)
            except httpx.HTTPError:
                raise HTTPException(502, 'Freshdesk could not be reached. Retry.') from None
            if r.status_code == 429 and attempt == 0:
                await asyncio.sleep(min(float(r.headers.get('Retry-After') or 2), 10))
                continue
            if r.status_code in (401, 403):
                if self.c.shared:
                    crm_vault.expire()  # a rotated key in Key Vault is picked up on the next call
                where = 'Check the freshdesk-api-key secret in Key Vault.' if self.c.shared else 'Update it in Settings → Connections.'
                raise HTTPException(502, f'Freshdesk refused the API key. {where}' if r.status_code == 401 else FD_DENIED)
            if r.status_code == 404:
                raise HTTPException(404, 'That Freshdesk ticket was not found.')
            if r.status_code == 400:
                errors = '; '.join(f"{e.get('field')}: {e.get('message')}" for e in (r.json().get('errors') or [])[:3]) if r.headers.get('content-type', '').startswith('application/json') else ''
                raise HTTPException(422, f'Freshdesk did not accept this: {errors or "invalid request"}.')
            if r.is_error:
                raise HTTPException(502, f'Freshdesk request failed (HTTP {r.status_code}).')
            return r.json() if r.content else {}
        raise HTTPException(429, 'Freshdesk is busy. Retry in a minute.')

    async def companies_for(self, domains):
        ids = []
        for d in [d for d in domains if d and d not in PUBLIC_MAIL][:3]:
            found = await self.call('GET', '/search/companies', params={'query': f"\"domain:'{d}'\""})
            ids += [c['id'] for c in found.get('results') or []]
        return list(dict.fromkeys(ids))

    async def walk(self, q, since=None):
        """Every ticket matching `q` updated since `since`, oldest change first, one page at a time.

        Freshdesk serves at most 300 pages (30,000 tickets) per query, so after that the
        query starts again from the last ticket's updated_at. A busy Freshdesk (429) is
        waited out rather than ending the read."""
        cursor = since or '2015-01-01T00:00:00Z'
        while True:
            last, full = cursor, False
            for page in range(1, MAX_TICKET_PAGES + 1):
                for attempt in range(6):
                    try:
                        rows = await self.call('GET', '/tickets', params={**q, 'updated_since': cursor, 'order_by': 'updated_at', 'order_type': 'asc',
                                                                          'per_page': 100, 'page': page, 'include': 'requester,stats'})
                        break
                    except HTTPException as e:
                        if e.status_code != 429 or attempt == 5:
                            raise
                        await asyncio.sleep(60)
                rows = rows or []
                if rows:
                    last = rows[-1].get('updated_at') or last
                    yield [shape_ticket(t, self.host) for t in rows]
                if len(rows) < 100:
                    return
                full = page == MAX_TICKET_PAGES
            if not full or last <= cursor:
                return
            cursor = last  # the next window repeats this second's tickets; callers keep them by id

    async def tickets(self, company_ids, emails, since=None):
        out = {}
        queries = [{'company_id': cid} for cid in company_ids] or [{'email': e} for e in emails[:5]]
        for q in queries:
            async for rows in self.walk(q, since):
                for t in rows:
                    out[t['id']] = t
        names = await self.agents() if out else {}
        for t in out.values():
            t['agent'] = names.get(t.get('responder_id'), '') if t.get('responder_id') else ''
        return list(out.values())

    async def companies(self):
        """Company id → name, to show who an unlinked ticket is from."""
        names = {}
        try:
            for page in range(1, 301):
                rows = await self.call('GET', '/companies', params={'per_page': 100, 'page': page})
                for c in rows or []:
                    names[c.get('id')] = (c.get('name') or '')[:200]
                if len(rows or []) < 100:
                    break
        except HTTPException:
            pass
        return names

    async def agents(self):
        """Agent id → name, for "assigned to". Read once per sync; empty when the key may not list agents."""
        if getattr(self, '_agents', None) is not None:
            return self._agents
        names = {}
        try:
            for page in range(1, 21):
                rows = await self.call('GET', '/agents', params={'per_page': 100, 'page': page})
                for a in rows or []:
                    contact = a.get('contact') or {}
                    names[a.get('id')] = (contact.get('name') or contact.get('email') or '')[:120]
                if len(rows or []) < 100:
                    break
        except HTTPException:
            pass
        self._agents = names
        return names

    async def ticket(self, ticket_id):
        t = await self.call('GET', f'/tickets/{int(ticket_id)}', params={'include': 'requester,stats'})
        # include=conversations stops at 10; the conversations list has the whole thread.
        raw = []
        for page in range(1, 11):
            rows = await self.call('GET', f'/tickets/{int(ticket_id)}/conversations', params={'per_page': 100, 'page': page})
            raw += rows or []
            if len(rows or []) < 100:
                break
        convs = [shape_conversation(c) for c in raw]
        requester = t.get('requester') or {}
        return {**shape_ticket(t, self.host), 'description': (t.get('description_text') or '')[:20000], 'conversations': convs, 'tags': t.get('tags') or [],
                'cc_emails': t.get('cc_emails') or [], 'to_emails': t.get('to_emails') or [], 'attachments': files_of(t), 'requester_email': requester.get('email') or t.get('requester_email', '')}

    async def reply(self, ticket_id, body):
        return await self.call('POST', f'/tickets/{int(ticket_id)}/reply', json={'body': as_html(body)})

    async def note(self, ticket_id, body, private=True):
        return await self.call('POST', f'/tickets/{int(ticket_id)}/notes', json={'body': as_html(body), 'private': bool(private)})

    async def update(self, ticket_id, changes):
        return shape_ticket(await self.call('PUT', f'/tickets/{int(ticket_id)}', json=changes), self.host)

    async def create(self, email, subject, description, priority, status, company_id=None):
        body = {'email': email, 'subject': subject, 'description': as_html(description), 'priority': int(priority), 'status': int(status)}
        if company_id:
            body['company_id'] = int(company_id)
        return shape_ticket(await self.call('POST', '/tickets', json=body), self.host)


def as_html(text):
    """Plain text from the app, escaped, line breaks kept: no HTML is ever passed through."""
    import html
    return '<br>'.join(html.escape(line) for line in (text or '').splitlines()) or ' '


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


# ------------------------------------------------- stored snapshot + incremental sync

FULL_EVERY_HOURS = 24


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def _minus(iso, minutes):
    import datetime as dt
    t = dt.datetime.strptime(iso, '%Y-%m-%dT%H:%M:%SZ') - dt.timedelta(minutes=minutes)
    return t.strftime('%Y-%m-%dT%H:%M:%SZ')


def _age_hours(iso):
    import datetime as dt
    if not iso:
        return 1e9
    then = dt.datetime.strptime(iso, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - then).total_seconds() / 3600


async def read_snapshot(owner, customer_id):
    import gzip
    import json
    try:
        raw = await blob.download(owner, customer_id, blob.blob_path(owner, customer_id, 'crm', 'snapshot', 'crm.json.gz'))
    except HTTPException as e:
        if e.status_code in (404, 503):
            return None
        raise
    try:
        return json.loads(gzip.decompress(raw))
    except (OSError, ValueError):
        return None


async def write_snapshot(owner, customer_id, data):
    import gzip
    import json
    await blob.upload(owner, customer_id, 'crm', 'snapshot', 'crm.json.gz', gzip.compress(json.dumps(data, default=str).encode()))


def _merge(old, new, key='id'):
    out = {str(r[key]): r for r in old or []}
    out.update({str(r[key]): r for r in new or []})
    return list(out.values())


def _domains(account, contacts):
    found = [domain_of(account.get('website'))] + [domain_of(x) for x in account.get('domains') or []] + [domain_of(c['email']) for c in contacts if c.get('email')]
    return [x for x in dict.fromkeys(found) if x and x not in PUBLIC_MAIL]


async def sync(owner, customer, full=False):
    """Bring the stored CRM snapshot up to date. First time / daily: full fetch.
    Otherwise only contacts, deals and tickets changed since the last sync."""
    account_id = customer.get('crm_account_id') or ''
    if not account_id:
        return None
    c = await creds(owner)
    snap = await read_snapshot(owner, customer['id'])
    # A snapshot from another account, or from a different CRM (domain changed), is not reused.
    if snap and (snap.get('account', {}).get('id') != str(account_id) or snap.get('crm_domain', c.fs_domain) != c.fs_domain):
        snap = None
    started = _now()
    incremental = not full and bool(snap) and _age_hours(snap.get('full_at')) < FULL_EVERY_HOURS
    since = _minus(snap['synced_at'], 10) if incremental else None
    fs = Freshsales(c)
    try:
        account, contacts, deals = await fs.account(account_id, since)
    finally:
        await fs.close()
    if incremental:
        contacts, deals = _merge(snap['contacts'], contacts), _merge(snap['deals'], deals)
    deals.sort(key=lambda d: d['created_at'], reverse=True)
    domains = _domains(account, contacts)
    # Tickets keep the whole history: once fully loaded, only changes are fetched
    # (also on the daily full refresh of contacts and deals).
    have_history = bool(snap) and snap.get('ticket_version') == TICKET_VERSION and bool(snap.get('tickets_synced_at'))
    ticket_rows = snap.get('tickets', []) if have_history else []
    ticket_since = _minus(snap['tickets_synced_at'], 10) if have_history else None
    company_ids = (snap or {}).get('company_ids') if incremental else None
    ticket_error = ''
    tickets_synced_at = snap.get('tickets_synced_at', '') if have_history else ''
    ticket_version = TICKET_VERSION if have_history else (snap or {}).get('ticket_version', 0)
    if c.fd_ok:
        fd = Freshdesk(c)
        try:
            if company_ids is None:
                company_ids = await fd.companies_for(domains)
            fresh = await fd.tickets(company_ids, [e for c in contacts for e in c['emails']], ticket_since)
            ticket_rows = _merge(ticket_rows, fresh)
            tickets_synced_at, ticket_version = started, TICKET_VERSION
        except HTTPException as e:
            ticket_error = e.detail
            if not have_history:
                ticket_rows = (snap or {}).get('tickets', [])
        finally:
            await fd.close()
    else:
        ticket_error = c.fd_message
    ticket_rows.sort(key=lambda t: t.get('updated_at') or '', reverse=True)
    data = {'account': account, 'contacts': contacts, 'deals': deals, 'tickets': ticket_rows[:MAX_TICKETS], 'tickets_error': ticket_error,
            'tickets_synced_at': tickets_synced_at, 'ticket_version': ticket_version, 'crm_domain': c.fs_domain,
            'company_ids': company_ids or [], 'domains': domains, 'synced_at': started,
            'full_at': snap.get('full_at') if incremental else started, 'mode': 'incremental' if incremental else 'full',
            'fetched_at': started}
    await write_snapshot(owner, customer['id'], data)
    return data


async def profile(owner, customer, refresh=False):
    """Stored snapshot; synced first when missing, or incrementally when refresh is asked."""
    if not customer.get('crm_account_id'):
        return None
    snap = None if refresh else await read_snapshot(owner, customer['id'])
    if snap and snap.get('account', {}).get('id') == str(customer['crm_account_id']):
        return snap
    return await sync(owner, customer)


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
