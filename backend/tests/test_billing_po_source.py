import httpx
import pytest
from fastapi import HTTPException

from services import billing_po_source as src

SITE = 'https://contoso.sharepoint.com/sites/Finance'


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setattr(src.settings, 'BILLING_PO_SHAREPOINT_SITE', SITE)
    src._sites.clear()
    seen = []

    def respond(request):
        seen.append(request)
        url = str(request.url)
        if request.url.host == 'download.example.com':
            assert 'authorization' not in request.headers
            return httpx.Response(200, content=b'%PDF po bytes')
        if '/sites/contoso.sharepoint.com:' in url:
            return httpx.Response(200, json={'id': 'site1', 'displayName': 'Finance', 'webUrl': SITE})
        if url.endswith('/drives?$select=id,name') or '/sites/site1/drives' in url:
            return httpx.Response(200, json={'value': [{'id': 'd1', 'name': 'Documents'}]})
        if '/search(' in url:
            return httpx.Response(200, json={'value': [
                {'id': 'f1', 'name': 'Acme - PO.pdf', 'size': 10, 'file': {}, 'parentReference': {'driveId': 'd1', 'path': '/drives/d1/root:/Azure Billing'}},
                {'id': 'f2', 'name': 'notes.html', 'size': 10, 'file': {}, 'parentReference': {'driveId': 'd1'}},
                {'id': 'x', 'name': 'Other site.pdf', 'file': {}, 'parentReference': {'driveId': 'other'}}]})
        if url.endswith('/items/f1/content'):
            return httpx.Response(302, headers={'location': 'https://download.example.com/f1'})
        if '/items/f1?' in url:
            return httpx.Response(200, json={'id': 'f1', 'name': 'Acme - PO.pdf', 'size': 10, 'file': {}})
        if '/items/f2?' in url:
            return httpx.Response(200, json={'id': 'f2', 'name': 'notes.html', 'size': 10, 'file': {}})
        return httpx.Response(404)

    real = httpx.AsyncClient
    monkeypatch.setattr(src.httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(respond), **{k: v for k, v in kw.items() if k == 'follow_redirects'}))
    return seen


@pytest.mark.asyncio
async def test_search_lists_only_the_configured_site(graph):
    result = await src.browse('tok', 'Acme')
    assert result['site'] == 'Finance'
    assert [i['name'] for i in result['items']] == ['Acme - PO.pdf', 'notes.html']
    assert result['items'][0]['path'] == 'Documents/Azure Billing' and result['items'][0]['supported']
    assert not result['items'][1]['supported']
    with pytest.raises(HTTPException) as err:
        await src.browse('tok', '', drive_id='other')
    assert err.value.status_code == 403


@pytest.mark.asyncio
async def test_download_follows_graph_redirect_without_sending_the_token(graph):
    name, content = await src.download('tok', 'd1', 'f1')
    assert name == 'Acme - PO.pdf' and content == b'%PDF po bytes'
    with pytest.raises(HTTPException) as err:
        await src.download('tok', 'other', 'f1')
    assert err.value.status_code == 403
    with pytest.raises(HTTPException) as err:
        await src.download('tok', 'd1', 'f2')
    assert err.value.status_code == 422


@pytest.mark.asyncio
async def test_not_configured(monkeypatch):
    monkeypatch.setattr(src.settings, 'BILLING_PO_SHAREPOINT_SITE', '')
    assert not src.configured()
    with pytest.raises(HTTPException) as err:
        await src.browse('tok')
    assert err.value.status_code == 409
