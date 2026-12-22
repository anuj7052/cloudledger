"""Customer billing workspace with private cloud originals and reviewed totals."""
import asyncio
import hashlib
import io
import json
import uuid
import zipfile
from decimal import Decimal
from datetime import date
from pathlib import Path
from urllib.parse import quote
from typing import Literal

import aiosqlite
import httpx
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user, require_workspace_admin
from core.config import settings
from core.db import get_db
from services.billing_files import file_response
from services.billing_ledger import BILLING_TYPES
from services import billing_invoices as invoices, billing_sharepoint as sp, workspace_config
from services import billing_blob as blob
from services import billing_ledger as ledger

router = APIRouter(prefix="/api/billing", tags=["Azure Billing"])


@router.get('/dashboard')
async def dashboard(from_date: date, to_date: date, currency: str = '', source: Literal['ledger', 'invoices'] = 'ledger', customer_id: str = '', user=Depends(get_current_user), db=Depends(get_db)):
    from services.billing_dashboard import load
    if to_date < from_date or (to_date - from_date).days > 3660:
        raise HTTPException(422, 'Choose an end date on or after the start date, within ten years.')
    if currency and (len(currency) != 3 or not currency.isalpha() or not currency.isupper()):
        raise HTTPException(422, 'Use a three-letter uppercase currency code.')
    if customer_id:
        await customer_for(db, user['account_id'], customer_id)
    result = await load(db, user['account_id'], from_date, to_date, currency, source, customer_id)
    return {**result, 'can_edit': bool(user.get('can_administer')), 'workspace_role': 'admin' if user.get('can_administer') else 'user'}


class CustomerInput(BaseModel):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    company: str = Field(default="", max_length=200)
    contact_email: str = Field(default="", max_length=254)
    notes: str = Field(default="", max_length=4000)
    # CRM fields. None means "not sent": update keeps the stored value, so older
    # callers that only send name/company/email/notes never blank them.
    phone: str | None = Field(default=None, max_length=40)
    gstin: str | None = Field(default=None, max_length=20)
    billing_address: str | None = Field(default=None, max_length=1000)
    account_manager: str | None = Field(default=None, max_length=150)
    status: Literal["active", "prospect", "on_hold", "churned"] | None = None
    payment_terms: str | None = Field(default=None, max_length=100)


CRM_FIELDS = ("phone", "gstin", "billing_address", "account_manager", "status", "payment_terms")


class ConnectionInput(BaseModel):
    site_url: str = Field(max_length=500)
    library: str = Field(default="Documents", min_length=1, max_length=150)
    folder: str = Field(default="", max_length=500)


class ReviewInput(BaseModel):
    invoice_number: str = Field(default="", max_length=150)
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    net_amount: Decimal = Field(max_digits=18, decimal_places=4, allow_inf_nan=False)
    tax_amount: Decimal = Field(default=Decimal(0), max_digits=18, decimal_places=4, allow_inf_nan=False)


async def one(db, sql, params):
    async with db.execute(sql, params) as cursor:
        row = await cursor.fetchone()
    return dict(row) if row else None


async def customer_for(db, owner, customer_id):
    row = await one(db, "SELECT * FROM billing_customers WHERE id=? AND owner_id=?", (customer_id, owner))
    if not row:
        raise HTTPException(404, "Customer not found.")
    return row


async def documents_for(db, owner, customer_id):
    async with db.execute("SELECT * FROM billing_documents WHERE owner_id=? AND customer_id=? ORDER BY created_at DESC", (owner, customer_id)) as cursor:
        return [dict(row) for row in await cursor.fetchall()]


def document_output(row):
    return {**row, "storage_provider": "azure_blob" if row["drive_id"] == "azure-blob" else "sharepoint", "extraction": json.loads(row["extraction"])}


async def connection_for(db, owner):
    """This workspace's own storage (or the shared one for home workspaces), else its SharePoint folder."""
    if await blob.available(owner):
        t = await blob.target(owner)
        return {"provider": "azure_blob", "drive_id": "azure-blob", "container": t.base.rsplit("/", 1)[-1], "own": not t.shared}
    row = await one(db, "SELECT * FROM billing_connections WHERE owner_id=?", (owner,))
    if not row:
        raise HTTPException(409, blob.NO_STORAGE)
    return row


@router.get("/connection")
async def connection(user=Depends(get_current_user), db=Depends(get_db)):
    owner = user["account_id"]
    if await blob.available(owner):
        row = await connection_for(db, owner)
    else:
        row = await one(db, "SELECT * FROM billing_connections WHERE owner_id=?", (owner,))
    return {"connection": row, "ocr_configured": bool(await workspace_config.ocr(owner)), "can_edit": bool(user.get("can_administer"))}


@router.post("/storage/check")
async def check_storage(user=Depends(require_workspace_admin)):
    owner = user["account_id"]
    provider = await blob.verify(owner)
    t = await blob.target(owner)
    return {"provider": provider, "status": "ready", "container": t.base.rsplit("/", 1)[-1]}


@router.put("/connection")
async def connect(body: ConnectionInput, user=Depends(require_workspace_admin), db=Depends(get_db), graph_token: str = Header(default="", alias="X-Billing-Graph-Token")):
    async with httpx.AsyncClient(timeout=30) as client:
        await sp.verify_identity(client, graph_token, user)
        target = await sp.resolve_folder(client, graph_token, body.site_url, body.library, body.folder)
    await db.execute("""INSERT INTO billing_connections(owner_id,site_url,drive_id,folder_id,folder_url,connected_by)
        VALUES(?,?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET site_url=excluded.site_url,
        drive_id=excluded.drive_id,folder_id=excluded.folder_id,folder_url=excluded.folder_url,
        connected_by=excluded.connected_by,updated_at=CURRENT_TIMESTAMP""", (user["account_id"], body.site_url, target["drive_id"], target["folder_id"], target["folder_url"], user["user_id"]))
    await db.commit()
    return {"connection": await connection_for(db, user["account_id"])}


@router.get("/customers")
async def customers(user=Depends(get_current_user), db=Depends(get_db)):
    async with db.execute("SELECT c.*, a.entity_id IS NOT NULL AS archived FROM billing_customers c LEFT JOIN billing_archives a ON a.owner_id=c.owner_id AND a.entity_type='customer' AND a.entity_id=c.id WHERE c.owner_id=? ORDER BY c.name", (user["account_id"],)) as cursor:
        return {"items": [dict(row) for row in await cursor.fetchall()]}


@router.post("/customers", status_code=201)
async def create_customer(body: CustomerInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    key = str(uuid.uuid4())
    crm = {f: getattr(body, f) for f in CRM_FIELDS if getattr(body, f) is not None}
    columns = ["id", "owner_id", "name", "company", "contact_email", "notes", *crm]
    await db.execute(f"INSERT INTO billing_customers({','.join(columns)}) VALUES({','.join('?' * len(columns))})", (key, user["account_id"], body.name.strip(), body.company, body.contact_email, body.notes, *[v.strip() for v in crm.values()]))
    await ledger.audit(db, user['account_id'], user['user_id'], 'customer', key, 'create', {}, {**body.model_dump(), 'customer_id': key})
    await db.commit()
    return await customer_for(db, user["account_id"], key)


@router.put("/customers/{customer_id}")
async def update_customer(customer_id: str, body: CustomerInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    previous = await customer_for(db, user["account_id"], customer_id)
    crm = {f: getattr(body, f).strip() for f in CRM_FIELDS if getattr(body, f) is not None}
    assignments = ",".join(f"{f}=?" for f in ["name", "company", "contact_email", "notes", *crm])
    await db.execute(f"UPDATE billing_customers SET {assignments} WHERE id=? AND owner_id=?", (body.name.strip(), body.company, body.contact_email, body.notes, *crm.values(), customer_id, user["account_id"]))
    await ledger.audit(db, user['account_id'], user['user_id'], 'customer', customer_id, 'update', previous, body.model_dump(exclude_none=True))
    await db.commit()
    return await customer_for(db, user["account_id"], customer_id)


@router.get("/customers/{customer_id}")
async def profile(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    customer = await customer_for(db, user["account_id"], customer_id)
    documents = await documents_for(db, user["account_id"], customer_id)
    return {"customer": customer, "documents": [document_output(row) for row in documents], "comparison": invoices.comparison(documents)}


@router.post("/customers/{customer_id}/documents", status_code=201)
async def upload_document(customer_id: str, kind: Literal["customer", "distributor", "azure_usage"] = Form(...), period: str = Form(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), file: UploadFile = File(...), graph_token: str = Header(default="", alias="X-Billing-Graph-Token"), user=Depends(require_workspace_admin), db: aiosqlite.Connection = Depends(get_db)):
    owner = user["account_id"]
    await customer_for(db, owner, customer_id)
    if await ledger.is_archived(db, owner, "customer", customer_id):
        raise HTTPException(409, "Restore this customer before uploading bills.")
    destination = await connection_for(db, owner)
    filename = (file.filename or "invoice").replace("\\", "/").rsplit("/", 1)[-1][:180]
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".csv"}:
        raise HTTPException(422, "Upload a PDF, PNG, JPEG, XLSX or CSV file.")
    content = await file.read(10 * 1024 * 1024 + 1)
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "Upload a non-empty file up to 10 MB.")
    if extension == ".xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
                    raise HTTPException(413, "Expanded spreadsheet exceeds the 40 MB processing limit.")
        except zipfile.BadZipFile:
            raise HTTPException(422, "Invalid XLSX workbook.") from None
    digest = hashlib.sha256(content).hexdigest()
    existing = await one(db, "SELECT * FROM billing_documents WHERE owner_id=? AND customer_id=? AND kind=? AND sha256=?", (owner, customer_id, kind, digest))
    if existing:
        return {"document": document_output(existing), "duplicate": True}
    # Deterministic storage path makes a network retry overwrite the same bytes,
    # rather than creating another original. The database also rejects duplicates.
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"billing:{owner}:{customer_id}:{kind}:{digest}"))
    if destination.get("provider") == "azure_blob":
        saved = await blob.upload(owner, customer_id, period, kind, digest + extension, content)
    else:
        async with httpx.AsyncClient(timeout=60) as client:
            await sp.verify_identity(client, graph_token, user)
            saved = await sp.upload(client, graph_token, destination, owner, customer_id, period, kind, digest + extension, content)
    await db.execute("""INSERT INTO billing_documents(id,owner_id,customer_id,kind,period,filename,sha256,drive_id,item_id,web_url,uploaded_by)
        VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id,customer_id,kind,sha256) DO NOTHING""", (key, owner, customer_id, kind, period, filename, digest, destination["drive_id"], saved["id"], saved.get("webUrl", ""), user["user_id"]))
    await ledger.audit(db, owner, user['user_id'], 'document', key, 'create', {}, {'customer_id': customer_id, 'kind': kind, 'period': period, 'filename': filename})
    await db.commit()
    try:
        extracted, message = await asyncio.wait_for(invoices.extract_invoice(content, extension, await workspace_config.ocr(owner)), timeout=55)
    except (TimeoutError, ValueError):
        extracted, message = {"method": "manual", "suggestions": {}}, "Original saved to cloud storage. Extraction timed out; review it and enter totals manually."
    await db.execute("UPDATE billing_documents SET extraction=?,extraction_message=? WHERE id=? AND owner_id=?", (json.dumps(extracted), message, key, owner))
    await db.commit()
    return {"document": document_output(await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (key, owner))), "duplicate": False}


@router.get("/documents/{document_id}/download")
async def download_document(document_id: str, user=Depends(get_current_user), db=Depends(get_db), inline: bool = False):
    row = await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, user["account_id"]))
    if not row:
        raise HTTPException(404, "Bill not found.")
    if row["drive_id"] != "azure-blob":
        raise HTTPException(409, "This original is in SharePoint. Use its original document link.")
    content = await blob.download(user["account_id"], row["customer_id"], row["item_id"])
    return file_response(content, row['filename'], inline)


@router.put("/documents/{document_id}/review")
async def review_document(document_id: str, body: ReviewInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    row = await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, user["account_id"]))
    if not row:
        raise HTTPException(404, "Bill not found.")
    if row["status"] == "void":
        raise HTTPException(409, "This bill was excluded. Upload the corrected document instead.")
    if await ledger.is_archived(db, user["account_id"], "customer", row["customer_id"]):
        raise HTTPException(409, "Restore this customer before reviewing bills.")
    if body.invoice_number.strip():
        duplicate = await one(db, "SELECT id FROM billing_documents WHERE owner_id=? AND customer_id=? AND kind=? AND invoice_number=? AND status='confirmed' AND id<>?", (user["account_id"], row["customer_id"], row["kind"], body.invoice_number.strip(), document_id))
        if duplicate:
            raise HTTPException(409, "This invoice number has already been confirmed for this customer and bill type.")
    try:
        await db.execute("UPDATE billing_documents SET invoice_number=?,period=?,currency=?,net_amount=?,tax_amount=?,status='confirmed',reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND owner_id=?", (body.invoice_number.strip(), body.period, body.currency, str(body.net_amount), str(body.tax_amount), user["user_id"], document_id, user["account_id"]))
        await ledger.audit(db, user['account_id'], user['user_id'], 'document', document_id, 'update',
                           {k: row.get(k) for k in ('customer_id', 'filename', 'invoice_number', 'period', 'currency', 'net_amount', 'tax_amount', 'status')},
                           {'customer_id': row['customer_id'], 'filename': row['filename'], 'invoice_number': body.invoice_number.strip(), 'period': body.period, 'currency': body.currency, 'net_amount': str(body.net_amount), 'tax_amount': str(body.tax_amount), 'status': 'confirmed'})
        await db.commit()
    except Exception as exc:
        # Backstop the friendly precheck when two reviewers confirm at once.
        if isinstance(exc, aiosqlite.IntegrityError) or getattr(exc, "sqlstate", None) == "23505":
            await db.rollback()
            raise HTTPException(409, "This invoice number has already been confirmed.") from None
        raise
    return {"status": "confirmed"}


class BillEntryInput(BaseModel):
    """Every column of the monthly entry, as the person left it in the form."""
    invoice_number: str = Field(default="", max_length=200)
    customer_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    distributor_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    usage_amount: Decimal | None = Field(default=None, max_digits=18, decimal_places=4, allow_inf_nan=False)
    distributor: str = Field(default="", max_length=120)
    distributor_invoice: str = Field(default="", max_length=200)
    billing_type: Literal[BILLING_TYPES] = "Azure usage"
    received_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)
    received_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    payment_status: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=4000)
    amount_basis: Literal["unspecified", "gross", "net"] = "gross"
    status: Literal["recorded", "needs_review"] = "recorded"
    cost_scope: Literal["subscription", "tenant"] = "subscription"
    # The entry this form was filled from and its revision, so another person's edit is not lost.
    entry_id: str = Field(default="", max_length=64)
    revision: int = Field(default=0, ge=0)


class ToEntryInput(ReviewInput):
    workload_id: str = Field(default="", max_length=64)
    entry: BillEntryInput | None = None


# Which entry column a bill's full amount (before tax + tax) goes into, by bill type.
ENTRY_TARGET = {"customer": ("customer_amount", "invoice_number"),
                "distributor": ("distributor_amount", "distributor_invoice"),
                "azure_usage": ("usage_amount", "")}
ENTRY_COLUMNS = tuple(f for f in BillEntryInput.model_fields if f not in ("entry_id", "revision"))


async def bill_for(db, owner, document_id):
    row = await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, owner))
    if not row:
        raise HTTPException(404, "Bill not found.")
    return row


async def entry_for(db, owner, row, workload_id, period):
    """The entry a bill belongs on: the one already made from it, else that
    subscription and month's entry whose amount is still empty, else None."""
    if row["entry_id"]:
        entry = await one(db, "SELECT * FROM billing_ledger WHERE id=? AND owner_id=?", (row["entry_id"], owner))
        if entry and not await ledger.is_archived(db, owner, "entry", entry["id"]):
            return entry
    column = ENTRY_TARGET.get(row["kind"], ENTRY_TARGET["customer"])[0]
    async with db.execute(f"SELECT * FROM billing_ledger WHERE owner_id=? AND customer_id=? AND workload_id=? AND period=? AND ({column} IS NULL OR {column}='') ORDER BY created_at",
                          (owner, row["customer_id"], workload_id, period)) as cursor:
        for entry in [dict(r) for r in await cursor.fetchall()]:
            if not await ledger.is_archived(db, owner, "entry", entry["id"]):
                return entry
    return None


@router.get("/documents/{document_id}/entry-targets")
async def entry_targets(document_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    """The customer's subscriptions a bill can be entered under."""
    owner = user["account_id"]
    row = await bill_for(db, owner, document_id)
    async with db.execute("SELECT id, name, distributor FROM billing_workloads WHERE owner_id=? AND customer_id=? ORDER BY name", (owner, row["customer_id"])) as cursor:
        works = [dict(r) for r in await cursor.fetchall()]
    works = [w for w in works if not await ledger.is_archived(db, owner, "workload", w["id"])]
    entry = await entry_for(db, owner, row, "", "") if row["entry_id"] else None
    return {"workloads": works, "entry_id": entry["id"] if entry else "", "workload_id": entry["workload_id"] if entry else "",
            "column": ENTRY_TARGET.get(row["kind"], ENTRY_TARGET["customer"])[0], "billing_types": list(BILLING_TYPES)}


@router.get("/documents/{document_id}/entry-draft")
async def entry_draft(document_id: str, workload_id: str, period: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user=Depends(get_current_user), db=Depends(get_db)):
    """The saved entry this bill would be put on, so the form shows all its columns. Changes nothing."""
    owner = user["account_id"]
    entry = await entry_for(db, owner, await bill_for(db, owner, document_id), workload_id, period)
    return {"entry": {k: entry.get(k) for k in (*ENTRY_COLUMNS, "id", "revision", "period", "currency")} if entry else None}


@router.post("/documents/{document_id}/entry")
async def document_to_entry(document_id: str, body: ToEntryInput, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Confirm the bill with these amounts and save the month's entry with every column
    as the person left it. Without `entry`, only the full amount (including tax) and the
    invoice number are put on the entry."""
    owner = user["account_id"]
    row = await bill_for(db, owner, document_id)
    column, invoice_column = ENTRY_TARGET.get(row["kind"], ENTRY_TARGET["customer"])
    works = (await entry_targets(document_id, user, db))["workloads"]
    workload_id = body.workload_id or (works[0]["id"] if len(works) == 1 else "")
    if not works:
        raise HTTPException(409, "Add a subscription for this customer first (Monthly billing → Subscriptions).")
    if workload_id not in {w["id"] for w in works}:
        raise HTTPException(422, "Choose which subscription this bill is for.")
    entry = await entry_for(db, owner, row, workload_id, body.period)
    form = body.entry
    if form and (form.entry_id != (entry["id"] if entry else "") or (entry and form.revision != entry["revision"])):
        raise HTTPException(409, "This month's entry changed since the form was opened. Check the columns again, then save.")
    total = str(body.net_amount + body.tax_amount)
    invoice = body.invoice_number.strip()
    note = f"Amount from bill {row['filename']}"
    if form:
        data = form.model_dump()
        fields = {k: (str(data[k]) if isinstance(data[k], Decimal) else data[k].strip() if isinstance(data[k], str) else data[k]) for k in ENTRY_COLUMNS}
    else:
        fields = {column: total, **({invoice_column: invoice} if invoice_column and invoice else {})}
        if not entry:
            fields.update(amount_basis="gross", notes=note)
    fields.update(period=body.period, currency=body.currency)
    await review_document(document_id, ReviewInput(**body.model_dump(include=set(ReviewInput.model_fields))), user, db)
    if entry:
        cursor = await db.execute(f"UPDATE billing_ledger SET {','.join(f'{k}=?' for k in fields)},workload_id=?,revision=revision+1,updated_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND owner_id=? AND revision=?",
                                  (*fields.values(), workload_id, user["user_id"], entry["id"], owner, entry["revision"]))
        if cursor.rowcount != 1:
            raise HTTPException(409, "This month's entry changed since the form was opened. Check the columns again, then save.")
        await ledger.audit(db, owner, user["user_id"], "entry", entry["id"], "update", {k: entry.get(k) for k in fields}, {**fields, "source": note})
        key, created = entry["id"], False
    else:
        key, created = str(uuid.uuid4()), True
        await db.execute(f"INSERT INTO billing_ledger(id,owner_id,customer_id,workload_id,{','.join(fields)},updated_by) VALUES(?,?,?,?,{','.join('?' for _ in fields)},?)",
                         (key, owner, row["customer_id"], workload_id, *fields.values(), user["user_id"]))
        await ledger.audit(db, owner, user["user_id"], "entry", key, "create", {}, {**fields, "source": note})
    await db.execute("UPDATE billing_documents SET entry_id=? WHERE id=? AND owner_id=?", (key, document_id, owner))
    await db.commit()
    return {"entry_id": key, "created": created, "amount": fields.get(column) or "0", "column": column, "workload_id": workload_id}


@router.delete("/documents/{document_id}")
async def delete_document(document_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Delete a wrongly uploaded bill and its stored file. A file kept from a mail
    stays with that mail (only the bill record goes)."""
    owner = user["account_id"]
    row = await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, owner))
    if not row:
        raise HTTPException(404, "Bill not found.")
    if row["drive_id"] == "azure-blob" and row["item_id"] and row["uploaded_by"] != "mail-import":
        try:
            await blob.delete(owner, row["customer_id"], row["item_id"])
        except HTTPException as exc:
            if exc.status_code not in (404, 409):
                raise
    await db.execute("DELETE FROM billing_documents WHERE id=? AND owner_id=?", (document_id, owner))
    from services.billing_mail_import import released
    await released(db, owner, 'document', [document_id])
    await ledger.audit(db, owner, user["user_id"], "document", document_id, "delete",
                       {k: row.get(k) for k in ("customer_id", "kind", "period", "filename", "invoice_number", "currency", "net_amount", "status")}, {})
    await db.commit()
    return {"deleted": True}


@router.post("/documents/{document_id}/read")
async def read_document_again(document_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    """Read the bill's file again (with OCR when set up). Only the suggestions shown
    while checking it change; the saved amounts never do."""
    owner = user["account_id"]
    row = await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, owner))
    if not row:
        raise HTTPException(404, "Bill not found.")
    if row["drive_id"] != "azure-blob" or not row["item_id"]:
        raise HTTPException(409, "This bill's file is not in app storage, so it cannot be read again.")
    content = await blob.download(owner, row["customer_id"], row["item_id"])
    extension = Path(row["filename"]).suffix.lower() or ".pdf"
    try:
        extracted, message = await asyncio.wait_for(invoices.extract_invoice(content, extension, await workspace_config.ocr(owner), thorough=True), timeout=55)
    except (TimeoutError, ValueError):
        raise HTTPException(504, "Reading the file took too long. Enter the amounts by hand.") from None
    old = json.loads(row["extraction"] or "{}")
    await db.execute("UPDATE billing_documents SET extraction=?,extraction_message=? WHERE id=? AND owner_id=?", (json.dumps({**{k: v for k, v in old.items() if k not in ("confidence", "adds_up")}, **extracted}), message, document_id, owner))
    await db.commit()
    return document_output(await one(db, "SELECT * FROM billing_documents WHERE id=? AND owner_id=?", (document_id, owner)))


@router.post("/documents/{document_id}/exclude")
async def exclude_document(document_id: str, user=Depends(require_workspace_admin), db=Depends(get_db)):
    row = await one(db, "SELECT id,customer_id,filename,status FROM billing_documents WHERE id=? AND owner_id=?", (document_id, user["account_id"]))
    if not row:
        raise HTTPException(404, "Bill not found.")
    await db.execute("UPDATE billing_documents SET status='void',reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND owner_id=?", (user["user_id"], document_id, user["account_id"]))
    await ledger.audit(db, user['account_id'], user['user_id'], 'document', document_id, 'update', dict(row), {**dict(row), 'status': 'void'})
    await db.commit()
    return {"status": "void"}


@router.get("/customers/{customer_id}/export")
async def export(customer_id: str, user=Depends(get_current_user), db=Depends(get_db)):
    customer = await customer_for(db, user["account_id"], customer_id)
    content = await asyncio.to_thread(invoices.workbook, customer, await documents_for(db, user["account_id"], customer_id), await ledger.customer_ledger(db, user['account_id'], customer_id))
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="azure-billing.xlsx"'})


@router.post("/customers/{customer_id}/export-cloud")
@router.post("/customers/{customer_id}/export-sharepoint", include_in_schema=False)
async def export_sharepoint(customer_id: str, graph_token: str = Header(default="", alias="X-Billing-Graph-Token"), user=Depends(require_workspace_admin), db=Depends(get_db)):
    owner = user["account_id"]
    customer = await customer_for(db, owner, customer_id)
    destination = await connection_for(db, owner)
    content = await asyncio.to_thread(invoices.workbook, customer, await documents_for(db, owner, customer_id), await ledger.customer_ledger(db, owner, customer_id))
    filename = f"comparison-{uuid.uuid4().hex[:12]}.xlsx"
    if destination.get("provider") == "azure_blob":
        await blob.upload(owner, customer_id, "Reports", "comparison", filename, content)
        return {"provider": "azure_blob", "filename": filename}
    async with httpx.AsyncClient(timeout=60) as client:
        await sp.verify_identity(client, graph_token, user)
        saved = await sp.upload(client, graph_token, destination, owner, customer_id, "Reports", "comparison", filename, content)
    return {"provider": "sharepoint", "web_url": saved.get("webUrl", "")}
