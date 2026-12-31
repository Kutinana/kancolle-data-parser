"""Produce a local review bundle, including the evidence behind each decision."""

import csv
import difflib
import hashlib
import json
from pathlib import Path
import re
import zipfile
from collections import Counter

from .kcwiki_merge import TABLES, MISSING, Document, merge
from .kcwiki_source import save_json
from . import wiki_supplement_parser as w
from .kcwiki_proofs import classify


def digest(body):
    return hashlib.sha256(body).hexdigest()


def show(value):
    if value is MISSING:
        return '〈不存在〉'
    if isinstance(value, str):
        return value or '〈空字符串〉'
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def column(module, path):
    names = []
    for k in path[1:]:
        if type(k) is int:
            if path[1] == '数据':
                k = ('下界', '上限')[k]
            elif path[-2] in ('开发', '改修'):
                k = ('通常', '确保')[k]
            else:
                k = f'[{k}]'
        names.append(str(k))
    return ' · '.join(names) or '整条记录'


def explain(module, path, entry, evidence):
    key, attr = path[0], path[1] if len(path) > 1 else ''
    sid = entry.get('ID') if isinstance(entry, dict) else None
    if module == '舰娘数据':
        if attr == '改造' and '改造前' in path:
            return (
                f'ID {sid}。从全表 api_aftershipid 反查前驱，核对 Lv.1 实测起点和改造路径，排除回转与多前驱'
            )
        if attr == '改造' and '系列' in path:
            return 'series.json 的 Lv.1 实测起点和官方改造路径'
        if attr == '改造' and '图纸' in path:
            return 'remodel.json 的主数据与客户端材料数，保留未识别的条件'
        if attr == '数据' and path[2] in ('回避', '对潜', '索敌'):
            g = (
                evidence.get('growth', {})
                .get(str(sid), {})
                .get({'回避': 'evasion', '对潜': 'asw', '索敌': 'los'}[path[2]], {})
            )
            return (
                '主数据优先，玩家空装观测'
                + (f"覆盖 {g['levels']} 个等级" if 'levels' in g else '')
                + ('，下界须为唯一解' if path[-1] == 0 else '，上限取可信观测区间')
            )
        mapping = {
            '火力': 'houg',
            '速力': 'soku',
            '舰种': 'stype',
            '耐久': 'taik',
            '雷装': 'raig',
            '装甲': 'souk',
            '对空': 'tyku',
            '射程': 'leng',
            '图鉴号': 'sortno',
            '搭载': 'maxeq',
            '格数': 'slot_num',
            '运': 'luck',
            '稀有': 'backs',
            '改造后': 'aftershipid',
            '等级': 'afterlv',
            '时间': 'buildtime',
        }
        field = mapping.get(path[-1] if type(path[-1]) is str else path[-2])
        if attr == '解体':
            field = 'broken'
        if attr == '改修':
            field = 'powup'
        if attr == '消耗':
            field = {'燃料': 'fuel_max', '弹药': 'bull_max'}.get(path[-1])
        if attr == '改造' and path[-1] in ('弹药', '钢材'):
            field = 'afterbull' if path[-1] == '弹药' else 'afterfuel'
        return f'游戏主表 api_mst_ship，ID {sid}' + ('，api_' + field if field else '，按游戏编号映射')
    if module == '舰娘装备数据改':
        if attr == '装备适用':
            return '游戏舰种、单舰和装备类型许可，按可装备集合核对'
        if attr.startswith('装备改修') or attr == '状态':
            ids = evidence.get('recipes', {}).get(str(sid), [])
            prefix = 'poi 实测' + ('，装备相关配方 ' + ' / '.join(ids) if ids else '')
            if '日期' in path:
                return prefix + '。同一星期和二号舰近 14 天有开放及消耗记录，累计至少两个星级'
            if '更新装备' in path:
                return prefix + '。目标装备匹配且继承星级唯一'
            if attr == '状态':
                return prefix + '。实际消耗或更新结果证明正例'
            return prefix + '。阶段消耗须覆盖相应星级且一致，基础资源须多个星级一致'
        return f'游戏主表 api_mst_slotitem，ID {sid}，按原始类型和属性映射'
    if module == '舰娘装备格数据':
        sid = evidence.get('ids', {}).get(key, '')
        prefix = f'舰船 ID {sid}。' if sid else ''
        if attr in ('改造系列', '前形态'):
            return prefix + '由实测 Lv.1 起点沿 api_aftershipid 追踪，与舰娘数据的编号对应'
        if attr == '主格':
            return prefix + '普通装备许可与客户端逐格排除规则取交集，格数取 api_slot_num'
        if attr == '补强增设' and path[-1] == '通用来源':
            return prefix + '追加游戏主表和客户端依据，原有说明保留'
        if not attr:
            return prefix + '补充缺失的形态，普通格和增设格均可由客户端与主表核对'
        return prefix + '主表增设许可与客户端 SlotUtil 交叉校验，按最低星级和前形态分组'
    if module == '深海栖舰数据改二':
        if '速力' in path:
            speed = evidence.get('speeds', {}).get(str(key))
            return f'游戏主表 api_mst_ship，ID {key}，日文名一致，api_soku={speed}（0 陆上，5 低速，10 高速，15 高速+）'
        return '深海舰游戏编号与 api_slot_num，仅扩展空白格位'
    if module == '深海装备数据':
        return 'api_mst_slotitem，核对历史 ID 与日文名，不用主表零值覆盖已有非零属性'
    if module == '舰娘系列数据':
        return '实测起点与主表改造方向，回转链单独保留返回节点'
    if module == '舰娘耐久':
        return 'api_taik 初始值和上限，按婚后加成档位重新计算，改修量最多 2'
    return '游戏 api_ctype 与现有唯一同类分组对应，只补有依据的成员'


def as_tsv(path, fields, records):
    with path.open('w', encoding='utf-8-sig', newline='') as h:
        wri = csv.writer(h, delimiter='\t')
        wri.writerow(fields)
        for record in records:
            # Protect spreadsheet users without changing machine-readable JSON.
            def escape(v):
                text = str(v)
                return (
                    "'" + text
                    if text.lstrip().startswith(('=', '+', '@', '-')) and not re.fullmatch(r'-?\d+', text)
                    else text
                )

            wri.writerow([escape(v) for v in record])


def permissions(code, name, old, new, labels):
    def unpack(row):
        result = {}
        for group in ('通用', '继承', '追加'):
            for tag in row.get('补强增设', {}).get(group, []):
                ids = labels.identify('潜水舰后部鱼雷发射管' if tag == '潜水舰鱼雷' else tag)
                if not ids:
                    return None
                star = re.search(r'｜★\+(\d+)以上', tag)
                for eid in ids:
                    result[eid] = (group, int(star[1]) if star else 0)
        return result

    a, b = unpack(old), unpack(new)
    if a is None or b is None:
        return
    for i in sorted(a.keys() | b.keys()):
        if a.get(i) == b.get(i):
            continue
        category = (
            '增加许可'
            if i not in a
            else '移出许可' if i not in b else '最低星级调整' if a[i][1] != b[i][1] else '调整分组'
        )
        yield [code, name, category, i, labels.names.get(i, ''), *a.get(i, ('', '')), *b.get(i, ('', ''))]


EQUIPMENT = '舰娘装备数据改'


def star_differences(findings, base, live, blocked):
    """Compare frozen card evidence to C, ignoring deleted, ambiguous and replaced rows."""
    for f in findings:
        if f['module'] != EQUIPMENT or f['category'] != '卡面星数' or f['field'] != '稀有度':
            continue
        key = f['code']
        before, now = base.get(key), live.get(key)
        if key in blocked or not isinstance(before, dict) or not isinstance(now, dict):
            continue
        if type(now.get('ID')) is not int or now['ID'] != before.get('ID') or key != f"{now['ID']:03d}":
            continue
        stars = now.get('稀有度', '')
        card = f['value']
        if not (isinstance(stars, str) and re.fullmatch('☆*', stars.strip())
                and isinstance(card, str) and re.fullmatch('☆{1,7}', card.strip())):
            continue
        if stars.strip() != card.strip():
            yield dict(code=key, name=now.get('中文名') or now.get('日文名', ''),
                       base=show(before.get('稀有度', MISSING)), live=show(now.get('稀有度', MISSING)),
                       card=card.strip(), reason=f['reason'], source=f.get('source', ''))


def resolve(folder, baseline, proposal, live, base_ids, live_ids, meta):
    """Render C + accepted edits. Conflict candidates never replace C."""
    changes, pending, rules = [], list(meta.get('issues', [])), []
    summary = {}
    ready = folder / 'updated'
    diffs = folder / 'diff'
    ready.mkdir()
    diffs.mkdir()
    names = meta.get('names', {})
    proofs = {(f['module'], f['code'], f['field']): f['reason'] for f in meta.get('findings', [])}

    labels = None
    dependent = set()
    for module in TABLES:
        filename = module + '.lua'
        orig = (baseline / filename).read_bytes()
        edit = (proposal / filename).read_bytes()
        now = (live / filename).read_bytes()
        c = Document(module, now)
        a = c if orig == now else Document(module, orig)
        b = a if edit == orig else c if edit == now else Document(module, edit)
        locked = a.locked.keys() | b.locked.keys() | c.locked.keys()
        stars_only = {k for k in locked if all(
            k not in doc.locked or k in doc.stars_only for doc in (a, b, c)
        )}
        for key in sorted(locked):
            note = c.locked.get(key) or a.locked.get(key) or b.locked.get(key)
            pending.append(
                dict(
                    module=module,
                    code=key,
                    field='Lua 结构',
                    old=None,
                    kind='疑点',
                    reason=note + ('，卡面星数仅作参考，整条保留线上代码'
                                   if key in stars_only else '，整条保留线上代码'),
                )
            )
        frozen = set()
        if module == '舰娘数据':
            dependent = set(locked)
            for key, row in a.rows.items():
                if key not in c.rows or c.rows[key].get('ID') != row.get('ID'):
                    dependent.add(key)
            for key, row in b.rows.items():
                refs = row.get('改造', {})
                if any(refs.get(k) in dependent for k in ('改造前', '改造后', '系列')):
                    frozen.add(key)
        elif module in ('舰娘装备格数据', '舰娘耐久', '舰娘系列数据'):
            frozen = dependent
        elif module == '舰娘装备数据改':
            # Avoid reinterpreting one simultaneous change as two different IDs.
            frozen = {k for k in b.rows if k in c.rows and b.rows[k].get('ID') != c.rows[k].get('ID')}
            meta['star_differences'] = sorted(
                star_differences(meta.get('findings', []), a.rows, c.rows, (locked - stars_only) | frozen),
                key=lambda f: f['code'],
            )
        result, edits = merge(module, a.rows, b.rows, c.rows, locked, freeze=frozen)
        if module == '舰娘数据':
            dependent |= {e.path[0] for e in edits if e.action == '冲突'}
        if module == '舰娘装备数据改':
            labels = w.SlotLabels(
                {v['ID']: v['中文名'] for v in result.values() if v.get('ID') and v.get('中文名')},
                {int(k): v for k, v in meta.get('item_types', {}).items()},
            )
        data = c.render(result)
        accepted, conflicts = set(), set()
        for e in edits:
            key = e.path[0]
            entry = result.get(key, b.rows.get(key, {}))
            name = names.get(key, '') if module in ('舰娘系列数据', '舰娘耐久', '舰娘装备格数据') else ''
            if isinstance(entry, dict):
                name = entry.get('中文名') or entry.get('名称') or name or entry.get('日文名', '')
            if e.action == '采用':
                accepted.add(key)
            if e.action == '冲突':
                conflicts.add(key)
            why = e.note or (
                '只有线上修改，保留最新值' if e.action == '线上保留' else explain(module, e.path, entry, meta)
            )
            if e.action in ('采用', '双方一致'):
                name_key = column(module, e.path)
                if len(e.path) == 4 and e.path[1:3] == ('装备改修', '日期'):
                    name_key = '改修.星期' + e.path[3]
                if module == 'ShipClass' and isinstance(e.proposed, list):
                    added = set(e.proposed) - set(e.base if isinstance(e.base, list) else ())
                    why = '。'.join(f['reason'] for f in meta.get('findings', [])
                                   if f['module'] == module and meta.get('ids', {}).get(f['code']) in added) or why
                why = proofs.get((module, key, name_key), why)
            changes.append(
                dict(
                    module=module,
                    code=key,
                    name=name,
                    field=column(module, e.path),
                    action=e.action,
                    base=show(e.base),
                    local=show(e.proposed),
                    live=show(e.live),
                    final=show(e.proposed if e.action == '采用' else e.live),
                    reason=why,
                )
            )
        if module == '舰娘装备格数据' and labels is not None and meta.get('item_types'):
            for k in sorted(accepted):
                rules.extend(permissions(k, names.get(k, ''), c.rows.get(k, {}), result[k], labels))
        if bool(accepted) != (data != now):
            raise ValueError(f'{module} 字段变动与字节差异不一致')
        if accepted:
            (ready / filename).write_bytes(data)
            lines = difflib.unified_diff(
                now.decode().splitlines(),
                data.decode().splitlines(),
                fromfile=f"kcwiki/{live_ids[module]['revid']}/{filename}",
                tofile='updated/' + filename,
                n=3,
                lineterm='',
            )
            (diffs / (module + '.diff')).write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
        summary[module] = dict(
            base=base_ids[module]['revid'],
            live=live_ids[module]['revid'],
            before_sha1=live_ids[module]['sha1'],
            merged_sha1=hashlib.sha1(data).hexdigest(),
            proposal_sha256=digest(edit),
            edited_rows=len(accepted),
            conflict_rows=len(conflicts),
            actions=dict(Counter(e.action for e in edits)),
        )
        print(module, '采用条目', len(accepted), summary[module]['actions'], flush=True)
        del a, b, c
    pending.sort(key=lambda x: (x['module'], str(x['code']), x['field']))
    for key in pending:
        key.setdefault('category', classify(key['module'], key['field']))
        key.setdefault('name', meta.get('display', {}).get(key['module'], {}).get(str(key['code']), ''))
    return changes, pending, rules, summary


def equipment_changes(changes, previous=None):
    """Compare accepted live-to-merged values against the last proposal replayed on this base."""
    def accepted(rows):
        return [r for r in rows if r['module'] == EQUIPMENT and r['action'] == '采用']

    rows = accepted(changes)
    if not rows:
        return {}
    info = dict(rows=len({r['code'] for r in rows}), fields=len(rows))
    if previous is not None:
        old = {(r['code'], r['field']): (r['live'], r['final']) for r in accepted(previous)}
        for r in rows:
            before = old.get((r['code'], r['field']))
            r['batch'] = ('新增' if before is None else
                          '上批已有' if before == (r['live'], r['final']) else '值有变化')
        info['batch'] = dict(Counter(r['batch'] for r in rows))
    return info


def export(folder, meta, summary, changes, pending, rules, drift, local=False, replay=None):
    from datetime import datetime, timezone

    counts = Counter(x['action'] for x in changes)
    verified = sorted(meta.get('findings', []), key=lambda x: (x['module'], x['code'], x['field']))
    for f in verified:
        f['name'] = meta.get('display', {}).get(f['module'], {}).get(f['code'], '')
        f['result'] = '原值吻合' if f['old'] == f['value'] else '生成候选'
        if f['category'] == '卡面星数' and f['old'] != f['value']:
            f['result'] = '卡面实测' if f['old'] is None else '仅供参考'
    for x in pending:
        x.setdefault('category', classify(x['module'], x['field']))
    as_tsv(folder / 'verified.tsv',
           ['分类', '模块', '编号', '名称', '字段', '基线核验', '原值 A', '证据值 B', '依据', '来源'],
           ([x['category'], x['module'], x['code'], x.get('name', ''), x['field'], x['result'],
             show(x['old']), show(x['value']), x['reason'], x['source']] for x in verified))

    fields = ['模块', '编号', '名称', '字段', '结论', '基线 A', '本地 B', '线上 C', '合并后', '依据']

    def vals(row):
        return [
            row[k]
            for k in ('module', 'code', 'name', 'field', 'action', 'base', 'local', 'live', 'final', 'reason')
        ]

    priority = [x for x in changes if x.get('priority')]
    as_tsv(folder / 'priority.tsv', fields, (vals(x) for x in priority))
    for filename, actions in [
        ('changes', {'采用'}),
        ('conflicts', {'冲突'}),
        ('retained', {'双方一致', '线上保留'}),
    ]:
        as_tsv(folder / (filename + '.tsv'), fields, (vals(x) for x in changes if x['action'] in actions))
    as_tsv(
        folder / 'pending.tsv',
        ['模块', '编号', '名称', '字段', '检查时原值', '暂缓原因', '分类'],
        (
            [x['module'], x['code'], x.get('name', ''), x['field'], show(x['old']), x['reason'], x['category']]
            for x in pending
        ),
    )
    as_tsv(
        folder / 'protected.tsv',
        ['编号', '名称', '保留改造前', '游戏前驱集合', '原因'],
        ([p['code'], p['name'], p['old'], show(p['parents']), p['reason']] for p in meta['protected']),
    )
    as_tsv(
        folder / 'permissions.tsv',
        ['形态', '名称', '类别', '装备ID', '装备名称', '原分组', '原最低★', '新分组', '新最低★'],
        rules,
    )
    permissions_count = dict(Counter(r[2] for r in rules))
    safe = [n for n, s in summary.items() if s['edited_rows'] and not s['conflict_rows'] and not drift]
    previous = None
    if replay and EQUIPMENT in summary:
        # Only compare changes calculated against the same live revision content.
        prior = replay['manifest']['modules'][EQUIPMENT]
        if prior['before_sha1'] == summary[EQUIPMENT]['before_sha1']:
            previous = replay['changes']
    equipment = equipment_changes(changes, previous)
    stars = meta.get('star_differences', [])
    as_tsv(folder / 'stars.tsv', ['编号', '名称', '基线 A', '线上 C（保留）', '卡面星数（仅参考）', '依据', '来源'],
           ([r[k] for k in ('code', 'name', 'base', 'live', 'card', 'reason', 'source')] for r in stars))
    as_tsv(folder / 'equipment.tsv', ['与上批回放比较', *fields],
           ([r.get('batch', '未对照'), *vals(r)] for r in changes
            if r['module'] == EQUIPMENT and r['action'] == '采用'))
    manifest = dict(
        generated=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        local_input=local,
        commit=meta['commit'],
        sources=meta['sources'],
        recent_conditions=meta['recent_conditions'],
        client_rules=meta.get('client_rules', True),
        priority=len(priority),
        priority_rows=len({(x['module'], x['code']) for x in priority}),
        checked=meta['verified'],
        protected=len(meta['protected']),
        pending=len(pending),
        categories=dict(Counter(x['category'] for x in pending)),
        cards=dict(Counter(x['result'] for x in verified if x['category'] == '卡面星数')),
        equipment=equipment,
        star_differences=len(stars),
        moved=drift,
        actions=dict(counts),
        permissions=permissions_count,
        modules=summary,
        included=safe,
    )
    save_json(folder / 'manifest.json', manifest)
    save_json(
        folder / 'review.json',
        dict(
            manifest=manifest,
            changes=changes,
            stars=stars,
            pending=pending,
            verified=verified,
            protected=meta['protected'],
            permissions=rules,
        ),
    )
    for name in summary:
        if summary[name]['edited_rows'] and name not in safe:
            withheld = folder / 'withheld'
            withheld.mkdir(exist_ok=True)
            (folder / 'updated' / (name + '.lua')).rename(withheld / (name + '.lua'))
    mode = '本地快照回放，未进行实时复核。' if local else '已读取最新修订并在合并后复查页面版本。'
    if drift:
        mode = '复查时线上又有编辑，暂停打包全部 Lua。请重新运行 check。' + show(drift)
    rows = [
        '# kcwiki 更新核对',
        '',
        mode + ' 本工具不提交编辑。',
        '',
        f"游戏版本 {meta['sources']['version']} · [采集提交 {meta['commit'][:10]}](https://github.com/Kutinana/kancolle-data-parser/tree/{meta['commit']}/data) · {manifest['generated']}",
        '',
        f"可采用 {counts['采用']} 项，冲突 {counts['冲突']} 项，线上独有 {counts['线上保留']} 项，双方一致 {counts['双方一致']} 项。另有 {len(pending)} 条疑点和 {len(meta['protected'])} 个受保护的改造前字段。",
        '',
        '[打开可筛选报告](index.html) · [一手核验](verified.tsv) · [优先复核](priority.tsv) · [采用](changes.tsv) · [冲突](conflicts.tsv) · [疑点](pending.tsv) · [保留与一致](retained.tsv) · [多前驱或回转](protected.tsv) · [逐件许可](permissions.tsv)',
        '',
        '每行以一处字段为单位。固定属性的上下界分别比较，存在关联的成组列表整体核对。同一字段双方不同或关联修改有风险时保留线上值。冲突模块不放入 updated。',
        '',
        '|模块|基线修订 A|线上修订 C|改动条目|采用字段|冲突字段|可审阅文件|',
        '|---|---:|---:|---:|---:|---:|---|',
    ]
    if verified or pending:
        rows[7:7] = [
            '一手核验清单对比基线与证据。实际采用和冲突请以本次三方合并结果为准。',
            '',
            '待核分类　' + '，'.join(f'{k} {v}' for k, v in manifest['categories'].items()),
            '',
        ]
    if priority:
        rows[4:4] = [
            f"**优先复核**　{manifest['priority_rows']} 个条目的 {len(priority)} 处变动曾涉及上批冲突。本轮已用最新修订重新计算，详细见 [优先清单](priority.tsv)。",
            '',
        ]
    for n, v in summary.items():
        link = f'[候选](updated/{n}.lua)' if n in safe else ('待复核' if v['conflict_rows'] else '无变化')
        if v['edited_rows']:
            link += f' · [与最新线上比较](diff/{n}.diff)'
        rows.append(
            f"|{n}|{v['base']}|[{v['live']}](https://zh.kcwiki.cn/index.php?oldid={v['live']})|{v['edited_rows']}|{v['actions'].get('采用',0)}|{v['actions'].get('冲突',0)}|{link}|"
        )
    if not manifest['client_rules']:
        rows += ['', '**未能核验对应版本的客户端规则，本批保留线上装备适用与装备格。**']
    if equipment or stars:
        rows += ['', '## 舰娘装备数据改', '',
                 f"相对线上采用 {equipment.get('rows', 0)} 件装备的 {equipment.get('fields', 0)} 处改动。"
                 f"另有 {len(stars)} 件卡面星数差异，仅供参考，保留线上星数。",
                 '', '[装备改动](equipment.tsv) · [卡面星数差异](stars.tsv)']
        if 'batch' in equipment:
            b = equipment['batch']
            rows += ['', f"与上批回放比较，{b.get('上批已有', 0)} 处已有相同改动，"
                     f"{b.get('新增', 0)} 处新增，{b.get('值有变化', 0)} 处值有变化。"]
    rows += [
        '',
        '## 如何审阅',
        '',
        '先看冲突和疑点，再按模块核对候选。基线 A 为生成时的线上表，本地 B 是纠错后的候选，线上 C 为复核时重新读取的页面。合并结果在 C 的原文上改动已确认字段，保留其余文本。若页面又有修订，重新执行 check。',
        '',
        f"改造前可唯一判定 {meta['verified']} 个形态。多个前驱和有返回边的起始形态保留原字段。改修星期仅凭带时间的工厂列表及消耗观测核对。空位、跨日、指定形态分别判断，详见核验清单。",
        '',
        '### 本轮示例',
        '',
    ]
    for n, v in summary.items():
        examples = [x for x in changes if x['module'] == n and x['action'] == '采用']
        if not examples:
            continue
        rows.extend([f'**{n}**', ''])
        for x in examples[:4]:

            def brief(s):
                return s.replace('\n', ' ')[:105] + ('…' if len(s) > 105 else '')

            rows.append(
                f"- {x['code']} {x['name']} · {x['field']}。{brief(x['live'])} → {brief(x['final'])}。{x['reason']}。"
            )
        rows.append('')
    if rules:
        rows += [
            '补强增设按形态和装备 ID 展开，'
            + '，'.join(f'{k} {v} 组' for k, v in permissions_count.items())
            + '。',
            '',
        ]
    rows += [
        '本报告的 updated 仅收录无冲突且有改动的模块。深海实装、图鉴资料、原创备注、缺少实测的条件不凭推测改写。装备格数据仍按原模块的沙盒标记单独审阅。',
        '',
    ]
    (folder / 'README.md').write_text('\n'.join(rows), encoding='utf-8', newline='\n')
    template = Path(__file__).with_name('kcwiki_review.html').read_text(encoding='utf-8')
    inline = (
        (folder / 'review.json')
        .read_text(encoding='utf-8')
        .replace('<', r'\u003c')
        .replace('>', r'\u003e')
        .replace('&', r'\u0026')
    )
    (folder / 'index.html').write_text(
        template.replace('/*REVIEW_DATA*/', inline), encoding='utf-8', newline='\n'
    )
    files = [
        folder / n
        for n in (
            'README.md',
            'manifest.json',
            'review.json',
            'index.html',
            'verified.tsv',
            'changes.tsv',
            'equipment.tsv',
            'stars.tsv',
            'conflicts.tsv',
            'pending.tsv',
            'permissions.tsv',
            'retained.tsv',
            'protected.tsv',
            'priority.tsv',
        )
    ]
    files += [folder / 'updated' / (n + '.lua') for n in safe]
    files += sorted((folder / 'diff').glob('*.diff'))
    archive = folder / 'kcwiki-review.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in files:
            z.write(path, path.relative_to(folder).as_posix())
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None or any(
            z.read(p.relative_to(folder).as_posix()) != p.read_bytes() for p in files
        ):
            raise ValueError('压缩包回读失败')
    print('已核对压缩包', archive, '疑点', len(pending), '可审阅', safe)
