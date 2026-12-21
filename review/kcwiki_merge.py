"""Lossless, three-way, field-level merge of kcwiki literal tables. Never execute Lua."""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from .equipment_lua_source import LuaTableSource, UnsupportedLua, field_assignment, literal
from . import parser as ships
from . import equip_parser as equipment
from . import abyss_data_parser as enemies
from . import abyss_equip_parser as enemy_items
from . import kanmusu_series_data_parser as series
from . import wiki_supplement_parser as companion


def hp_value(value, depth):
    if isinstance(value, list) and all(type(n) is int for n in value):
        return '{' + ', '.join(map(str, value)) + '}'
    return enemies.serialize_value(value, depth)


TABLES = {
    '舰娘数据': ('d.shipDataTb', ships.serialize_lua_value),
    '舰娘装备数据改': ('d.equipDataTb', equipment.serialize_lua_value),
    '舰娘系列数据': ('d.shipSeriesDataTb', series.serialize_value),
    '深海栖舰数据改二': ('d.shipDataTable', enemies.serialize_value),
    '深海装备数据': ('d.equipDataTable', enemy_items.serialize_value),
    '舰娘装备格数据': (companion.SLOT_TABLE, enemies.serialize_value),
    '舰娘耐久': (companion.HP_TABLE, hp_value),
    'ShipClass': (companion.CLASS_TABLE, enemies.serialize_value),
}


class Document:
    def __init__(self, module, body):
        self.module = module
        self.body = body
        marker, self.encode = TABLES[module]
        self.lua = LuaTableSource(body.decode('utf-8'), marker)
        tokens = self.lua.tokens
        self.rows, self.locked, self.stars_only = {}, {}, set()
        locations = {}
        for start, end in self.lua.table[0]:
            key, pos = field_assignment(tokens, start, end)
            if type(key) is not str:
                raise UnsupportedLua(f'{module} 的主键不是字符串，无法安全定位')
            if key in locations:
                self.locked[key] = '同一编号有多条记录'
            locations[key] = (pos, end)
        for key, (pos, end) in locations.items():
            try:
                self.rows[key] = literal(tokens, pos, end)
            except UnsupportedLua as err:
                unique = key not in self.locked
                self.locked.setdefault(key, str(err))
                if tokens[pos].group() == '{':
                    from .equipment_lua_source import table_fields

                    row, repeated = {}, set()
                    fields, close = table_fields(tokens, pos)
                    literal_row = close == end - 1
                    for a, b in fields:
                        try:
                            k, val = field_assignment(tokens, a, b)
                            if type(k) is not str:
                                literal_row = False
                                continue
                            value = literal(tokens, val, b)
                            if k in row:
                                repeated.add(k)
                                if value != row[k]:
                                    self.locked[key] = f'Lua 重复键 {k}，两个值不同'
                                else:
                                    self.locked[key] = f'Lua 重复键 {k}，两个值相同'
                            row[k] = value
                        except UnsupportedLua:
                            literal_row = False
                    self.rows[key] = row
                    # Duplicate notes stay byte-for-byte unchanged. Only the
                    # single, independently addressed printed star string can move.
                    if (module == '舰娘装备数据改' and unique and literal_row
                            and repeated and repeated <= {'备注', '无数量列'}
                            and type(row.get('稀有度')) is str and type(row.get('ID')) is int
                            and key == f"{row['ID']:03d}"):
                        self.stars_only.add(key)
        if module in ('舰娘数据', '舰娘装备数据改'):
            ids = Counter(v.get('ID') for v in self.rows.values() if isinstance(v, dict))
            for k, v in self.rows.items():
                sid = v.get('ID') if isinstance(v, dict) else None
                if type(sid) is not int or sid <= 0 or ids[sid] != 1:
                    self.locked[k] = '游戏 ID 缺失或不唯一'
                    self.stars_only.discard(k)
        if not self.rows:
            raise UnsupportedLua(f'{module} 主表为空')

    def render(self, rows):
        for k in self.locked:
            if same(rows.get(k), self.rows.get(k)):
                continue
            row = rows.get(k)
            if (k not in self.stars_only or not isinstance(row, dict)
                    or not isinstance(row.get('稀有度'), str)
                    or not 1 <= len(row['稀有度']) <= 7 or set(row['稀有度']) != {'☆'}
                    or not same(row, dict(self.rows[k], 稀有度=row['稀有度']))):
                raise UnsupportedLua('尝试改写受保护条目')
        if self.rows == rows:
            return self.body
        result = self.lua.render_changes(self.rows, rows, self.encode).encode()
        verify = Document(self.module, result)
        if verify.rows != rows or verify.locked != self.locked or verify.stars_only != self.stars_only:
            raise UnsupportedLua(f'{self.module} 回读与合并结果不同')
        return result


MISSING = object()


def same(x, y):
    if type(x) is not type(y):
        return False
    if isinstance(x, dict):
        return x.keys() == y.keys() and all(same(v, y[k]) for k, v in x.items())
    if isinstance(x, list):
        return len(x) == len(y) and all(same(i, j) for i, j in zip(x, y))
    return x == y


@dataclass
class Edit:
    path: tuple
    base: object
    proposed: object
    live: object
    action: str
    note: str = ''


def independent_pair(module, path):
    return (module == '舰娘数据' and len(path) == 3 and path[1] == '数据') or (
        module == '舰娘装备数据改'
        and len(path) == 4
        and path[1].startswith('装备改修')
        and path[-1] in ('开发', '改修')
    )


def walk(module, path, a, b, c):
    if same(a, b) and same(a, c):
        return
    if all(isinstance(v, dict) for v in (a, b, c)):
        for k in dict.fromkeys([*a, *b, *c]):
            yield from walk(module, path + (k,), a.get(k, MISSING), b.get(k, MISSING), c.get(k, MISSING))
        return
    if independent_pair(module, path) and all(
        isinstance(v, list) and len(v) == 2 and all(type(n) is int for n in v) for v in (a, b, c)
    ):
        for j in (0, 1):
            yield from walk(module, path + (j,), a[j], b[j], c[j])
        return
    if same(a, b):
        action = '线上保留'
    elif same(b, c):
        action = '双方一致'
    elif same(a, c) and b is not MISSING:
        action = '采用'
    else:
        action = '冲突'
    yield Edit(path, a, b, c, action)


def group(module, path):
    # An edit of a linked list cannot be safely separated from its companion list.
    if module == '舰娘装备格数据':
        if path[1:2] == ('补强增设',) and path[-1] in ('通用', '通用类型', '继承', '追加', '通用来源'):
            return '增设许可'
        if len(path) >= 3 and path[1] == '主格' and path[2] in ('说明', '逐格例外', '来源'):
            return '主格规则'
    if module == '舰娘系列数据' and path[-1] in ('编号', '符号'):
        return '改造序列'
    if module == '舰娘数据' and path[1:2] == ('装备',):
        return '格数与初装'
    if (
        module == '舰娘数据'
        and path[1:2] == ('改造',)
        and path[-1] in ('改造后', '等级', '弹药', '钢材', '图纸')
    ):
        return '改造消耗'
    if module == '舰娘装备数据改' and len(path) >= 3 and path[1].startswith('装备改修'):
        if path[2] in ('更新装备', '更新消费'):
            return path[1] + '更新'
        if path[-1] in ('装备', '装备数'):
            return path[1] + str(path[2]) + '素材'
    return None


def merge(module, base, proposed, live, locked=(), freeze=(), stars_only=()):
    """Keep live on conflict, preserve deletions and never synthesize an unknown reference."""
    out, all_edits = deepcopy(live), []
    for key in dict.fromkeys([*base, *proposed, *live]):
        a, b, c = (rows.get(key, MISSING) for rows in (base, proposed, live))
        edits = list(walk(module, (key,), a, b, c))
        changed_online = {group(module, e.path) for e in edits if e.action in ('线上保留', '冲突')}
        changed_online.discard(None)
        identity = any(e.path[-1] == 'ID' and e.action != '双方一致' for e in edits)
        for e in edits:
            if e.action == '采用':
                dependency = group(module, e.path)
                allowed_star = key in stars_only and e.path == (key, '稀有度')
                if (key in locked and not allowed_star) or key in freeze or identity:
                    e.action, e.note = '冲突', '条目不唯一、无法解析或身份发生变化'
                elif dependency in changed_online:
                    e.action, e.note = '冲突', f'关联的{dependency}同时有线上编辑'
            if e.action == '采用':
                pointer = out
                for part in e.path[:-1]:
                    pointer = pointer[part]
                pointer[e.path[-1]] = deepcopy(e.proposed)
            elif e.action == '冲突' and not e.note:
                e.note = '同一字段两边改为不同值或发生删除'
        all_edits.extend(edits)
    if module == 'ShipClass':
        members = Counter(i for ids in out.values() if isinstance(ids, list) for i in ids)
        for e in all_edits:
            if e.action == '采用' and len(e.path) == 1 and isinstance(e.proposed, list):
                added = set(e.proposed) - set(e.base if isinstance(e.base, list) else ())
                if any(members[i] > 1 for i in added):
                    e.action, e.note = '冲突', '同一舰船在线上已被归入另一显示分组'
                    if e.live is MISSING:
                        out.pop(e.path[0], None)
                    else:
                        out[e.path[0]] = deepcopy(e.live)
    # A pair of independently reasonable edits can imply a negative growth rate.
    for e in all_edits:
        if e.action == '采用' and module == '舰娘数据' and len(e.path) == 4 and e.path[1] == '数据':
            key, _, field, idx = e.path
            lo, hi = out[key]['数据'][field]
            if hi >= 0 and lo > hi:
                out[key]['数据'][field][idx] = e.live
                e.action, e.note = '冲突', '合并后下界将超过上限'
    return out, all_edits
