"""Workspace-scoped customer billing records. Original documents live in SharePoint."""
SCHEMAS = {
    "billing_archives": """CREATE TABLE IF NOT EXISTS billing_archives (
        owner_id INTEGER NOT NULL, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
        archived_by TEXT NOT NULL, archived_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        PRIMARY KEY(owner_id,entity_type,entity_id)
    )""",
    "billing_connections": """CREATE TABLE IF NOT EXISTS billing_connections (
        owner_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        site_url TEXT NOT NULL, drive_id TEXT NOT NULL, folder_id TEXT NOT NULL,
        folder_url TEXT NOT NULL, connected_by TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_customers": """CREATE TABLE IF NOT EXISTS billing_customers (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL, contact_email TEXT NOT NULL DEFAULT '',
        company TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_documents": """CREATE TABLE IF NOT EXISTS billing_documents (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        customer_id TEXT NOT NULL REFERENCES billing_customers(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, period TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
        drive_id TEXT NOT NULL, item_id TEXT NOT NULL, web_url TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'needs_review', extraction TEXT NOT NULL DEFAULT '{}',
        extraction_message TEXT NOT NULL DEFAULT '', invoice_number TEXT NOT NULL DEFAULT '',
        currency TEXT NOT NULL DEFAULT '', net_amount TEXT, tax_amount TEXT,
        uploaded_by TEXT NOT NULL, reviewed_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP), reviewed_at TEXT,
        UNIQUE(owner_id, customer_id, kind, sha256)
    )""",
    "billing_imports": """CREATE TABLE IF NOT EXISTS billing_imports (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        source_hash TEXT NOT NULL, billing_year INTEGER NOT NULL, filename TEXT NOT NULL,
        blob_path TEXT NOT NULL, created_by TEXT NOT NULL, summary TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        UNIQUE(owner_id,source_hash,billing_year)
    )""",
    "billing_workloads": """CREATE TABLE IF NOT EXISTS billing_workloads (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        name TEXT NOT NULL, po_id TEXT NOT NULL DEFAULT '', po_date TEXT NOT NULL DEFAULT '',
        period_start TEXT NOT NULL DEFAULT '', period_end TEXT NOT NULL DEFAULT '',
        frequency TEXT NOT NULL DEFAULT '', plan_name TEXT NOT NULL DEFAULT '',
        requirement_id TEXT NOT NULL DEFAULT '', distributor TEXT NOT NULL DEFAULT '',
        owner TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_ledger": """CREATE TABLE IF NOT EXISTS billing_ledger (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        workload_id TEXT NOT NULL REFERENCES billing_workloads(id),
        period TEXT NOT NULL, currency TEXT NOT NULL, invoice_number TEXT NOT NULL DEFAULT '',
        customer_amount TEXT, distributor_amount TEXT, usage_amount TEXT,
        payment_status TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        distributor TEXT NOT NULL DEFAULT '',
        amount_basis TEXT NOT NULL DEFAULT 'unspecified', status TEXT NOT NULL DEFAULT 'recorded',
        source_import_id TEXT, source_row INTEGER, raw_cells TEXT NOT NULL DEFAULT '{}',
        revision INTEGER NOT NULL DEFAULT 1, updated_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP), updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_extra_charges": """CREATE TABLE IF NOT EXISTS billing_extra_charges (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        period TEXT NOT NULL, charge_type TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        invoice_number TEXT NOT NULL DEFAULT '', amount TEXT NOT NULL, currency TEXT NOT NULL,
        amount_basis TEXT NOT NULL DEFAULT 'gross', created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    # Money received against an extra charge; several part payments are fine.
    "billing_extra_payments": """CREATE TABLE IF NOT EXISTS billing_extra_payments (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        charge_id TEXT NOT NULL, amount TEXT NOT NULL, received_on TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    # Quotations / proposals to (or from) a customer, entered by hand or read from mail.
    "billing_quotes": """CREATE TABLE IF NOT EXISTS billing_quotes (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id), customer_id TEXT NOT NULL,
        number TEXT NOT NULL DEFAULT '', quote_date TEXT NOT NULL DEFAULT '', valid_until TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '', amount TEXT, currency TEXT NOT NULL DEFAULT 'INR', amount_basis TEXT NOT NULL DEFAULT 'net',
        status TEXT NOT NULL DEFAULT 'sent', notes TEXT NOT NULL DEFAULT '', service_id TEXT NOT NULL DEFAULT '',
        file_name TEXT NOT NULL DEFAULT '', file_path TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual',
        created_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP), updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    # Monthly Azure cost per tenant / subscription / service, kept so the all-tenants
    # view loads from the database; refreshed from Cost Management in the background.
    "billing_estate_costs": """CREATE TABLE IF NOT EXISTS billing_estate_costs (
        owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL, subscription_id TEXT NOT NULL, period TEXT NOT NULL, service TEXT NOT NULL,
        tenant_name TEXT NOT NULL DEFAULT '', subscription_name TEXT NOT NULL DEFAULT '', amount REAL NOT NULL DEFAULT 0, currency TEXT NOT NULL DEFAULT '',
        synced_at TEXT NOT NULL DEFAULT '', PRIMARY KEY(owner_id, tenant_id, subscription_id, period, service)
    )""",
    "billing_estate_sync": """CREATE TABLE IF NOT EXISTS billing_estate_sync (
        owner_id INTEGER NOT NULL, tenant_id TEXT NOT NULL, tenant_name TEXT NOT NULL DEFAULT '', subscriptions INTEGER NOT NULL DEFAULT 0,
        synced_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', PRIMARY KEY(owner_id, tenant_id)
    )""",
    "billing_services": """CREATE TABLE IF NOT EXISTS billing_services (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        workload_id TEXT NOT NULL REFERENCES billing_workloads(id),
        name TEXT NOT NULL, po_number TEXT NOT NULL DEFAULT '', po_date TEXT NOT NULL DEFAULT '',
        boq_ref TEXT NOT NULL DEFAULT '', activated_on TEXT NOT NULL DEFAULT '', stopped_on TEXT NOT NULL DEFAULT '',
        monthly_cost TEXT, currency TEXT NOT NULL DEFAULT 'INR', status TEXT NOT NULL DEFAULT 'active',
        description TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP), updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_service_files": """CREATE TABLE IF NOT EXISTS billing_service_files (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL, service_id TEXT NOT NULL REFERENCES billing_services(id),
        kind TEXT NOT NULL, filename TEXT NOT NULL, item_id TEXT NOT NULL, size INTEGER NOT NULL,
        uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_service_notes": """CREATE TABLE IF NOT EXISTS billing_service_notes (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        service_id TEXT NOT NULL REFERENCES billing_services(id), body TEXT NOT NULL,
        author TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_azure_links": """CREATE TABLE IF NOT EXISTS billing_azure_links (
        owner_id INTEGER NOT NULL REFERENCES users(id),
        tenant_id TEXT NOT NULL, subscription_id TEXT NOT NULL, azure_name TEXT NOT NULL DEFAULT '',
        customer_id TEXT NOT NULL, workload_id TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL DEFAULT 'auto', score REAL NOT NULL DEFAULT 0,
        updated_by TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        PRIMARY KEY(owner_id, tenant_id, subscription_id)
    )""",
    "billing_combined_bills": """CREATE TABLE IF NOT EXISTS billing_combined_bills (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        period TEXT NOT NULL, invoice_number TEXT NOT NULL DEFAULT '',
        distributor TEXT NOT NULL DEFAULT '', distributor_invoice TEXT NOT NULL DEFAULT '',
        currency TEXT NOT NULL DEFAULT 'INR', amount_basis TEXT NOT NULL DEFAULT 'gross',
        lines TEXT NOT NULL DEFAULT '[]', received_amount TEXT, payment_status TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_credit_notes": """CREATE TABLE IF NOT EXISTS billing_credit_notes (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL REFERENCES billing_customers(id),
        workload_id TEXT NOT NULL DEFAULT '', period TEXT NOT NULL,
        distributor TEXT NOT NULL DEFAULT '', cn_number TEXT NOT NULL DEFAULT '', cn_date TEXT NOT NULL DEFAULT '',
        amount TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'INR', amount_basis TEXT NOT NULL DEFAULT 'net',
        reason TEXT NOT NULL DEFAULT 'Other', notes TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_reminders": """CREATE TABLE IF NOT EXISTS billing_reminders (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        customer_id TEXT NOT NULL, sent_to TEXT NOT NULL, subject TEXT NOT NULL,
        body TEXT NOT NULL, total_due TEXT NOT NULL, approved_by TEXT NOT NULL,
        status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_changes": """CREATE TABLE IF NOT EXISTS billing_changes (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id), entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL, action TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
        actor TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    # Mail auto-import: one row per mail attachment (or approval mail) the
    # importer acted on, so nothing is imported twice and every automatic
    # change can be reviewed, approved or undone.
    "billing_mail_items": """CREATE TABLE IF NOT EXISTS billing_mail_items (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
        message_id TEXT NOT NULL, part_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'review', customer_id TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL DEFAULT '',
        mail_subject TEXT NOT NULL DEFAULT '', mail_from TEXT NOT NULL DEFAULT '', mail_date TEXT NOT NULL DEFAULT '',
        web_link TEXT NOT NULL DEFAULT '', fields TEXT NOT NULL DEFAULT '{}', created TEXT NOT NULL DEFAULT '[]',
        reviewed_by TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        UNIQUE(owner_id, message_id, part_id)
    )""",
    # Contacts of the linked Freshsales account, used to recognise a customer's mail.
    "billing_crm_contacts": """CREATE TABLE IF NOT EXISTS billing_crm_contacts (
        owner_id INTEGER NOT NULL, customer_id TEXT NOT NULL, email TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_id, customer_id, email)
    )""",
    # Freshdesk tickets of linked customers, copied from the stored CRM snapshot for reports.
    # Requests found in customer mail / tickets ("please upgrade this VM"), kept as notes.
    "billing_action_notes": """CREATE TABLE IF NOT EXISTS billing_action_notes (
        id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, customer_id TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'manual', source_key TEXT NOT NULL DEFAULT '', source_label TEXT NOT NULL DEFAULT '',
        source_link TEXT NOT NULL DEFAULT '', requested_by TEXT NOT NULL DEFAULT '', requested_at TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL DEFAULT '', target TEXT NOT NULL DEFAULT '', text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open', done_by TEXT NOT NULL DEFAULT '', done_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
        UNIQUE(owner_id, customer_id, source, source_key, text)
    )""",
    "billing_crm_tickets": """CREATE TABLE IF NOT EXISTS billing_crm_tickets (
        owner_id INTEGER NOT NULL, customer_id TEXT NOT NULL, ticket_id INTEGER NOT NULL,
        subject TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '', status_code INTEGER,
        priority TEXT NOT NULL DEFAULT '', priority_code INTEGER, type TEXT NOT NULL DEFAULT '',
        requester TEXT NOT NULL DEFAULT '', opened_at TEXT NOT NULL DEFAULT '', resolved_at TEXT NOT NULL DEFAULT '',
        first_response_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
        synced_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_id, customer_id, ticket_id)
    )""",
    # Workspace-wide Freshdesk ticket read: where it stopped, so it resumes and then reads only changes.
    "billing_crm_ticket_sync": """CREATE TABLE IF NOT EXISTS billing_crm_ticket_sync (
        owner_id INTEGER PRIMARY KEY, synced_until TEXT NOT NULL DEFAULT '', synced_at TEXT NOT NULL DEFAULT '',
        complete INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
    )""",
    # The workspace's own connections (storage SAS, CRM / OCR / mail keys), encrypted.
    "billing_workspace_settings": """CREATE TABLE IF NOT EXISTS billing_workspace_settings (
        owner_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        sealed TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
    )""",
    "billing_mail_sync": """CREATE TABLE IF NOT EXISTS billing_mail_sync (
        owner_id INTEGER PRIMARY KEY REFERENCES users(id), mailbox TEXT NOT NULL DEFAULT '',
        last_run TEXT NOT NULL DEFAULT '', last_result TEXT NOT NULL DEFAULT '{}'
    )""",
}

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_billing_mail_items_owner ON billing_mail_items(owner_id,status,created_at)",
    "CREATE INDEX IF NOT EXISTS idx_billing_changes_owner ON billing_changes(owner_id,created_at)",
    "CREATE INDEX IF NOT EXISTS idx_billing_services_owner ON billing_services(owner_id,customer_id,workload_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_service_files ON billing_service_files(owner_id,service_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_service_notes ON billing_service_notes(owner_id,service_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_credit_owner ON billing_credit_notes(owner_id,customer_id,period)",
    "CREATE INDEX IF NOT EXISTS idx_billing_extra_owner ON billing_extra_charges(owner_id,customer_id,period)",
    "CREATE INDEX IF NOT EXISTS idx_billing_extra_payments ON billing_extra_payments(owner_id,charge_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_quotes ON billing_quotes(owner_id,customer_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_tickets_id ON billing_crm_tickets(owner_id,ticket_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_tickets_opened ON billing_crm_tickets(owner_id,opened_at)",
    "CREATE INDEX IF NOT EXISTS idx_billing_workloads_owner ON billing_workloads(owner_id,customer_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_ledger_owner ON billing_ledger(owner_id,customer_id,period)",
    "CREATE INDEX IF NOT EXISTS idx_billing_ledger_workload_period ON billing_ledger(owner_id,workload_id,period)",
    "CREATE INDEX IF NOT EXISTS idx_billing_customer_owner ON billing_customers(owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_billing_documents_customer ON billing_documents(owner_id,customer_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_billing_invoice_number ON billing_documents(owner_id,customer_id,kind,invoice_number) WHERE status='confirmed' AND invoice_number<>''",
]

# Columns added after the first release, applied to databases that already exist.
MIGRATIONS = {
    # Mail inbox folders: inbox / archive / deleted (folder_from: where a deleted mail goes back to).
    "billing_mail_items": {"folder": "TEXT NOT NULL DEFAULT 'inbox'", "folder_from": "TEXT NOT NULL DEFAULT ''"},
    "billing_changes": {"reason": "TEXT NOT NULL DEFAULT ''"},
    # Ticket filters: assigned agent and tags (JSON list).
    "billing_crm_tickets": {"agent": "TEXT NOT NULL DEFAULT ''", "tags": "TEXT NOT NULL DEFAULT '[]'", "company": "TEXT NOT NULL DEFAULT ''"},
    "billing_ledger": {"distributor": "TEXT NOT NULL DEFAULT ''", "distributor_invoice": "TEXT NOT NULL DEFAULT ''", "billing_type": "TEXT NOT NULL DEFAULT 'Azure usage'", "received_amount": "TEXT", "received_on": "TEXT NOT NULL DEFAULT ''", "cost_scope": "TEXT NOT NULL DEFAULT 'subscription'", "proof_documents": "TEXT NOT NULL DEFAULT '[]'"},
    "billing_workloads": {"owner": "TEXT NOT NULL DEFAULT ''"},
    # Quotation or BOQ (bill of quantities): the two sections of the Quotation tab.
    "billing_quotes": {"kind": "TEXT NOT NULL DEFAULT 'quotation'"},
    # The monthly entry a bill was turned into (Make entry), so a second click updates it.
    "billing_documents": {"entry_id": "TEXT NOT NULL DEFAULT ''"},
    "billing_extra_charges": {"distributor": "TEXT NOT NULL DEFAULT ''", "distributor_amount": "TEXT", "distributor_invoice": "TEXT NOT NULL DEFAULT ''", "notes": "TEXT NOT NULL DEFAULT ''",
                              "invoice_date": "TEXT NOT NULL DEFAULT ''", "due_date": "TEXT NOT NULL DEFAULT ''"},
    # CRM profile fields. Added columns only: existing customer rows keep every value.
    "billing_customers": {"phone": "TEXT NOT NULL DEFAULT ''", "gstin": "TEXT NOT NULL DEFAULT ''", "billing_address": "TEXT NOT NULL DEFAULT ''",
                          "account_manager": "TEXT NOT NULL DEFAULT ''", "status": "TEXT NOT NULL DEFAULT 'active'", "payment_terms": "TEXT NOT NULL DEFAULT ''",
                          "crm_account_id": "TEXT NOT NULL DEFAULT ''", "crm_name": "TEXT NOT NULL DEFAULT ''", "crm_domains": "TEXT NOT NULL DEFAULT ''"},
    # Mail import on/off. Rows that already exist (mail imported before this) stay connected;
    # new workspaces get a row only when someone clicks Connect.
    "billing_mail_sync": {"connected": "INTEGER NOT NULL DEFAULT 1", "connected_by": "TEXT NOT NULL DEFAULT ''", "connected_at": "TEXT NOT NULL DEFAULT ''", "auto_approve": "INTEGER NOT NULL DEFAULT 1"},
}

# Distributors offered by default; any other name typed in is remembered.
DEFAULT_DISTRIBUTORS = ("Savex", "Redington", "Tata", "Ingram", "Tech Data")


# A subscription can have more than one bill in the same month (e.g. a usage
# bill and a separate RI / marketplace bill). Databases created before this
# carried UNIQUE(owner_id,workload_id,period) on billing_ledger. SQLite cannot
# drop a table constraint, so the table is rebuilt once with identical columns
# and every row copied across. A file copy of the database is taken first.
LEDGER_UNIQUE = "UNIQUE(owner_id,workload_id,period)"


async def relax_ledger_unique_sqlite(db, db_path):
    import re
    import shutil
    async with db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='billing_ledger'") as cursor:
        row = await cursor.fetchone()
    if not row or LEDGER_UNIQUE not in re.sub(r"\s+", "", row[0]):
        return False
    await db.commit()
    if db_path and db_path != ":memory:":
        try:
            shutil.copy2(db_path, f"{db_path}.before-multi-bill.bak")
        except OSError:
            pass
    new_sql = re.sub(r",\s*UNIQUE\s*\(\s*owner_id\s*,\s*workload_id\s*,\s*period\s*\)", "", row[0])
    new_sql = new_sql.replace("billing_ledger", "billing_ledger_rebuild", 1)
    async with db.execute("SELECT COUNT(*) FROM billing_ledger") as cursor:
        before = (await cursor.fetchone())[0]
    await db.execute("PRAGMA foreign_keys=OFF")
    try:
        await db.execute("BEGIN")
        await db.execute("DROP TABLE IF EXISTS billing_ledger_rebuild")
        await db.execute(new_sql)
        await db.execute("INSERT INTO billing_ledger_rebuild SELECT * FROM billing_ledger")
        async with db.execute("SELECT COUNT(*) FROM billing_ledger_rebuild") as cursor:
            after = (await cursor.fetchone())[0]
        if after != before:
            raise RuntimeError(f"billing_ledger rebuild copied {after} of {before} rows")
        await db.execute("DROP TABLE billing_ledger")
        await db.execute("ALTER TABLE billing_ledger_rebuild RENAME TO billing_ledger")
        await db.execute("COMMIT")
    except Exception:
        await db.execute("ROLLBACK")
        raise
    finally:
        await db.execute("PRAGMA foreign_keys=ON")
    return True


POSTGRES_LEDGER_RELAX = "ALTER TABLE billing_ledger DROP CONSTRAINT IF EXISTS billing_ledger_owner_id_workload_id_period_key"
