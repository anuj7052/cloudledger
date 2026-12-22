from fastapi import APIRouter, Depends, HTTPException
import aiosqlite
from auth.dependencies import get_current_user, require_workspace_admin
from services.azure_mgmt import (
    get_sp_token, is_expired, list_subscriptions, read_token_claims, token_expiry,
)
from models.schemas import (
    AddCostReaderTenantRequest, AddSessionTokenRequest, AddTenantRequest, TenantInfo,
)
from services import cost_reader, secret_box, workspace_config
from core.db import get_db

router = APIRouter(prefix="/api/tenants", tags=["tenants"])


@router.get("", response_model=list[TenantInfo])
async def get_tenants(
    current_user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Return tenants from the user's delegated token + any stored service principals."""
    results = []
    seen_ids = set()

    # 0. Always include the user's own login tenant first (guaranteed from JWT tid claim)
    own_tenant_id = current_user.get("tenant_id", "")
    if own_tenant_id:
        results.append(TenantInfo(
            tenant_id=own_tenant_id,
            tenant_name=own_tenant_id,  # will be enriched below if possible
            source="delegated",
        ))
        seen_ids.add(own_tenant_id)

    # Only the signed-in tenant and credentials explicitly registered by this
    # account are returned. Do not enumerate every directory the user can see.
    async with db.execute(
        "SELECT tenant_id, tenant_name FROM service_principals WHERE user_id = ?",
        (current_user["account_id"],),
    ) as cursor:
        rows = await cursor.fetchall()
        for row in rows:
            if row["tenant_id"] not in seen_ids:
                results.append(TenantInfo(
                    tenant_id=row["tenant_id"],
                    tenant_name=row["tenant_name"],
                    source="service_principal",
                ))
                seen_ids.add(row["tenant_id"])

    # Pasted session tokens win over a delegated entry for the same
    #    tenant, because the user added them to reach something their own login
    #    could not.
    async with db.execute(
        "SELECT tenant_id, tenant_name, expires_at, account FROM session_tokens "
        "WHERE user_id = ?",
        (current_user["account_id"],),
    ) as cursor:
        rows = await cursor.fetchall()

    for row in rows:
        entry = TenantInfo(
            tenant_id=row["tenant_id"],
            tenant_name=row["tenant_name"],
            source="session_token",
            expires_at=row["expires_at"],
            account=row["account"],
        )
        existing = next((r for r in results if r.tenant_id == row["tenant_id"]), None)
        if existing:
            results[results.index(existing)] = entry
        else:
            results.append(entry)
            seen_ids.add(row["tenant_id"])

    # Customer tenants reached through the cost-reader app. A session token or
    # service principal for the same tenant is the one actually used, so it
    # keeps its badge.
    async with db.execute(
        "SELECT tenant_id, tenant_name FROM cost_reader_tenants WHERE user_id = ?",
        (current_user["account_id"],),
    ) as cursor:
        rows = await cursor.fetchall()
    for row in rows:
        if row["tenant_id"] not in seen_ids:
            results.append(TenantInfo(
                tenant_id=row["tenant_id"], tenant_name=row["tenant_name"], source="cost_reader",
            ))
            seen_ids.add(row["tenant_id"])

    # Approved customers set on the server (COST_READER_TENANTS) show up for
    # Foetron's workspace on their own.
    presets = cost_reader.preset()
    if presets and await workspace_config.is_home(current_user["account_id"]):
        for tenant, name in presets.items():
            if tenant not in seen_ids:
                results.append(TenantInfo(
                    tenant_id=tenant, tenant_name=name, source="cost_reader", managed=True,
                ))
                seen_ids.add(tenant)

    return results


@router.get("/cost-reader")
async def cost_reader_status(current_user: dict = Depends(get_current_user)):
    """Is the cost-reader app set up here, and may this workspace use it?"""
    allowed = await workspace_config.is_home(current_user["account_id"])
    ready = cost_reader.configured()
    return {
        "configured": ready,
        "allowed": allowed,
        "app_id": cost_reader.app_id() if ready and allowed else "",
        "consent_url": cost_reader.consent_url() if allowed else "",
        # Tenants listed in Key Vault: how many are approved and read every run,
        # and which still wait for their admin (ids and names only).
        "discovery": cost_reader.discovery() if ready and allowed else None,
    }


@router.post(
    "/cost-reader", response_model=TenantInfo, status_code=201,
    dependencies=[Depends(require_workspace_admin)],
)
async def add_cost_reader_tenant(
    body: AddCostReaderTenantRequest,
    current_user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """
    Connect a customer tenant through the cost-reader app (no secret).

    Signs in to that tenant first and lists its subscriptions, so a tenant
    whose admin has not approved the app fails here with a clear reason
    instead of later on every page. Read-only: nothing in the customer's
    tenant is changed.
    """
    owner = current_user["account_id"]
    if not await workspace_config.is_home(owner):
        raise HTTPException(status_code=403, detail="The cost-reader app is only for Foetron's own workspace.")
    if not cost_reader.configured():
        raise HTTPException(status_code=503, detail="The cost-reader app is not set up on this server.")
    try:
        token = await cost_reader.token(body.tenant_id)
        subscriptions = await list_subscriptions(token)
    except cost_reader.CostReaderError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception:
        cost_reader.forget(body.tenant_id)
        raise HTTPException(
            status_code=502,
            detail="Signed in, but Azure would not list this tenant's subscriptions. Check the app has Reader there.",
        )
    name = body.tenant_name or body.tenant_id
    await db.execute(
        """
        INSERT INTO cost_reader_tenants (user_id, tenant_id, tenant_name) VALUES (?, ?, ?)
        ON CONFLICT(user_id, tenant_id) DO UPDATE SET tenant_name=excluded.tenant_name
        """,
        (owner, body.tenant_id, name),
    )
    await db.commit()
    return TenantInfo(
        tenant_id=body.tenant_id, tenant_name=name, source="cost_reader",
        subscription_count=len(subscriptions),
    )


@router.post(
    "/token", response_model=TenantInfo, status_code=201,
    dependencies=[Depends(require_workspace_admin)],
)
async def add_session_token(
    body: AddSessionTokenRequest,
    current_user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """
    Connect a tenant with an access token copied from an existing Azure session.

    Useful when the signed-in user cannot register an app but can already read
    costs in the portal or CLI. The token is proved against Azure before it is
    stored, so a bad paste fails immediately instead of at the first query.
    """
    try:
        claims = read_token_claims(body.access_token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    audience = str(claims.get("aud") or "")
    if "management.azure.com" not in audience and "management.core.windows.net" not in audience:
        raise HTTPException(
            status_code=400,
            detail=(
                "This token is for "
                f"'{audience or 'an unknown audience'}', not the Azure management API. "
                "Get one with: az account get-access-token --resource https://management.azure.com"
            ),
        )

    tenant_id = claims.get("tid")
    if not tenant_id:
        raise HTTPException(status_code=400, detail="The token carries no tenant (tid) claim.")

    expires_at = token_expiry(claims)
    if is_expired(expires_at):
        raise HTTPException(
            status_code=400,
            detail="That token has already expired. Generate a fresh one and paste it again.",
        )

    account = claims.get("upn") or claims.get("unique_name") or claims.get("appid")

    # Prove the token actually works before storing it.
    try:
        subscriptions = await list_subscriptions(body.access_token)
    except Exception as exc:
        # Never echo the exception verbatim — Azure SDK errors quote the
        # Authorization header, which would print the token back into the UI.
        reason = str(exc).replace(body.access_token, "<token>")
        if len(reason) > 200:
            reason = reason[:200] + "…"
        raise HTTPException(
            status_code=502,
            detail=f"Azure rejected that token when listing subscriptions: {reason}",
        )

    name = body.tenant_name or claims.get("tenant_display_name") or account or tenant_id

    await db.execute(
        """
        INSERT INTO session_tokens (user_id, tenant_id, tenant_name, access_token,
                                    expires_at, account)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, tenant_id) DO UPDATE SET
            tenant_name=excluded.tenant_name,
            access_token=excluded.access_token,
            expires_at=excluded.expires_at,
            account=excluded.account
        """,
        (current_user["account_id"], tenant_id, name, secret_box.seal(current_user["account_id"], body.access_token), expires_at, account),
    )
    await db.commit()

    return TenantInfo(
        tenant_id=tenant_id,
        tenant_name=name,
        source="session_token",
        expires_at=expires_at,
        account=account,
        subscription_count=len(subscriptions),
    )


@router.post(
    "", response_model=TenantInfo, status_code=201,
    dependencies=[Depends(require_workspace_admin)],
)
async def add_tenant(
    body: AddTenantRequest,
    current_user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Validate and store a Service Principal tenant configuration."""
    try:
        subscriptions = await list_subscriptions(
            get_sp_token(body.tenant_id, body.client_id, body.client_secret)
        )
    except Exception as exc:
        reason = str(exc)
        for secret in (body.client_secret, body.client_id):
            reason = reason.replace(secret, "<redacted>")
        if len(reason) > 200:
            reason = reason[:200] + "..."
        raise HTTPException(
            status_code=502,
            detail=f"Azure rejected these service principal credentials: {reason}",
        )
    try:
        await db.execute(
            """
            INSERT INTO service_principals (user_id, tenant_id, tenant_name,
                                            client_id, client_secret)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, tenant_id) DO UPDATE SET
                tenant_name=excluded.tenant_name,
                client_id=excluded.client_id,
                client_secret=excluded.client_secret
            """,
            (current_user["account_id"], body.tenant_id, body.tenant_name,
             body.client_id, secret_box.seal(current_user["account_id"], body.client_secret)),
        )
        await db.commit()
    except Exception:
        raise HTTPException(status_code=500, detail="Could not save the tenant connection.")

    return TenantInfo(
        tenant_id=body.tenant_id,
        tenant_name=body.tenant_name,
        source="service_principal",
        subscription_count=len(subscriptions),
    )


@router.delete(
    "/{tenant_id}", status_code=204,
    dependencies=[Depends(require_workspace_admin)],
)
async def delete_tenant(
    tenant_id: str,
    current_user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Remove a stored Service Principal, session-token or cost-reader tenant."""
    account_id = current_user["account_id"]
    await db.execute(
        "DELETE FROM service_principals WHERE tenant_id = ? AND user_id = ?",
        (tenant_id, account_id),
    )
    await db.execute(
        "DELETE FROM session_tokens WHERE tenant_id = ? AND user_id = ?",
        (tenant_id, account_id),
    )
    await db.execute(
        "DELETE FROM cost_reader_tenants WHERE tenant_id = ? AND user_id = ?",
        (tenant_id, account_id),
    )
    await db.commit()
