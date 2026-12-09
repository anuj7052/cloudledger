"""Billing files in Blob storage, per workspace.

A workspace that connected its own storage (a container SAS, saved encrypted in
workspace_config) uses only that. The app's own Blob account (managed identity)
serves only the home workspaces (workspace_config.is_home); for them, if Blob
refuses the app identity, files fall back to a private folder on the app's
persistent disk (see local_root). Any other workspace without its own storage
cannot store files here at all.

Production uses App Service's managed identity. Development can explicitly opt
into the developer's Azure CLI identity for this container only, never for ARM
tenant queries. All resource paths are built by the server after workspace checks.
"""
import asyncio
import json
import os
import re
import time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from core.config import settings
from services import workspace_config

MAX_BYTES = 10 * 1024 * 1024
_token = ""
_expires = 0.0
_denied_until = 0.0
DENIED = "Storage access denied. The app identity needs Storage Blob Data Contributor on the billing container."
OWN_DENIED = "Your storage refused access (the SAS expired, lacks permission, or the storage firewall blocks this app). Update it in Azure Billing → Settings → Connections."
NO_STORAGE = "Connect your own storage first: Azure Billing → Settings → Connections → Storage."


class Target:
    """Where one workspace's files go: its own container (SAS) or the shared one."""
    def __init__(self, base, sas='', shared=False):
        self.base, self.sas, self.shared = base, sas, shared


async def target(owner):
    own = (await workspace_config.get(owner)).get('storage')
    if own:
        return Target(f"https://{own['account']}.blob.core.windows.net/{own['container']}", own['sas'])
    if configured() and await workspace_config.is_home(owner):
        return Target(destination(), shared=True)
    raise HTTPException(409, NO_STORAGE)


async def available(owner):
    try:
        await target(owner)
        return True
    except HTTPException:
        return False


def configured():
    return bool(settings.BILLING_BLOB_ACCOUNT)


def destination():
    account, container = settings.BILLING_BLOB_ACCOUNT, settings.BILLING_BLOB_CONTAINER
    if not re.fullmatch(r"[a-z0-9]{3,24}", account or "") or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]", container or "") or "--" in container:
        raise HTTPException(503, "Azure Billing Blob storage is not configured correctly.")
    return f"https://{account}.blob.core.windows.net/{container}"


async def access_token():
    global _token, _expires
    if _token and time.time() < _expires:
        return _token
    endpoint, header = os.getenv("IDENTITY_ENDPOINT"), os.getenv("IDENTITY_HEADER")
    try:
        if endpoint and header:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(endpoint, params={"resource": "https://storage.azure.com/", "api-version": "2019-08-01"}, headers={"X-IDENTITY-HEADER": header})
                response.raise_for_status()
                data = response.json()
                token, expiry = data["access_token"], float(data["expires_on"])
        elif settings.ENVIRONMENT == "development" and settings.BILLING_BLOB_LOCAL_CLI:
            process = await asyncio.create_subprocess_exec("az", "account", "get-access-token", "--resource", "https://storage.azure.com/", "--output", "json", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(), 20)
            except TimeoutError:
                process.kill()
                await process.communicate()
                raise ValueError("Token timeout") from None
            if process.returncode:
                raise ValueError("CLI unavailable")
            data = json.loads(stdout)
            token, expiry = data["accessToken"], float(data.get("expires_on") or time.time() + 600)
        else:
            raise ValueError("No storage identity")
    except (httpx.HTTPError, ValueError, KeyError, OSError):
        raise HTTPException(503, "Azure storage identity is unavailable. Check the app managed identity and its container access.") from None
    _token, _expires = token, expiry - 300
    return token


def blob_path(owner, customer, period, kind, filename):
    parts = [f"workspace-{int(owner)}", f"customer-{customer}", period, kind, filename]
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in {".", ".."} for part in parts):
        raise HTTPException(422, "Invalid billing storage path.")
    return "/".join(parts)


def headers(token):
    return {"Authorization": f"Bearer {token}", "x-ms-version": "2023-11-03", "x-ms-date": datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")}


async def request(client, method, path="", target=None, **kwargs):
    target = target or Target(destination(), shared=True)
    url = target.base + ("/" + quote(path, safe="/") if path else "")
    if target.sas:
        url += "?" + target.sas  # httpx merges any params given below
        auth_headers = {"x-ms-version": "2023-11-03"}
    else:
        auth_headers = headers(await access_token())
    auth_headers.update(kwargs.pop("headers", {}))
    try:
        response = await client.request(method, url, headers=auth_headers, **kwargs)
    except httpx.HTTPError:
        raise HTTPException(502, "Azure Blob Storage could not be reached. Retry the request.") from None
    if response.status_code in (401, 403):
        raise HTTPException(503, DENIED if target.shared else OWN_DENIED)
    if response.status_code == 404:
        raise HTTPException(404, "Billing document or storage container not found.")
    if response.is_error:
        raise HTTPException(502, f"Azure Blob Storage returned HTTP {response.status_code}. Retry later.")
    return response


# ---- App-disk fallback -------------------------------------------------
# Same server-built paths as Blob, under a private folder on persistent disk.
# Used only when Blob answers "access denied" / no identity (HTTP 503 here).

def local_root():
    folder = settings.BILLING_LOCAL_STORAGE_DIR or os.path.join(os.path.dirname(os.path.abspath(settings.DB_PATH)), "billing-files")
    return Path(folder).resolve()


def local_file(path):
    root = local_root()
    target = (root / path).resolve()
    if root not in target.parents:
        raise HTTPException(422, "Invalid billing storage path.")
    return target


def _write_local(path, content):
    target = local_file(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    temp.write_bytes(content)
    os.replace(temp, target)


def _blob_usable():
    return configured() and time.time() >= _denied_until


def _fallback_allowed(exc, target):
    global _denied_until
    if target.shared and exc.status_code == 503 and settings.BILLING_LOCAL_FALLBACK:
        # Skip Blob for a few minutes so each upload does not wait on a refusal.
        _denied_until = time.time() + 300
        return True
    return False


async def verify(owner):
    """Returns "own_blob", "azure_blob" or "app_disk" (fallback). Raises when none works."""
    t = await target(owner)
    if not t.shared:
        await workspace_config.check_storage((await workspace_config.get(owner))['storage'])
        return "own_blob"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await request(client, "HEAD", target=t, params={"restype": "container"})
        return "azure_blob"
    except HTTPException as exc:
        if not _fallback_allowed(exc, t):
            raise
    await asyncio.to_thread(local_root().mkdir, parents=True, exist_ok=True)
    return "app_disk"


async def upload(owner, customer, period, kind, filename, content):
    path = blob_path(owner, customer, period, kind, filename)
    t = await target(owner)
    stored = "azure_blob" if t.shared else "own_blob"
    try:
        if t.shared and not _blob_usable():
            raise HTTPException(503, DENIED)
        async with httpx.AsyncClient(timeout=60) as client:
            await request(client, "PUT", path, target=t, headers={"x-ms-blob-type": "BlockBlob", "Content-Type": "application/octet-stream"}, content=content)
        # A file rewritten in place (e.g. the CRM snapshot) may still have an
        # older app-disk copy from a fallback write; download reads disk first.
        stale = local_file(path)
        if await asyncio.to_thread(stale.is_file):
            await asyncio.to_thread(stale.unlink)
    except HTTPException as exc:
        if not _fallback_allowed(exc, t):
            raise
        await asyncio.to_thread(_write_local, path, content)
        stored = "app_disk"
    # Prefix distinguishes Blob originals from existing SharePoint rows without
    # rewriting old documents. No publicly usable URL is persisted or returned.
    return {"drive_id": "azure-blob", "id": path, "webUrl": "", "stored": stored}


async def download(owner, customer, path):
    prefix = f"workspace-{int(owner)}/customer-{customer}/"
    if not path.startswith(prefix) or any(part in {".", "..", ""} for part in path.split("/")):
        raise HTTPException(403, "This billing document belongs to another workspace.")
    local = local_file(path)
    if await asyncio.to_thread(local.is_file):
        return await asyncio.to_thread(local.read_bytes)
    t = await target(owner)
    async with httpx.AsyncClient(timeout=60) as client:
        response = await request(client, "GET", path, target=t)
    if len(response.content) > MAX_BYTES:
        raise HTTPException(413, "Document exceeds the download size limit.")
    return response.content


async def delete(owner, customer, path):
    prefix = f"workspace-{int(owner)}/customer-{customer}/"
    if not path.startswith(prefix) or any(part in {".", "..", ""} for part in path.split("/")):
        raise HTTPException(403, "This billing document belongs to another workspace.")
    local = local_file(path)
    if await asyncio.to_thread(local.is_file):
        await asyncio.to_thread(local.unlink)
        return
    t = await target(owner)
    async with httpx.AsyncClient(timeout=60) as client:
        try:
            await request(client, "DELETE", path, target=t)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise


# ---- Move app-disk files into Blob once Blob access works ---------------

async def move_local_to_blob(limit=500):
    """Upload files that were kept on the app disk (Blob was denied) to the same
    path in Blob, then remove the disk copy. Stops at the first refusal."""
    if not configured():
        return {'moved': 0, 'left': 0, 'blob': False}
    root = local_root()
    files = await asyncio.to_thread(lambda: [p for p in root.rglob('*') if p.is_file() and not p.name.endswith('.part')] if root.is_dir() else [])
    moved = 0
    async with httpx.AsyncClient(timeout=120) as client:
        for path in files[:limit]:
            rel = path.relative_to(root).as_posix()
            m = re.match(r"workspace-(\d+)/", rel)
            if not m:
                continue
            try:
                t = await target(int(m.group(1)))
                content = await asyncio.to_thread(path.read_bytes)
                await request(client, "PUT", rel, target=t, headers={"x-ms-blob-type": "BlockBlob", "Content-Type": "application/octet-stream"}, content=content)
            except HTTPException as exc:
                if exc.status_code == 503 and t.shared:
                    return {'moved': moved, 'left': len(files) - moved, 'blob': False}
                continue
            await asyncio.to_thread(path.unlink)
            moved += 1
    return {'moved': moved, 'left': max(0, len(files) - moved), 'blob': True}


async def run_forever_move():
    import logging
    log = logging.getLogger("app")
    await asyncio.sleep(120)
    while True:
        try:
            result = await move_local_to_blob()
            if result['moved']:
                log.info("billing files moved to blob", extra=result)
        except Exception:
            log.exception("moving billing files to blob failed")
        await asyncio.sleep(3600 if not _blob_usable() else 900)
