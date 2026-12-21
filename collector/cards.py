"""Read the gold stars printed on a public slot card. Retain only facts and hashes."""

from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
import json
import re
import struct
import time
import zlib

from . import sources

# Pixel centres on the 390 x 390 in-game equipment card. One to three large
# stars, then four to seven small stars. A new pattern must be verified first.
CENTRES = {
    1: ((57, 346),),
    2: ((41, 335), (73, 357)),
    3: ((25, 323), (57, 346), (90, 369)),
    4: ((18, 316), (40, 333), (65, 351), (89, 370)),
    5: ((20, 333), (46, 351), (47, 323), (71, 369), (73, 341)),
    6: ((19, 334), (34, 312), (44, 353), (59, 332), (70, 371), (85, 350)),
    7: ((19, 334), (22, 305), (44, 352), (46, 322), (70, 371), (71, 340), (97, 359)),
}


# The aircraft overlaps a star on these four cards. Checked against the
# original artwork. A different file cannot inherit a visual observation.
VISUAL = {
    (110, '49d3275c1795f5d7dfa41f616eebda8a0247d91cf5c8815e171ec99b45dc240d'): 4,
    (388, '5d08497b40fbda555b38ec1b14a444da5099b2095754344e3766c08e1dad6eb5'): 5,
    (389, '2184c1a304d053f688fc3e2b4028fce64898046fc6959cd4e9ea4791973fdc18'): 6,
    (504, '3d470dacc8209679f49e7a02cae95262c5ec88ed16d064b8cb6866d392b4cb0d'): 5,
}


def resource_table(js):
    """The resource filename table embedded in main.js, not a third-party index."""
    marker = b64encode(b'{"resource":').decode().swapcase()
    encoded = re.findall("'" + marker + r"[A-Za-z0-9+/=]{500,1800}'", js)
    if len(encoded) != 1:
        raise ValueError('Unknown client resource table')
    numbers = json.loads(b64decode(encoded[0][1:-1].swapcase() + '==='))['resource']
    if (
        not isinstance(numbers, list)
        or len(numbers) != 100
        or not all(type(n) is int and 0 < n < 10000 for n in numbers)
    ):
        raise ValueError('Unexpected resource table')
    return numbers


def filename(row, numbers):
    # SlotLoader.getPath(id, "card") and VersionUtil.getResourceVersion(1, id).
    i, v = row['api_id'], row.get('api_version', 1)
    if type(i) is not int or not 0 < i < 1500 or type(v) is not int or v < 1:
        raise ValueError('Invalid card identity')
    key = 'slot_card'
    n = numbers[(sum(map(ord, key)) + i * len(key)) % 100]
    return f'{i:04d}_{17 * (i + 7) * n % 8973 + 1000}.png' + (f'?version={v}' if v != 1 else '')


def read_ribbon(blob):
    """Only decode the red ribbon area. Reject unfamiliar layouts and damaged PNGs."""
    if len(blob) > 2_000_000 or not blob.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Expected a PNG card')
    pos = 8
    compressed = bytearray()
    while pos + 12 <= len(blob):
        length, kind = struct.unpack_from('>I4s', blob, pos)
        end = pos + 8 + length
        if end + 4 > len(blob) or zlib.crc32(blob[pos + 4 : end]) != int.from_bytes(
            blob[end : end + 4], 'big'
        ):
            raise ValueError('Broken PNG chunk')
        payload = blob[pos + 8 : end]
        if pos == 8 and kind != b'IHDR':
            raise ValueError('Missing card dimensions')
        if kind == b'IHDR':
            if pos != 8 or payload != struct.pack('>IIBBBBB', 390, 390, 8, 6, 0, 0, 0):
                raise ValueError('Unsupported equipment card format')
        elif kind == b'IDAT':
            compressed.extend(payload)
        elif kind == b'IEND':
            if length or end + 4 != len(blob):
                raise ValueError('Unexpected PNG trailer')
            break
        pos = end + 4
    else:
        raise ValueError('Incomplete card')
    stride = 390 * 4 + 1
    stream = zlib.decompressobj()
    raw = stream.decompress(compressed, 390 * stride + 1)
    if not stream.eof or stream.unused_data or len(raw) != 390 * stride:
        raise ValueError('Bad PNG row count')
    previous = bytearray(145 * 4 + 4)
    for y in range(390):
        start = stride * y
        f = raw[start]
        row = bytearray(4) + raw[start + 1 : start + 1 + 145 * 4]
        if f > 4:
            raise ValueError('Unknown PNG filter')
        if f:
            for j in range(4, len(row)):
                a, b = row[j - 4], previous[j]
                if f == 4:
                    c = previous[j - 4]
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    v = a if pa <= pb and pa <= pc else b if pb <= pc else c
                else:
                    v = a if f == 1 else b if f == 2 else (a + b) // 2
                row[j] = (row[j] + v) & 255
        if y >= 270:
            yield y, row[4:]
        previous = row


def recognize(points):
    """Require the exact number, location, size and fill of separate gold glyphs."""
    shapes = []
    remaining = set(points)
    while remaining:
        component = [remaining.pop()]
        for x, y in component:
            for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if p in remaining:
                    remaining.remove(p)
                    component.append(p)
        if len(component) <= 68:
            continue
        xs, ys = zip(*component)
        shapes.append(
            (
                (min(xs) + max(xs)) // 2,
                (min(ys) + max(ys)) // 2,
                max(xs) - min(xs) + 1,
                max(ys) - min(ys) + 1,
                len(xs),
            )
        )
    count = len(shapes)
    if count not in CENTRES:
        return None
    targets = set(CENTRES[count])
    for x, y, w, h, area in shapes:
        close = {p for p in targets if abs(p[0] - x) <= 4 and abs(p[1] - y) <= 4}
        if len(close) != 1 or not 0.35 <= area / (w * h) <= 0.64:
            return None
        if count <= 3:
            if not (350 <= area <= 435 and 26 <= w <= 33 and 22 <= h <= 33):
                return None
        elif not (185 <= area <= 275 and 19 <= w <= 26 and 16 <= h <= 26):
            return None
        targets -= close
    return count


def count_stars(blob):
    gold = set()
    for y, row in read_ribbon(blob):
        for x in range(145):
            if abs(y - (x * 0.72 + 304)) > 32:
                continue
            r, g, b, alpha = row[x * 4 : x * 4 + 4]
            if r > 191 and g >= 150 and r - b > 32 and g - b > 14 and alpha > 220:
                gold.add((x, y))
    return recognize(gold)


def download(name):
    for host in sources.SERVERS:
        try:
            time.sleep(0.5)
            return sources.request(
                f'https://{host}.kancolle-server.com/kcs2/resources/slot/card/{name}', limit=2_000_000
            )[0]
        except OSError:
            continue
    raise OSError('Card unavailable')


def annotate(items, api, previous, js, fetch=download):
    """Fetch only new or changed assets. Never carry a measurement across versions."""
    try:
        table = resource_table(js)
    except (ValueError, KeyError, TypeError):
        print('Card path format unknown. Keeping wiki stars unchanged.')
        return
    raw = {s['api_id']: s for s in api['api_mst_slotitem']}

    def measure(i):
        try:
            name = filename(raw[i], table)
            old = previous.get(str(i), {})
            cached = old.get('card', {})
            if (
                cached.get('file') == name
                and old.get('id') == i
                and old.get('name') == items[i]['name']
                and old.get('rarity') == items[i]['rarity']
                and cached.get('method') == 1
            ):
                return cached
            blob = fetch(name)
            digest = sources.sha(blob)
            n = count_stars(blob)
            if n is None and (i, digest) in VISUAL:
                return dict(method=1, file=name, sha256=digest, stars=VISUAL[i, digest], visual=True)
            return dict(method=1, file=name, sha256=digest, stars=n)
        except (ValueError, OSError, zlib.error):
            print(f'Unable to verify slot card {i}. Preserving wiki value.')
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, card in zip(items, pool.map(measure, items)):
            if card:
                items[i]['card'] = card
            else:
                items[i].pop('card', None)
