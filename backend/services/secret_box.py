"""Encryption for secrets a workspace saves (storage SAS, CRM / OCR / mail keys).

AES-256-GCM with a key derived from APP_SECRET_KEY. The workspace id is bound
in as associated data, so a ciphertext copied to another workspace's row does
not decrypt. Values are never logged or returned to the browser.
Changing APP_SECRET_KEY makes saved secrets unreadable: workspaces then have
to enter them again (the settings page says so).
"""
import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.config import settings

PREFIX = 'v1:'


def _key():
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b'cloudledger-workspace-secrets', info=b'workspace-settings-v1').derive(settings.APP_SECRET_KEY.encode())


def seal(owner: int, plaintext: str) -> str:
    nonce = os.urandom(12)
    data = AESGCM(_key()).encrypt(nonce, plaintext.encode(), f'workspace-{int(owner)}'.encode())
    return PREFIX + base64.b64encode(nonce + data).decode()


def open_(owner: int, sealed: str) -> str | None:
    """The plaintext, or None when it cannot be decrypted (wrong workspace / key changed)."""
    if not (sealed or '').startswith(PREFIX):
        return None
    try:
        raw = base64.b64decode(sealed[len(PREFIX):])
        return AESGCM(_key()).decrypt(raw[:12], raw[12:], f'workspace-{int(owner)}'.encode()).decode()
    except (InvalidTag, ValueError):
        return None
