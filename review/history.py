"""Resolve only successful, same-repository main runs. Never execute artifact contents."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json
import os
import re
import subprocess
import zipfile

from . import kcwiki_source as wiki
from .kcwiki_merge import TABLES

NAME = 'kcwiki-state'
WORKFLOWS = ('.github/workflows/collect.yml', '.github/workflows/kcwiki.yml')


def state_files():
    return (
        {'evidence.json', 'base/revisions.json', 'priority.json'}
        | {'base/' + wiki.filename(n) for n in wiki.PAGES}
        | {'proposal/' + n + '.lua' for n in TABLES}
    )


def trusted(run, repo):
    return (
        run.get('path') in WORKFLOWS
        and run.get('conclusion') == 'success'
        and run.get('head_branch') == 'main'
        and (run.get('head_repository') or {}).get('full_name') == repo
        and run.get('event') in ('push', 'schedule', 'workflow_dispatch')
    )


def choose(repo, fetch, requested=''):
    if requested and not re.fullmatch('[1-9][0-9]{0,19}', requested):
        raise ValueError('Enter the numeric Actions run ID from the source report')
    if requested:
        url = f'actions/runs/{requested}/artifacts?per_page=100'
    else:
        url = f'actions/artifacts?name={NAME}&per_page=100'
    artifacts = fetch(url)['artifacts']
    # Artifact IDs can decrease across consecutive uploads. Use GitHub's UTC timestamps.
    for artifact in sorted(artifacts, key=lambda a: (a['created_at'], a['id']), reverse=True):
        if artifact['name'] != NAME or artifact['expired']:
            continue
        rid = str((artifact.get('workflow_run') or {}).get('id') or requested)
        if not rid.isdecimal() or (requested and rid != requested):
            continue
        run = fetch('actions/runs/' + rid)
        if str(run['id']) == rid and trusted(run, repo):
            return artifact, rid
    if requested:
        raise ValueError('No unexpired trusted state for this run. Use the original fresh run ID.')
    return None, None


def restore(blob, digest, path):
    if not digest or 'sha256:' + sha256(blob).hexdigest() != digest:
        raise ValueError('Artifact checksum mismatch')
    allowed = state_files()
    with zipfile.ZipFile(BytesIO(blob)) as archive:
        files = [e for e in archive.infolist() if not e.is_dir()]
        names = {e.filename for e in files}
        if (
            len(files) != len(names)
            or not names <= allowed
            or allowed - names - {'priority.json'}
            or sum(e.file_size for e in files) > 80_000_000
        ):
            raise ValueError('Unexpected review state layout')
        path.mkdir(parents=True, exist_ok=False)
        for part in files:
            dest = path / part.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(part))


def main():
    repo = os.environ['GITHUB_REPOSITORY']
    mode = os.environ['REVIEW_MODE']
    requested = os.environ.get('SOURCE_RUN', '').strip()
    if mode != 'check' and requested:
        raise ValueError('Run ID only applies to check mode')

    def api(endpoint):
        return subprocess.check_output(['gh', 'api', f'repos/{repo}/{endpoint}'], timeout=90)

    artifact, rid = choose(repo, lambda p: json.loads(api(p)), requested)
    if artifact is None:
        if mode == 'check':
            raise ValueError('No valid frozen batch. Generate a fresh report first.')
        print('First fresh batch, no previous state available.')
        return
    blob = api('actions/artifacts/' + str(artifact['id']) + '/zip')
    restore(blob, artifact.get('digest'), Path('local/previous'))
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        print('run_id=' + rid, file=out)
    print('Restored verified kcwiki-state from run', rid)


if __name__ == '__main__':
    main()
