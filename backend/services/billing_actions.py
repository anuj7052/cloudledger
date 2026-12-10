"""Requests found in customer mail and tickets ("please upgrade this VM", "update the
licence") kept as notes on the customer, so nothing asked for gets lost.

Only a sentence that names an action (upgrade, resize, add, renew...) close to
something we run for them (VM, disk, licence, subscription...) becomes a note.
Quoted earlier mail is skipped, and the same sentence from the same mail or ticket
is stored once. Notes are per workspace and per customer.
"""
import re
import uuid

ACTIONS = {
    'Upgrade': r'upgrad\w*|scale\s*up|increase|extend|expand|bump\s*up',
    'Downgrade': r'downgrad\w*|scale\s*down|reduce|decrease',
    'Resize': r'resiz\w*|change\s+(?:the\s+)?size',
    'Add': r'add|create|provision|deploy|set\s*up|setup|install|spin\s*up|launch|allocate',
    'Update': r'updat\w*|patch\w*|modif\w*|chang\w*|configur\w*|renew\w*|upgrade\s+os',
    'Remove': r'remov\w*|delet\w*|decommission\w*|terminat\w*|cancel\w*|deallocat\w*',
    'Restart': r'restart\w*|reboot\w*|start|stop|shut\s*down|power\s*(?:on|off)',
    'Migrate': r'migrat\w*|move|shift|transfer',
    'Backup / restore': r'back\s*up|backup|restor\w*|snapshot',
    'Access': r'enable|disable|open|whitelist|allow|block|grant|revoke|reset',
}
TARGETS = (r'vms?|virtual\s+machines?|servers?|vm\s*size|disks?|storage(?:\s+account)?|ram|memory|cpus?|v?cores?|vcpus?|sku|'
           r'databases?|db|sql|cosmos|app\s*services?|web\s*apps?|functions?|subscriptions?|licen[cs]es?|seats?|plans?|'
           r'reserved\s+instances?|reservations?|\bri\b|savings\s+plan|public\s+ips?|\bips?\b|firewall|nsg|ports?|vpn|gateway|'
           r'backups?|snapshots?|domains?|dns|ssl|certificates?|users?|accounts?|mailbox(?:es)?|load\s*balancer|aks|clusters?|kubernetes|'
           r'\bos\b|windows|linux|quota|bandwidth|tenant|resource\s+group|network|vnet|bastion|monitoring|alerts?|budget')
ACTION_RE = {name: re.compile(rf'\b(?:{rx})\b', re.I) for name, rx in ACTIONS.items()}
TARGET_RE = re.compile(rf'\b(?:{TARGETS})\b', re.I)
QUOTE_START = re.compile(r'^\s*(?:On .{5,200} wrote:|-{2,}\s*Original Message|From:\s.+|Sent from my)', re.I | re.M)
REQUEST_HINT = re.compile(r'\b(?:please|pls|kindly|can you|could you|need|needs|required?|want|would like|request|asap|urgent)\b', re.I)


def own_text(text):
    """The new part of a mail or reply: quoted history and '>' lines dropped."""
    text = text or ''
    m = QUOTE_START.search(text)
    if m and m.start() > 0:
        text = text[:m.start()]
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('>'))


def find(text, limit=5):
    """[{action, target, text}] for sentences that ask for a change to something we run."""
    out, seen = [], set()
    for sentence in re.split(r'(?<=[.!?])\s+|\n+', own_text(text)):
        sentence = ' '.join(sentence.split())
        if not 12 <= len(sentence) <= 400:
            continue
        target = TARGET_RE.search(sentence)
        if not target:
            continue
        action = next((name for name, rx in ACTION_RE.items() if rx.search(sentence)), None)
        if not action:
            continue
        # "start" / "open" / "change" alone are common words; ask for a request word too.
        if action in ('Restart', 'Access', 'Update', 'Migrate') and not REQUEST_HINT.search(sentence):
            continue
        key = sentence.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({'action': action, 'target': ' '.join(target.group(0).split()).upper() if len(target.group(0)) <= 3 else ' '.join(target.group(0).split()).lower(), 'text': sentence[:400]})
        if len(out) >= limit:
            break
    return out


async def save(db, owner, customer_id, source, source_key, found, label='', link='', by='', when=''):
    """Store found requests; the same sentence from the same mail or ticket only once."""
    added = 0
    for f in found:
        cursor = await db.execute(
            'INSERT INTO billing_action_notes(id,owner_id,customer_id,source,source_key,source_label,source_link,requested_by,requested_at,action,target,text) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id,customer_id,source,source_key,text) DO NOTHING',
            (str(uuid.uuid4()), owner, customer_id, source, str(source_key)[:300], (label or '')[:300], (link or '')[:1000], (by or '')[:200], (when or '')[:40],
             f['action'], f['target'][:80], f['text']))
        added += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
    return added
