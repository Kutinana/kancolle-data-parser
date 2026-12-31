"""A short Actions summary. Detailed values are kept in the escaped offline report."""

from pathlib import Path
import json
import os

from .kcwiki_merge import TABLES


def summary(manifest, env):
    url = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}"
    recheck = env.get('REVIEW_MODE') == 'check'
    previous = env.get('PREVIOUS_RUN')
    number = previous if recheck else env['GITHUB_RUN_ID']
    sha = manifest['commit']
    total = manifest['actions']
    rows = [
        '## kcwiki 数据复核' if recheck else '## kcwiki 更新报告',
        '',
        f"[下载审阅包]({env['REPORT_URL']}) · [数据提交 {sha[:10]}]({url}/commit/{sha}) · "
        f"[手动复核]({url}/actions/workflows/kcwiki.yml)",
        '',
        f"复核用的原始运行 ID 为 `{number}`。选择 `check` 可固定这批候选、重新获取线上修订。",
        '',
        f"采用 {total.get('采用',0)} 个字段，冲突 {total.get('冲突',0)} 个字段。"
        f"有 {manifest['pending']} 条疑点、{manifest['protected']} 个受保护的改造关系。"
        f"历史冲突对应的优先复核字段有 {manifest['priority']} 处。",
        '',
    ]
    if manifest.get('cards'):
        c = manifest['cards']
        rows += [f"官方卡面核对 {sum(c.values())} 件，基线吻合 {c.get('原值吻合', 0)} 件，"
                 f"与线上星数不同的 {manifest.get('star_differences', 0)} 件单列在 `stars.tsv`，"
                 "仅供参考，保留线上星数。", '']
    if manifest.get('equipment'):
        e = manifest['equipment']
        rows += [f"**装备相对线上**　{e['rows']} 件、{e['fields']} 处，不含卡面星数纠错。", '']
        if 'batch' in e:
            b = e['batch']
            rows += [f"与上批回放对照，{b.get('上批已有', 0)} 处已有相同改动，"
                     f"{b.get('新增', 0)} 处新增，{b.get('值有变化', 0)} 处值有变化。详见 `equipment.tsv`。", '']
    if manifest.get('categories'):
        rows += ['疑点分类　' + '，'.join(f'{k} {v}' for k,v in manifest['categories'].items()), '']
    if manifest['moved']:
        rows += ['**核对期间有新的线上修订，本次不提供 Lua。请重新复核。**', '']
    if not manifest.get('client_rules', True):
        rows += ['**未能核验对应版本的客户端规则，本批保留原装备许可与装备格。**', '']
    if not manifest['recent_conditions']:
        rows += ['近期改修证据不足。保留现有星期。', '']
    if previous and not recheck:
        rows += [f"[前批基线与候选]({url}/actions/runs/{previous}) 的回放结果见包内 `replay/`。", '']
    rows += [
        '|模块|基线|线上|改动条目|仅线上|两边一致|冲突|候选文件|',
        '|---|---:|---:|---:|---:|---:|---:|---|',
    ]
    for name in TABLES:
        m = manifest['modules'][name]
        act = m['actions']
        state = (
            '可审阅'
            if name in manifest['included']
            else ('暂缓' if m['conflict_rows'] or m['edited_rows'] else '无改动')
        )
        rows.append(
            f"|{name}|{m['base']}|[{m['live']}](https://zh.kcwiki.cn/index.php?oldid={m['live']})|"
            f"{m['edited_rows']}|{act.get('线上保留',0)}|{act.get('双方一致',0)}|{act.get('冲突',0)}|{state}|"
        )
    rows += [
        '',
        '解压后打开 `index.html`，可搜索原值、候选、线上值、合并结果和依据。'
        '冲突模块不放入 `updated/`。本流程没有 kcwiki 写入步骤。',
        '',
    ]
    return '\n'.join(rows)


if __name__ == '__main__':
    manifest = json.loads(Path('local/result/delivery/manifest.json').read_bytes())
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
        out.write(summary(manifest, os.environ))
