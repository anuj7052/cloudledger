"""Company PO library in SharePoint, read with the signed-in user's own Graph token.

The site comes from the workspace's settings (workspace_config.po_site), never from the
request. Every item is checked to belong to one of that site's libraries before
it is listed or downloaded, so the token is only ever used for this site.
"""
import time

import httpx
from fastapi import HTTPException

from core.config import settings
from services.billing_sharepoint import GRAPH, graph, segment, site_address

ALLOWED = ('.pdf', '.png', '.jpg', '.jpeg', '.xlsx', '.xls', '.csv', '.docx', '.doc', '.msg', '.eml', '.txt')
MAX_FILE = 15 * 1024 * 1024
_sites = {}  # site url -> (expires, {"name", "drives": {id: name}})


async def site(client, token, url):
    """url: the workspace's PO site (workspace_config.po_site). Graph still checks the user's own access."""
    url = (url or '').strip()
    if not url:
        raise HTTPException(409, "No SharePoint PO library is connected for this workspace. Add it in Settings → Connections.")
    cached = _sites.get(url)
    if cached and cached[0] > time.time():
        return cached[1]
    host, path = site_address(url)
    found = await graph(client, token, "GET", f"/sites/{host}:{path or '/'}?$select=id,displayName,webUrl")
    drives = await graph(client, token, "GET", f"/sites/{segment(found['id'])}/drives?$select=id,name")
    info = {"name": found.get("displayName", ""), "url": found.get("webUrl", url), "drives": {d["id"]: d.get("name", "") for d in drives.get("value", [])}}
    if not info["drives"]:
        raise HTTPException(404, "The SharePoint PO site has no document library you can open.")
    _sites[url] = (time.time() + 600, info)
    return info


def shape(item, drive_name):
    parent = (item.get("parentReference") or {}).get("path", "")
    folder = parent.split("root:", 1)[1].lstrip("/") if "root:" in parent else ""
    name = item.get("name", "")
    return {
        "id": item.get("id"), "drive_id": (item.get("parentReference") or {}).get("driveId", ""),
        "name": name, "folder": bool(item.get("folder")), "children": (item.get("folder") or {}).get("childCount"),
        "size": item.get("size"), "modified": item.get("lastModifiedDateTime", ""), "path": "/".join(p for p in (drive_name, folder) if p),
        "web_url": item.get("webUrl", ""), "supported": bool(item.get("folder")) or name.lower().endswith(ALLOWED),
    }


async def browse(token, url, query="", drive_id="", folder_id=""):
    async with httpx.AsyncClient(timeout=30) as client:
        info = await site(client, token, url)
        drives = info["drives"]
        if drive_id and drive_id not in drives:
            raise HTTPException(403, "That folder is outside the configured PO site.")
        drive = drive_id or next(iter(drives))
        fields = "$select=id,name,size,folder,file,parentReference,lastModifiedDateTime,webUrl"
        if query.strip():
            q = query.strip().replace("'", "''")[:200]
            items = []
            for d in ([drive] if drive_id else list(drives)[:5]):
                data = await graph(client, token, "GET", f"/drives/{segment(d)}/root/search(q='{segment(q)}')?{fields}&$top=50")
                items += [shape({**i, "parentReference": {**(i.get("parentReference") or {}), "driveId": (i.get("parentReference") or {}).get("driveId") or d}}, drives[d]) for i in data.get("value", [])]
            items = [i for i in items if i["drive_id"] in drives]
        else:
            where = f"/items/{segment(folder_id)}" if folder_id else "/root"
            data = await graph(client, token, "GET", f"/drives/{segment(drive)}{where}/children?{fields}&$top=200&$orderby=name")
            items = [shape({**i, "parentReference": {**(i.get("parentReference") or {}), "driveId": drive}}, drives[drive]) for i in data.get("value", [])]
        items.sort(key=lambda i: (not i["folder"], not i["supported"], -(int(i["modified"][:4] or 0) if i["modified"][:4].isdigit() else 0), i["name"].lower()))
        return {"site": info["name"], "site_url": info["url"], "drives": [{"id": k, "name": v} for k, v in drives.items()], "drive_id": drive, "items": items}


async def download(token, url, drive_id, item_id):
    async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
        info = await site(client, token, url)
        if drive_id not in info["drives"]:
            raise HTTPException(403, "That file is outside the configured PO site.")
        meta = await graph(client, token, "GET", f"/drives/{segment(drive_id)}/items/{segment(item_id)}?$select=id,name,size,file")
        name = meta.get("name", "document")
        if "file" not in meta or not name.lower().endswith(ALLOWED):
            raise HTTPException(422, "Choose a PDF, image, Office document, CSV, email or text file.")
        if (meta.get("size") or 0) > MAX_FILE:
            raise HTTPException(413, "That file is larger than 15 MB.")
        try:
            # Graph answers with a redirect to a short-lived download URL; it needs no token.
            first = await client.get(f"{GRAPH}/drives/{segment(drive_id)}/items/{segment(item_id)}/content", headers={"Authorization": f"Bearer {token}"})
            if first.status_code in (301, 302, 303, 307, 308):
                location = first.headers.get("location", "")
                if not location.startswith("https://"):
                    raise HTTPException(502, "SharePoint returned an unexpected download address.")
                async with httpx.AsyncClient(timeout=60) as plain:
                    response = await plain.get(location)
            else:
                response = first
        except httpx.HTTPError:
            raise HTTPException(502, "SharePoint could not be reached. Retry.") from None
        if response.status_code in (401, 403):
            raise HTTPException(403, "SharePoint refused access to this file.")
        if response.is_error:
            raise HTTPException(502, f"SharePoint download failed (HTTP {response.status_code}).")
        if len(response.content) > MAX_FILE:
            raise HTTPException(413, "That file is larger than 15 MB.")
        return name, response.content
