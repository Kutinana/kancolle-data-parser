"""Read immutable kcwiki revisions with anonymous GET requests only."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1
import json
from urllib.parse import urlencode
from collector.sources import request

API = 'https://zh.kcwiki.cn/api.php'
PAGES = (
    '舰娘数据 舰娘系列数据 舰娘装备数据改 深海栖舰数据改二 深海装备数据 深海装备数据2 '
    '舰娘函数 舰娘装备函数改二 深海栖舰函数改二 深海装备函数2 舰娘数据/doc '
    '舰娘装备数据改/doc 深海装备数据/doc 深海装备函数 舰娘装备函数改 舰娘装备格数据 '
    '舰娘装备格 舰娘改造改 舰娘耐久 舰娘装备数据改二 装备增益 舰娘特殊装备 ShipClass'
).split()


def save_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
        encoding='utf-8',
        newline='\n',
    )


def filename(name):
    if name not in PAGES:
        raise ValueError(f'不支持的模块 {name}')
    return name.replace('/', '_') + ('.txt' if name.endswith('/doc') else '.lua')


def query(**args):
    params = dict(action='query', format='json', formatversion=2, prop='revisions', **args)
    raw = request(API + '?' + urlencode(params), limit=12_000_000)[0]
    return json.loads(raw)['query']['pages']


def heads():
    out = {}
    pages = query(titles='|'.join('模块:' + n for n in PAGES), rvprop='ids|timestamp|sha1')
    for page in pages:
        name = page['title'].split(':', 1)[1]
        out[name] = dict(title=page['title'], file=filename(name), **page['revisions'][0])
    if set(out) != set(PAGES):
        raise ValueError('未能取得全部模块修订号')
    return out


def read_revisions(folder):
    revisions = {}
    for entry in json.loads((folder / 'revisions.json').read_bytes()):
        name = entry['title'].split(':', 1)[1]
        if name in revisions or entry['file'] != filename(name):
            raise ValueError('快照文件名或模块重复')
        if sha1((folder / filename(name)).read_bytes()).hexdigest() != entry['sha1']:
            raise ValueError(f'快照有变动 {name}，请保留原始基线')
        revisions[name] = entry
    if set(revisions) != set(PAGES):
        raise ValueError('快照缺少页面')
    return revisions


def snapshot(folder, *, source=None, cache=None):
    """Either copy a verified local snapshot or capture current heads pinned by revision."""
    index = read_revisions(source) if source else heads()
    folder.mkdir(parents=True, exist_ok=False)

    def fetch(name):
        rec = index[name]
        ref = rec['revid']
        path = filename(name)
        body = None
        for base in (source, cache):
            if base and (base / path).is_file():
                data = (base / path).read_bytes()
                if sha1(data).hexdigest() == rec['sha1']:
                    body = data
                    break
        if body is None:
            if source:
                raise ValueError(f'缺失本地修订 {ref}')
            page = query(revids=ref, rvprop='ids|timestamp|sha1|content')[0]
            rev = page['revisions'][0]
            if page['title'] != rec['title'] or rev['revid'] != ref:
                raise ValueError('kcwiki 返回了另一修订')
            body = rev['content'].encode()
        if sha1(body).hexdigest() != rec['sha1']:
            raise ValueError(f'内容校验失败 {name} {ref}')
        (folder / path).write_bytes(body)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fetch, PAGES))
    save_json(folder / 'revisions.json', [index[k] for k in PAGES])
    return index


def moved(index):
    current = heads()
    return {
        n: [index[n]['revid'], current[n]['revid']]
        for n in PAGES
        if index[n]['revid'] != current[n]['revid'] or index[n]['sha1'] != current[n]['sha1']
    }
