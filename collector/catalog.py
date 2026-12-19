"""Allowlisted projection of start2 into ID-keyed, WCTF-compatible records."""
from collections import defaultdict

from . import client, growth

SHIP = dict(hp='taik', fire='houg', torpedo='raig', aa='tyku', armor='souk', luck='luck')
ITEM = dict(fire='houg', torpedo='raig', bomb='baku', asw='tais', aa='tyku', armor='souk',
            evasion='houk', hit='houm', los='saku', range='leng', distance='distance', cost='cost')
MATERIALS = ('drawing', 'catapult', 'report', 'aviation_mat', 'arms_mat', 'tech')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def natural(n):
    check(type(n) is int and n >= 0, 'Expected nonnegative integer')
    return n


def vector(values, size):
    check(isinstance(values, list) and len(values) == size, f'Expected array of size {size}')
    return [natural(x) for x in values]


def label(name):
    check(isinstance(name, str) and 0 < len(name) < 160 and name.isprintable(), 'Bad name')
    return name


def records(api, table):
    found = {}
    for row in api['api_mst_' + table]:
        if not (row.get('api_sortno') or 0) > 0:
            continue
        i = natural(row['api_id'])
        check(i and i not in found, f'Duplicate or invalid {table} ID {i}')
        found[i] = row
    return dict(sorted(found.items()))


def ship(s):
    stats = {}
    for key, raw in SHIP.items():
        stats[key], stats[key + '_max'] = vector(s['api_' + raw], 2)
        check(stats[key] <= stats[key + '_max'], f'Reversed {raw} bounds')
    if s.get('api_tais') is not None:
        stats['asw'] = vector(s['api_tais'], 1)[0]
    n = natural(s['api_slot_num'])
    slots = vector(s['api_maxeq'][:n], n)
    stats.update(speed=natural(s['api_soku']), range=natural(s['api_leng']), carry=sum(slots))
    return dict(id=s['api_id'], no=natural(s['api_sortno']),
                name={'ja_jp': label(s['api_name']), 'ja_kana': label(s['api_yomi'])},
                type_ingame=natural(s['api_stype']), class_ingame=natural(s['api_ctype']),
                stat=stats, slot=slots, rare=natural(s['api_backs']),
                consum={'fuel': natural(s['api_fuel_max']), 'ammo': natural(s['api_bull_max'])},
                buildtime=natural(s['api_buildtime']), scrap=vector(s['api_broken'], 4),
                modernization=vector(s['api_powup'], 4))


def item(s):
    stats = {k: s['api_' + v] for k, v in ITEM.items() if 'api_' + v in s}
    check(all(type(x) is int for x in stats.values()) and
          set(ITEM) - stats.keys() <= {'distance', 'cost'}, 'Invalid slotitem stats')
    return dict(id=s['api_id'], name={'ja_jp': label(s['api_name'])},
                stat=stats, type_ingame=vector(s['api_type'], 5),
                rarity=natural(s['api_rare']), dismantle=vector(s['api_broken'], 4))


def remodel(api, raw, ships, rules):
    upgrades, parents, costs = {}, defaultdict(list), {}
    for r in api['api_mst_shipupgrade']:
        sid = r['api_current_ship_id']
        if not sid:
            continue
        check(sid in ships and sid not in upgrades and
              int(raw[sid]['api_aftershipid']) == r['api_id'], f'Bad upgrade edge {sid}')
        upgrades[sid] = {k: natural(r['api_' + k + '_count']) for k in MATERIALS}
    for sid, row in raw.items():
        target = int(row['api_aftershipid'])
        if not target:
            continue
        lv = natural(row['api_afterlv'])
        check(lv and target in ships and target != sid, f'Bad remodel edge {sid}')
        ships[sid]['remodel'] = {'next': target, 'next_lvl': lv}
        parents[target].append(sid)
        steel = natural(row['api_afterfuel'])
        base = {'ammo': natural(row['api_afterbull']), 'steel': steel}
        ships[sid]['remodel_cost'] = base
        materials = {k: n for k, n in upgrades.get(sid, {}).items() if n}
        costs[sid] = {'to': target, 'level': lv, **base, 'materials': materials,
                      'client': client.additional(rules, sid, target, steel, materials.get('drawing', 0))}
    return costs, parents


def series(ships, starts, parents):
    chains = {}
    for root in sorted(starts):
        path, current, level = [], root, 1
        while current and current not in path:
            path.append(current)
            row = ships[current]
            row['base_lvl'] = min(row.get('base_lvl', level), level)
            edge = row.get('remodel', {})
            level = max(level, edge.get('next_lvl', 0))
            current = edge.get('next')
        chains[root] = {'ids': path, 'loop_to': current}
    for target, sources in parents.items():
        if target not in starts and len(sources) == 1:
            ships[target].setdefault('remodel', {})['prev'] = sources[0]
    return chains


def equip_rules(api):
    """These are master rules only, without client-side exceptions."""
    def ids(values):
        return sorted(natural(x) for x in values)

    def grants(row):
        return {natural(int(t)): None if v is None else ids(v)
                for t, v in row['api_equip_type'].items()}

    def mapping(value):
        if value is None:
            return None
        return {natural(int(i)): natural(flag) for i, flag in value.items()}

    return {
        'by_type': {natural(x['api_id']): mapping(x['api_equip_type']) for x in api['api_mst_stype']},
        'by_ship': {natural(int(i)): grants(x) for i, x in api['api_mst_equip_ship'].items()},
        'extra_types': ids(api['api_mst_equip_exslot']),
        'extra_limits': {natural(int(i)): ids(types) for i, types in api['api_mst_equip_limit_exslot'].items()},
        'extra_grants': {natural(int(i)): {
            'ships': mapping(x['api_ship_ids']), 'types': mapping(x['api_stypes']),
            'classes': mapping(x['api_ctypes']), 'stars': natural(x['api_req_level'])}
            for i, x in api['api_mst_equip_exslot_ship'].items()},
    }


def build(api, reports, rules, release_ms):
    raw = records(api, 'ship')
    ships = {i: ship(row) for i, row in raw.items()}
    items = {i: item(row) for i, row in records(api, 'slotitem').items()}
    check(len(ships) >= 875 and len(items) >= 585, 'Incomplete or outdated start2')
    groups = growth.observations(reports, ships)
    check(len(groups) >= 0.95 * len(ships), 'Incomplete ship-stat dump')
    evidence, unresolved = growth.attach(ships, groups, release_ms)
    costs, parents = remodel(api, raw, ships, rules)
    starts = {i for i, rows in groups.items() if any(r['lv'] == 1 for r in rows)}
    chains = series(ships, starts, parents)
    return {'ships': ships, 'items': items, 'remodel': costs, 'series': chains,
            'growth': evidence, 'pending': unresolved, 'equipment_rules': equip_rules(api)}
