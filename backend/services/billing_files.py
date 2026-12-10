"""Serving stored files: PDFs and images inline for preview, everything else as a download."""
from urllib.parse import quote as _quote

from fastapi import Response

PREVIEW_TYPES = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp'}


def file_response(content, name, inline=False):
    ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    kind = PREVIEW_TYPES.get(ext) if inline else None
    return Response(content, media_type=kind or ('message/rfc822' if ext == '.eml' else 'application/octet-stream'),
                    headers={'Content-Disposition': f"{'inline' if kind else 'attachment'}; filename*=UTF-8''{_quote(name, safe='')}", 'Cache-Control': 'no-store',
                             'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"})
