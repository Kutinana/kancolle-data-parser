"""First-party checks for ambiguous kcwiki fields. A match can confirm the current value."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

JST = timezone(timedelta(hours=9))
DAY = 86400000
DAYS = '日一二三四五六'


def classify(module, field):
    if module == 'ShipClass':
        return '舰级分组'
    if module == '深海栖舰数据改二' and field == '装备.格数':
        return '深海实装格'
    if module == '深海装备数据':
        return '深海稀有度' if field == '稀有度' else '深海装备属性'
    if module == '舰娘装备格数据' and field == '名称':
        return '原名与译名'
    if field.startswith('改修.星期'):
        return '改修星期'
    return {
        '稀有度': '卡面星数',
        '状态.开发': '开发记录',
        '更新装备': '更新分支',
        '装备改修': '改修配方',
        'Lua 结构': 'Lua 结构',
    }.get(field, field)


def normalized(name):
    if not isinstance(name, str):
        return ''
    return ''.join(unicodedata.normalize('NFKC', name).split())


def card_fact(key, old, raw, observed):
    """Match the pinned card to this exact slotitem, separately from its API rarity."""
    card = observed.get('card') or {}
    i = raw.get('api_id')
    if not (
        type(i) is int
        and key == f'{i:03d}'
        and i == old.get('ID') == observed.get('id')
        and raw.get('api_name') == observed.get('name', {}).get('ja_jp')
        and raw.get('api_rare') == observed.get('rarity')
        and card.get('method') == 1
        and re.fullmatch('[a-f0-9]{64}', card.get('sha256', ''))
    ):
        return None
    version = raw.get('api_version', 1)
    suffix = '' if version == 1 else re.escape(f'?version={version}')
    if not re.fullmatch(rf'{i:04d}_[0-9]{{4}}\.png{suffix}', card.get('file', '')):
        return None
    if old.get('类别') != raw.get('api_type') and normalized(old.get('日文名')) != normalized(
        raw['api_name']
    ):
        return None
    n = card.get('stars')
    if type(n) is not int or not 1 <= n <= 7:
        return None
    return card


def apply_card(key, old, raw, observed):
    """Keep typography on a correct row, including deliberate spaces around the stars."""
    current = old.get('稀有度')
    card = card_fact(key, old, raw, observed)
    if card is None or (
        current is not None and (not isinstance(current, str) or not re.fullmatch('[☆]*', current.strip()))
    ):
        return current
    if current and current.strip() == '☆' * card['stars']:
        return current
    return '☆' * card['stars']


def assess_card(g, key, old, item, raw):
    before = old.get('稀有度')
    card = card_fact(key, old or item, raw, g.snap.items.get(raw['api_id'], {}))
    if not card or not isinstance(item.get('稀有度'), str) or item['稀有度'].strip() != '☆' * card['stars']:
        g.issue(key, '稀有度', before, '卡面版本、星形或原字段未能验证，不按 api_rare 换算')
        return
    mode = '按原图摘要人工核对遮挡' if card.get('visual') else '核对星形位置、形状和数量'
    url = 'https://w12p.kancolle-server.com/kcs2/resources/slot/card/' + card['file']
    g.confirm(
        key,
        '稀有度',
        before,
        item['稀有度'],
        f"官方图鉴 {card['stars']} 星，{mode}。主表 api_rare={raw['api_rare']} 单独保留。"
        f"卡面 SHA-256 {card['sha256']}",
        url,
    )


def list_window(row, day, end, *, has_cost=False):
    """A recent list is evidence of availability, not of costs or upgrade outcomes."""
    if not isinstance(row, list) or len(row) != 4 or any(type(t) is not int or t <= 0 for t in row):
        return False, '缺少带时间的工厂列表'
    first, last, report, count = row
    if first > last or report > end or abs(last - report) > 180000:
        return False, '上报时钟与观测不符'
    times = [datetime.fromtimestamp(t / 1000, JST) for t in (first, last)]
    if any((t.weekday() + 1) % 7 != day for t in times):
        return False, '日本时间与星期不一致'
    detail = f"{count} 次列表，末次 {times[1]:%Y-%m-%d %H:%M} JST"
    if all(min((t.hour * 60 + t.minute), 1439 - (t.hour * 60 + t.minute)) < 3 for t in times) and count <= 2:
        return False, detail + '，样本集中于换日边界'
    if report < end - 14 * DAY:
        return False, detail + '，最近 14 天未见'
    # A same-day ordinary detail corroborates sightings close together.
    # Otherwise require observations separated by at least an hour.
    if not 3 <= times[1].hour * 60 + times[1].minute < 1437:
        return False, detail + '，末次列表接近换日'
    if count < 2 or (last - first < 3600000 and not has_cost):
        return False, detail + '，独立时段或消耗证据不足'
    if has_cost:
        detail += '，另有近期同日普通改修消耗'
    return True, detail


def ordinary_levels(recipe, helper, day):
    return {
        s
        for v in recipe.get('costs', {}).values()
        if v['cost']['changeFlag'] == 0
        for s in v['seen'].get(str(helper), {}).get(str(day), [])
        if 0 <= s < 10
    }


def weekday(i, recipes, day, pairs, end, names, ships):
    """Evaluate an empty day only. Never generalise one remodel to a whole family."""
    options = [(rid, r, r.get('days', {}).get(str(day), [])) for rid, r in recipes.items()]
    active = [(rid, r, h) for rid, r, h in options if h]
    if not active:
        return None, ''
    if len(active) != 1:
        return None, '多份配方在同一天出现，不能唯一归入当前分支'
    rid, recipe, helpers = active[0]
    prefix = f'poi 工厂列表，配方 {rid}，星期{DAYS[day]}。'
    facts = recipe.get('lists', {})
    if 0 in helpers:
        live = {
            h
            for h in helpers
            if h in ships and h and (i, rid, day, h) in pairs and ordinary_levels(recipe, h, day)
        }
        types = {ships[h].get('api_stype') for h in live} - {None}
        levels = ordinary_levels(recipe, 0, day)
        # 0 denotes an empty second position, not a wildcard by itself.
        if (
            (i, rid, day, 0) in pairs
            and len(levels) >= 2
            and len(live) >= 3
            and len(types) >= 3
            and len(helpers) >= 30
        ):
            return ['〇'], (
                prefix + f'空二号位有近期列表及普通消耗，累计覆盖 {len(levels)} 个星级。'
                f'另有 {len(live)} 个形态、{len(types)} 个舰种的近期双重正例，无需指定二号舰'
            )
        return None, prefix + '有空位观测，缺足够的空位消耗或跨舰种实测，不据此写任意舰'
    accepted, details = [], []
    for h in sorted(helpers):
        levels = ordinary_levels(recipe, h, day)
        leader = names.get(h)
        ok, info = list_window(
            facts.get(f'{day}/{h}'), day, end, has_cost=bool(levels) and (i, rid, day, h) in pairs
        )
        status = '采纳' if ok and leader and h in ships else '暂缓'
        details.append(f"{status} ID {h} {leader or ''}，{info}，已见普通改修星级 {sorted(levels)}")
        if ok and leader and h in ships:
            accepted.append(leader)
    # A positive list identifies this exact helper. Do not silently drop weak
    # alternatives when several appear together. They are reported separately.
    return accepted or None, prefix + '。'.join(details)


def recipe_detail(rid, recipe, names):
    days = recipe.get('days', {})
    rows = [
        f"配方 {rid}，列表 "
        + '、'.join(
            DAYS[int(d)] + ' ' + '/'.join(f'{names.get(h, h)}({h})' for h in helpers)
            for d, helpers in sorted(days.items())
        )
    ]
    for v in recipe.get('costs', {}).values():
        cost = v['cost']
        stars = sorted({n for d in v['seen'].values() for values in d.values() for n in values})
        resources = '/'.join(str(cost[k]) for k in ('fuel', 'ammo', 'steel', 'bauxite'))
        rows.append(
            f"★{stars} 油弹钢铝 {resources}，开发 {cost['buildkit']}/{cost['certainBuildkit']}，"
            f"改修 {cost['remodelkit']}/{cost['certainRemodelkit']}，"
            f"装备(ID,数) {cost['reqSlotItems']}，道具(ID,数) {cost['reqUseItems']}"
        )
    if recipe.get('upgrades'):
        rows.append(f"实测更新(装备 ID,★) {recipe['upgrades']}")
    return '。'.join(rows)


def review_recipes(g, key, item, recipes, names):
    sid = item['ID']
    branches = [v for field, v in item.items() if re.fullmatch(r'装备改修\d*', field) and isinstance(v, dict)]
    if not branches:
        facts = '。'.join(recipe_detail(rid, r, names) for rid, r in recipes.items())
        g.issue(key, '装备改修', None, '缺少完整的消耗阶段或星级上限，不构造整表。' + facts)
        return
    targets = {
        (int(dst['装备']), dst.get('等级'))
        for br in branches
        if isinstance(dst := br.get('更新装备'), dict) and str(dst.get('装备')).isdigit()
    }
    extras = [
        recipe_detail(rid, r, names)
        for rid, r in recipes.items()
        if any(tuple(pair) not in targets for pair in r.get('upgrades', []))
    ]
    if extras:
        g.issue(
            key,
            '更新装备',
            sorted(targets),
            '已证明新目标，缺独立的完整阶段消耗或日期，不套用其他分支。' + '。'.join(extras),
        )
        return
    if len(branches) != 1:
        return
    for d, current in branches[0].get('日期', {}).items():
        if not isinstance(d, str) or len(d) != 1 or d not in DAYS or current not in (['×'], ['?']):
            continue
        selected, why = weekday(
            sid, recipes, DAYS.index(d), g.snap.recent_pairs, getattr(g.snap, 'list_end', 0), names, g.raw
        )
        if not why:
            continue
        field = '改修.星期' + d
        if selected:
            branches[0]['日期'][d] = selected
            g.confirm(
                key,
                field,
                current,
                selected,
                why,
                'https://api.poi.moe/api/report/v3/item_improvement_recipes/availability',
            )
        else:
            g.issue(key, field, current, why)


@lru_cache(maxsize=1)
def samples():
    return json.loads(Path(__file__).with_name('enemy_slots.json').read_bytes())


def extra_slots(key, raw, entry):
    """A positive last slot proves a minimum. An empty trailing slot proves no maximum."""
    sample = samples().get(key)
    slots = entry.get('装备', {})
    count = slots.get('格数')
    listed = slots.get('装备', [])
    name = raw.get('api_name', '')
    allowed = {normalized(name)}
    if raw.get('api_yomi') in ('flagship', 'elite') and name:
        allowed.add(normalized(name + raw['api_yomi']))
    if not (
        sample
        and sample['samples'] >= 2
        and str(raw.get('api_id')) == key
        and name
        and normalized(entry.get('日文名')) in allowed
        and type(count) is int
        and 0 < raw['api_slot_num'] < count <= len(sample['slots'])
        and len(listed) == count
        and all(type(i) is int for i in listed)
    ):
        return None, '主表与当前配置不一致，缺可信的完整实装样本'
    actual = sample['slots']
    normalized_ids = [i + 1000 if 500 <= i < 1000 else i for i in listed]
    msg = (
        f"主表 {raw['api_slot_num']} 格。KCNav {sample['kind']}，{sample['dates'][-1]}，"
        f"{sample['samples']} 次匹配记录，实装 {actual}"
    )
    if actual[:count] != normalized_ids or any(i != -1 for i in actual[count:]):
        return None, msg + '，装备序列有差异，暂缓'
    if actual[count - 1] <= 0:
        return None, msg + '，空位不能证明最大格数，保留格数和搭载'
    return sample['url'], msg + f'，第 {count} 格有实装，保留现值。搭载量未作推断'
