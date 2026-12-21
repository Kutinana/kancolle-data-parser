"""Assemble and verify a full snapshot before publishing any part of it."""
import argparse
import json
from pathlib import Path

from . import cards, catalog, client, growth, sources
from .catalog import check
from .sources import canonical, sha
from .storage import read, render, save

DEFAULT = Path('data')
FILES = ('ships', 'items', 'growth', 'pending', 'series', 'equipment_rules', 'remodel')


def audit(folder):
    meta = read(folder, 'manifest')
    if not meta:
        return None
    for name in FILES:
        path = folder / (name + '.json')
        check(sha(path.read_bytes()) == meta['files'][name], 'Digest mismatch for ' + name)
    return meta


def validate(data, previous, prior_items):
    ships = data['ships']
    check(set(map(int, previous)) <= ships.keys(), 'Existing ship IDs disappeared')
    check(set(map(int, prior_items)) <= data['items'].keys(), 'Existing equipment IDs disappeared')
    check(len(data['pending']) < len(ships) // 10, 'Unexpected number of unresolved ships')
    for key, old in previous.items():
        sid = int(key)
        new = ships[sid]['stat']
        for field in growth.STATS:
            mk = field + '_max'
            if mk in old['stat']:
                check(mk in new, f'Lost an existing {field} cap for {sid}')
            if field in old['stat'] and field not in new:
                check(new.get(mk) != old['stat'].get(mk),
                      f'Unexplained loss of {field} estimate for {sid}')


def publish(folder, api, reports, rules, provenance, *, card_client=None):
    data = catalog.build(api, reports, rules, provenance['client_epoch'] * 1000)
    previous = read(folder, 'items', {})
    validate(data, read(folder, 'ships', {}), previous)
    if card_client:
        cards.annotate(data['items'], api, previous, card_client)
    files = {k: render(data[k]) for k in FILES}
    coverage = dict(ships=len(data['ships']), items=len(data['items']), remodels=len(data['remodel']),
                    level_one_starts=len(data['series']), unresolved_ships=len(data['pending']),
                    observed_since_client=sum(x['observed_since_client'] is True
                                              for x in data['growth'].values()))
    meta = {'format': 1, 'sources': provenance, 'coverage': coverage,
            'files': {k: sha(body) for k, body in files.items()}}
    files['manifest'] = (json.dumps(meta, indent=2, ensure_ascii=False) + '\n').encode()
    save(folder, files)
    audit(folder)
    print(json.dumps(coverage), flush=True)


def live(folder, force=False):
    previous = audit(folder)
    old = previous['sources'] if previous else {}
    ver = sources.version()
    ref, commit_time = sources.master_ref()
    modified = sources.modified(sources.request(sources.POI, head=True)[1])
    print(f'Game {ver}, start2 {ref[:12]}, poi {modified}', flush=True)
    check(modified >= old.get('poi_epoch', 0), 'Regressed poi snapshot')
    check(commit_time >= old.get('start2_commit_epoch', 0), 'Regressed start2 revision')
    if old:
        check(tuple(map(int, ver.split('.'))) >= tuple(map(int, old['version'].split('.'))),
              'Regressed game version')
    if (not force and old.get('version') == ver and old.get('start2_commit') == ref
            and modified == old.get('poi_epoch')):
        print('Inputs unchanged. No bulk download.')
        return
    if old and old['version'] != ver and old['start2_commit'] == ref:
        print('New game version detected. Waiting for the first matching master capture.')
        return
    js, released = sources.get_client(ver)
    if old.get('version') == ver and old.get('client_sha256') == sha(js):
        # Game servers can have slightly different deployment times.
        released = old['client_epoch']
    if commit_time < released:
        print('Waiting for a new start2 capture after the client update. Keeping previous snapshot.')
        return
    rules = client.extract(js.decode('utf-8-sig'))
    api = sources.master_data(sources.get_master(ref))
    body, headers = sources.request(sources.POI)
    stamp = sources.modified(headers)
    check(stamp >= modified, 'Regressed poi response')
    check(sources.version() == ver, 'Client changed during collection')
    meta = dict(version=ver, client_epoch=released, client_sha256=sha(js),
                start2_commit=ref, start2_commit_epoch=commit_time,
                start2_data_sha256=sha(canonical(api)), poi_epoch=stamp, poi_sha256=sha(body))
    publish(folder, api, map(json.loads, body.splitlines()), rules, meta, card_client=js.decode('utf-8-sig'))


def offline(path, output):
    # An isolated target prevents personal files and overrides entering the CI path.
    api = sources.master_data((path / 'start2.json').read_bytes())
    js = (path / 'main.js').read_bytes()
    reports = (path / 'ship-stat.jsonl').read_bytes()
    meta = dict(version='local', client_epoch=0, client_sha256=sha(js),
                start2_data_sha256=sha(canonical(api)), poi_sha256=sha(reports))
    publish(output, api, map(json.loads, reports.splitlines()), client.extract(js.decode('utf-8-sig')), meta)


def export(folder, destination):
    """Materialize optional WCTF positive flags without treating silence as false."""
    check(audit(folder), 'Missing public dataset')
    destination.mkdir(exist_ok=True, parents=True)
    for kind in ('ships', 'items'):
        data = read(folder, kind)
        if kind == 'items':
            for archive in read(folder, 'development', {}).values():
                for eid in archive['successes']:
                    data[eid]['craftable'] = True
            for eid, recipes in read(folder, 'improvements', {}).items():
                targets = set()
                for recipe in recipes.values():
                    for variant in recipe.get('costs', {}).values():
                        if any(level < 10 for days in variant['seen'].values()
                               for levels in days.values() for level in levels):
                            data[eid]['improvable'] = True
                    targets.update(map(tuple, recipe.get('upgrades', [])))
                if targets:
                    data[eid]['upgrade_to'] = sorted(targets)
                    for target in {t[0] for t in targets}:
                        data[str(target)].setdefault('upgrade_from', []).append(int(eid))
        path = destination / f'WhoCallsTheFleet_{kind}.nedb'
        with path.open('wb') as f:
            for i, record in data.items():
                f.write(canonical({'_id': kind[:-1] + i, **record}) + b'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['poll', 'refresh', 'offline', 'export', 'verify', 'equipment'])
    parser.add_argument('--inputs', type=Path, default=Path('inputs'))
    args = parser.parse_args()
    if args.command == 'offline':
        offline(args.inputs, Path('local/data'))
    elif args.command == 'export':
        export(DEFAULT, Path('local'))
    elif args.command == 'verify':
        check(audit(DEFAULT), 'Missing dataset')
        from .equipment import read_recent
        read_recent(DEFAULT, read(DEFAULT, 'poi_cursors', {}))
    elif args.command == 'equipment':
        from .equipment import update
        check(audit(DEFAULT), 'Missing dataset')
        update(DEFAULT, read(DEFAULT, 'items'), read(DEFAULT, 'ships'))
    else:
        live(DEFAULT, args.command == 'refresh')


if __name__ == '__main__':
    main()
