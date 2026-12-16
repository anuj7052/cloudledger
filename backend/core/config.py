from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List

# The value the application ships with. Treated as "unset" rather than as a
# secret, so a deployment that never configured one is caught instead of
# running on a key that is published in this repository.
INSECURE_SECRET_KEY = "change-this-secret"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # development | staging | production. Only "production" turns on the strict
    # checks, so local work and the test suite are unaffected.
    ENVIRONMENT: str = "development"

    AZURE_CLIENT_ID: str = ""
    AZURE_CLIENT_SECRET: str = ""
    AZURE_TENANT_ID: str = "common"

    # Retired. The machine's `az login` used to be a credential source, so no
    # service principal and no pasted session token were needed for any tenant
    # that CLI account could reach.
    #
    # It was removed rather than tightened. The CLI identity belongs to whoever
    # runs the process, not to whoever is calling the API, and the feature
    # therefore lent one person's Azure access to everybody signed in: a user
    # from one directory was shown another company's tenants in their switcher,
    # picked one, and read real cost figures for an estate they have no access
    # to. Nothing on screen suggested anything unusual had happened, which is
    # the worst way for an access failure to present.
    #
    # The field stays so that a deployment still carrying the old setting is
    # told it no longer does anything, rather than silently behaving
    # differently to the environment file its operator is reading.
    AZURE_CLI_AUTH: bool = False

    APP_SECRET_KEY: str = INSECURE_SECRET_KEY
    CORS_ORIGINS: str = "http://localhost:5174,http://127.0.0.1:5174"
    DB_PATH: str = "./data/azure_cost.db"

    # sqlite | postgres. Defaults to sqlite so that nothing changes until the
    # switch is thrown deliberately, and so that throwing it back is a config
    # change rather than a redeploy -- which is the difference between a
    # database migration you can abandon and one you are committed to.
    DB_BACKEND: str = "sqlite"
    # Only read when DB_BACKEND is postgres. Empty by default rather than
    # carrying a localhost fallback: a connection string that silently points
    # somewhere plausible is how production ends up writing to a developer's
    # machine.
    DATABASE_URL: str = ""
    # Optional shared response cache, e.g. rediss://:<key>@<name>.redis.cache.windows.net:6380/0
    REDIS_URL: str = ""

    # --- API protection ---
    # A token bucket per account. Generous enough that no legitimate page load
    # notices it, low enough that a loop cannot amplify into Azure throttling
    # for the whole tenant.
    RATE_LIMIT_REQUESTS: int = 240
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    RATE_LIMIT_ENABLED: bool = True

    # Serving the frontend from a different origin than the API means HSTS and
    # CSP belong on whichever host terminates TLS. Off by default so local HTTP
    # development is not broken by an upgrade-insecure-requests policy.
    SECURITY_HEADERS_HSTS: bool = False

    # Comma-separated emails that get platform-admin rights. Kept out of the
    # database on purpose: an admin cannot be created by anything the app
    # itself exposes, only by whoever controls the deployment environment.
    ADMIN_EMAILS: str = ""
    ACS_CONNECTION_STRING: str = ""
    ACS_SENDER: str = ""
    # While testing, every billing mail goes here instead of the customer.
    BILLING_TEST_MAIL_TO: str = ""

    # --- BOQ chat assistant ---
    # Leave OPENAI_BASE_URL empty for api.openai.com, or point it at a gateway.
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = ""
    OPENAI_MODEL: str = "gpt-4o"
    OPENAI_MAX_TOKENS: int = 1500
    # Only read for classic Azure OpenAI endpoints, where the API version is a
    # required query parameter rather than an optional refinement. It must be
    # recent enough to expose /openai/responses, because the reasoning models
    # Azure now ships are reachable no other way; older versions answer 404
    # there and the assistant loses its only route to those deployments.
    OPENAI_API_VERSION: str = "2025-04-01-preview"

    # Optional invoice OCR. Set in deployment settings; never sent to browsers.
    BILLING_OCR_ENDPOINT: str = ""
    BILLING_OCR_KEY: str = ""
    BILLING_BLOB_ACCOUNT: str = ""
    BILLING_BLOB_CONTAINER: str = "billing-documents"
    # Explicit development-only access to application-owned document storage.
    # Never used as a credential for customer Azure resource APIs.
    BILLING_BLOB_LOCAL_CLI: bool = False
    # When Blob access is denied (the app identity has no data role yet), keep
    # billing files on the app's persistent disk instead of failing the upload.
    # Empty = a "billing-files" folder next to DB_PATH (/home/data on App Service).
    BILLING_LOCAL_FALLBACK: bool = True
    BILLING_LOCAL_STORAGE_DIR: str = ""
    # SharePoint site that holds the company's POs (read with each user's own
    # Microsoft sign-in). Set in .env / App Service settings, not in code.
    BILLING_PO_SHAREPOINT_SITE: str = ""
    # Mail auto-import in the background (no one signed in). Needs the Graph
    # Mail.Read *application* permission with admin consent, AZURE_CLIENT_SECRET,
    # and the tenant id. Off by default: imports then run when a user opens the app.
    BILLING_MAIL_APP_SYNC: bool = False
    BILLING_MAIL_TENANT_ID: str = ""
    BILLING_MAIL_SYNC_MINUTES: int = 30
    # CRM for billing customers (same accounts as Customer360 Hub). On App
    # Service the keys are Key Vault references; never put real keys in code.
    FRESHSALES_DOMAIN: str = "foetron.freshsales.io"
    FRESHSALES_API_KEY: str = ""
    FRESHDESK_DOMAIN: str = "foetronsupport.freshdesk.com"
    FRESHDESK_API_KEY: str = ""
    # Preferred: read both keys from Key Vault at runtime (managed identity in
    # Azure, az CLI locally), like Customer360 Hub and foetroncrm-sync.
    FRESHSALES_VAULT_URL: str = ""
    FRESHSALES_SECRET_NAME: str = "freshsales-api-key"
    FRESHDESK_SECRET_NAME: str = "freshdesk-api-key"
    KEYVAULT_TENANT_ID: str = ""
    # Linked customers' CRM snapshots are refreshed incrementally this often.
    CRM_SYNC_MINUTES: int = 30
    # Entra tenant(s) whose workspaces may use the shared resources above
    # (Blob account, CRM keys, OCR, reminder sender, PO site, app mail sync).
    # Platform admins (ADMIN_EMAILS) also may. Every other workspace connects
    # its own. Empty in production means: platform admins only.
    HOME_TENANT_IDS: str = ""
    # Foetron's multi-tenant cost-reader app and the App Service managed
    # identity that signs in as it (federated, no secret). Identifiers only.
    COST_READER_CLIENT_ID: str = ""
    COST_READER_MI_CLIENT_ID: str = ""
    # Customer tenants that approved the cost-reader app, listed for Foetron's
    # workspace without anyone having to add them: "tenant-id=Name;tenant-id=Name".
    COST_READER_TENANTS: str = ""
    # More approved customers can be listed in Key Vault, so new ones are picked up
    # without a deploy: one secret holding the list, and/or one secret per tenant
    # whose name starts with the prefix. Vault defaults to FRESHSALES_VAULT_URL.
    COST_READER_VAULT_URL: str = ""
    COST_READER_TENANTS_SECRET: str = "cost-reader-tenants"
    COST_READER_TENANT_PREFIX: str = "cost-reader-tenant-"
    # How often daily cost per resource is read for every tenant (cost alerts).
    # How often costs and resource changes are read from Azure (minutes). Reads are free;
    # Azure itself refreshes cost figures a few times a day.
    COST_SYNC_MINUTES: int = 15
    # Team members per workspace; 0 means no limit.
    TEAM_MEMBER_LIMIT: int = 0

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",")]

    @property
    def admin_emails_list(self) -> List[str]:
        return [e.strip().lower() for e in self.ADMIN_EMAILS.split(",") if e.strip()]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"


def production_config_errors(config: "Settings") -> List[str]:
    """
    Configuration that is acceptable locally but must never reach production.

    Returned rather than raised so the caller decides what to do with it: the
    app refuses to start, while a test can assert on the list directly.
    """
    problems: List[str] = []

    if config.APP_SECRET_KEY.strip() in ("", INSECURE_SECRET_KEY):
        problems.append(
            "APP_SECRET_KEY is unset or still the shipped default. "
            "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    elif len(config.APP_SECRET_KEY.strip()) < 32:
        problems.append("APP_SECRET_KEY must be at least 32 characters.")

    if not config.AZURE_CLIENT_ID.strip():
        problems.append(
            "AZURE_CLIENT_ID is required in production. Without it the API "
            "cannot restrict which application's tokens it accepts."
        )

    if config.AZURE_CLI_AUTH:
        problems.append(
            "AZURE_CLI_AUTH is no longer supported and must be removed. The "
            "machine's own `az login` is no longer a credential source: it "
            "lent the operator's identity to whoever was signed in, so one "
            "user could read another customer's Azure estate. Connect each "
            "tenant with its own service principal or session token instead."
        )

    insecure_origins = [
        o for o in config.cors_origins_list
        if o and not o.startswith("https://")
    ]
    if insecure_origins:
        problems.append(
            f"CORS_ORIGINS must use https in production. Got: {', '.join(insecure_origins)}"
        )

    return problems


settings = Settings()
