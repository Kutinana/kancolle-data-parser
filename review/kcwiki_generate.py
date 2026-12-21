"""Build the eight proposals from one pinned game snapshot and one wiki baseline."""

from collections import Counter
from copy import deepcopy
import re

from . import abyss_data_parser as abyss
from . import abyss_equip_parser as enemy
from . import equip_parser as equip
from . import kanmusu_series_data_parser as series
from . import parser as ship
from . import wiki_supplement_parser as w
from .kcwiki_corrections import RemodelFacts, correct_series
from .kcwiki_merge import Document, TABLES
from . import kcwiki_proofs as proof


class Generator:
    def __init__(self, snap, client, api):
        self.snap = snap
        self.client = client
        self.api = api
        self.items = {s['api_id']: s for s in api['api_mst_slotitem'] if s.get('api_sortno', 0) > 0}
        self.facts = RemodelFacts.from_master(self.api, snap)
        self.resolver = equip.EquipmentFitResolver(self.api)
        self.raw = self.resolver.ships
        self.levels = self.resolver.extra_slot_levels(self.api)
        self.observed = snap.observed_stats()
        self.costs = ship.repository_kaisou(snap.remodel)
        self.deep = {str(v['api_id']): v for v in api['api_mst_ship'] if v['api_id'] >= 1500}
        self.deep_items = {str(v['api_id']): v for v in api['api_mst_slotitem'] if v.get('api_sortno') == 0}
        self.issues = []
        self.protected = []
        self.findings = []

    def issue(self, code, path, value, reason, category='疑点'):
        self.issues.append(dict(module=self.module, code=code, field=path, old=value,
                                reason=reason, kind=category, category=proof.classify(self.module, path)))

    def confirm(self, code, path, old, value, reason, source=''):
        self.findings.append(dict(module=self.module, code=code, field=path, old=old,
                                  value=value, reason=reason, source=source,
                                  category=proof.classify(self.module, path)))

    def ships(self, old):
        api, fallback = ship.apply_origin_remodel_fallback(self.api, old)
        rows = {s['api_id']: s for s in api['api_mst_ship']}
        book = ship.update_and_merge(
            old,
            rows,
            *ship.build_mappings(old, rows),
            api_data=api,
            observed_stats=self.observed,
            remodel_facts=self.facts,
            computed_kaisou={i: v for i, v in self.costs.items() if i not in fallback},
        )
        self.codes = {v['ID']: k for k, v in book.items()}
        for k, now in book.items():
            prior = old.get(k, {})
            sid = now['ID']
            if sid not in self.raw:
                self.issue(k, 'ID', sid, '游戏快照没有此 ID，保留整条')
                book[k] = prior
                continue
            if sid in fallback:
                self.issue(k, '改造', prior.get('改造'), '线上后继形态尚未进入主数据，保留手填关系')
            if prior:
                # A partially populated wiki entry is not permission to guess editorial data.
                for field in ('中文名', '画师', '声优', '级别', '日文WIKI', '英文WIKI'):
                    if field in prior:
                        now[field] = prior[field]
                    else:
                        now.pop(field, None)
                if prior.get('图鉴号') != self.raw[sid]['api_sortno'] and prior.get('日文名', '').replace(
                    ' ', ''
                ) != self.raw[sid]['api_name'].replace(' ', ''):
                    self.issue(k, 'ID', sid, '编号与日文名同时不匹配，保留整条')
                    book[k] = prior
                    continue
            if sid not in self.facts.previous:
                parents = sorted(self.codes[i] for i in self.facts.incoming.get(sid, ()) if i in self.codes)
                self.protected.append(
                    dict(
                        code=k,
                        name=now['中文名'],
                        old=now['改造'].get('改造前'),
                        parents=parents,
                        reason='存在回转边或多个前驱，保留原改造前',
                    )
                )
            elif prior:
                v = now['改造'].get('改造前')
                target = self.codes.get(self.facts.previous[sid], -1)
                if v != target:
                    self.issue(k, '改造.改造前', v, f'无法无歧义映射旧引用，推得 {target}')
            if sid in self.facts.root:
                root = self.codes[self.facts.root[sid]]
                if now['改造'].get('系列') != root:
                    self.issue(
                        k, '改造.系列', now['改造'].get('系列'), f'原引用无法可靠定位，首形态为 {root}'
                    )
            growth = self.snap.growth[sid]
            for label, field, rawkey in (
                ('对潜', 'asw', 'api_tais'),
                ('索敌', 'los', 'api_saku'),
                ('回避', 'evasion', 'api_kaih'),
            ):
                g = growth[field]
                direct = self.raw[sid].get(rawkey)
                known = isinstance(direct, list) and direct and type(direct[0]) is int and direct[0] >= 0
                if field not in self.observed[sid] and not known:
                    self.issue(
                        k,
                        '数据.' + label,
                        now['数据'][label],
                        f"下界未唯一确定，观测 {g.get('levels',0)} 个等级，候选 {g.get('candidates',[])}",
                    )
                # No recent confirmation: a historical result can fill a blank but
                # should not overwrite a different, explicitly supplied current value.
                before = prior.get('数据', {}).get(label)
                if not growth.get('observed_since_client') and isinstance(before, list):
                    for j, val in enumerate(before[:2]):
                        values = direct if isinstance(direct, list) else [direct]
                        if j < len(values) and type(values[j]) is int and values[j] >= 0:
                            continue
                        if type(val) is int and val >= 0 and now['数据'][label][j] != val:
                            self.issue(k, '数据.' + label, before, '只有旧版观测，暂不覆盖现值')
                            now['数据'][label][j] = val
            if now['装备']['格数'] != self.raw[sid]['api_slot_num']:
                self.issue(k, '装备.格数', now['装备']['格数'], '更改格数可能丢失已有初装或星级')
        self.book = book
        return book

    def equipment(self, old):
        names = {s['ID']: s['中文名'] for s in self.book.values() if s.get('中文名')}
        result = equip.update_and_merge_equip(
            old, self.items, api_data=self.api, ship_cn_names=names, snapshot=self.snap
        )
        if self.client is None:
            self.issue('全部', '装备适用', None, '客户端选择规则变化，暂不调整装备许可')
            for k, item in result.items():
                if '装备适用' in old.get(k, {}):
                    item['装备适用'] = old[k]['装备适用']
                else:
                    item.pop('装备适用', None)
        freq = Counter(names.values())
        helpers = {i: n for i, n in names.items() if n and freq[n] == 1}
        for k, item in result.items():
            sid = item['ID']
            raw = self.items.get(sid)
            if not raw or not k.isdigit() or int(k) != sid:
                self.issue(k, 'ID', sid, '未能验证装备编号，不改此行')
                if k in old:
                    result[k] = old[k]
                continue
            proof.assess_card(self, k, old.get(k, {}), item, raw)
            if not item.get('状态', {}).get('开发') and sid in self.snap.development:
                count = sum(self.snap.development[sid].values())
                self.issue(
                    k,
                    '状态.开发',
                    item.get('状态', {}).get('开发'),
                    f'月档有 {count} 次开发成功，未证明当前仍可开发',
                )
            recipes = self.snap.recipes.get(sid, {})
            if not recipes:
                continue
            proof.review_recipes(self, k, item, recipes, helpers)
        self.labels = w.SlotLabels(
            {v['ID']: v['中文名'] for v in result.values() if v.get('中文名')}, self.items
        )
        return result

    def slot_rows(self, old):
        if self.client is None:
            self.issue('全部', '装备格', None, '未能验证客户端规则，保留整表')
            return deepcopy(old)
        result = w.update_slots(old, self.book, self.labels, self.levels, self.client, facts=self.facts)
        for code, s in self.book.items():
            sid = s['ID']
            row = result.get(code)
            if row is None:
                self.issue(code, '形态', None, '无可安全构造的完整装备格记录')
                continue
            if row.get('名称') != s['中文名']:
                name = row.get('名称')
                original = self.raw.get(sid, {}).get('api_name')
                if original and proof.normalized(name) == proof.normalized(original):
                    self.confirm(code, '名称', name, name,
                                 f'游戏 ID {sid} 的 api_name 为 {original}，原名匹配。中文译名属于编辑选择')
                else:
                    self.issue(code, '名称', name, f"舰娘表使用 {s['中文名']}，译名差异保留")
            if not s['装备']['格数']:
                continue
            output = {}
            unknown = []
            for group in ('通用', '继承', '追加'):
                for label in row['补强增设'][group]:
                    ids = self.labels.identify(label)
                    if not ids:
                        unknown.append(label)
                        continue
                    match = re.search(r'｜★\+(\d+)以上', label)
                    for eid in ids:
                        if eid in output:
                            unknown.append(label)
                        output[eid] = int(match[1]) if match else 0
            if unknown or output != self.levels[sid]:
                self.issue(code, '补强增设', unknown, '显示名称、星级或装备范围无法逐件核对，保留原记录')
                if code in old:
                    result[code] = old[code]
                else:
                    del result[code]
        return result

    def derive(self, module, old):
        if module == '舰娘数据':
            return self.ships(old)
        if module == '舰娘装备数据改':
            return self.equipment(old)
        if module == '舰娘系列数据':
            inferred = series.derive_series(self.raw, self.codes)
            result = series.merge_incrementally(old, inferred)
            correct_series(old, result, self.book, self.facts)
            for k, v in inferred.items():
                if any(result.get(k, {}).get(field) != val for field, val in v.items()):
                    self.issue(k, '编号与符号', result.get(k), '含自定义形态或标记，保留原序列')
            return result
        if module == '舰娘耐久':
            return w.update_hp(old, self.book, self.raw, verified=True)
        if module == 'ShipClass':
            result = w.update_classes(old, self.book, self.raw)
            assigned = Counter(i for ids in result.values() for i in ids)
            for i, k in self.codes.items():
                ctype = self.raw.get(i, {}).get('api_ctype')
                if assigned[i] != 1:
                    labels = [g for g, ids in old.items()
                              if any(self.raw.get(t, {}).get('api_ctype') == ctype for t in ids)]
                    self.issue(k, '舰级分组', assigned[i],
                               f'api_ctype={ctype}，无法唯一对应现有分组 {labels}')
                elif not any(i in ids for ids in old.values()):
                    label = next(g for g, ids in result.items() if i in ids)
                    self.confirm(k, '舰级分组', 0, label, f'游戏 ID {i}，api_ctype={ctype}，对应分组 {label}')
            return result
        if module == '舰娘装备格数据':
            return self.slot_rows(old)
        if module == '深海栖舰数据改二':
            result = abyss.merge_incrementally(old, self.deep)
            for k, v in self.deep.items():
                if result[k]['装备']['格数'] != v['api_slot_num']:
                    url, reason = proof.extra_slots(k, v, result[k])
                    count = result[k]['装备']['格数']
                    if url:
                        self.confirm(k, '装备.格数', count, count, reason, url)
                    else:
                        self.issue(k, '装备.格数', count, reason)
                if result[k]['属性']['速力'] != abyss.SPEED_MAP.get(v['api_soku']):
                    self.issue(k, '属性.速力', result[k]['属性']['速力'], '名称或速力语义无法确认')
            return result
        if module == '深海装备数据':
            result = enemy.merge_incrementally(old, self.deep_items)
            for eid, rec in self.deep_items.items():
                k = eid if eid in result else str(int(eid) - 1000)
                if result.get(k, {}).get('日文名', '').strip() != rec['api_name'].strip():
                    self.issue(k, '日文名', result.get(k, {}).get('日文名'), '历史编号与主表名称不符')
                    continue
                prior = old.get(k, {}).get('稀有度')
                if prior != result[k].get('稀有度') and rec.get('api_rare') == 0:
                    self.confirm(k, '稀有度', prior, 0,
                                 f'api_mst_slotitem ID {eid}，原日文名和类型均匹配，数值型 api_rare 明确为 0')
                for field, attr in (*enemy.STAT_FIELDS, ('api_rare', '稀有度')):
                    if rec.get(field) == 0 and result[k].get(attr):
                        self.issue(k, attr, result[k][attr], f'{field} 为零，未证明实战属性为零')
            return result
        raise KeyError(module)

    def build(self, baseline, output):
        output.mkdir()
        counts = {}
        for module in TABLES:
            self.module = module
            filename = module + '.lua'
            doc = Document(module, (baseline / filename).read_bytes())
            before = deepcopy(doc.rows)
            proposed = self.derive(module, doc.rows)
            for k in proposed.keys() - before.keys():
                if module in ('舰娘数据', '舰娘装备数据改'):
                    self.issue(
                        k,
                        '新条目',
                        None,
                        '只掌握主数据，暂用游戏原名。翻译、初期装备和未证实的获取途径需人工补充',
                    )
            for k in doc.locked:
                if k in before:
                    stars = proposed.get(k, {}).get('稀有度') if k in doc.stars_only else None
                    proposed[k] = before[k] if not stars else dict(before[k], 稀有度=stars)
            if doc.rows != before:
                raise ValueError(f'{module} 生成过程修改了原始数据')
            data = doc.render(proposed)
            (output / filename).write_bytes(data)
            counts[module] = sum(v != before.get(k) for k, v in proposed.items())
            print(module, '条目', len(before), '→', len(proposed), '调整', counts[module], flush=True)
            del doc
        return counts
