from core.middleware import SecurityHeadersMiddleware as M


def test_preview_frames_allowed_but_nothing_else():
    csp = M.DOCUMENT_CSP
    frame = next(p for p in csp.split(';') if p.strip().startswith('frame-src')).split()[1:]
    assert frame == ['blob:', 'https://login.microsoftonline.com']
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
