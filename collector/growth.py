"""Infer growth endpoints from empty-slot observations without treating counts as votes."""
from collections import defaultdict

STATS = ('asw', 'los', 'evasion')


def integer(x):
    return type(x) is int and 0 <= x <= 1000


def solve(pairs, cap):
    # For L > 99 the coefficient of base is negative, so reverse both bounds.
    low, high = 0, cap
    for level, actual in pairs:
        k = 99 - level
        a = 99 * actual - level * cap
        b = a + 98
        if k == 0:
            if not a <= 0 <= b:
                return []
            continue
        if k < 0:
            a, b, k = -b, -a, -k
        low = max(low, -((-a) // k))
        high = min(high, b // k)
    return list(range(low, high + 1))


def infer(rows, field):
    """Use only the last contiguous cap segment. Same-level conflicts fail closed."""
    key = field + '_max'
    latest = max((x['last_timestamp'] for x in rows), default=None)
    if not latest:
        return {'status': 'missing'}
    caps = {x[key] for x in rows if x['last_timestamp'] == latest}
    if len(caps) != 1:
        return {'status': 'cap_conflict'}
    cap = caps.pop()
    cutoff = max((x['last_timestamp'] for x in rows if x[key] != cap), default=0)
    by_level = defaultdict(list)
    for x in rows:
        if x['last_timestamp'] > cutoff:
            by_level[x['lv']].append(x)
    levels = sorted(by_level)
    info = {'levels': len(levels), 'span': [levels[0], levels[-1]]}
    if len(levels) < 2:
        return dict(info, status='insufficient')
    pairs = []
    for level in levels:
        observations = by_level[level]
        kept = max(observations, key=lambda x: x['last_timestamp'])
        for x in observations:
            if x[field] == kept[field]:
                continue
            if (x.get('count') == 1 and kept.get('count', 0) > 1
                    and x['last_timestamp'] < kept['last_timestamp']):
                info.setdefault('excluded', []).append([level, x[field]])
            else:
                return dict(info, status='conflict')
        pairs.append((level, kept[field]))
    options = solve(pairs, cap)
    if not options:
        return dict(info, status='conflict')
    if len(options) > 1:
        return dict(info, status='ambiguous', cap=cap, candidates=options)
    return dict(info, status='unique', cap=cap, base=options[0])


def observations(rows, ships):
    groups = defaultdict(list)
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError('Bad observation')
        if not r.get('last_timestamp') or r['id'] not in ships:
            continue
        if not (type(r['id']) is int and integer(r['lv']) and r['lv'] > 0
                and type(r['last_timestamp']) in (int, float)
                and 0 < r['last_timestamp'] < 10**13
                and all(integer(r[t + suffix]) for t in STATS for suffix in ('', '_max'))):
            raise ValueError('Invalid ship-stat record')
        groups[r['id']].append(r)
    return groups


def attach(ships, groups, release_ms):
    evidence, unresolved = {}, {}
    for sid, ship in ships.items():
        rows = groups.get(sid, [])
        last = max((r['last_timestamp'] for r in rows), default=0)
        evidence[sid] = {'observed_since_client': last >= release_ms if release_ms else None}
        for field in STATS:
            info = infer(rows, field)
            stats = ship['stat']
            # Official api_tais[0] takes precedence. Do not mix a contradicting cap.
            if field in stats and 'cap' in info:
                options = info.get('candidates', [info.get('base')])
                if stats[field] not in options:
                    info = {'status': 'master_conflict'}
            evidence[sid][field] = info
            if 'base' in info:
                stats[field] = info['base']
            if 'cap' in info:
                stats[field + '_max'] = info['cap']
            if info['status'] != 'unique':
                unresolved.setdefault(sid, {})[field] = info
    return evidence, unresolved
