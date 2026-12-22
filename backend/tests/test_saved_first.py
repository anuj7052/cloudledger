"""Pages get the saved figures at once; Azure is read behind them, and by Refresh."""
import asyncio
import base64
import json
import time
from datetime import date, timedelta

import httpx
import pytest
import pytest_asyncio

from core import db as db_module
from services import cost_cache, cost_client, coverage, response_cache, secret_box

URL = 'https://management.azure.com/subscriptions/s1/providers/x/query'


def bearer(oid, tid='t'):
    part = base64.urlsafe_b64encode(json.dumps({'oid': oid, 'tid': tid}).encode()).decode().rstrip('=')
    return {'Authorization': f'Bearer h.{part}.s'}


def body(end=None, start='2026-01-01', granularity='Daily'):
    end = end or date.today().isoformat()
    return {'timePeriod': {'from': f'{start}T00:00:00Z', 'to': f'{end}T23:59:59Z'}, 'dataset': {'granularity': granularity}}


def answer(value):
    return {'properties': {'columns': [{'name': 'Cost'}], 'rows': [[value]]}}


@pytest_asyncio.fixture
async def azure(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, 'DB_PATH', str(tmp_path / 'c.db'))
    await db_module.init_db()
    for store in (cost_client._cache, cost_client._refresh_failed, cost_client._refresh_tasks, cost_client._inflight, cost_client._throttled_until):
        store.clear()
    state = {'value': 1, 'calls': 0, 'error': None, 'gate': None}

    async def post(client, url, headers, payload, patient=False):
        state['calls'] += 1
        if state['gate']:
            await state['gate'].wait()
        if state['error']:
            raise state['error']
        return state.get('reply') or answer(state['value'])
    monkeypatch.setattr(cost_client, '_post_query', post)
    yield state
    coverage.SERVED.set(None)


async def ask(headers, payload):
    coverage.track_served()
    pages = await cost_client._run_paged_query(URL, headers, payload, 60)
    return pages[0]['properties']['rows'][0][0], dict(coverage.SERVED.get())


async def settle():
    await asyncio.gather(*list(cost_client._refresh_tasks.values()))


async def age(minutes):
    async with db_module.open_db(db_module.DB_PATH) as db:
        await db.execute('UPDATE cost_cache SET stored_at=?', (time.time() - minutes * 60,))
        await db.commit()
    for k, (exp, value, at) in list(cost_client._cache.items()):
        cost_client._cache[k] = (exp, value, time.time() - minutes * 60)


@pytest.mark.asyncio
async def test_saved_figures_are_shown_at_once_and_replaced(azure):
    me = bearer('a')
    assert (await ask(me, body()))[0] == 1
    value, info = await ask(me, body())
    assert value == 1 and not info['updating'] and azure['calls'] == 1      # minutes old: Azure left alone
    await age(20)
    azure['value'], azure['gate'] = 2, asyncio.Event()
    value, info = await asyncio.wait_for(ask(me, body()), 2)                # Azure has not answered yet
    assert value == 1 and info['updating'] and not info['stale']
    await ask(me, body())
    azure['gate'].set()
    await settle()
    assert azure['calls'] == 2                                              # one background read, not two
    value, info = await ask(me, body())
    assert value == 2 and not info['updating']


@pytest.mark.asyncio
async def test_refresh_and_scheduled_reads_ask_azure(azure):
    me = bearer('a')
    await ask(me, body())
    azure['value'] = 5
    token = response_cache.refresh_requested.set(True)
    try:
        assert (await ask(me, body()))[0] == 5
    finally:
        response_cache.refresh_requested.reset(token)
    azure['value'] = 6
    coverage.SERVED.set(None)
    assert (await cost_client._run_paged_query(URL, me, body(), 60))[0]['properties']['rows'] == [[6]]


@pytest.mark.asyncio
async def test_yesterdays_answer_opens_the_page_in_the_morning(azure):
    me = bearer('a')
    await ask(me, body((date.today() - timedelta(days=1)).isoformat()))
    azure['value'] = 9
    value, info = await ask(me, body())
    assert value == 1 and info['updating']
    await settle()
    assert (await ask(me, body()))[0] == 9


@pytest.mark.asyncio
async def test_a_different_credential_never_gets_someone_elses_saved_figures(azure):
    await ask(bearer('a'), body())
    azure['error'] = httpx.HTTPStatusError('no', request=httpx.Request('POST', URL), response=httpx.Response(403))
    with pytest.raises(httpx.HTTPStatusError):
        await ask(bearer('b'), body())
    with pytest.raises(httpx.HTTPStatusError):
        await ask(bearer('a', tid='other'), body())


@pytest.mark.asyncio
async def test_lost_access_drops_the_saved_figures_and_failure_says_stale(azure):
    me = bearer('a')
    await ask(me, body())
    await age(20)
    azure['error'] = httpx.ConnectError('down')
    await ask(me, body())
    await settle()
    value, info = await ask(me, body())
    assert value == 1 and info['stale'] and azure['calls'] == 2             # not asked again straight away
    cost_client._refresh_failed.clear()
    azure['error'] = httpx.HTTPStatusError('no', request=httpx.Request('POST', URL), response=httpx.Response(403))
    await ask(me, body())
    await settle()
    with pytest.raises(httpx.HTTPStatusError):
        await ask(me, body())


@pytest.mark.asyncio
async def test_finished_months_are_kept_apart_so_refresh_reads_only_the_open_part(azure, monkeypatch):
    me = bearer('a')
    today = date.today()
    start = (today.replace(day=1) - timedelta(days=100)).replace(day=1)
    months, cursor = [], start
    while cursor <= today:
        months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    azure['reply'] = {'properties': {'columns': [{'name': 'Cost'}, {'name': 'BillingMonth'}],
                                     'rows': [[10, f'{m.isoformat()}T00:00:00'] for m in months]}}
    query = body(start=start.isoformat(), granularity='Monthly')
    coverage.track_served()
    rows = await cost_client._query_months(URL, me, query, 60, 'Monthly')
    assert sum(r['Cost'] for r in rows) == 10 * len(months)
    asked = []

    async def post(client, url, headers, payload, patient=False):
        asked.append(payload['timePeriod']['from'][:7])
        first = asked[-1]
        return {'properties': {'columns': [{'name': 'Cost'}, {'name': 'BillingMonth'}],
                               'rows': [[11, f'{m.isoformat()}T00:00:00'] for m in months if m.isoformat()[:7] >= first]}}
    monkeypatch.setattr(cost_client, '_post_query', post)
    token = response_cache.refresh_requested.set(True)
    try:
        rows = await cost_client._query_months(URL, me, query, 60, 'Monthly')
    finally:
        response_cache.refresh_requested.reset(token)
    opened = [m for m in months if m.isoformat()[:7] >= asked[0]]
    assert len(asked) == 1 and asked[0] > start.isoformat()[:7]
    assert sum(r['Cost'] for r in rows) == 10 * (len(months) - len(opened)) + 11 * len(opened)


@pytest.mark.asyncio
async def test_tenant_secrets_are_encrypted_in_the_database(azure):
    async with db_module.open_db(db_module.DB_PATH) as db:
        await db.execute("INSERT INTO users(id,azure_oid) VALUES(1,'u1'),(2,'u2')")
        await db.execute("INSERT INTO service_principals(user_id,tenant_id,tenant_name,client_id,client_secret) VALUES(1,'t','T','c','plain-value')")
        await db.commit()
    await db_module.init_db()   # the next start encrypts what older versions saved
    await db_module.init_db()
    async with db_module.open_db(db_module.DB_PATH) as db:
        async with db.execute('SELECT client_secret FROM service_principals') as cursor:
            stored = (await cursor.fetchone())[0]
    assert 'plain-value' not in stored and secret_box.reveal(1, stored) == 'plain-value'
    with pytest.raises(secret_box.SecretUnreadable):
        secret_box.reveal(2, stored)
