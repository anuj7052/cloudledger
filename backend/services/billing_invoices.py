"""Invoice suggestions and reviewed monetary comparisons.

Extraction never posts a ledger entry: an admin reviews net amount, currency
and period first. Monetary arithmetic uses Decimal and never adds currencies.
"""
import asyncio
import io
import re
from decimal import Decimal
from urllib.parse import urlparse

import httpx
import pdfplumber
from openpyxl import Workbook, load_workbook
from core.config import settings

KINDS = ("customer", "distributor", "azure_usage")


# A money figure: Indian (1,23,456.00) or western (123,456.00) grouping, or a
# plain number with decimals / at least 3 digits. Not a percentage, not part of
# a longer number.
MONEY = re.compile(r"(?<![\w.,/-])(?:₹|Rs\.?|INR|USD|US\$|\$|EUR|€|GBP|£)?\s*(\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+\.\d{1,2}|\d{3,})(?![\d,]|\.\d|\s*%)")
NET = re.compile(r"taxable\s*(?:value|amount|amt)|total\s*taxable|sub[\s\-]?total|(?:total|amount)\s*(?:before|excl\.?|excluding|without|w/o)\s*(?:tax|gst)|assessable\s*value", re.I)
TAX = re.compile(r"total\s*(?:tax|gst)\b(?!\s*able)|(?:tax|gst)\s*amount|total\s*(?:igst|cgst\s*\+\s*sgst)", re.I)
TOTAL = re.compile(r"grand\s*total|(?:total\s*)?invoice\s*(?:total|value|amount|amt)|total\s*(?:amount|amt|value)|amount\s*(?:payable|due|chargeable)|net\s*(?:payable|amount)|balance\s*due|total\s*(?:payable|due)|total\s*\((?:inr|rs\.?|₹|usd)\)", re.I)
IN_WORDS = re.compile(r"in\s*words|rupees\s+[a-z]", re.I)
SKIP = re.compile(r"\b(?:hsn|sac|gstin|pan|cin|phone|mobile|tel|a/c|account|ifsc|pin\s*code|po\s*(?:no|number)|invoice\s*(?:no|number|date)|date)\b", re.I)


def _money(raw):
    try:
        value = Decimal(raw.replace(",", ""))
    except Exception:
        return None
    return value if value > 0 else None


def _figures(line):
    """Money figures on a line, skipping years and long id-like numbers."""
    out = []
    for m in MONEY.finditer(line):
        raw = m[1]
        if "," not in raw and "." not in raw and (len(raw) > 9 or re.fullmatch(r"(?:19|20)\d{2}", raw)):
            continue
        value = _money(raw)
        if value is not None:
            out.append(value)
    return out


GST_RATES = tuple(Decimal(r) / 100 for r in ("5", "12", "18", "28", "40"))
ROUNDING = Decimal("1.00")  # invoices round the total to the rupee


def adds_up(values):
    """True / False when before tax + tax does / does not make the total; None when one is missing."""
    try:
        net, tax, total = (Decimal(str(values[k])) for k in ("net_amount", "tax_amount", "total_amount"))
    except (KeyError, ArithmeticError):
        return None
    return abs(net + tax - total) <= ROUNDING


def _reconcile(figures, net, tax, total):
    """The (net, tax, total) the document itself supports, when the labelled ones do not.

    A label on a crowded table row can pick up a neighbouring figure. The three amounts
    are only replaced by figures printed in the document that add up at a GST rate."""
    known = sum(v is not None for v in (net, tax, total))
    if known == 3 and abs(net + tax - total) <= ROUNDING:
        return None
    if not known:
        return None
    pool = sorted(set(figures), reverse=True)[:80]
    best = None
    for t in pool:
        for n in pool:
            if n >= t:
                continue
            gap = t - n
            if not any(abs(n * rate - gap) <= ROUNDING for rate in GST_RATES):
                continue
            # The tax itself, or its CGST / SGST halves, must be printed too.
            printed = next((x for x in pool if abs(x - gap) <= ROUNDING), None)
            half = next((x for x in pool if abs(x * 2 - gap) <= ROUNDING), None)
            if printed is None and half is None:
                continue
            agrees = (n == net) + (t == total) + (tax is not None and abs(gap - tax) <= ROUNDING)
            if not agrees:
                continue
            score = (agrees, t)
            if best is None or score > best[0]:
                best = (score, (n, printed if printed is not None else half * 2, t))
    return best[1] if best else None


def amounts(text):
    """Net (before tax), tax and total read from invoice text, line by line.

    The label and its figure may be far apart on a table row ("Taxable Value  18%  1,00,000.00")
    or on the next line, so the last figure on the label's line is taken, else the first
    figure on the next line. Returns {'net_amount', 'tax_amount', 'total_amount'} as strings."""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    found = {"net": [], "tax": [], "total": [], "igst": [], "cgst": [], "sgst": [], "bare": []}

    def figure(i):
        figs = _figures(lines[i])
        if figs:
            return figs[-1]
        if i + 1 < len(lines) and len(lines[i + 1]) <= 40 and not IN_WORDS.search(lines[i + 1]):
            nxt = _figures(lines[i + 1])
            return nxt[0] if nxt else None
        return None

    for i, line in enumerate(lines):
        if not line or IN_WORDS.search(line):
            continue
        label = line.split(":")[0] if ":" in line[:60] else line
        if NET.search(line):
            key = "net"
        elif TAX.search(line):
            key = "tax"
        elif TOTAL.search(line):
            key = "total"
        elif re.match(r"(?:igst|integrated\s*tax)\b", line, re.I):
            key = "igst"
        elif re.match(r"(?:cgst|central\s*tax)\b", line, re.I):
            key = "cgst"
        elif re.match(r"(?:sgst|utgst|state\s*tax)\b", line, re.I):
            key = "sgst"
        elif re.match(r"total\b", line, re.I):
            key = "bare"
        else:
            continue
        if key in ("net", "total") and SKIP.search(label) and not re.search(r"total|taxable|payable", label, re.I):
            continue
        value = figure(i)
        if value is not None:
            found[key].append(value)

    net = max(found["net"]) if found["net"] else None
    total = max(found["total"]) if found["total"] else (max(found["bare"]) if found["bare"] else None)
    if total is None and not found["net"]:
        # No labelled total: take the largest figure written with a currency sign / code
        # (₹, Rs, INR, USD). Only ever shown as a suggestion for a person to check.
        money = []
        for line in lines:
            if IN_WORDS.search(line) or SKIP.search(line):
                continue
            if re.search(r"₹|\brs\.?\s|\binr\b|\busd\b|\$", line, re.I):
                money += _figures(line)
        if money:
            total = max(money)
    tax = max(found["tax"]) if found["tax"] else None
    if tax is None and (found["igst"] or (found["cgst"] and found["sgst"])):
        tax = found["igst"][-1] if found["igst"] else found["cgst"][-1] + found["sgst"][-1]
    checked = _reconcile([v for ln in lines if not IN_WORDS.search(ln) for v in _figures(ln)], net, tax, total)
    if checked:
        net, tax, total = checked
    if net is not None and total is not None and net > total:
        net, total = (total, net) if tax is None else (net, None)
    if net is None and total is not None and tax is not None and tax < total:
        net = total - tax
    if total is None and net is not None and tax is not None:
        total = net + tax
    if net is not None and total is not None and tax is None and total > net:
        tax = total - net
    out = {}
    for key, value in (("net_amount", net), ("tax_amount", tax), ("total_amount", total)):
        if value is not None:
            out[key] = f"{value:.2f}"
    return out


INVOICE_NO = re.compile(r"(?<!way )(?<!way-)(?:tax\s*)?(?:invoice|inv\.?|bill)\s*(?:number|no\.?|num|#|id)\s*[:#\-.]?\s*([A-Za-z0-9][A-Za-z0-9/\-_.]{1,40})", re.I)


DATE = re.compile(r"\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]+\d{2,4}|\d{4}-\d{2}-\d{2}")
HEADER_NO = re.compile(r"^(?:tax\s*)?invoice\s*(?:number|no\.?|#)(?=\s|$)", re.I)
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
PERIOD = re.compile(r"(?:(?:billing|service|usage)\s*(?:period|month)|for\s+the\s+month(?:\s+of)?)\s*[:\-]?\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,'\-]*(20\d{2}|\d{2})\b", re.I)


def invoice_number(text):
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        for match in INVOICE_NO.finditer(line):
            value = match[1].rstrip(".-/")
            if re.search(r"\d", value) and not DATE.fullmatch(value):
                return value
        # A header row ("Invoice No.   Dated") with its values on the next line.
        if HEADER_NO.search(line.strip()) and i + 1 < len(lines):
            first = (lines[i + 1].split() or [""])[0].strip(":#").rstrip(".-/")
            if re.search(r"\d", first) and len(first) >= 2 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/\-_.]*", first) and not DATE.match(lines[i + 1].strip()):
                return first
    return ""


def suggestions(text):
    out = {}
    if number := invoice_number(text):
        out["invoice_number"] = number
    if period := PERIOD.search(text or ""):  # only when the bill says its month in words
        year = int(period[2]) + (2000 if len(period[2]) == 2 else 0)
        out["period"] = f"{year}-{MONTHS[period[1].lower()]:02d}"
    out.update(amounts(text))
    currency = re.search(r"\b(INR|USD|EUR|GBP|AUD|CAD|AED|SGD)\b", text or "")
    if currency:
        out["currency"] = currency[1]
    elif "₹" in (text or "") or re.search(r"\bRs\.?\s*\d", text or ""):
        out["currency"] = "INR"
    # '$' alone is ambiguous: no currency is guessed.
    return out


def read_text(content, extension):
    if extension == ".pdf":
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            return "\n".join((page.extract_text() or "")[:30000] for page in pdf.pages[:10])[:100000]
    if extension == ".csv":
        return content.decode("utf-8-sig", errors="replace")[:100000]
    if extension == ".xlsx":
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            lines = []
            for sheet in book.worksheets[:3]:
                for row in sheet.iter_rows(max_row=500, max_col=20, values_only=True):
                    lines.append(" ".join(str(v)[:500] for v in row if v is not None))
            return "\n".join(lines)[:100000]
        finally:
            book.close()
    return ""


async def extract_invoice(content, extension, ocr=None, thorough=False):
    """ocr: (endpoint, key) of the workspace (workspace_config.ocr), or None for no OCR.

    thorough (Read file again): never settles for the first reading. The file's own text
    and OCR are both read, and the one whose amounts add up is used."""
    try:
        text = await asyncio.to_thread(read_text, content, extension)
    except Exception:
        text = ""
    found = suggestions(text) if text.strip() else {}
    scannable = extension not in (".csv", ".xlsx")
    if text.strip():
        good = adds_up(found) is True if thorough else (found.get("net_amount") or found.get("total_amount"))
        # A PDF whose text layer has no readable total (scanned pages with a thin text
        # layer, amounts drawn as images) is worth sending to OCR when it is connected.
        if not (ocr and scannable) or (good and not thorough) or (extension != ".pdf" and not thorough):
            return _with_check("embedded_text", found, "Review extracted suggestions against the original document. Only the first 10 PDF pages / 500 spreadsheet rows were inspected.")
    if not scannable:
        return {"method": "manual", "suggestions": {}}, "No readable invoice totals were extracted. Enter and verify the amounts manually."
    if not ocr:
        return {"method": "manual", "suggestions": {}}, "Document saved. Scanned-image OCR needs Azure Document Intelligence: connect it in Settings → Connections, or enter totals manually."
    result = await analyze_document(content, ocr)
    if result is None or result == "invalid":
        if found:
            return _with_check("embedded_text", found, "OCR did not complete, so only the file's own text was read. Check the amounts against the original.")
        return {"method": "manual", "suggestions": {}}, ("OCR endpoint configuration is invalid. Document saved; manual review is available." if result
                else "Document saved, but OCR did not complete. Download the original and enter the amounts manually.")
    values, confidence = _ocr_values(result)
    page_text = suggestions(result.get("content") or "")
    if thorough:
        # Best first: amounts that add up, then the most complete reading. OCR wins a tie.
        readings = [values, page_text, found]
        best = max(range(3), key=lambda i: (adds_up(readings[i]) is True, sum(k in readings[i] for k in AMOUNT_KEYS), -i))
        chosen = {k: v for k, v in readings[best].items() if k in AMOUNT_KEYS}
        if best:
            confidence = {k: v for k, v in confidence.items() if k not in AMOUNT_KEYS}
        for key in ("invoice_number", "currency", "period"):
            value = values.get(key) or found.get(key) or page_text.get(key)
            if value:
                chosen[key] = value
        values = chosen
    elif not (values.get("net_amount") or values.get("total_amount")):
        # The invoice model found no totals: read the page text OCR returned.
        for k in AMOUNT_KEYS:
            if page_text.get(k):
                values.setdefault(k, page_text[k])
    out, message = _with_check("azure_invoice_ocr", values, "OCR suggestions require review. Multiple invoices in one file must be uploaded separately.")
    return {**out, "confidence": confidence}, message


AMOUNT_KEYS = ("net_amount", "tax_amount", "total_amount")


def _with_check(method, values, message):
    ok = adds_up(values)
    if ok is False:
        message = "The amounts read do not add up (before tax + tax is not the total). Correct them from the original before saving."
    return {"method": method, "suggestions": values, "adds_up": ok}, message


def _ocr_values(result):
    fields = ((result.get("documents") or [{}])[0]).get("fields", {})
    values = {}
    confidence = {}
    for field, key in (("SubTotal", "net_amount"), ("TotalTax", "tax_amount"), ("InvoiceTotal", "total_amount"), ("AmountDue", "amount_due"), ("InvoiceId", "invoice_number")):
        entry = fields.get(field, {})
        if field == "InvoiceId":
            value = entry.get("valueString")
        else:
            money = entry.get("valueCurrency") or {}
            value = money.get("amount")
            if money.get("currencyCode"):
                values["currency"] = money["currencyCode"]
        if value is not None:
            values[key] = str(value)
            confidence[key] = entry.get("confidence")
    due = values.pop("amount_due", None)
    if not values.get("total_amount") and due:
        values["total_amount"] = due
    if not values.get("net_amount") and values.get("total_amount") and values.get("tax_amount"):
        try:
            net = Decimal(values["total_amount"]) - Decimal(values["tax_amount"])
            if net > 0:
                values["net_amount"] = f"{net:.2f}"
        except Exception:
            pass
    return values, confidence


async def analyze_document(content, ocr, model="prebuilt-invoice"):
    """Run Azure Document Intelligence with the workspace's (endpoint, key). Returns
    analyzeResult, None on failure, or "invalid" when the endpoint is not an Azure AI endpoint."""
    if not ocr:
        return None
    endpoint, key = ocr
    endpoint = endpoint.rstrip("/")
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"} or not (parsed.hostname or "").endswith((".cognitiveservices.azure.com", ".api.cognitive.microsoft.com")):
        return "invalid"
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            headers = {"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/octet-stream"}
            response = await client.post(endpoint + f"/documentintelligence/documentModels/{model}:analyze", params={"api-version": "2024-11-30", "pages": "1-10"}, headers=headers, content=content)
            response.raise_for_status()
            operation = response.headers.get("operation-location", "")
            op = urlparse(operation)
            if op.scheme != "https" or op.netloc != parsed.netloc:
                raise ValueError("Invalid operation location")
            for _ in range(20):
                response = await client.get(operation, headers={"Ocp-Apim-Subscription-Key": key})
                response.raise_for_status()
                result = response.json()
                if result.get("status") == "failed":
                    return None
                if result.get("status") == "succeeded":
                    return result.get("analyzeResult") or {}
                await asyncio.sleep(1)
    except (httpx.HTTPError, ValueError, KeyError, AttributeError):
        pass
    return None


def comparison(documents):
    groups = {}
    for row in documents:
        if row["status"] == "void":
            continue
        key = (row["period"], row["currency"] or "Unspecified")
        entry = groups.setdefault(key, {"period": key[0], "currency": key[1], "pending": 0, **{kind: None for kind in KINDS}})
        if row["status"] != "confirmed":
            entry["pending"] += 1
            continue
        kind = row["kind"]
        entry[kind] = (entry[kind] or Decimal(0)) + Decimal(row["net_amount"])
    result = []
    for entry in groups.values():
        revenue, cost, usage = (entry[k] for k in KINDS)
        profit = revenue - cost if revenue is not None and cost is not None else None
        variance = cost - usage if cost is not None and usage is not None else None
        pending_period = sum(row["status"] == "needs_review" and row["period"] == entry["period"] for row in documents)
        result.append({**{key: str(value) if isinstance(value, Decimal) else value for key, value in entry.items()},
                       "pending": pending_period,
                       "profit": str(profit) if profit is not None else None,
                       "distributor_vs_usage": str(variance) if variance is not None else None,
                       "margin_pct": str((profit / revenue * 100).quantize(Decimal("0.01"))) if profit is not None and revenue > 0 else None})
    return sorted(result, key=lambda item: (item["period"], item["currency"]), reverse=True)


def workbook(customer, documents, ledger_data=None):
    book = Workbook()
    sheet = book.active
    sheet.title = "Comparison"
    sheet.append(["Customer", "Period", "Currency", "Revenue net", "Distributor net", "Azure usage net", "Gross profit/loss", "Distributor less usage", "Margin %", "Pending review"])
    for row in comparison(documents):
        sheet.append([customer["name"], row["period"], row["currency"], *[float(row[k]) if row[k] is not None else None for k in ("customer", "distributor", "azure_usage", "profit", "distributor_vs_usage", "margin_pct")], row["pending"]])
    sheet = book.create_sheet("Documents")
    sheet.append(["Type", "Period", "Invoice number", "Currency", "Net", "Tax", "Status", "Original filename", "SharePoint URL"])
    for row in documents:
        sheet.append([row[k] for k in ("kind", "period", "invoice_number", "currency", "net_amount", "tax_amount", "status", "filename", "web_url")])
    if ledger_data:
        sheet = book.create_sheet('Monthly ledger')
        sheet.append(['Month', 'Currency', 'Customer recorded', 'Distributor recorded', 'Azure usage', 'Net profit/loss', 'Needs review'])
        for row in ledger_data['months']:
            sheet.append([row[k] for k in ('period', 'currency', 'customer_amount', 'distributor_amount', 'usage_amount', 'profit', 'review_count')])
        sheet = book.create_sheet('Workload entries')
        keys = ('workload', 'period', 'currency', 'invoice_number', 'customer_amount', 'distributor_amount', 'usage_amount', 'payment_status', 'amount_basis', 'status', 'notes', 'source_row', 'archived', 'workload_archived')
        sheet.append(list(keys))
        for row in ledger_data['entries']:
            sheet.append([row.get(k) for k in keys])
    for sheet in book:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for row in sheet:
            for cell in row:
                # Customer-controlled strings must never become Excel formulas.
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 24
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
