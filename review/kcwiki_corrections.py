"""Positive corrections authorized by a verified game snapshot. No wiki as evidence."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re


@dataclass
class RemodelFacts:
    # None means review; -1 is the verified absence of a predecessor.
    previous: dict
    root: dict
    incoming: dict
    paths: dict

    @classmethod
    def from_master(cls, master, snapshot):
        """Use all incoming edges, including return edges, before choosing a predecessor."""
        snapshot.validate_master(master)
        raw = {s['api_id']: s for s in master['api_mst_ship'] if s.get('api_sortno', 0) > 0}
        if len(raw) != sum(s.get('api_sortno', 0) > 0 for s in master['api_mst_ship']):
            raise ValueError('主数据存在重复的舰船 ID')
        incoming = defaultdict(set)
        targets = {}
        for sid, row in raw.items():
            dest = int(row['api_aftershipid'])
            if dest and dest not in raw:
                raise ValueError(f'改造目标缺失 {sid} → {dest}')
            if dest != snapshot.ships[sid].get('remodel', {}).get('next', 0):
                raise ValueError(f'改造链与舰船资料不一致 {sid}')
            targets[sid] = dest
            if dest:
                incoming[dest].add(sid)
        roots, paths = {}, {}
        # The collector only starts a path with an actual observed Lv.1 ship.
        for start in sorted(set(snapshot.families.values())):
            path, cur = [], start
            while cur and cur not in path:
                if snapshot.families.get(cur) != start or cur not in targets:
                    break
                path.append(cur)
                cur = targets[cur]
            if not path or (cur and cur not in path):
                continue
            if snapshot.ships[start].get('base_lvl') != 1:
                continue
            roots.update(dict.fromkeys(path, start))
            paths[start] = path + ([cur] if cur else [])
        previous = {}
        for sid in raw:
            parents = incoming[sid]
            if sid not in roots:
                continue
            prev = snapshot.ships[sid].get('remodel', {}).get('prev')
            if roots[sid] == sid and not parents and prev is None:
                previous[sid] = -1
            elif roots[sid] != sid and len(parents) == 1 and prev in parents:
                previous[sid] = prev
        return cls(previous, roots, dict(incoming), paths)


def verified_references(ships, facts):
    """Reject duplicate or absent keys. Return the existing wiki spelling of each ID."""
    counts = Counter(v.get('ID') for v in ships.values())
    return {s['ID']: k for k, s in ships.items() if s.get('ID') in facts.root and counts[s['ID']] == 1}


def correct_ships(old, result, raw, facts):
    """Run after the regular merge. Do not resolve missing targets using fallback data."""
    ids = verified_references(result, facts)
    for sid, code in ids.items():
        ship = result[code]
        prior = old.get(code, {})
        master = raw[sid]
        if prior and prior.get('ID') != sid:
            continue
        if (
            prior
            and prior.get('图鉴号') != master.get('api_sortno')
            and (prior.get('日文名', '').replace(' ', '') != master.get('api_name', '').replace(' ', ''))
        ):
            result[code] = prior
            continue
        if type(master.get('api_stype')) is int and master['api_stype'] > 0:
            ship['舰种'] = master['api_stype']
        rem = ship['改造']
        original = prior.get('改造', {})
        root = ids.get(facts.root[sid])
        if root and (not prior or original.get('系列') in old or original.get('系列') in (None, '', -1)):
            rem['系列'] = root
        if sid not in facts.previous:
            if '改造前' in original:
                rem['改造前'] = original['改造前']
            elif not prior and root:
                # The canonical first visit is known for a new reversible form.
                path = facts.paths[facts.root[sid]]
                idx = path.index(sid)
                rem['改造前'] = ids.get(path[idx - 1], -1) if idx else -1
            continue
        value = original.get('改造前', -1)
        if value not in (-1, '-1', '') and (
            not isinstance(value, str) or value not in old or old[value].get('ID') not in ids
        ):
            continue
        previous = facts.previous[sid]
        if previous == -1:
            rem['改造前'] = -1
        elif previous in ids and int(raw[previous]['api_aftershipid']) == sid:
            rem['改造前'] = ids[previous]
            if prior.get('获得', {}).get('改造') in (0, -1):
                ship['获得']['改造'] = 1
        if previous == -1 and prior.get('获得', {}).get('改造') == 1:
            ship['获得']['改造'] = -1


def correct_slot_references(slots, ships, facts):
    """Only update existing structural references. Do not translate names or notes."""
    ids = verified_references(ships, facts)
    for sid, code in ids.items():
        if code not in slots:
            continue
        row = slots[code]
        root = ids.get(facts.root[sid])
        ref = row.get('改造系列')
        if root and ref in ships and ships[code]['改造'].get('系列') == root:
            row['改造系列'] = root
        prev = ids.get(facts.previous.get(sid))
        if prev and row.get('前形态') in ships and ships[code]['改造'].get('改造前') == prev:
            row['前形态'] = prev


def correct_series(before, merged, ships, facts):
    """Repair standard sequences only. Preserve special annotations and unmapped chains."""
    ids = verified_references(ships, facts)
    for start, path in facts.paths.items():
        if any(sid not in ids for sid in path) or len(path) < 2:
            continue
        key = ids[start]
        entry = before.get(key)
        if not entry:
            continue
        codes, symbols = entry.get('编号'), entry.get('符号')
        if not (
            isinstance(codes, list)
            and isinstance(symbols, list)
            and codes
            and codes[0] == key
            and len(codes) == len(symbols)
            and all(x in ships and ships[x].get('ID') in ids for x in codes)
            and all(x in ('→', '⇒', 'end') for x in symbols)
        ):
            continue
        if any(ships[x]['ID'] not in path for x in codes):
            continue
        back = path.index(path[-1])
        arrows = ['→' if i < back else '⇒' for i in range(len(path) - 1)] + ['end']
        merged[key] = {**entry, '编号': [ids[i] for i in path], '符号': arrows}


def correct_materials(old, computed):
    """Change either direction only for explicit, positive and unambiguous requirements."""
    known = dict(re.findall(r'(\S+)x(\d+)', computed or ''))
    key = lambda name: '高速建造材' if name == '高速建造资材' else name
    counts = Counter(key(n) for n in re.findall(r'(?<!\S)(\S+)x\d+(?=\s|$)', old))

    def change(match):
        name = match[1]
        k = key(name)
        if k in known and counts[k] == 1 and int(known[k]) > 0:
            return f'{name}x{known[k]}'
        return match[0]

    return re.sub(r'(?<!\S)(\S+)x\d+(?=\s|$)', change, old)
