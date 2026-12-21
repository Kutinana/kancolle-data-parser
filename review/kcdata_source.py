from dataclasses import dataclass, field as dataclass_field
import hashlib
import json

REPO = 'Kutinana/kancolle-data-parser'
CORE = ('ships', 'items', 'growth', 'remodel', 'pending', 'series', 'equipment_rules')
FILES = (*CORE, 'manifest', 'development', 'improvements', 'poi_cursors')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def master_hash(api):
    return digest(
        json.dumps(api, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    )


def indexed(data, name):
    result = {}
    for key, row in data.items():
        i = int(key)
        check(i > 0 and str(i) == key and isinstance(row, dict), f'Invalid {name} row {key}')
        if name in ('ships', 'items'):
            check(row.get('id') == i, f'Inconsistent {name} ID {key}')
        result[i] = row
    return result


@dataclass
class Snapshot:
    commit: str
    sources: dict
    ships: dict
    items: dict
    growth: dict
    remodel: dict
    recipes: dict
    development: dict
    families: dict = dataclass_field(default_factory=dict)
    recent_pairs: frozenset = frozenset()
    list_end: int = 0

    def observed_stats(self):
        """Only promote substantiated endpoints. A unique zero is meaningful."""
        result = {}
        for sid, row in self.ships.items():
            facts = result[sid] = {}
            for field in ('asw', 'los', 'evasion'):
                info = self.growth[sid][field]
                if info.get('status') not in ('unique', 'ambiguous') or info.get('levels', 0) < 2:
                    continue
                cap = info['cap']
                check(
                    type(cap) is int and cap >= 0 and row['stat'][field + '_max'] == cap,
                    f'Inconsistent cap for {sid} {field}',
                )
                facts[field + '_max'] = cap
                if info['status'] == 'unique':
                    base = info['base']
                    check(
                        type(base) is int and 0 <= base <= cap and row['stat'][field] == base,
                        f'Inconsistent base for {sid} {field}',
                    )
                    facts[field] = base
        return result

    def validate_master(self, api):
        check(
            master_hash(api) == self.sources['start2_data_sha256'],
            'Local start2 differs from the repository. Refusing to combine two game versions.',
        )
        for name, records in [('ship', self.ships), ('slotitem', self.items)]:
            active = {r['api_id'] for r in api['api_mst_' + name] if r.get('api_sortno', 0) > 0}
            check(active == records.keys(), f'{name} IDs disagree with the repository')
        for s in api['api_mst_ship']:
            if s['api_id'] not in self.ships:
                continue
            edge = self.remodel.get(s['api_id'], {})
            check(edge.get('to', 0) == int(s['api_aftershipid']), 'Remodel target mismatch')
        self.observed_stats()


def read_snapshot(directory, commit):
    raw = {name: (directory / (name + '.json')).read_bytes() for name in FILES}
    manifest = json.loads(raw['manifest'])
    check(manifest['format'] == 1, 'Unknown collector format')
    for key in CORE:
        check(digest(raw[key]) == manifest['files'][key], 'Bad collector digest for ' + key)
    check(
        digest(raw['improvements']) == json.loads(raw['poi_cursors'])['sha256'],
        'Inconsistent improvement snapshot',
    )
    rows = {
        k: indexed(json.loads(raw[k]), k) for k in ('ships', 'items', 'growth', 'remodel', 'improvements')
    }
    for k in ('ships', 'items'):
        check(len(rows[k]) == manifest['coverage'][k] > 0, 'Invalid count for ' + k)
    check(rows['growth'].keys() == rows['ships'].keys(), 'Growth IDs differ from ship IDs')
    check(rows['improvements'].keys() <= rows['items'].keys(), 'Unknown recipe item ID')
    check(rows['remodel'].keys() <= rows['ships'].keys(), 'Unknown remodel ship ID')
    # A family can suppress duplicate labels. It never grants a different ship a recipe.
    families = {}
    for family, group in json.loads(raw['series']).items():
        for sid in group['ids']:
            check(sid in rows['ships'] and sid not in families, 'Invalid ship series membership')
            families[sid] = int(family)
    development = {}
    for archive, r in json.loads(raw['development']).items():
        for key, count in r['successes'].items():
            check(int(key) in rows['items'] and type(count) is int and count > 0, 'Bad development count')
            development.setdefault(int(key), {})[archive] = count
    return Snapshot(
        commit,
        manifest['sources'],
        rows['ships'],
        rows['items'],
        rows['growth'],
        rows['remodel'],
        rows['improvements'],
        development,
        families,
    )
