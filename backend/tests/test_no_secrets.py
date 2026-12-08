"""Fails if a secret-looking value is committed. Keys live in Key Vault / app settings only."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERNS = {
    'Azure storage account key': r'AccountKey=[A-Za-z0-9+/=]{40,}',
    'Private key': r'-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY',
    'Freshsales token': r'Token token=[A-Za-z0-9_\-]{15,}',
    'Client secret value': r'client_secret["\']?\s*[:=]\s*["\'][A-Za-z0-9~._\-]{30,}["\']',
    'GitHub token': r'gh[pousr]_[A-Za-z0-9]{30,}',
    'AWS key': r'AKIA[0-9A-Z]{16}',
    'Cognitive Services key': r'Ocp-Apim-Subscription-Key["\']?\s*[:=]\s*["\'][0-9a-f]{32}["\']',
}


def tracked_files():
    out = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    return [ROOT / f for f in out if not f.endswith(('.png', '.jpg', '.jpeg', '.ico', '.pdf', '.lock', '.woff', '.woff2', 'package-lock.json'))]


def test_no_env_files_tracked():
    out = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    assert [f for f in out if re.search(r'(^|/)\.env(\.|$)', f) and not f.endswith(('.example', '.sample'))] == []


def test_no_secret_values_in_tracked_files():
    found = []
    for path in tracked_files():
        try:
            text = path.read_text(errors='ignore')
        except (OSError, IsADirectoryError):
            continue
        for label, pattern in PATTERNS.items():
            if re.search(pattern, text):
                found.append(f'{path.relative_to(ROOT)}: {label}')
    assert found == []
