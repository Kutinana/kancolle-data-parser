"""Generate a frozen review batch, or compare that exact batch with a later wiki revision."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import shutil

from collector import sources, equipment
from . import kcwiki_source as wiki
from . import kcdata_source as source
from .kcwiki_generate import Generator
from .kcwiki_merge import TABLES
from .kcwiki_report import digest, resolve, export
from .slot_rules import client_slots
from .history import state_files


def data(path):
    return json.loads(path.read_bytes())


def proposal_hashes(path):
    return {n: digest((path / (n + '.lua')).read_bytes()) for n in TABLES}


def inputs(folder, revision, inputs=None):
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Expected an immutable dataset revision')
    snap = source.read_snapshot(folder, revision)
    cursors = data(folder / 'poi_cursors.json')
    recent = equipment.read_recent(folder, cursors)
    pairs = set()
    for key, times in recent.items():
        eid, rid, day, helper = key.split('/')
        if all(times):
            pairs.add((int(eid), rid, int(day), int(helper)))
    snap.recent_pairs = frozenset(pairs)
    snap.list_end = cursors.get("availability", 0)
    origin = snap.sources
    master = (inputs / 'start2.json').read_bytes() if inputs else sources.get_master(origin['start2_commit'])
    api = sources.master_data(master)
    snap.validate_master(api)
    if inputs:
        js = (inputs / 'main.js').read_bytes()
    else:
        try:
            js = sources.get_client(origin['version'])[0]
        except (RuntimeError, OSError):
            js = b''
    if digest(js) != origin['client_sha256']:
        if inputs:
            raise ValueError('Local client does not match the data commit')
        print('Pinned game client unavailable. Suppressing client-dependent changes.')
        js = b''
    return snap, api, js, cursors


def prepare(run, revision, dataset, baseline=None, inputs_dir=None, previous=None):
    snap, api, js, cursors = inputs(dataset, revision, inputs_dir)
    base = run / 'base'
    wiki.snapshot(base, source=baseline, cache=previous / 'base' if previous else None)
    try:
        client = client_slots(api, js.decode('utf-8-sig')) if js else None
    except (ValueError, KeyError, IndexError, TypeError) as err:
        # Keep collecting other fields if the game replaces its equipment functions.
        print('Equipment selectors need verification:', type(err).__name__)
        client = None
    g = Generator(snap, client, api)
    proposal = run / 'proposal'
    counts = g.build(base, proposal)
    display = {
        '舰娘数据': {k: v.get('中文名', '') for k, v in g.book.items()},
        '舰娘装备数据改': {f'{i:03d}': v['api_name'] for i, v in g.items.items()},
        '深海栖舰数据改二': {k: v['api_name'] for k, v in g.deep.items()},
        '深海装备数据': {k: v['api_name'] for k, v in g.deep_items.items()},
    }
    for module in ('舰娘装备格数据', '舰娘耐久', 'ShipClass', '舰娘系列数据'):
        display[module] = display['舰娘数据']
    meta = dict(
        format=1,
        created=datetime.now(timezone.utc).isoformat(),
        commit=revision,
        sources=snap.sources,
        cursors=cursors,
        client_rules=client is not None,
        recent_conditions=len(snap.recent_pairs),
        names=display['舰娘数据'],
        display=display,
        ids={k: v['ID'] for k, v in g.book.items()},
        item_types={i: {'api_id': i, 'api_type': v['api_type']} for i, v in g.items.items()},
        speeds={k: v.get('api_soku') for k, v in g.deep.items()},
        recipes={k: sorted(v) for k, v in snap.recipes.items()},
        growth=snap.growth,
        issues=g.issues,
        findings=g.findings,
        protected=g.protected,
        counts=counts,
        verified=len(g.facts.previous),
        master=source.master_hash(api),
        client=digest(js) if js else None,
        baseline=digest((base / 'revisions.json').read_bytes()),
        proposals=proposal_hashes(proposal),
    )
    wiki.save_json(run / 'evidence.json', meta)
    return meta


def validate(run):
    meta = data(run / 'evidence.json')
    if (
        meta['format'] != 1
        or digest((run / 'base/revisions.json').read_bytes()) != meta['baseline']
        or proposal_hashes(run / 'proposal') != meta['proposals']
    ):
        raise ValueError('Changed base or proposal, refusing to reuse this batch')
    return meta, wiki.read_revisions(run / 'base')


def check(run, dest, current=None, replay=None):
    meta, origin = validate(run)
    base = run / 'base'
    dest.mkdir(parents=True, exist_ok=False)
    live = dest / 'live'
    latest = wiki.snapshot(live, source=current, cache=base)
    changes, pending, rules, summary = resolve(dest, base, run / 'proposal', live, origin, latest, meta)
    previous = run / 'priority.json'
    if previous.exists():
        flagged = {tuple(key) for key in data(previous)}
        for e in changes:
            if e['action'] == '采用' and (e['module'], e['code'], e['field']) in flagged:
                e['priority'] = True
                e['reason'] = '上批在此字段或关联组发生过冲突。本次对新基线重算。' + e['reason']
    drift = {} if current else wiki.moved(latest)
    export(dest, meta, summary, changes, pending, rules, drift, local=bool(current), replay=replay)
    return data(dest / 'review.json')


def package_state(run, dest):
    """Include only public wiki revisions, frozen proposals and derived evidence."""
    validate(run)
    dest.mkdir()
    for name in sorted(state_files()):
        if name == 'priority.json' and not (run / name).exists():
            continue
        path = dest / name
        path.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(run / name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['fresh', 'check'])
    parser.add_argument('--revision', help='exact commit of the checked out data')
    parser.add_argument('--dataset', type=Path, default=Path('data'))
    parser.add_argument('--previous', type=Path, help='verified state directory')
    parser.add_argument('--out', type=Path, default=Path('local/result'))
    parser.add_argument('--inputs', type=Path, help='offline start2.json and raw main.js')
    parser.add_argument('--base', type=Path, help='local base snapshot for tests')
    parser.add_argument('--live', type=Path, help='local C snapshot for tests')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    fresh = args.mode == 'fresh'
    history = None
    if fresh:
        if not args.revision:
            parser.error('fresh requires --revision')
        run = args.out / 'run'
        prepare(run, args.revision, args.dataset, args.base, args.inputs, args.previous)
        if args.previous:
            history = check(args.previous, args.out / 'replay', current=run / 'base')
            priority = [
                [x['module'], x['code'], x['field']] for x in history['changes'] if x['action'] == '冲突'
            ]
            wiki.save_json(run / 'priority.json', priority)
    else:
        if not args.previous:
            parser.error('check requires a saved batch')
        run = args.previous
    report = check(run, args.out / 'current', current=args.live, replay=history)
    if fresh:
        package_state(run, args.out / 'state')
    delivery = args.out / 'delivery'
    for name in ('current', 'replay'):
        path = args.out / name
        if not path.exists():
            continue
        dest = delivery if name == 'current' else delivery / 'replay'
        dest.mkdir()
        for item in path.iterdir():
            if item.name in ('updated', 'diff'):
                shutil.copytree(item, dest / item.name)
            elif item.is_file() and item.suffix in ('.md', '.tsv', '.html', '.json'):
                shutil.copyfile(item, dest / item.name)
    print('Local review', delivery / 'index.html')
    if report['manifest']['moved']:
        print('Wiki revisions changed during review. All Lua candidates withheld.')


if __name__ == '__main__':
    main()
