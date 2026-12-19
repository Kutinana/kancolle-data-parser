"""GET/HEAD only. All upstream URLs are constants or use validated public identifiers."""
import hashlib
import json
import re
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .catalog import check

VERSION = 'https://w00g.kancolle-server.com/gadget_html5/js/kcs_const.js'
VERSION_CACHE = 'https://kcwiki.github.io/cache/gadget_html5/js/kcs_const.js'
SERVERS = ('w12p', 'w01y')
MASTER = 'https://api.github.com/repos/Tibowl/api_start2/commits?path=start2.json&per_page=1'
POI = 'https://api.poi.moe/dump/ship-stat.json'
FACTS = 'https://api.poi.moe/api/report/v3/item_improvement_recipes/'


def sha(value):
    return hashlib.sha256(value).hexdigest()


def request(url, *, head=False, limit=40_000_000):
    req = Request(url, method='HEAD' if head else 'GET', headers={
        'User-Agent': 'Kutinana/kancolle-data-parser (public game data collector)',
        'Accept-Encoding': 'identity'})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=40) as response:
                check(response.status == 200 and response.url.startswith('https://'), 'Bad response')
                body = response.read(limit + 1)
                check(len(body) <= limit and (head or body), 'Empty or oversized response')
                return body, response.headers
        except (URLError, OSError) as exc:
            if attempt == 2 or (isinstance(exc, HTTPError) and exc.code not in (429, 500, 502, 503, 504)):
                raise
            time.sleep(2 ** attempt)


def modified(headers):
    return int(parsedate_to_datetime(headers['Last-Modified']).timestamp())


def version():
    for url in (VERSION, VERSION_CACHE):
        try:
            data, _ = request(url, limit=200_000)
            match = re.search(rb'''scriptVesion\s*=\s*['"]([0-9]+(?:\.[0-9]+){2,4})['"]''', data)
            if match:
                return match[1].decode()
        except (OSError, ValueError):
            pass
    raise RuntimeError('No valid official client version available')


def master_ref():
    latest = json.loads(request(MASTER, limit=500_000)[0])[0]
    ref = latest['sha']
    check(re.fullmatch('[a-f0-9]{40}', ref), 'Invalid master revision')
    stamp = datetime.fromisoformat(latest['commit']['committer']['date'])
    return ref, int(stamp.timestamp())


def get_master(ref):
    check(re.fullmatch('[a-f0-9]{40}', ref), 'Invalid master revision')
    return request(f'https://raw.githubusercontent.com/Tibowl/api_start2/{ref}/start2.json',
                   limit=12_000_000)[0]


def get_client(ver):
    check(re.fullmatch(r'[0-9]+(?:\.[0-9]+){2,4}', ver), 'Invalid game version')
    for host in SERVERS:
        try:
            body, headers = request(
                f'https://{host}.kancolle-server.com/kcs2/js/main.js?version={ver}', limit=25_000_000)
            check(len(body) > 1_000_000 and b'function' in body[:200], 'Invalid client response')
            return body, modified(headers)
        except (OSError, ValueError, TypeError):
            pass
    raise RuntimeError('No valid main.js on either official server')


def master_data(body):
    payload = json.loads(body.removeprefix(b'svdata='))
    check(isinstance(payload, dict) and payload.get('api_result', 1) == 1, 'Invalid start2 response')
    data = payload.get('api_data', payload)
    check(isinstance(data, dict) and 'api_mst_ship' in data, 'Expected api_start2')
    return data


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
