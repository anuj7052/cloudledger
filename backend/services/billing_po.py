"""Read a purchase order and suggest the PO / service fields.

Text PDFs, spreadsheets and CSVs are read directly. Scanned PDFs and photos
go to Azure Document Intelligence (when configured), and the recognised text
runs through the same rules. Nothing is saved here: the user reviews the
suggestions in the form before the PO is created.
"""
import asyncio
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from services import billing_invoices as invoices

MONTHS = {m: i for i, m in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
DATE = r'(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?[\s\-]*[A-Za-z]{3,9}[\s\-,]*\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})'
AMOUNT = r'(?:INR|Rs\.?|₹|USD|US\$|\$|EUR|€|GBP|£)?\s*([0-9]{1,3}(?:,[0-9]{2,3})+(?:\.\d{1,2})?|[0-9]+(?:\.\d{1,2})?)'
SERVICE_WORDS = re.compile(r'\b(azure|microsoft|m365|office\s*365|virtual\s*machine|vm\b|sql|app\s*service|storage|backup|subscription|reserved\s*instance|reservation|license|licence|cloud|kubernetes|aks|firewall|vpn|defender|sentinel)\b', re.I)


def parse_date(raw):
    raw = (raw or '').strip().rstrip('.,')
    try:
        m = re.fullmatch(r'(\d{4})-(\d{1,2})-(\d{1,2})', raw)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.fullmatch(r'(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})', raw)
        if m:
            d, mo, y = int(m[1]), int(m[2]), int(m[3])
            y += 2000 if y < 100 else 0
            if mo > 12 and d <= 12:  # US style 03/25/2026
                d, mo = mo, d
            return date(y, mo, d).isoformat()  # Indian POs are day/month/year
        m = re.fullmatch(r'(\d{1,2})(?:st|nd|rd|th)?[\s\-]*([A-Za-z]{3,9})[\s\-,]*(\d{2,4})', raw)
        if m and m[2][:3].lower() in MONTHS:
            y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            return date(y, MONTHS[m[2][:3].lower()], int(m[1])).isoformat()
        m = re.fullmatch(r'([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})', raw)
        if m and m[1][:3].lower() in MONTHS:
            return date(int(m[3]), MONTHS[m[1][:3].lower()], int(m[2])).isoformat()
    except ValueError:
        return ''
    return ''


def money(raw):
    try:
        value = Decimal(raw.replace(',', ''))
    except (InvalidOperation, AttributeError):
        return None
    return value if value > 0 else None


def first(pattern, text, flags=re.I):
    m = re.search(pattern, text, flags)
    return m[1].strip() if m else ''


def from_text(text):
    """Rule-based PO fields from plain text. Returns (fields, notes)."""
    out, notes = {}, []
    flat = re.sub(r'[ \t]+', ' ', text)

    po = re.search(r'(?:purchase\s*order|\bP\.?\s?O\.?)\s*(?:number|no\.?|num(?:ber)?|#|ref(?:erence)?|id)?\s*[:#\-.]?\s*([A-Z0-9][A-Z0-9/\-_.]{2,40})', flat, re.I)
    while po and not re.search(r'\d', po[1]):
        po = re.compile(r'(?:purchase\s*order|\bP\.?\s?O\.?)\s*(?:number|no\.?|num(?:ber)?|#|ref(?:erence)?|id)?\s*[:#\-.]?\s*([A-Z0-9][A-Z0-9/\-_.]{2,40})', re.I).search(flat, po.end())
    if po:
        out['po_number'] = po[1].rstrip('.-/')

    for label in (r'P\.?\s?O\.?\s*date', r'order\s*date', r'date\s*of\s*(?:p\.?o\.?|order|issue)', r'dated', r'\bdate'):
        found = parse_date(first(label + r'\s*[:\-]?\s*' + DATE, flat))
        if found:
            out['po_date'] = found
            break

    start = parse_date(first(r'(?:service\s*start|start\s*date|effective\s*(?:from|date)|activation\s*date|go[\s\-]*live)\s*[:\-]?\s*' + DATE, flat))
    if start:
        out['activated_on'] = start

    boq = first(r'\bBOQ\s*(?:ref(?:erence)?|no\.?|number|#)?\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9/\-_.]{1,60})', flat)
    if boq and re.search(r'\d', boq):
        out['boq_ref'] = boq

    vendor = first(r'(?:vendor|supplier)\s*(?:name)?\s*[:\-]\s*([^\n]{2,120})', text)
    if vendor:
        out['vendor'] = vendor

    if re.search(r'\bINR\b|₹|\bRs\.?\s*\d', flat):
        out['currency'] = 'INR'
    else:
        cur = first(r'\b(USD|EUR|GBP|AUD|CAD|AED|SGD)\b', flat, 0)
        if cur:
            out['currency'] = cur

    totals = [money(m) for m in re.findall(r'(?:grand\s*total|total\s*(?:po\s*|order\s*)?(?:amount|value)|amount\s*payable|net\s*payable)\s*(?:\([^)]{0,30}\))?\s*[:\-]?\s*' + AMOUNT, flat, re.I)]
    totals = [t for t in totals if t]
    if totals:
        out['total_amount'] = str(max(totals))
    sub = [money(m) for m in re.findall(r'(?:sub[\s\-]?total|taxable\s*(?:value|amount)|total\s*(?:before|excl\.?|excluding)\s*(?:tax|gst))\s*[:\-]?\s*' + AMOUNT, flat, re.I)]
    sub = [s for s in sub if s]
    if sub:
        out['net_amount'] = str(max(sub))

    monthly = first(r'(?:monthly\s*(?:cost|charges?|fee|amount|value|rental)|per\s*month\s*(?:cost|charges?))\s*(?:\([^)]{0,30}\))?\s*[:\-]?\s*' + AMOUNT, flat)
    monthly = monthly or first(AMOUNT + r'\s*(?:INR|Rs\.?)?\s*(?:/\s*month|per\s*month|p\.\s?m\.|monthly)\b', flat)
    if money(monthly):
        out['monthly_cost'] = str(money(monthly))
    else:
        months = first(r'(?:for|tenure|term|period|duration)\s*(?:of)?\s*[:\-]?\s*(\d{1,2})\s*months?', flat)
        base = money(out.get('net_amount') or out.get('total_amount') or '')
        if months and base and 1 < int(months) <= 60:
            out['monthly_cost'] = str((base / int(months)).quantize(Decimal('0.01')))
            notes.append(f"Monthly cost worked out as the {'subtotal' if out.get('net_amount') else 'total'} ÷ {int(months)} months. Check it.")

    subject = first(r'(?:subject|sub|re|description\s*of\s*(?:work|service|goods)|scope)\s*[:\-]\s*([^\n]{3,200})', text)
    lines = [ln.strip(' -•*\t') for ln in text.splitlines() if 3 < len(ln.strip()) < 200]
    service_line = next((ln for ln in lines if SERVICE_WORDS.search(ln) and not re.search(r'purchase\s*order|invoice|gstin|address|phone|email|bank', ln, re.I)), '')
    name = subject or service_line
    if name:
        out['name'] = re.sub(r'\s{2,}', ' ', name)[:300]
    items = [ln for ln in lines if SERVICE_WORDS.search(ln)][:6]
    if items:
        out['description'] = '\n'.join(dict.fromkeys(items))[:4000]
    return out, notes


def from_ocr(result):
    """Fields Azure's invoice model recognises on a PO (it labels the PO date as InvoiceDate)."""
    doc = ((result.get('documents') or [{}])[0]).get('fields', {})
    out, confidence = {}, {}

    def put(key, value, entry):
        if value not in (None, ''):
            out[key] = str(value).strip()
            if entry.get('confidence') is not None:
                confidence[key] = entry['confidence']

    for field, key in (('PurchaseOrder', 'po_number'), ('VendorName', 'vendor')):
        entry = doc.get(field) or {}
        put(key, entry.get('valueString') or entry.get('content'), entry)
    entry = doc.get('InvoiceDate') or {}
    put('po_date', entry.get('valueDate'), entry)
    for field, key in (('InvoiceTotal', 'total_amount'), ('SubTotal', 'net_amount')):
        entry = doc.get(field) or {}
        amount = (entry.get('valueCurrency') or {}).get('amount')
        put(key, amount, entry)
        code = (entry.get('valueCurrency') or {}).get('currencyCode')
        if code and 'currency' not in out:
            out['currency'] = code
    items = ((doc.get('Items') or {}).get('valueArray')) or []
    names = [((i.get('valueObject') or {}).get('Description') or {}).get('valueString', '') for i in items]
    names = [n.strip() for n in names if n and n.strip()]
    if names:
        out['name'] = names[0][:300]
        out['description'] = '\n'.join(names[:8])[:4000]
    return out, confidence


async def extract_po(content, extension):
    """Returns {method, fields, confidence, notes, message}."""
    try:
        text = await asyncio.to_thread(invoices.read_text, content, extension)
    except Exception:
        text = ''
    fields, notes, confidence, method = {}, [], {}, 'manual'
    if text.strip():
        fields, notes = from_text(text)
        method = 'document_text'
    useful = fields.get('po_number') and (fields.get('total_amount') or fields.get('net_amount') or fields.get('monthly_cost'))
    if not useful and extension in ('.pdf', '.png', '.jpg', '.jpeg') and invoices.ocr_configured():
        result = await invoices.analyze_document(content)
        if isinstance(result, dict):
            ocr_fields, confidence = from_ocr(result)
            text_fields, text_notes = from_text(result.get('content') or '')
            # Prefer what the user already had from embedded text, then the model's
            # labelled fields, then rules run over the OCR text.
            fields = {**text_fields, **ocr_fields, **fields}
            notes = notes + [n for n in text_notes if n not in notes]
            method = 'azure_ocr'
    if fields.get('po_number') and not fields.get('name'):
        fields['name'] = f"Services under PO {fields['po_number']}"
    if not fields:
        if extension in ('.png', '.jpg', '.jpeg') or (extension == '.pdf' and not text.strip()):
            message = 'This looks like a scan and OCR is not available, so nothing could be read. Fill the details by hand; the file will still be attached.' if not invoices.ocr_configured() else 'OCR could not read this PO. Fill the details by hand; the file will still be attached.'
        else:
            message = 'No PO details were found in this file. Fill them by hand; the file will still be attached.'
    else:
        message = 'Details read from the PO. Check each field before saving.'
    return {'method': method, 'fields': fields, 'confidence': confidence, 'notes': notes, 'message': message}
