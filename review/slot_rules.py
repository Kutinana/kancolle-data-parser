"""Static SlotUtil parser. Do not execute remote JS or Lua in Actions."""

from base64 import b64decode
import re

from collector.client import aligned, decimal, REF, VAR
from collector.sources import sha
from .equipment_compatibility import EquipmentFitResolver


def properties(source):
    bundle, strings, shift, _ = aligned(source)

    def lookup(ref):
        encoded = strings[(int(ref, 16) + shift) % len(strings)]
        try:
            name = b64decode(encoded.swapcase() + '===').decode()
        except (ValueError, UnicodeError):
            return '?'
        return name if re.fullmatch(r'[A-Za-z_$][\w$]*', name) else '?'

    bundle = re.sub(REF, lambda m: '.' + lookup(m[1]), bundle)
    return bundle, lookup


def method(bundle, lookup, owner, name):
    offset = bundle.index('.' + owner + '=class') if owner else 0
    if not owner and bundle.count(name + '(') != 1:
        raise ValueError('Non-unique slot method ' + name)
    match = re.compile(re.escape(name) + r'\([^()]*\)\{').search(bundle, offset)
    if not match:
        raise ValueError('Missing slot method ' + name)
    pos, depth = match.end(), 1
    while pos < len(bundle) and depth:
        depth += (bundle[pos] == '{') - (bundle[pos] == '}')
        pos += 1
    if depth or pos - match.start() > 20000:
        raise ValueError('Unrecognized slot method ' + name)
    body = bundle[match.start() : pos]
    # Normalize rotated string indexes and random identifiers, keeping constants.
    body = re.sub(rf'{VAR}\((0x[0-9a-f]+)\)', lambda m: repr(lookup(m[1])), body)
    symbols = {}
    return re.sub(VAR, lambda m: symbols.setdefault(m[0], 'v' + str(len(symbols))), decimal(body))


METHODS = [
    ('SlotitemMstModel', 'get.equipTypeSp'),
    ('EquipModel', '.isEquipmentValid'),
    ('EquipModelHolder', '.get'),
    ('SlotitemModelHolder', '.getExSlotEquipTypes'),
    ('SlotitemModelHolder', '.getExtraEquipShipData'),
    ('SlotitemModelHolder', '._contain'),
    ('', '.isEquipAbleSlot=function'),
    ('', '.getEquipTypes=function'),
]


def fingerprint(bundle, lookup):
    return sha('\n'.join(method(bundle, lookup, *key) for key in METHODS).encode())


# Verified against all 875 ships and the 6.3.9.0 client. A changed selector
# invalidates our type overrides, land/extra model and per-ship precedence.
VERIFIED = 'ef4faacee36743d7a36746fd71509cfe199230a356eeddeeadd42d6115ccbf0b'
LIST = r'\[\d+(?:,\d+)*\]'


def parse_exclusions(body, all_types):
    """Read ordered branches as (ship IDs, slot indexes, blocked type IDs)."""
    body = re.sub(r'v\d+\.EquipType\._(\d+)_[A-Z0-9_]+', lambda m: str(int(m[1])), body)
    head = (
        '.excludeEquipList=function(v0,v1,v2){const v3=v4;if(v2)return[];'
        'const v5=v6.default.model.ship.get(v0),v7=v6.default.model.slot.'
        "getEquipTypeAll().map(v8=>v8['id']);"
    )
    if not body.startswith(head) or not body.endswith('[];}'):
        raise ValueError('Slot exclusion header or default changed')
    body = body[len(head) : -4]
    # Convert the early return list-complement form to the same grammar as the tail.
    body = re.sub(
        r"\{const (v\d+)=(" + LIST + r");return v6\.default\.model\.slot\.getEquipTypeAll\(\)"
        r"\.map\((v\d+)=>\3\['id'\]\)\.filter\((v\d+)=>\1\.indexOf\(\4\)<0\);\}",
        r'return!\2;',
        body,
    )
    body = re.sub(r'v7\.filter\((v\d+)=>!(' + LIST + r')\.includes\(\1\)\)', r'!\2', body)
    fleet = (
        r'(\(\d+===v5\.mstID(?:\|\|\d+===v5\.mstID)*\)|'
        + LIST
        + r'\.(?:indexOf\(v5\.mstID\)>=0|includes\(v5\.mstID\)))'
    )
    indexes = r'(v1>=\d+|\d+==v1|' + LIST + r'\.includes\(v1\))'
    guard = fleet + r'&&' + indexes
    early = re.compile(r'if\(' + guard + r'\)return(!?)(' + LIST + r');')
    tail = re.compile(guard + r'\?(!?)(' + LIST + r'):')
    branches = []

    def add(match):
        cond, test, invert, tags = match.groups()
        ids = (
            [int(x) for x in re.findall(r'(\d+)===', cond)]
            if cond[0] == '('
            else list(map(int, cond[1 : cond.index(']')].split(',')))
        )
        if test.startswith('v1>='):
            positions = range(int(test[4:]), 100)
        elif test.startswith('['):
            positions = list(map(int, test[1 : test.index(']')].split(',')))
        else:
            positions = [int(test.split('==')[0])]
        types = list(map(int, tags[1:-1].split(',')))
        denied = [i for i in all_types if i not in types] if invert else types
        branches.append((ids, positions, denied))
        return body[match.end() :]

    while m := early.match(body):
        body = add(m)
    if not body.startswith('return'):
        raise ValueError('Unknown early-return exclusion')
    body = body[6:]
    while m := tail.match(body):
        body = add(m)
    if body or not branches:
        raise ValueError('Unknown slot restriction')
    return branches


def client_slots(api, source):
    bundle, lookup = properties(source)
    if fingerprint(bundle, lookup) != VERIFIED:
        raise ValueError('Equipment selection methods changed')
    rules = parse_exclusions(
        method(bundle, lookup, '', '.excludeEquipList=function'),
        [x['api_id'] for x in api['api_mst_slotitem_equiptype']],
    )
    resolver = EquipmentFitResolver(api)
    levels = resolver.extra_slot_levels(api)
    result = {}
    for sid, ship in resolver.ships.items():
        types = sorted(resolver.ship_rules[sid])
        blocked = {}
        for j in range(ship['api_slot_num']):
            for ids, indexes, denied in rules:
                if sid in ids and j in indexes:
                    matches = [t for t in denied if t in types]
                    if matches:
                        blocked[str(j + 1)] = matches
                    break
        result[str(sid)] = dict(
            extra={str(k): v for k, v in levels[sid].items()}, types=types, blocked=blocked
        )
    return result
