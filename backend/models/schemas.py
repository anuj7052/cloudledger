from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
import json
import re

from core.pagination import PageInfo


# ── Accounts / admin ───────────────────────────────────────────────────────

INTEGRATION_KINDS = ("openai", "azure_openai", "webhook", "custom")


class Integration(BaseModel):
    """A customer-supplied endpoint. The key is never returned, only a hint."""
    id: int
    label: str
    kind: str
    base_url: str = ""
    model: str = ""
    enabled: bool = True
    has_key: bool = False
    key_hint: str = ""
    # The ceiling the customer set, and how much of today is already spent.
    rate_limit_per_day: int = 0
    used_today: int = 0
    remaining_today: int = 0
    created_at: Optional[str] = None


class CreateIntegrationRequest(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    kind: str = "openai"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    enabled: bool = True
    # Deliberately has no default. The service refuses a missing value rather
    # than choosing a number that would be spending the customer's money on
    # their behalf.
    rate_limit_per_day: Optional[int] = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in INTEGRATION_KINDS:
            raise ValueError(f"kind must be one of {', '.join(INTEGRATION_KINDS)}")
        return v

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, v: str) -> str:
        v = (v or "").strip()
        # Anything other than https would send the customer's own key over the
        # wire in the clear. localhost is allowed for development gateways.
        if v and not (v.startswith("https://") or v.startswith("http://localhost")):
            raise ValueError("base_url must start with https://")
        return v


class UpdateIntegrationRequest(BaseModel):
    label: Optional[str] = Field(default=None, min_length=1, max_length=60)
    kind: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None      # omit to keep the stored key
    enabled: Optional[bool] = None
    rate_limit_per_day: Optional[int] = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in INTEGRATION_KINDS:
            raise ValueError(f"kind must be one of {', '.join(INTEGRATION_KINDS)}")
        return v

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if v and not (v.startswith("https://") or v.startswith("http://localhost")):
            raise ValueError("base_url must start with https://")
        return v


class UserSummary(BaseModel):
    id: int
    email: str
    name: str
    role: str                      # "user" | "admin"
    status: str                    # "active" | "suspended"
    azure_tenant_id: str = ""
    created_at: Optional[str] = None
    last_login_at: Optional[str] = None
    tenant_count: int = 0
    # Whatever the person typed into their profile. Entra sign-in tokens carry
    # no phone number, so this is empty until they fill it in, and the admin
    # centre says "Not available" rather than inventing one.
    phone: str = ""
    login_count: int = 0
    # Whole days since the account was created. This is account age, not days
    # of measured usage -- the app does not record a per-day activity log, so
    # calling it "days active" would claim more than is known.
    days_since_registered: Optional[int] = None
    # "Administrator" or "Standard", plus who they belong to when they are an
    # invited member rather than a workspace owner.
    access_level: str = "Standard"
    is_owner: bool = True
    owner_email: str = ""
    team_size: int = 0


class TeamMember(BaseModel):
    id: Optional[int] = None
    email: str
    name: str = ""
    phone: str = ""
    state: str                     # "accepted" | "pending"
    account_status: str = ""
    role: str = "user"             # "admin" | "user", within this workspace
    role_label: str = "User"
    joined_at: Optional[str] = None
    last_login_at: Optional[str] = None
    login_count: int = 0
    invitation_id: Optional[int] = None


class TeamOverview(BaseModel):
    is_owner: bool
    owner_email: str = ""
    limit: Optional[int] = None      # None: no limit on team members
    used: int
    remaining: Optional[int] = None
    accepted: int
    pending: int
    members: List[TeamMember] = []


class InviteRequest(BaseModel):
    email: str
    role: str = "user"


class MemberRoleRequest(BaseModel):
    role: str


class DirectoryPerson(BaseModel):
    id: str = ""
    name: str = ""
    email: str = ""
    job_title: str = ""
    department: str = ""


class DirectorySearchResult(BaseModel):
    people: List[DirectoryPerson] = []
    # Why the list is empty, when it is empty for a reason other than "nobody
    # matched". The page says something different for each.
    reason: Optional[str] = None
    note: str = ""


# ── Provisioning ───────────────────────────────────────────────────────────


class ProvisionChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: List[dict] = []
    location: str = Field(default="centralindia", max_length=40)
    currency: str = Field(default="INR", max_length=8)
    # Which directory to answer questions about. Optional: without it the
    # assistant can still draft and price, it just cannot see the account.
    tenant_id: str = Field(default="", max_length=64)
    # "ask" is the read-only assistant; "build" additionally drafts and prices
    # resources. Anything else is treated as "ask", so a malformed request
    # cannot widen what the assistant is able to do.
    mode: str = Field(default="build", max_length=16)


class ProvisionChatResponse(BaseModel):
    # "model_source" names the LLM endpoint, not a pydantic model, so the
    # protected-namespace warning is not telling us anything here.
    model_config = {"protected_namespaces": ()}

    answer: str
    used_tools: List[str] = []
    # Server-built specifications, not text the model wrote. The Create button
    # is rendered against these and nothing else.
    drafts: List[dict] = []
    model_source: str = ""


class ProvisionResourceSpec(BaseModel):
    kind: str
    fields: dict = {}


class ProvisionDeployRequest(BaseModel):
    tenant_id: str
    subscription_id: str = Field(min_length=1, max_length=64)
    resource_group: str = Field(min_length=1, max_length=90)
    location: str = Field(min_length=2, max_length=40)
    currency: str = Field(default="INR", max_length=8)
    resources: List[ProvisionResourceSpec] = []
    # A public key, not a secret, and it never travels through the chat.
    ssh_public_key: str = Field(default="", max_length=4096)
    # No default. Creating resources is a spend, and a request that forgot to
    # say so is a bug we would rather refuse than guess at.
    confirm: bool = False


class ProvisionDeployment(BaseModel):
    id: str
    subscription_id: str = ""
    resource_group: str = ""
    location: str = ""
    state: str
    state_label: str = ""
    message: str = ""
    spec: List[dict] = []
    resources: List[dict] = []
    estimated_monthly: Optional[float] = None
    currency: str = ""
    created_at: Optional[str] = None
    finished_at: Optional[str] = None


class ProfileUpdate(BaseModel):
    phone: Optional[str] = None
    company: Optional[str] = None
    # Whether the person agrees to us keeping the optional details above and a
    # record of their sessions. Tri-state on purpose: None means "this request
    # is not about consent", so an ordinary profile edit cannot flip it by
    # omission, in either direction.
    consent: Optional[bool] = None

    @field_validator("company")
    @classmethod
    def valid_company(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 120:
            raise ValueError("Company name is too long.")
        return v

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 32:
            raise ValueError("Phone number is too long.")
        # Deliberately permissive: country formats vary far too much to
        # validate properly, and rejecting a real number is worse than storing
        # an odd one. Only characters that could not belong are refused.
        if v and not all(c.isdigit() or c in " +-()" for c in v):
            raise ValueError("Phone number can only contain digits and + - ( ) spaces.")
        return v


class UserConnection(BaseModel):
    tenant_id: str
    tenant_name: str
    source: str                    # "service_principal" | "session_token"
    created_at: Optional[str] = None
    expires_at: Optional[str] = None
    account: Optional[str] = None


class UserDetail(UserSummary):
    connections: List[UserConnection] = []


class UpdateUserRequest(BaseModel):
    role: Optional[str] = None
    status: Optional[str] = None

    @field_validator("role")
    @classmethod
    def valid_role(cls, v):
        if v is not None and v not in ("user", "admin"):
            raise ValueError("role must be 'user' or 'admin'")
        return v

    @field_validator("status")
    @classmethod
    def valid_status(cls, v):
        if v is not None and v not in ("active", "suspended"):
            raise ValueError("status must be 'active' or 'suspended'")
        return v


# ── Tenant / Subscription ──────────────────────────────────────────────────

class TenantInfo(BaseModel):
    tenant_id: str
    tenant_name: str
    source: str = "delegated"  # "delegated" | "service_principal" | "session_token" | "cost_reader"
    expires_at: Optional[str] = None      # session tokens only
    account: Optional[str] = None         # who the session token belongs to
    subscription_count: Optional[int] = None
    managed: bool = False                 # listed by the server; cannot be removed here


class SubscriptionInfo(BaseModel):
    subscription_id: str
    display_name: str
    tenant_id: str
    state: str


class AddSessionTokenRequest(BaseModel):
    """A raw Azure management access token pasted by the user."""
    access_token: str
    tenant_name: Optional[str] = None

    @field_validator("access_token")
    @classmethod
    def strip_bearer(cls, v: str) -> str:
        """Accept whatever the user pasted and dig the raw JWT out of it.

        People paste the whole `az account get-access-token` JSON blob far more
        often than the bare token, so pull `accessToken` out of it rather than
        making them edit the text by hand.
        """
        v = (v or "").strip()

        # Whole JSON output from `az account get-access-token`.
        if v.startswith("{"):
            try:
                blob = json.loads(v)
            except ValueError:
                raise ValueError(
                    "That looks like JSON but it could not be parsed. Paste the full "
                    "output of `az account get-access-token`, or just the accessToken value."
                )
            token = blob.get("accessToken") or blob.get("access_token")
            if not token:
                raise ValueError("That JSON has no 'accessToken' field.")
            v = str(token).strip()

        v = v.strip().strip('"').strip("'").strip()
        if v.lower().startswith("bearer "):
            v = v[7:].strip()
        # A token copied out of a terminal can arrive with wrapped lines; a JWT
        # never contains whitespace, so anything in the middle is safe to drop.
        v = "".join(v.split())
        if not v:
            raise ValueError("Access token is required")
        return v


class AddCostReaderTenantRequest(BaseModel):
    """A customer tenant to reach through the cost-reader app."""
    tenant_id: str
    tenant_name: Optional[str] = None

    @field_validator("tenant_id")
    @classmethod
    def validate_tenant_id(cls, v: str) -> str:
        v = (v or "").strip()
        if not re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", v):
            raise ValueError("tenant_id must be a valid GUID")
        return v.lower()

    @field_validator("tenant_name")
    @classmethod
    def trim_name(cls, v):
        return (v or "").strip()[:120] or None


class AddTenantRequest(BaseModel):
    tenant_id: str
    tenant_name: str
    client_id: str
    client_secret: str

    @field_validator("tenant_id")
    @classmethod
    def validate_tenant_id(cls, v: str) -> str:
        # Basic GUID format validation
        pattern = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        if not re.match(pattern, v):
            raise ValueError("tenant_id must be a valid GUID")
        return v

    @field_validator("client_id")
    @classmethod
    def validate_client_id(cls, v: str) -> str:
        pattern = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        if not re.match(pattern, v):
            raise ValueError("client_id must be a valid GUID")
        return v

    @field_validator("client_secret")
    @classmethod
    def validate_secret_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("client_secret cannot be empty")
        return v


# ── Pricing model (reserved vs on-demand) ──────────────────────────────────

class PricingServiceSplit(BaseModel):
    service: str
    total: float
    reserved: float = 0.0
    on_demand: float = 0.0
    spot: float = 0.0
    savings_plan: float = 0.0


class PricingMonthSplit(BaseModel):
    month: str
    reserved: float = 0.0
    on_demand: float = 0.0
    spot: float = 0.0
    savings_plan: float = 0.0
    total: float = 0.0


class PricingResponse(BaseModel):
    currency: str = "USD"
    total: float = 0.0
    reserved: float = 0.0
    savings_plan: float = 0.0
    spot: float = 0.0
    on_demand: float = 0.0
    committed: float = 0.0
    # None when there is no spend at all. Zero spend is not full coverage, and
    # reporting 100% for an empty subscription would be actively misleading.
    committed_pct: Optional[float] = None
    by_model: dict = {}
    services: List[PricingServiceSplit] = []
    months: List[PricingMonthSplit] = []
    # False when Azure never returned the PricingModel dimension — the split
    # cannot be drawn and the UI has to say why rather than show zeroes.
    has_pricing_data: bool = False
    errors: List[dict] = []


class ReservedMeter(BaseModel):
    name: str
    cost: float


class ReservedResource(BaseModel):
    resource_id: str
    # "Unattributed" when Azure bills the reservation at the scope rather than
    # against a specific resource — a real case, not a parsing failure.
    name: str
    resource_group: str = ""
    subscription_id: str = ""
    resource_type: str = ""
    service: str = ""
    cost: float = 0.0
    # The meter name carries the SKU (e.g. "D2s v3"), which is what a renewal
    # decision turns on, so meters are kept rather than summed away.
    meters: List[ReservedMeter] = []


class ReservedDetailResponse(BaseModel):
    currency: str = "USD"
    total: float = 0.0
    resource_count: int = 0
    resources: List[ReservedResource] = []
    errors: List[dict] = []


# ── Scans and search ───────────────────────────────────────────────────────

class ScanRequest(BaseModel):
    tenant_id: str
    subscription_ids: List[str]


class ScanSummary(BaseModel):
    id: int
    tenant_id: str
    status: str                     # "running" | "complete" | "failed"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    resource_count: int = 0
    error: Optional[str] = None


class SearchResult(BaseModel):
    resource_id: str
    name: str
    type: str
    resource_group: str
    subscription_id: str
    location: str
    sku: str = ""
    tags: dict = {}
    # False means the resource was present in an earlier scan but not the latest
    # one — the deleted-resource case the Azure portal cannot answer at all.
    live: bool
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None


class SearchResponse(BaseModel):
    results: List[SearchResult]
    total: int
    # None means no completed scan exists yet, which is a different answer to
    # "nothing matched" and needs a different prompt in the UI.
    latest_scan_id: Optional[int] = None
    truncated: bool = False
    # Additive: existing callers ignore it, paging callers use it. Optional so
    # the field can appear without breaking any current consumer.
    page: Optional[PageInfo] = None


# ── Microsoft published (retail) prices ────────────────────────────────────

class SavingsPlanPrice(BaseModel):
    term: Optional[str] = None
    unit_price: Optional[float] = None


class RetailPrice(BaseModel):
    # Microsoft's stable identity for a meter. Names get reworded and regions
    # renamed, so price history keys on this rather than on anything readable.
    meter_id: str = ""
    sku_id: str = ""
    product_id: str = ""
    meter_name: str = ""
    sku_name: str = ""
    arm_sku_name: str = ""
    product_name: str = ""
    service_name: str = ""
    service_family: str = ""
    region: str = ""
    location: str = ""
    unit_of_measure: str = ""
    retail_price: Optional[float] = None
    unit_price: Optional[float] = None
    currency: str = "USD"
    price_type: str = ""
    reservation_term: Optional[str] = None
    savings_plans: List[SavingsPlanPrice] = []
    effective_from: Optional[str] = None


class RetailPriceResponse(BaseModel):
    prices: List[RetailPrice] = []
    count: int = 0
    # Azure lists several meters per size (Windows/Linux, spot/standard), so the
    # cheapest is surfaced with its meter name rather than presented as "the"
    # price for that size.
    cheapest: Optional[RetailPrice] = None
    currency: str = "USD"
    # Echoed so the caller can reproduce the query against Microsoft's docs.
    odata_filter: str = ""
    # True for any non-USD currency: Microsoft prices in USD and converts for
    # reference only, so those figures are estimates.
    is_reference_currency: bool = False


# ── BOQ generated from a live subscription ─────────────────────────────────

class GeneratedBoqItem(BaseModel):
    service: str
    spec: str
    region: str
    quantity: int
    # None when Cost Management reported nothing for any resource in the group.
    # Not the same as free — the query may simply have been throttled.
    unit_monthly_cost: Optional[float] = None
    monthly_cost: float = 0.0
    resource_groups: List[str] = []
    examples: List[str] = []
    priced_quantity: int = 0


class GeneratedBoqResponse(BaseModel):
    items: List[GeneratedBoqItem] = []
    currency: str = "USD"
    total_monthly: float = 0.0
    # A projection of current spend, not a commitment.
    total_yearly: float = 0.0
    resource_count: int = 0
    line_count: int = 0
    # How many resources carried no billed cost, so the total can be read
    # honestly rather than as complete.
    unpriced_count: int = 0


# ── Activity log (who changed what) ────────────────────────────────────────

class ActivityEvent(BaseModel):
    id: str = ""
    at: str = ""
    # A user principal name for a person, a GUID for a service principal.
    # "an application did this" is a different answer to "we do not know".
    caller: str = "Unknown"
    operation: str = ""
    summary: str = ""
    status: str = ""
    succeeded: bool = True
    resource_id: str = ""
    resource_group: str = ""
    subscription_id: str = ""
    level: str = ""
    is_write: bool = False


class ActivityCount(BaseModel):
    caller: Optional[str] = None
    operation: Optional[str] = None
    count: int = 0


class ActivityResponse(BaseModel):
    events: List[ActivityEvent] = []
    total: int = 0
    failed: int = 0
    callers: List[ActivityCount] = []
    operations: List[ActivityCount] = []
    # Azure keeps roughly 90 days. Older changes have an actor that no longer
    # exists anywhere, which the UI has to say rather than show an empty list.
    retention_days: int = 90
    window_days: int = 7
    errors: List[dict] = []


# ── Change tracking ────────────────────────────────────────────────────────

class TagChange(BaseModel):
    added: dict = {}
    removed: dict = {}
    changed: dict = {}


class FieldChange(BaseModel):
    field: str
    label: str
    # Populated for scalar fields; tags carry a per-key breakdown instead,
    # because a whole-blob before/after is unreadable once there are more than
    # a couple of tags.
    from_: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None
    tags: Optional[TagChange] = None

    model_config = {"populate_by_name": True}


class ChangedResource(BaseModel):
    resource_id: str
    name: str
    type: str = ""
    resource_group: str = ""
    subscription_id: str = ""
    location: str = ""
    sku: str = ""
    tags: dict = {}
    changes: List[FieldChange] = []
    # The provider's configuration bag as captured, so the detail view can show
    # the resource exactly as Azure reported it. None means it was never
    # captured — not that the resource had no configuration.
    properties: Optional[dict] = None
    # True when the owner has said this change is expected. Sent even when the
    # entry is being hidden, so a suppressed row can be greyed out rather than
    # silently disappearing.
    ignored: bool = False


class ChangeGroup(BaseModel):
    key: str
    added: int = 0
    removed: int = 0
    modified: int = 0
    total: int = 0


class ScanRef(BaseModel):
    id: int
    started_at: Optional[str] = None


class ChangeDiffResponse(BaseModel):
    added: List[ChangedResource] = []
    removed: List[ChangedResource] = []
    modified: List[ChangedResource] = []
    added_count: int = 0
    removed_count: int = 0
    modified_count: int = 0
    total_changes: int = 0
    before: Optional[ScanRef] = None
    after: Optional[ScanRef] = None
    # False when fewer than two completed scans exist. A new user has nothing to
    # compare yet, which is a state to explain rather than an error.
    comparable: bool = False
    # Why a comparison could not be made, or which capture a date resolved to.
    # A range that silently resolved elsewhere would be impossible to trust.
    note: Optional[str] = None
    # How many changes were suppressed. Reported even when they are hidden, so
    # the page can say "3 changes ignored" instead of quietly showing less.
    ignored_count: int = 0
    groups: List[ChangeGroup] = []
    grouped_by: Optional[str] = None


class IgnoreRule(BaseModel):
    resource_id: str
    field: str = ""
    note: str = ""
    created_by: str = ""
    created_at: Optional[str] = None


class IgnoreListResponse(BaseModel):
    ignores: List[IgnoreRule] = []
    count: int = 0


class IgnoreRequest(BaseModel):
    tenant_id: str
    resource_id: str
    # Empty means the whole resource. A named field silences only that one, so
    # a nightly tag rewrite does not also hide the day the resource is deleted.
    field: str = ""
    note: str = ""


class HistoryEvent(BaseModel):
    scan_id: int
    at: Optional[str] = None
    kind: str                      # "first_seen" | "modified" | "removed"
    changes: List[FieldChange] = []


class EntityHistoryResponse(BaseModel):
    resource: Optional[ChangedResource] = None
    events: List[HistoryEvent] = []
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None
    scan_count: int = 0


# ── Orphaned resources ─────────────────────────────────────────────────────

class OrphanedRequest(BaseModel):
    tenant_id: str
    subscription_ids: List[str]


class OrphanedItem(BaseModel):
    id: str
    name: str
    type: str
    resource_group: str
    subscription_id: str
    location: str
    tags: dict = {}
    detail: str = ""
    # None means "Cost Management did not report a charge for this resource",
    # which is not the same as "it is free" — the query may have been throttled.
    monthly_cost: Optional[float] = None
    # Which rule found it, carried on the item so the flattened list stays
    # meaningful once it is regrouped by subscription or resource group.
    rule: str = ""
    rule_title: str = ""
    severity: str = ""
    reason: str = ""
    # Always "inventory" today. Present as a field so a future metrics-based
    # rule cannot quietly be presented as the same kind of proof.
    method: str = ""
    # The Graph columns behind the finding, keyed by a readable label.
    evidence: dict = {}
    # Age of the resource, not of the orphaning. Only the snapshot rule
    # computes it; None everywhere else rather than a guess.
    age_days: Optional[int] = None


class OrphanedCategory(BaseModel):
    key: str
    title: str
    severity: str            # "certain" | "likely"
    reason: str
    count: int
    monthly_cost: float
    items: List[OrphanedItem]


class OrphanedResponse(BaseModel):
    categories: List[OrphanedCategory]
    total_count: int
    total_monthly_cost: float
    currency: str = "USD"
    # Which month the costs are actually from, and whether that month is still
    # running. Empty when Cost Management returned nothing at all, which is a
    # different thing from a scan that found nothing being billed.
    cost_month: str = ""
    cost_partial: bool = False
    # Why the prices are missing, when they are. A failed billing query and an
    # estate that is genuinely billing nothing produce the same empty column,
    # and only one of them is safe to act on.
    cost_errors: List[dict] = []
    # How many resources Cost Management priced at all, across the whole
    # subscription -- not how many of them are orphaned. Zero here with no
    # errors means the billing query succeeded and returned nothing.
    priced_count: int = 0
    errors: List[dict] = []


# ── Cost Query ─────────────────────────────────────────────────────────────

class CostQueryRequest(BaseModel):
    tenant_id: str
    include_reservation_context: bool = False
    subscription_ids: List[str]
    months: int = Field(default=6, ge=1, le=24)
    from_date: Optional[str] = None   # ISO date "YYYY-MM-DD" (overrides months)
    to_date: Optional[str] = None     # ISO date "YYYY-MM-DD" (overrides months)
    service: Optional[str] = None
    resource_group: Optional[str] = None
    location: Optional[str] = None
    group_by: List[str] = Field(
        default=["ServiceName", "SubscriptionId"]
    )


class MonthlyCost(BaseModel):
    month: str          # "2026-01"
    total_cost: float
    currency: str = "USD"
    by_service: dict    # { "Virtual Machines": 1234.56, ... }
    by_subscription: dict
    reservation_context: dict = {}


class Coverage(BaseModel):
    """
    What a result actually covers.

    Any subscription can fail on its own, and the total is still a number that
    looks like an answer. It is only the answer for the subscriptions that
    responded, so every aggregate says which those were.
    """
    source: str = "Azure Cost Management"
    fetched_at: Optional[str] = None
    requested_subscriptions: int = 0
    succeeded_subscriptions: int = 0
    failed_subscriptions: List[str] = []
    partial: bool = False
    errors: List[dict] = []


class CostQueryResponse(BaseModel):
    months: List[MonthlyCost]
    total_6m: float
    mom_change_pct: Optional[float]   # latest vs previous month
    top_services: List[dict]          # [{ name, cost, mom_change_pct }]
    anomalies: List[dict]             # [{ service, month, pct_change, reason }]
    savings: List[dict]               # [{ service, month, pct_change }]
    # Never omitted. A total with no coverage cannot be told apart from a
    # complete one, which is exactly the confusion this field exists to stop.
    coverage: Optional[Coverage] = None


class CostRow(BaseModel):
    """One month of one meter — the granularity month-over-month analysis needs."""
    month: str                        # "2026-07"
    cost: float
    quantity: float = 0.0
    unit_of_measure: str = ""
    service: str = ""
    meter: str = ""
    resource_group: str = ""
    resource_name: str = ""
    resource_id: str = ""
    subscription_id: str = ""
    region: str = ""


class CostRowsResponse(BaseModel):
    rows: List[CostRow]
    months: List[str]
    currency: str = "USD"
    errors: List[dict] = []


class ServiceResourceRequest(BaseModel):
    """
    The rows behind one service, split by the resource that incurred them.

    Separate from `/costs/rows` because the two queries cannot be the same one.
    Cost Management accepts three grouping dimensions and refuses ResourceId on
    a query that also asks for usage quantity, so the row set that powers the
    BOQ comparison can never carry a resource name. This asks the narrower
    question -- one service, cost only -- and gets the names back in exchange
    for the quantities.
    """
    tenant_id: str
    subscription_ids: List[str]
    service: str = Field(min_length=1, max_length=200)
    months: int = Field(default=6, ge=1, le=24)
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    resource_group: Optional[str] = None


# ── Services ───────────────────────────────────────────────────────────────

class ServiceMeter(BaseModel):
    name: str
    cost: float


class ActiveService(BaseModel):
    name: str
    type: str
    resource_group: str
    subscription_id: str
    location: str
    tags: dict = {}
    # Size and price of the resource. All optional: Resource Graph does not
    # report a SKU for every provider, and Cost Management only knows about
    # resources that have actually been billed.
    sku: str = ""
    size: str = ""
    tier: str = ""
    service: str = ""
    cost: Optional[float] = None
    currency: str = "USD"
    meters: List[ServiceMeter] = []


# ── CSV Upload ─────────────────────────────────────────────────────────────

class UploadedCostRecord(BaseModel):
    month: str
    service_name: str
    resource_group: str
    subscription_id: str
    cost: float
    currency: str


# ── Resource Group ─────────────────────────────────────────────────────────

class RgCostRequest(BaseModel):
    tenant_id: str
    subscription_ids: List[str]
    months: int = Field(default=6, ge=1, le=24)
    from_date: Optional[str] = None
    to_date: Optional[str] = None


class RgCostItem(BaseModel):
    rg_name: str
    total: float
    currency: str
    by_service: dict
    by_month: dict  # { "2026-01": 1234.56 }


class RgCostResponse(BaseModel):
    resource_groups: List[RgCostItem]
    total: float
    currency: str
    coverage: Optional[Coverage] = None


# ── Daily Cost ─────────────────────────────────────────────────────────────

class DailyCostRequest(BaseModel):
    tenant_id: str
    include_reservation_context: bool = False
    subscription_ids: List[str]
    months: int = Field(default=1, ge=1, le=6)
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    resource_group: Optional[str] = None  # if set, filter by this RG


class DailyCostItem(BaseModel):
    date: str        # "2026-01-15"
    total: float
    currency: str
    by_service: dict
    reservation_context: dict = {}


class DailyCostResponse(BaseModel):
    days: List[DailyCostItem]
    total: float
    currency: str
    coverage: Optional[Coverage] = None


# ── Bandwidth / Data Transfer ──────────────────────────────────────────────

class BandwidthRequest(BaseModel):
    tenant_id: str
    subscription_ids: List[str]
    months: int = Field(default=6, ge=1, le=24)
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    granularity: str = "Monthly"   # "Monthly" | "Daily"


class BandwidthMeter(BaseModel):
    meter: str
    category: str
    direction: str        # egress | ingress | intra | other
    bytes: float
    quantity: float
    cost: float


class BandwidthMonth(BaseModel):
    month: str
    egress_bytes: float
    ingress_bytes: float
    intra_bytes: float
    other_bytes: float
    total_bytes: float
    cost: float


class BandwidthSubscription(BaseModel):
    subscription_id: str
    bytes: float
    cost: float
    egress_bytes: float = 0
    egress_cost: float = 0
    ingress_bytes: float = 0
    ingress_cost: float = 0
    intra_bytes: float = 0
    intra_cost: float = 0
    other_bytes: float = 0
    other_cost: float = 0
    cost_per_gb: float = 0
    meter_count: int = 0
    top_meter: Optional[str] = None


class BandwidthResponse(BaseModel):
    currency: str
    total_bytes: float
    total_cost: float
    cost_per_gb: float
    mom_change_pct: Optional[float] = None
    egress_bytes: float
    egress_cost: float
    ingress_bytes: float
    ingress_cost: float
    intra_bytes: float
    intra_cost: float
    other_bytes: float
    other_cost: float
    months: List[BandwidthMonth]
    meters: List[BandwidthMeter]
    by_subscription: List[BandwidthSubscription]
    errors: List[dict] = []


# ── Azure write actions ────────────────────────────────────────────────────


class ActionCatalogueItem(BaseModel):
    """One capability, as the catalogue endpoint describes it.

    `destructive` and `reversible` are separate fields because they are
    separate questions. Deallocating a VM is destructive and reversible;
    deleting a disk is both destructive and not. A UI that only knew
    "dangerous" could not word those two warnings differently, and they are
    not the same warning.
    """
    key: str
    title: str
    description: str
    destructive: bool
    reversible: bool
    azure_permission: str = ""
    enabled: bool
    requires_confirmation: bool
    caveats: List[str] = []


class ActionCatalogueResponse(BaseModel):
    actions: List[ActionCatalogueItem]
    # Whether *this* caller may run any of them. The catalogue is readable by
    # everyone with a seat, so the client needs to be told separately that a
    # viewer is looking at a list of things they cannot do.
    can_run: bool


class ActionRecord(BaseModel):
    """One attempt to change Azure, successful or not.

    Failed attempts are returned, not filtered out. A history that shows only
    what worked cannot answer "did somebody try to remove that role?", which is
    most of the reason to keep one.
    """
    action_id: str
    action: str
    state: str
    tenant_id: str
    subscription_id: str = ""
    resource_id: str = ""
    resource_name: str = ""
    resource_kind: str = ""
    actor_name: str = ""
    actor_email: str = ""
    request: dict = {}
    previous_state: dict = {}
    new_state: dict = {}
    failure_reason: str = ""
    created_at: Optional[str] = None
    completed_at: Optional[str] = None


class ActionHistoryResponse(BaseModel):
    items: List[ActionRecord]


class TagRequest(BaseModel):
    tenant_id: str
    resource_id: str
    tags: dict
    subscription_id: str = ""
    resource_name: str = ""
    resource_kind: str = ""
    # Required by the server, not just by the dialog. The API is callable
    # directly, so an unconfirmed change to somebody's estate has to fail here.
    confirmation: bool = False

    @field_validator("resource_id")
    @classmethod
    def _must_be_an_arm_id(cls, value: str) -> str:
        """Reject anything that is not an ARM resource id before Azure sees it.

        This value is interpolated into a management.azure.com URL. Letting a
        caller supply an arbitrary string there is how a path becomes a way to
        reach a different endpoint than the one intended.
        """
        v = (value or "").strip()
        if not v.startswith("/subscriptions/"):
            raise ValueError("resource_id must be a full Azure resource id.")
        if ".." in v or "?" in v or "#" in v or "//" in v:
            raise ValueError("resource_id contains characters that are not allowed.")
        return v


class ElevateAccessRequest(BaseModel):
    """Take User Access Administrator at the root of a tenant.

    Carries an explicit confirmation because of reach rather than damage.
    Nothing running is touched and nothing is lost, but the assignment lands
    above every management group and subscription in the tenant -- including
    ones created afterwards -- and that is not something anybody should arrive
    at by clicking through a dialog they did not read.

    No scope field. The scope of this operation is the root and cannot be
    anything else, so accepting one would only create the impression that a
    narrower elevation was available.
    """

    tenant_id: str
    confirmation: bool = False


class RemoveElevationRequest(BaseModel):
    """Give back a root-scope assignment taken earlier.

    No confirmation, deliberately. This is the action that returns the tenant
    to its ordinary permissions, and putting a barrier in front of giving
    access back is how the access stays.
    """

    tenant_id: str


class SnapshotRequest(BaseModel):
    """Copy a disk before something irreversible is done to it.

    No `confirmation` field, and that is deliberate rather than an omission.
    Every other write here asks the caller to say they meant it, because every
    other write changes something. This one only creates a copy: the worst
    outcome of running it by accident is a small monthly charge for a snapshot
    nobody needed. Putting a confirmation in front of a safety net is how the
    safety net ends up being skipped.
    """

    tenant_id: str
    resource_id: str
    subscription_id: str = ""
    resource_name: str = ""

    @field_validator("resource_id")
    @classmethod
    def _must_be_an_arm_id(cls, value: str) -> str:
        # Same reasoning as TagRequest: this value is interpolated into a
        # management.azure.com URL, and a caller-supplied string in a path is
        # how a request reaches an endpoint other than the intended one. The
        # narrower check that it is specifically a *disk* lives in
        # services/disk_ops.py, next to the call that depends on it.
        v = (value or "").strip()
        if not v.startswith("/subscriptions/"):
            raise ValueError("resource_id must be a full Azure resource id.")
        if ".." in v or "?" in v or "#" in v or "//" in v:
            raise ValueError("resource_id contains characters that are not allowed.")
        return v


def _checked_arm_id(value: str) -> str:
    """One ARM id, checked before it is ever put in a URL.

    Shared by the delete request models for the same reason the validator above
    exists: these strings are interpolated into management.azure.com paths, and
    a traversal or a query fragment in one is how a request reaches an endpoint
    nobody intended.
    """
    v = (value or "").strip()
    if not v.startswith("/subscriptions/"):
        raise ValueError("resource_id must be a full Azure resource id.")
    if ".." in v or "?" in v or "#" in v or "//" in v:
        raise ValueError("resource_id contains characters that are not allowed.")
    return v


class DeletableQuery(BaseModel):
    """Ask whether a set of findings could be deleted by this caller.

    A list rather than one id because the orphaned-resources page shows many
    findings at once, and asking Azure once per row would be a burst of
    permission lookups every time somebody opens the page.
    """

    tenant_id: str
    resource_ids: List[str] = Field(default_factory=list, max_length=40)

    @field_validator("resource_ids")
    @classmethod
    def _all_arm_ids(cls, value: List[str]) -> List[str]:
        return [_checked_arm_id(v) for v in value]


class DeletableVerdict(BaseModel):
    """Whether one resource can be deleted, and if not, why not."""

    resource_id: str
    # Is this a type the platform will delete at all?
    supported: bool = False
    # Does Azure say this caller holds the delete permission?
    allowed: bool = False
    reason: str = ""
    azure_permission: str = ""
    consequence: str = ""
    # A lock blocks the delete regardless of role, so it is reported separately
    # from permission rather than folded into one "no".
    locked: bool = False
    lock_name: str = ""
    lock_level: str = ""
    lock_notes: str = ""
    # Disks are the one type with a recovery path, and the UI says so.
    recommend_snapshot: bool = False


class DeletableResponse(BaseModel):
    items: List[DeletableVerdict] = Field(default_factory=list)


class DeleteResourceRequest(BaseModel):
    """Remove one flagged resource.

    `confirmation` is required by the action registry for anything
    irreversible, and this is the only irreversible thing the platform does.
    """

    tenant_id: str
    resource_id: str
    subscription_id: str = ""
    resource_name: str = ""
    confirmation: bool = False

    @field_validator("resource_id")
    @classmethod
    def _must_be_an_arm_id(cls, value: str) -> str:
        return _checked_arm_id(value)
