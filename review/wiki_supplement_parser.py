"""Update the companion kcwiki tables using a local MediaWiki snapshot only."""

from collections import defaultdict
from copy import deepcopy
import re
import unicodedata
from .equipment_compatibility import normal_slot_equip_type

SLOT_TABLE = 'd["形态"]'
CLASS_TABLE = 'd.shipclassDataTb'
HP_TABLE = 'local durability'


def marriage_hp(pair):
    """The last column is api_taik[1], not the displayed married HP."""
    hp, cap = pair
    if not (0 < hp <= cap):
        raise ValueError(f'无效耐久 {pair}')
    gain = 3 + sum(hp >= threshold for threshold in (8, 30, 40, 50, 70, 90))
    married = min(hp + gain, cap)
    room = min(2, cap - married)
    return [married, room, married + room, cap]


def update_hp(before, ships, raw, *, verified=False):
    after = deepcopy(before)
    for code, ship in ships.items():
        pair = raw.get(ship.get('ID'), {}).get('api_taik')
        if not pair or len(pair) != 2 or pair != ship['数据']['耐久']:
            continue
        old = before.get(code)
        # A manual exception with an unchanged cap stays authoritative.
        if verified and isinstance(old, list) and len(old) == 4 and all(type(n) is int for n in old):
            after[code] = marriage_hp(pair)
        elif old is None or (
            isinstance(old, list)
            and len(old) == 4
            and old[3] != pair[1]
            and old[3] >= pair[0]
            and old == marriage_hp([pair[0], old[3]])
        ):
            after[code] = marriage_hp(pair)
    return after


def class_label(ship):
    title = ship['级别'][0]
    # Strip the wiki display suffix and hull number only, never a 改 prefix.
    match = re.fullmatch(r'(.+?)[型级級](?: [A-Z]+-\d+)?', title)
    return match[1] if match else None


def update_classes(before, ships, raw):
    """Resolve class labels using already classified peers of the same subtype."""
    after = deepcopy(before)
    assigned = {sid for ids in before.values() for sid in ids}
    groups = defaultdict(set)
    by_type = defaultdict(set)
    by_id = {ship['ID']: ship for ship in ships.values()}
    for group, ids in before.items():
        for sid in ids:
            if sid in by_id and sid in raw:
                ctype = raw[sid]['api_ctype']
                groups[ctype, class_label(by_id[sid])].add(group)
                by_type[ctype].add(group)
    peers = defaultdict(list)
    for sid, ship in by_id.items():
        if sid in raw:
            peers[raw[sid]['api_ctype']].append(class_label(ship))
    for sid, ship in by_id.items():
        if sid in assigned or sid not in raw:
            continue
        label = class_label(ship)
        ctype = raw[sid]['api_ctype']
        # Group names belong to the presentation layer. A new member
        # can use an existing label only if the mapping is unambiguous.
        known = groups[ctype, label] if label else set()
        if len(by_type[ctype]) == 1 and type(ctype) is int and ctype > 0:
            group = next(iter(by_type[ctype]))
            if not all(i in raw and raw[i]['api_ctype'] == ctype for i in before[group]):
                continue
        elif not label:
            continue
        elif len(known) == 1:
            group = next(iter(known))
        elif label == 'Fletcher' and by_type[ctype] == {'弗莱彻'}:
            group = '弗莱彻'
        elif (
            not by_type[ctype]
            and peers[ctype].count(label) >= 2
            and set(peers[ctype]) - {None} == {label}
            and label not in before
        ):
            group = label
        else:
            continue
        after.setdefault(group, []).append(sid)
    return after


# Labels used in the existing wiki lists. A group represents only the
# applicable variants, never the entire equipment category of a single item.
EXTRA_GROUPS = {
    '改良型舰船涡轮机': (17, {33}),
    '三式弹': (18, {35, 317, 483}),
    '潜水舰后部鱼雷发射管': (32, {442, 443}),
    '潜水舰装备': (51, {210, 211, 384, 458}),
    '熟练甲板要员': (35, {477, 478}),
    '爆雷': (15, {45, 226, 227, 346, 347, 488, 569}),
}
GENERIC_TYPES = {
    '对空机铳': 21,
    '高射装置': 36,
    '熟练瞭望员': 39,
    '应急修理要员': 23,
    '战斗粮食': 43,
    '增设装甲(中型)': 27,
    '增设装甲(大型)': 28,
}
ITEM_ALIASES = {'强化型舰船锅炉': 34, '新型高温高压锅炉': 87, '12.7cm连装高角炮+94式高射装置': 130}
# The three short labels only occur in Aoba's manually grouped list.
SHORT_GROUPS = {'8cm高角炮系': {66, 220}, '13号对空电探系': {27, 106, 450}, '22号对水上电探系': {28, 88, 240}}


def normalized(name):
    return unicodedata.normalize('NFKC', name).replace('机枪', '机铳').replace(' ', '')


def item_label(name, level):
    return name + (f'｜★+{level}以上' if level else '')


class SlotLabels:
    def __init__(self, names, items):
        self.names = names
        self.types = {eid: normal_slot_equip_type(item) for eid, item in items.items()}
        self.ids = defaultdict(set)
        for eid, name in names.items():
            self.ids[normalized(name)].add(eid)
        for name, eid in ITEM_ALIASES.items():
            self.ids[normalized(name)].add(eid)
        # The abbreviated mast is safe only while it names one known
        # type-12 radar. A future second mast must go back to review.
        masts = [i for i, n in names.items() if normalized(n).startswith('电探装备桅')]
        if masts == [506] and self.types.get(506) == 12:
            self.ids['电探装备桅'].add(506)
        self.groups = dict(EXTRA_GROUPS)
        for name, kind in GENERIC_TYPES.items():
            self.groups[name] = (kind, {eid for eid, t in self.types.items() if t == kind})

    def identify(self, text):
        name, _, condition = text.partition('｜')
        if condition and not re.fullmatch(r'★\+\d+以上', condition):
            return None
        if name in self.groups:
            return self.groups[name][1]
        if name in SHORT_GROUPS:
            return SHORT_GROUPS[name]
        ids = self.ids.get(normalized(name), set())
        return ids if len(ids) == 1 else None

    def reconcile(self, old, permitted, prev, sid):
        """Keep known names, sources, unrecognized syntax and manual ordering."""
        updated = deepcopy(old)
        covered = set()
        groups = ('通用', '继承', '追加')
        if any(not isinstance(old.get(key), list) for key in (*groups, '通用类型')) or len(
            old['通用']
        ) != len(old['通用类型']):
            raise ValueError(f'无法核对增设列表 {sid}')
        rows = {key: [] for key in groups}
        icons = []
        for key in groups:
            for index, text in enumerate(old[key]):
                label = '潜水舰后部鱼雷发射管' if text == '潜水舰鱼雷' else text
                ids = self.identify(label)
                target = key
                if ids and ids.issubset(self.types):
                    if not ids.isdisjoint(covered) or not ids.issubset(permitted):
                        continue
                    if len(ids) == 1:
                        eid = next(iter(ids))
                        label = item_label(label.partition('｜')[0], permitted[eid])
                    elif any(permitted[eid] for eid in ids) or (
                        key != '通用' and ids.intersection(prev) and not ids.issubset(prev)
                    ):
                        continue  # Break out individually below to display ★ requirements.
                    if key == '追加' and ids.issubset(prev):
                        target = '继承'
                    elif key == '继承' and ids.isdisjoint(prev):
                        target = '追加'
                    covered.update(ids)
                rows[target].append(label)
                if key == '通用':
                    icons.append(self.groups[label][0] if label in self.groups else old['通用类型'][index])
        # Fill group omissions only if all items are eligible without a threshold.
        for label, (kind, ids) in self.groups.items():
            if not ids or not ids.isdisjoint(covered) or not all(permitted.get(i) == 0 for i in ids):
                continue
            if label in ('增设装甲(中型)', '增设装甲(大型)'):
                if ids.intersection(prev) and not ids.issubset(prev):
                    continue
                target = '继承' if ids.issubset(prev) else '追加'
            else:
                target = '通用'
                icons.append(kind)
            rows[target].append(label)
            covered.update(ids)
        for eid in sorted(permitted.keys() - covered):
            if not self.names.get(eid):
                raise ValueError(f'缺失装备中文名 {eid}')
            target = '继承' if eid in prev else '追加'
            rows[target].append(item_label(self.names[eid], permitted[eid]))
        if not old['通用'] and not old['通用来源']:
            # Keep the new record in the same display order as its sister ships.
            order = {kind: i for i, kind in enumerate((21, 36, 39, 23, 43, 17))}
            index = sorted(range(len(icons)), key=lambda j: order.get(icons[j], 99))
            rows['通用'] = [rows['通用'][j] for j in index]
            icons = [icons[j] for j in index]
        updated.update(rows, 通用类型=icons)
        if updated != old:
            note = f'本表补强增设和最低星级据游戏 start2（舰船 ID {sid}）及客户端 SlotUtil 更新。'
            if note not in updated['通用来源']:
                updated['通用来源'].insert(0, note)
        return updated


def new_form(ship):
    remodel = ship['改造']
    return {
        '名称': ship['中文名'],
        '前形态': remodel['改造前'],
        '改造系列': remodel['系列'],
        '主格': {
            '说明': f"{ship['装备']['格数']} 格，客户端未列逐格限制。",
            '逐格例外': [],
            '来源': ['游戏主数据和客户端 SlotUtil.excludeEquipList。'],
            '待核': [],
        },
        '补强增设': {
            field: []
            for field in ('通用', '通用类型', '通用来源', '继承', '继承来源', '追加', '追加来源', '待核')
        },
    }


def update_slots(before, ships, labels, levels, client, *, facts=None):
    after = deepcopy(before)
    if facts is not None:
        from .kcwiki_corrections import correct_slot_references

        correct_slot_references(after, ships, facts)
    for code, ship in ships.items():
        sid = ship['ID']
        if sid not in levels:
            continue
        actual = client[str(sid)]
        if {int(k): v for k, v in actual['extra'].items()} != levels[sid]:
            raise ValueError(f'客户端补强增设不一致 {code}')
        if not ship['装备']['格数']:
            # The wiki explicitly suppresses both slot displays for Maruyu.
            continue
        if code not in after:
            if actual['blocked'] or ship['改造']['改造前'] not in ships:
                continue
            after[code] = new_form(ship)
        row = after[code]
        previous = ships.get(row.get('前形态'), {}).get('ID')
        row['补强增设'] = labels.reconcile(row['补强增设'], levels[sid], levels.get(previous, {}), sid)
        main = row['主格']
        count = ship['装备']['格数']
        if not actual['blocked'] and not main['逐格例外']:
            main['说明'] = re.sub(r'\d+格无逐格限制', f'{count}格无逐格限制', main['说明'])
        # A restricted whitelisted slot: only extend the list for allowed,
        # currently unlisted types. Keep editor notes about specific items.
        for index, blocked in actual['blocked'].items():
            exceptions = main['逐格例外']
            only = exceptions.get(int(index), {}).get('仅可') if isinstance(exceptions, dict) else None
            if only and set(blocked) == {5, 11, 22, 32, 45, 46}:
                # The listed types must equal a known subset of the client's
                # allowed set; do not broaden unknown or hand-labelled rules.
                known = {
                    10: '水上侦察机',
                    14: '声呐',
                    17: '机关部强化',
                    37: '对地装备',
                    51: '潜水艇装备',
                    23: '应急修理要员',
                    43: '战斗粮食',
                    50: '输送部材',
                }
                allowed = set(actual['types']) - set(blocked)
                if allowed == set(known) and set(only) < set(known.values()):
                    only.extend(n for n in known.values() if n not in only)
                    main['说明'] = f'第{index}格仅可装' + '、'.join(only) + '。'
                    main['来源'].append(
                        f'客户端第{index}格排除类别 5、11、22、32、45、46，其余取本舰普通装备许可的交集。'
                    )
    return after
