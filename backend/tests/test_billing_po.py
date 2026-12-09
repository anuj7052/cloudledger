import io
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from reportlab.pdfgen import canvas

from services import billing_blob as blob, billing_invoices as invoices, billing_po as po

PO_TEXT = """Foetron Technologies Pvt Ltd
PURCHASE ORDER
PO No: PO/2026/0142
PO Date: 14/03/2026
Vendor Name: Redington India Ltd
Subject: Azure SQL Database and VM D4s v5 for production
BOQ Ref: BOQ-v3-12
Service start date: 01-Apr-2026
Microsoft Azure Virtual Machine D4s v5 - 2 nos
Azure SQL Database General Purpose
Sub Total: INR 1,20,000.00
GST 18%: 21,600.00
Grand Total: INR 1,41,600.00
Tenure: 12 months
"""


def pdf_bytes(text):
    out = io.BytesIO()
    page = canvas.Canvas(out)
    y = 800
    for line in text.splitlines():
        page.drawString(40, y, line)
        y -= 16
    page.save()
    return out.getvalue()


def test_reads_indian_po_text():
    fields, notes = po.from_text(PO_TEXT)
    assert fields['po_number'] == 'PO/2026/0142'
    assert fields['po_date'] == '2026-03-14'
    assert fields['activated_on'] == '2026-04-01'
    assert fields['boq_ref'] == 'BOQ-v3-12'
    assert fields['vendor'] == 'Redington India Ltd'
    assert fields['currency'] == 'INR'
    assert fields['total_amount'] == '141600.00' and fields['net_amount'] == '120000.00'
    assert fields['monthly_cost'] == '10000.00' and notes  # 1,20,000 ÷ 12, flagged for checking
    assert fields['name'].startswith('Azure SQL Database')
    assert 'Virtual Machine' in fields['description']


def test_explicit_monthly_cost_wins_and_dates_parse():
    fields, notes = po.from_text('Purchase Order Number: 4500012345\nOrder Date: March 5, 2026\nMonthly charges: Rs. 8,450.50\n')
    assert fields['po_number'] == '4500012345' and fields['po_date'] == '2026-03-05'
    assert fields['monthly_cost'] == '8450.50' and not notes
    assert po.parse_date('2026-13-01') == ''


@pytest.mark.asyncio
async def test_text_pdf_needs_no_ocr(monkeypatch):
    analyze = AsyncMock()
    monkeypatch.setattr(invoices, 'analyze_document', analyze)
    result = await po.extract_po(pdf_bytes(PO_TEXT), '.pdf')
    assert result['method'] == 'document_text' and result['fields']['po_number'] == 'PO/2026/0142'
    analyze.assert_not_called()


@pytest.mark.asyncio
async def test_scanned_po_uses_azure_ocr(monkeypatch):
    monkeypatch.setattr(invoices.settings, 'BILLING_OCR_ENDPOINT', 'https://test.cognitiveservices.azure.com')
    monkeypatch.setattr(invoices.settings, 'BILLING_OCR_KEY', 'test-only')
    real_client = httpx.AsyncClient
    calls = []

    def respond(request):
        calls.append(request)
        if request.method == 'POST':
            return httpx.Response(202, headers={'operation-location': 'https://test.cognitiveservices.azure.com/operations/1'})
        return httpx.Response(200, json={'status': 'succeeded', 'analyzeResult': {'content': 'PO Date: 02/02/2026\nMonthly cost: INR 5,000.00', 'documents': [{'fields': {
            'PurchaseOrder': {'valueString': 'PO-77', 'confidence': 0.97},
            'InvoiceTotal': {'valueCurrency': {'amount': 59000, 'currencyCode': 'INR'}},
            'Items': {'valueArray': [{'valueObject': {'Description': {'valueString': 'Azure Backup vault'}}}]},
        }}]}})

    monkeypatch.setattr(invoices.httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
    result = await po.extract_po(b'image-bytes', '.png', ('https://test.cognitiveservices.azure.com', 'test-only'))
    f = result['fields']
    assert result['method'] == 'azure_ocr'
    assert f['po_number'] == 'PO-77' and f['total_amount'] == '59000' and f['name'] == 'Azure Backup vault'
    assert f['po_date'] == '2026-02-02' and f['monthly_cost'] == '5000.00'
    assert result['confidence']['po_number'] == 0.97


@pytest.mark.asyncio
async def test_scan_without_ocr_says_so(monkeypatch):
    monkeypatch.setattr(invoices.settings, 'BILLING_OCR_ENDPOINT', '')
    result = await po.extract_po(b'image-bytes', '.jpg')
    assert result['fields'] == {} and 'OCR is not available' in result['message']


@pytest.mark.asyncio
async def test_storage_falls_back_to_app_disk_when_blob_denied(tmp_path, monkeypatch):
    monkeypatch.setattr(blob.settings, 'BILLING_BLOB_ACCOUNT', 'testaccount')
    monkeypatch.setattr(blob.settings, 'BILLING_LOCAL_STORAGE_DIR', str(tmp_path / 'files'))
    monkeypatch.setattr(blob, '_denied_until', 0.0)
    monkeypatch.setattr(blob, 'access_token', AsyncMock(return_value='t'))
    real_client = httpx.AsyncClient
    monkeypatch.setattr(blob.httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(lambda r: httpx.Response(403))))
    saved = await blob.upload(1, 'c', 'services', 'service-s', 'a.pdf', b'po-bytes')
    assert saved['stored'] == 'app_disk'
    assert (tmp_path / 'files' / saved['id']).read_bytes() == b'po-bytes'
    assert await blob.download(1, 'c', saved['id']) == b'po-bytes'
    with pytest.raises(HTTPException):
        await blob.download(2, 'c', saved['id'])
    assert await blob.verify(1) == 'app_disk'
    await blob.delete(1, 'c', saved['id'])
    assert not (tmp_path / 'files' / saved['id']).exists()


@pytest.mark.asyncio
async def test_other_storage_errors_are_not_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(blob.settings, 'BILLING_BLOB_ACCOUNT', 'testaccount')
    monkeypatch.setattr(blob.settings, 'BILLING_LOCAL_STORAGE_DIR', str(tmp_path))
    monkeypatch.setattr(blob, '_denied_until', 0.0)
    monkeypatch.setattr(blob, 'access_token', AsyncMock(return_value='t'))
    real_client = httpx.AsyncClient
    monkeypatch.setattr(blob.httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    with pytest.raises(HTTPException) as err:
        await blob.upload(1, 'c', 'services', 'service-s', 'a.pdf', b'x')
    assert err.value.status_code == 502


@pytest.mark.asyncio
async def test_po_extract_route_checks_customer_and_file_type(tmp_path, monkeypatch):
    import aiosqlite
    from core import db as db_module
    from routers import billing as customers, billing_services as services
    path = str(tmp_path / 'po.db')
    monkeypatch.setattr(db_module, 'DB_PATH', path)
    await db_module.init_db()
    user = {'account_id': 1, 'user_id': 'one', 'actor_id': 1}
    async with aiosqlite.connect(path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("INSERT INTO users(id,azure_oid) VALUES(1,'one')")
        c = await customers.create_customer(customers.CustomerInput(name='Acme'), user, db)
        result = await services.extract_po(c['id'], UploadFile(io.BytesIO(pdf_bytes(PO_TEXT)), filename='po.pdf'), user, db)
        assert result['fields']['po_number'] == 'PO/2026/0142'
        with pytest.raises(HTTPException):
            await services.extract_po(c['id'], UploadFile(io.BytesIO(b'x'), filename='po.exe'), user, db)
        with pytest.raises(HTTPException):
            await services.extract_po(c['id'], UploadFile(io.BytesIO(b'x'), filename='po.pdf'), {'account_id': 2, 'user_id': 'two'}, db)
