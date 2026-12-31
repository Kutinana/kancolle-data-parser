"""Normal equipment applicability, attributes and upgrades."""

from collections import Counter
from .kcwiki_improvements import update_equipment
from .kcwiki_proofs import apply_card
import re
from .equipment_compatibility import (
    EquipmentFitDataError,
    EquipmentFitResolver,
    LAND_BASE_EQUIP_TYPES,
    normal_slot_equip_type,
)

LENG_MAP = {0: "无", 1: "短", 2: "中", 3: "长", 4: "超长", 5: "超长"}

STYPE_ID_TO_CN = {
    1: '海防舰',
    2: '驱逐舰',
    3: '轻巡洋舰',
    4: '重雷装巡洋舰',
    5: '重巡洋舰',
    6: '航空巡洋舰',
    7: '轻型航母',
    8: '战列巡洋舰',
    9: '战列舰',
    10: '航空战列舰',
    11: '正规航母',
    12: '超弩级战列舰',
    13: '潜艇',
    14: '航空潜艇',
    15: '补给舰',
    16: '水上机母舰',
    17: '登陆突击舰',
    18: '装甲航母',
    19: '维修舰',
    20: '潜艇补给舰',
    21: '练习巡洋舰',
    22: '舰队油船',
}


def canonical_ship_name(ship, names):
    """Use existing wiki names, including the two unrelated Glory ships."""
    jp = ship['api_name']
    name = names.get(ship['api_id']) or jp
    for original in ('Gloire', 'Glorious'):
        if jp.startswith(original) and ('光荣' in name or original in name):
            return '光荣(' + original + ')' + jp[len(original) :]
    return name


def compute_equip_fit(slotitem, api_data, ship_cn_names, converted_ships_warned=None, resolver=None):
    """Emit exact mixed type/ship/exclude rules from resolved game permissions."""
    if resolver is None:
        resolver = EquipmentFitResolver(api_data)
    allowed = resolver.allowed_ship_ids(slotitem)
    permission_type = normal_slot_equip_type(slotitem)
    names = {}
    for sid, ship in resolver.ships.items():
        names[sid] = canonical_ship_name(ship, ship_cn_names)
        jp = ship['api_name']
        if (
            converted_ships_warned is not None
            and not ship_cn_names.get(sid)
            and jp not in converted_ships_warned
        ):
            converted_ships_warned.add(jp)
            print(f'[警告] 舰娘未收录中文名，暂用游戏原名：{jp}')
    counts = Counter(names.values())
    result, covered = [], set()
    for stype, members in sorted(resolver.ships_by_stype.items()):
        label = STYPE_ID_TO_CN.get(stype)
        group = allowed & set(members)
        if not label or not group or resolver.stype_rules[stype].get(permission_type) != 1:
            continue
        excluded = set(members) - allowed
        if not excluded:
            result.append(label)
            covered.update(group)
            continue
        # Prefer an exclusion only when its Lua representation is smaller.
        rule = {'type': label, 'exclude': [names[sid] for sid in sorted(excluded)]}
        positives = [names[sid] for sid in sorted(group)]
        type_counts = Counter(names[sid] for sid in members)
        if all(type_counts[names[sid]] == 1 for sid in excluded) and len(
            serialize_lua_value([rule]).encode('utf-8')
        ) < len(serialize_lua_value(positives).encode('utf-8')):
            result.append(rule)
            covered.update(group)
    for sid in sorted(allowed - covered):
        ship, name = resolver.ships[sid], names[sid]
        if counts[name] > 1:
            kind = STYPE_ID_TO_CN.get(ship['api_stype'])
            members = resolver.ships_by_stype[ship['api_stype']]
            if not kind or sum(names[other] == name for other in members) != 1:
                raise EquipmentFitDataError(f'单舰规则不能唯一识别：{name}')
            result.append({'ship': name, 'type': kind})
        else:
            result.append(name)
    if permission_type in LAND_BASE_EQUIP_TYPES:
        result.append('基地航空队')
    return result


def build_equip_attributes(json_s, existing_props=None):
    """Build 属性 dictionary from raw api_mst_slotitem data."""
    props = dict(existing_props or {})

    # Raw stat mapping
    stat_mapping = [
        ('api_houg', '火力'),
        ('api_raig', '雷装'),
        ('api_baku', '爆装'),
        ('api_tyku', '对空'),
        ('api_souk', '装甲'),
        ('api_tais', '对潜'),
        ('api_houm', '命中'),
        ('api_saku', '索敌'),
        ('api_houk', '回避'),
    ]

    for api_key, lua_key in stat_mapping:
        val = json_s.get(api_key)
        if val is not None and (val != 0 or lua_key in props):
            props[lua_key] = val

    # 射程 (Range)
    api_leng = json_s.get('api_leng')
    if api_leng in LENG_MAP:
        props['射程'] = LENG_MAP[api_leng]
    elif not existing_props:
        props['射程'] = '无'

    # 航程 (Distance for aircraft/bombers, if > 0)
    api_dist = json_s.get('api_distance')
    if api_dist is not None and (api_dist > 0 or '航程' in props):
        props['航程'] = api_dist

    return props


def merge_equip_fit(existing, generated):
    """Keep editorial ordering, and leave rules with unknown syntax untouched."""
    if not isinstance(existing, list):
        return generated if existing is None else existing

    def signature(rules):
        result = []
        for rule in rules:
            if isinstance(rule, str):
                result.append(('name', rule))
            elif not isinstance(rule, dict) or not isinstance(rule.get('type'), str):
                return None
            elif set(rule) == {'type', 'exclude'} and isinstance(rule['exclude'], list):
                if not all(isinstance(s, str) for s in rule['exclude']):
                    return None
                result.append(('type', rule['type'], tuple(sorted(rule['exclude']))))
            elif set(rule) == {'ship', 'type'} and isinstance(rule['ship'], str):
                result.append(('ship', rule['type'], rule['ship']))
            else:
                return None
        return Counter(result)

    old = signature(existing)
    if old is None or old == signature(generated):
        return existing
    return generated


def update_and_merge_equip(lua_data, json_equip, api_data=None, ship_cn_names=None, snapshot=None):
    """Merge a verified repository snapshot and the corresponding game payload."""
    merged = {}
    if ship_cn_names is None:
        ship_cn_names = {}
    name_counts = Counter(ship_cn_names.values())
    helper_names = {i: name for i, name in ship_cn_names.items() if name and name_counts[name] == 1}

    families = {
        helper_names[sid]: root
        for sid, root in getattr(snapshot, 'families', {}).items()
        if sid in helper_names
    }
    converted_ships_warned = set()
    fit_resolver = None
    fit_data_error = '缺少有效 API 数据'
    if api_data:
        try:
            fit_resolver = EquipmentFitResolver(api_data)
        except EquipmentFitDataError as exc:
            fit_data_error = str(exc)
    all_equip_ids = set()

    for k, v in lua_data.items():
        all_equip_ids.add(str(k))

    for api_id in json_equip.keys():
        eq_key = f"{api_id:03d}" if api_id < 1000 else str(api_id)
        all_equip_ids.add(eq_key)

    def key_to_api_id(key):
        m = re.match(r'^(\d+)', str(key))
        return int(m.group(1)) if m else None

    for eq_key in all_equip_ids:
        existing = lua_data.get(eq_key, {})
        api_id = existing.get('ID') or key_to_api_id(eq_key)
        json_s = json_equip.get(api_id, {})
        observed = snapshot.items.get(api_id, {}) if snapshot else {}
        recipes = snapshot.recipes.get(api_id, {}) if snapshot else {}
        item = {}

        # 1. ID
        item['ID'] = api_id if api_id is not None else 0

        # 2. 日文名（Wiki 手工修订优先）
        jp_name = (
            existing.get('日文名') or observed.get('name', {}).get('ja_jp') or json_s.get('api_name', '')
        )
        item['日文名'] = jp_name

        # Translation is an editorial field.
        item['中文名'] = existing.get('中文名') or jp_name

        # 4. 类别
        item['类别'] = observed.get('type_ingame') or json_s.get(
            'api_type', existing.get('类别', [0, 0, 0, 0, 0])
        )

        # The API rarity and the number of stars actually printed are separate.
        stars = apply_card(eq_key, existing or item, json_s, observed, new=eq_key not in lua_data)
        if stars is not None or '稀有度' in existing:
            item['稀有度'] = stars

        # 6. 状态
        if '状态' in existing:
            item['状态'] = existing['状态']
        else:
            api_type = json_s.get('api_type', [])
            is_aircraft = len(api_type) >= 5 and api_type[4] > 0
            item['状态'] = {'开发': 0, '改修': 0, '更新': 0, '熟练': 1 if is_aircraft else 0}

        # 7. 属性
        if json_s:
            item['属性'] = build_equip_attributes(json_s, existing.get('属性'))
        else:
            item['属性'] = existing.get('属性', {'射程': '无'})

        # 8. 废弃
        broken = observed.get('dismantle', json_s.get('api_broken'))
        if isinstance(broken, list) and len(broken) == 4:
            item['废弃'] = {
                **(existing.get('废弃') or {}),
                **dict(zip(('燃料', '弹药', '钢材', '铝'), broken)),
            }
        else:
            item['废弃'] = existing.get('废弃', {'燃料': 0, '弹药': 0, '钢材': 0, '铝': 0})

        # 9. 装备适用: valid empty results are authoritative; only unknown data falls back.
        fit = None
        fit_error = fit_data_error if json_s else '装备缺少有效 API 数据'
        if json_s and fit_resolver is not None:
            try:
                fit = compute_equip_fit(
                    json_s,
                    api_data,
                    ship_cn_names,
                    converted_ships_warned=converted_ships_warned,
                    resolver=fit_resolver,
                )
            except EquipmentFitDataError as exc:
                fit_error = str(exc)
        if fit is not None:
            item['装备适用'] = merge_equip_fit(existing.get('装备适用'), fit)
        else:
            item['装备适用'] = existing.get('装备适用', [])
            eq_name = item['中文名'] or item['日文名'] or f'装备_{api_id}'
            action = '已回退至旧数据' if item['装备适用'] else '适用范围保留为空'
            print(f'[警告] 装备 {eq_name} (ID: {api_id}) {fit_error}，{action}')

        # 10. 备注
        if '备注' in existing:
            item['备注'] = existing['备注']

        # 11. 额外收益 / 额外收益2 ~ 额外收益N
        bonus_keys = [k for k in existing.keys() if k == '额外收益' or re.match(r'^额外收益\d+$', k)]
        bonus_keys.sort(key=lambda k: 1 if k == '额外收益' else int(re.match(r'^额外收益(\d+)$', k).group(1)))
        for bk in bonus_keys:
            item[bk] = existing[bk]

        # Never construct an entire schedule from partial observations.
        for key in existing:
            if key.startswith('装备改修'):
                item[key] = existing[key]
        update_equipment(item, recipes, helper_names, getattr(snapshot, 'recent_pairs', ()), families)

        # 13. 日文Wiki & 英文Wiki
        if '日文Wiki' in existing:
            item['日文Wiki'] = existing['日文Wiki']
        if '英文Wiki' in existing:
            item['英文Wiki'] = existing['英文Wiki']

        # 14. Preserve any other custom keys from existing lua
        for k, v in existing.items():
            if k not in item:
                item[k] = v

        merged[eq_key] = item

    return merged


def serialize_lua_value(val, indent=0):
    """Serialize Python value into formatted Lua table syntax."""
    tabs = '\t' * indent
    if val is None:
        return 'nil'
    elif isinstance(val, bool):
        return 'true' if val else 'false'
    elif isinstance(val, (int, float)):
        return str(val)
    elif isinstance(val, str):
        escaped = val.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
        return f'"{escaped}"'
    elif isinstance(val, list):
        if len(val) == 0:
            return '{}'
        is_simple = all(isinstance(x, (int, float, str, bool)) for x in val)
        if is_simple and len(val) <= 5 and not any(isinstance(x, str) and len(x) > 10 for x in val):
            items = []
            for item in val:
                if isinstance(item, str):
                    items.append(f'"{item}"')
                else:
                    items.append(str(item))
            return '{\n' + f'{tabs}\t' + f',\n{tabs}\t'.join(items) + f'\n{tabs}' + '}'
        else:
            lines = ['{\n']
            for i, item in enumerate(val):
                comma = ',' if i < len(val) - 1 else ''
                v_str = serialize_lua_value(item, indent + 1)
                lines.append(f'{tabs}\t{v_str}{comma}\n')
            lines.append(f'{tabs}}}')
            return "".join(lines)
    elif isinstance(val, dict):
        if len(val) == 0:
            return '{}'
        lines = ['{\n']
        keys = list(val.keys())
        for i, k in enumerate(keys):
            v = val[k]
            comma = ',' if i < len(keys) - 1 else ''
            key_str = f'["{k}"]' if isinstance(k, str) else f'[{k}]'
            v_str = serialize_lua_value(v, indent + 1)
            lines.append(f'{tabs}\t{key_str} = {v_str}{comma}\n')
        lines.append(f'{tabs}}}')
        return "".join(lines)
    return str(val)
