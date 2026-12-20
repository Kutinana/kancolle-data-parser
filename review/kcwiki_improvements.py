"""Merge only improvement facts that fit the existing kcwiki data model."""

from collections import Counter, defaultdict
from copy import deepcopy
import re

DAYS = '日一二三四五六'
RESOURCES = ('fuel', 'ammo', 'steel', 'bauxite')
STAGES = (('初期消费', 0, 5), ('中段消费', 6, 9), ('更新消费', 10, 10))


def variants(recipes):
    for recipe in recipes.values():
        for variant in recipe.get('costs', {}).values():
            cost = variant['cost']
            if cost['buildkit'] or cost['remodelkit'] or cost['reqSlotItems'] or cost['reqUseItems']:
                yield recipe, cost, variant['seen']


def levels(seen):
    return {n for by_day in seen.values() for stars in by_day.values() for n in stars}


def status_evidence(recipes):
    result = {}
    if any(not c['changeFlag'] and any(n < 10 for n in levels(s)) for _, c, s in variants(recipes)):
        result['改修'] = 1
    if any(r.get('upgrades') for r in recipes.values()):
        result['更新'] = 1
    return result


def scalar_update(table, field, value):
    if type(table.get(field)) is int and table[field] >= 0:
        table[field] = value


def stage_cost(row, recipes, stage, lo, hi):
    """One unambiguous set of kit prices and materials for the entire star range."""
    old = row.get(stage)
    if not isinstance(old, dict):
        return
    target = row.get('更新装备', {})
    forms, stars = set(), set()
    for recipe, cost, seen in variants(recipes):
        if bool(cost['changeFlag']) != (lo == 10):
            continue
        overlap = levels(seen).intersection(range(lo, hi + 1))
        if not overlap:
            continue
        if lo == 10:
            if not isinstance(target, dict) or not str(target.get('装备', '')).isdigit():
                return
            if [int(target['装备']), target.get('等级')] not in recipe.get('upgrades', []):
                return
        stars.update(overlap)
        forms.add(
            (
                cost['buildkit'],
                cost['certainBuildkit'],
                cost['remodelkit'],
                cost['certainRemodelkit'],
                tuple(map(tuple, cost['reqSlotItems'])),
            )
        )
    if len(forms) != 1 or len(stars) != hi - lo + 1:
        return
    a, b, c, d, materials = forms.pop()
    for key, price in (('开发', [a, b]), ('改修', [c, d])):
        pair = old.get(key)
        if isinstance(pair, list) and len(pair) == 2 and all(type(n) is int and n >= 0 for n in pair):
            old[key] = price
    if (
        len(materials) == 1
        and isinstance(old.get('装备'), str)
        and old['装备'].isdigit()
        and type(old.get('装备数')) is int
        and old['装备数'] > 0
    ):
        ((item, count),) = materials
        if item > 0 and count > 0:
            old['装备'], old['装备数'] = f'{item:03d}', count


def observed_days(row, recipes, helper_names, item_id, recent_pairs, families):
    """Require a matching list and a cost report with evidence at multiple stars."""
    dates = row.get('日期')
    if not isinstance(dates, dict):
        return
    used = {
        name
        for labels in dates.values()
        if isinstance(labels, list)
        for name in labels
        if isinstance(name, str)
    }
    for j, day in enumerate(DAYS):
        current = dates.get(day)
        empty = current in (['×'], ['?'])
        if not empty and (
            not families
            or not isinstance(current, list)
            or not current
            or any(not isinstance(n, str) or n not in families for n in current)
        ):
            continue
        confirmed = defaultdict(set)
        candidates = set()
        for recipe in recipes.values():
            candidates.update(recipe.get('days', {}).get(str(j), []))
        # A missing second ship does not prove that *every* helper works.
        if not candidates or 0 in candidates or not candidates <= helper_names.keys():
            continue
        for rid, recipe in recipes.items():
            for _, cost, seen in variants({rid: recipe}):
                if cost['changeFlag']:
                    continue
                for helper in recipe.get('days', {}).get(str(j), []):
                    if (item_id, rid, j, helper) in recent_pairs:
                        observed = seen.get(str(helper), {}).get(str(j), [])
                        confirmed[helper].update(n for n in observed if n < 10)
        if empty:
            if all(len(confirmed[s]) >= 2 for s in candidates):
                dates[day] = [helper_names[s] for s in sorted(candidates)]
            continue

        # Populated days can use a single name for several remodels. Do not
        # expand these labels. A new helper must have its own dated evidence.
        represented = {families[label] for label in current}
        eligible = [sid for sid, stars in confirmed.items() if len(stars) >= 2]
        for sid in sorted(eligible, key=lambda i: (helper_names[i] not in used, i)):
            name = helper_names[sid]
            if name in families and families[name] not in represented:
                current.append(name)
                represented.add(families[name])


def update_equipment(item, recipes, helper_names, recent_pairs=frozenset(), families=None):
    """Input contains only unambiguous literals. Leave opaque fields and notes intact."""
    if not recipes:
        return
    status = item.get('状态')
    if isinstance(status, dict):
        status = item['状态'] = status.copy()
        for k, v in status_evidence(recipes).items():
            if k not in status or (type(status[k]) is int and status[k] == 0):
                status[k] = v
    branches = [k for k in item if re.fullmatch(r'装备改修\d*', k)]
    if not branches or any(not isinstance(item[k], dict) for k in branches):
        return
    # Match the existing upgrade by its destination, never by order in the file.
    targets = defaultdict(set)
    for recipe in recipes.values():
        for to, star in recipe.get('upgrades', []):
            targets[to].add(star)
    existing = Counter()
    for key in branches:
        upgrade = item[key].get('更新装备')
        if isinstance(upgrade, dict) and str(upgrade.get('装备', '')).isdigit():
            existing[int(upgrade['装备'])] += 1
    for key in branches:
        row = item[key] = deepcopy(item[key])
        upgrade = row.get('更新装备')
        if isinstance(upgrade, dict) and str(upgrade.get('装备', '')).isdigit():
            to = int(upgrade['装备'])
            if existing[to] == 1 and len(targets[to]) == 1:
                scalar_update(upgrade, '等级', next(iter(targets[to])))
        if len(branches) != 1 or targets.keys() - existing.keys():
            continue
        base = row.get('资源消费')
        costs = set()
        observed = set()
        for _, cost, seen in variants(recipes):
            costs.add(tuple(cost[k] for k in RESOURCES))
            observed.update(levels(seen))
        if len(costs) == 1 and len(observed) >= 2 and isinstance(base, dict):
            for name, value in zip(('燃料', '弹药', '钢材', '铝'), costs.pop()):
                scalar_update(base, name, value)
        for stage, lo, hi in STAGES:
            stage_cost(row, recipes, stage, lo, hi)
        if recent_pairs:
            observed_days(row, recipes, helper_names, item['ID'], recent_pairs, families)
