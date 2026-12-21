"""Positive-only historical equipment evidence, independent of the game poll."""
from collections import Counter
import gzip
import io
import json
import re
import struct
import time
from urllib.parse import urlencode

from .catalog import check, natural
from .sources import FACTS, canonical, request, sha
from .storage import read, render, save

DB = 'https://db.poi.moe/'
TOPICS = ('availability', 'costs', 'updates')


def changes(topic, after):
    # Re-read the watermark millisecond. Facts are sets, so replay is harmless.
    cursor = {'updatedAfter': max(0, after - 1)}
    while True:
        url = FACTS + topic + '?' + urlencode({'limit': 1000, **cursor})
        page = json.loads(request(url, limit=3_000_000)[0])
        for row in page['records']:
            check(row['schemaVersion'] == 1 and natural(row['count']) > 0, 'Unknown poi fact')
            yield row
        nxt = page['next']
        if not nxt:
            break
        check(natural(nxt['updatedAfter']) and re.fullmatch('[a-f0-9]{24}', nxt['afterId']),
              'Invalid poi cursor')
        check((nxt['updatedAfter'], nxt['afterId']) >
              (cursor['updatedAfter'], cursor.get('afterId', '')), 'Non-increasing poi cursor')
        cursor = {'updatedAfter': nxt['updatedAfter'], 'afterId': nxt['afterId']}
        time.sleep(0.25)


def include(lst, value):
    if value not in lst:
        lst.append(value)
        lst.sort()


def positive(table, topic, row, items, ships):
    eid = str(natural(row['itemId']))
    helper = natural(row['observedSecondShipId'])
    day = natural(row['day'])
    check(eid in items and (helper == 0 or str(helper) in ships) and day <= 6,
          'Equipment reports ahead of game snapshot or malformed')
    rid = str(natural(row['recipeId']))
    rec = table.setdefault(eid, {}).setdefault(rid, {})
    if topic == 'availability':
        include(rec.setdefault('days', {}).setdefault(str(day), []), helper)
        # Only the actual workshop list proves a day. Retain the time range
        # and aggregate count, never a roster, account or individual report.
        if 'list' in (row.get('sources') or []):
            key = f'{day}/{helper}'
            observations = rec.setdefault('lists', {})
            fields = ('firstClientObservedAt', 'lastClientObservedAt', 'lastReported', 'count')
            facts = [row.get(k) for k in fields]
            if all(type(t) is int and t > 0 for t in facts) and facts[0] <= facts[1]:
                if key not in observations or facts[2] >= observations[key][2]:
                    observations[key] = facts
        return
    level = natural(row['itemLevel'])
    check(level <= 10, 'Invalid equipment improvement level')
    if topic == 'updates':
        target = natural(row['upgradeToItemId'])
        star = natural(row['upgradeToItemLevel'])
        check(row['upgradeObserved'] is True and level == 10 and str(target) in items and star <= 10,
              'Unsupported equipment conversion')
        include(rec.setdefault('upgrades', []), [target, star])
        return
    cost = {k: natural(row[k]) for k in ('fuel', 'ammo', 'steel', 'bauxite', 'buildkit',
            'certainBuildkit', 'remodelkit', 'certainRemodelkit', 'changeFlag')}
    for k in ('reqSlotItems', 'reqUseItems'):
        cost[k] = sorted([natural(x['id']), natural(x['count'])] for x in row[k])
    # Never join costs to the days table. Record the exact helper/day/level triples.
    key = sha(canonical(cost))[:16]
    variant = rec.setdefault('costs', {}).setdefault(key, {'cost': cost, 'seen': {}})
    check(variant['cost'] == cost, 'Cost key collision')
    include(variant['seen'].setdefault(str(helper), {}).setdefault(str(day), []), level)


DAY = 86400000
WINDOW = 14 * DAY


def add_recent(recent, topic, row):
    """Only keep the most recent list and ordinary cost evidence per condition."""
    if topic == 'updates' or (topic == 'costs' and (row['changeFlag'] or row['itemLevel'] >= 10)):
        return
    key = '/'.join(str(natural(row[k])) for k in ('itemId','recipeId','day','observedSecondShipId'))
    pair = recent.setdefault(key,[0,0])
    idx = int(topic == 'costs')
    pair[idx] = max(pair[idx],natural(row['lastReported']))


def trim_recent(recent, state):
    result = {}
    for key in sorted(recent):
        times = [n if state[t]-WINDOW <= n <= state[t] else 0
                 for t,n in zip(TOPICS[:2],recent[key])]
        if any(times):
            result[key] = times
    return result


def read_recent(folder, state):
    if 'recent_sha256' not in state:
        return {}
    body = (folder/'recent_improvements.json').read_bytes()
    check(sha(body) == state['recent_sha256'], 'Inconsistent dated observations')
    recent = json.loads(body)
    check(trim_recent(recent,state) == recent, 'Invalid dated observation window')
    return recent


def refresh_recipes(folder, items, ships):
    state = read(folder, 'poi_cursors', {})
    table = read(folder, 'improvements', {})
    if state:
        check(state['sha256'] == sha(render(table)), 'Inconsistent improvement snapshot')
    recent = read_recent(folder, state)
    for topic in TOPICS:
        count = 0
        start = state.get(topic, 0)
        if topic == 'availability' and not state.get('dated_lists'):
            start = 0
        if topic != 'updates' and 'recent_sha256' not in state:
            start = max(0, start - WINDOW)
        for row in changes(topic, start):
            positive(table, topic, row, items, ships)
            add_recent(recent,topic,row)
            state[topic] = max(state.get(topic, 0), natural(row['lastReported']))
            count += 1
        check(state.get(topic, 0) > 0, 'Empty initial observation feed')
        if topic == 'availability' and count:
            state['dated_lists'] = 1
        print(topic, count, 'facts read', flush=True)
    body = render(dict(sorted(table.items(), key=lambda p: int(p[0]))))
    state['sha256'] = sha(body)
    window = render(trim_recent(recent,state))
    state['recent_sha256'] = sha(window)
    save(folder, {'improvements': body, 'recent_improvements': window, 'poi_cursors': render(state)})


def development(blob):
    """Scan only itemId and successful from framed BSON. No database restoration."""
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
        # A million ordinary development records already take over 150 MB.
        raw = stream.read(350_000_001)
    check(len(raw) <= 350_000_000 and raw.startswith(b'm\xe2\x99\x81'), 'Bad MongoDB archive')
    widths = {1: 8, 7: 12, 8: 1, 9: 8, 10: 0, 16: 4, 17: 8, 18: 8}
    success = Counter()
    pos = 4
    while pos < len(raw):
        size = struct.unpack_from('<i', raw, pos)[0]
        if size == -1:
            pos += 4
            continue
        end = pos + size - 1
        check(size >= 5 and end < len(raw) and raw[end] == 0, 'Bad BSON length')
        i = pos + 4
        item = ok = None
        while i < end:
            tag = raw[i]
            zero = raw.index(b'\0', i + 1, end)
            key = raw[i + 1:zero]
            i = zero + 1
            if key == b'itemId' and tag in (1, 16, 18):
                value = struct.unpack_from({1: '<d', 16: '<i', 18: '<q'}[tag], raw, i)[0]
                check(value == int(value), 'Invalid development ID')
                item = int(value)
            if key == b'successful' and tag == 8:
                ok = raw[i] == 1
            if tag in (2, 3, 4, 5):
                step = struct.unpack_from('<i', raw, i)[0] + {2: 4, 3: 0, 4: 0, 5: 5}[tag]
                check(step >= 4, 'Invalid BSON field')
                i += step
            else:
                i += widths[tag]
        check(i == end, 'Truncated BSON')
        if ok and item and item > 0:
            success[str(item)] += 1
        pos = end + 1
    check(success, 'No successful developments found')
    return dict(success)


def refresh_development(folder, items):
    old = read(folder, 'development', {})
    index = request(DB, limit=5_000_000)[0]
    names = sorted(set(re.findall(r'href="/(createitemrecords-[a-f0-9]{8}\.gz)"', index.decode())))
    check(len(names) >= 3, 'Monthly development index is incomplete')
    # Bootstrap with three archives, then keep all subsequently observed positives.
    for name in names[-3:]:
        if name in old:
            continue
        body = request(DB + name, limit=32_000_000)[0]
        counts = development(body)
        check(counts.keys() <= items.keys(), 'Development results ahead of master')
        old[name] = {'sha256': sha(body), 'successes': counts}
        print(name, len(counts), 'items', flush=True)
    save(folder, {'development': render(old)})


def update(folder, items, ships):
    refresh_recipes(folder, items, ships)
    refresh_development(folder, items)
