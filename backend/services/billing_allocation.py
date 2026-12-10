"""Distributor cost paid for a whole tenant, shared across the subscriptions we bill.

A customer may have three subscriptions billed separately while the distributor
sends one invoice for the whole tenant. Profit per subscription is then only
meaningful once that one cost is shared out. The rule, per month and currency:

  * a bill's own distributor amount stays on that bill, unless the bill is
    marked "covers the whole tenant" (cost_scope = 'tenant');
  * a Tenant bill line split by subscription goes to those subscriptions;
  * everything else whole-tenant (unsplit Tenant bill lines, bills marked
    'tenant') is shared across that month's bills in proportion to what each
    was billed (equally when nothing was billed);
  * if the month has no bill to share it with, it stays "unallocated" so the
    month's total cost is still right.
The month total never changes: only where the cost sits.
"""
import json
from decimal import Decimal

ZERO = Decimal(0)
CENT = Decimal('0.01')


def _d(v):
    return None if v in (None, '') else Decimal(str(v))


def allocate(entries, bills):
    """Returns (per_entry, months).

    per_entry: {entry_id: {'own': Decimal|None, 'shared': Decimal, 'cost': Decimal|None}}
    months:    {(period, currency): {'tenant_cost': Decimal, 'unallocated': Decimal}}
    """
    live = [e for e in entries if not e.get('archived') and not e.get('workload_archived')]
    per = {e['id']: {'own': None if e.get('cost_scope') == 'tenant' else _d(e.get('distributor_amount')), 'shared': ZERO, 'cost': None} for e in live}
    pools, splits = {}, {}
    for e in live:
        if e.get('cost_scope') == 'tenant' and _d(e.get('distributor_amount')) is not None:
            key = (e['period'], e.get('currency') or 'INR')
            pools[key] = pools.get(key, ZERO) + _d(e['distributor_amount'])
    for b in bills:
        key = (b['period'], b.get('currency') or 'INR')
        lines = b['lines'] if isinstance(b['lines'], list) else json.loads(b['lines'] or '[]')
        for line in lines:
            cost = _d(line.get('distributor_amount'))
            if not cost:
                continue
            split = {k: _d(v) for k, v in (line.get('split') or {}).items() if _d(v)}
            if split and not _d(line.get('amount')):
                for sub, part in split.items():
                    splits.setdefault(key, {})[sub] = splits.get(key, {}).get(sub, ZERO) + part
            else:
                pools[key] = pools.get(key, ZERO) + cost
    months = {}
    for key in set(pools) | set(splits):
        group = [e for e in live if (e['period'], e.get('currency') or 'INR') == key]
        counted = [e for e in group if e.get('status') != 'needs_review'] or group
        tenant_cost = pools.get(key, ZERO) + sum(splits.get(key, {}).values(), ZERO)
        unallocated = ZERO
        for sub, part in splits.get(key, {}).items():
            on_sub = [e for e in counted if e.get('workload_id') == sub]
            if not on_sub:
                unallocated += part
                continue
            _share(per, on_sub, part)
        pool = pools.get(key, ZERO)
        if pool:
            if counted:
                _share(per, counted, pool)
            else:
                unallocated += pool
        months[key] = {'tenant_cost': tenant_cost, 'unallocated': unallocated}
    for e in live:
        p = per[e['id']]
        p['cost'] = None if p['own'] is None and not p['shared'] and e.get('cost_scope') != 'tenant' and (e['period'], e.get('currency') or 'INR') not in months else (p['own'] or ZERO) + p['shared']
    return per, months


def _share(per, group, amount):
    """Split amount across entries by billed amount; rounding left on the largest."""
    weights = [max(_d(e.get('customer_amount')) or ZERO, ZERO) for e in group]
    total = sum(weights, ZERO)
    if not total:
        weights, total = [Decimal(1)] * len(group), Decimal(len(group))
    parts = [(amount * w / total).quantize(CENT) for w in weights]
    parts[weights.index(max(weights))] += amount - sum(parts, ZERO)
    for e, part in zip(group, parts):
        per[e['id']]['shared'] += part
