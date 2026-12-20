"""Static reader for the remodel-cost subset of the game client. Never execute JS."""
from base64 import b64encode
from collections import Counter
import re

GETTERS = ('newhokohesosizai', 'boiler', 'arsenalmaterial', 'revkit',
           'watchmanLvMax', 'taikuDentanLv4', 'taisuijoDentanLv4',
           'radarAndPeriscope', 'reishikiSuijokiLv4', 'sanrensoukijuLv2',
           'rensohouTypeCKai2Lv4', 'dentan13taikuLv8')
NAMES = (*GETTERS, 'mst_id_after', 'mst_id_before', '_getRequiredDevkitNum',
         '_getRequiredBuildKitNum', '_USE_DEVKIT_GROUP_', 'indexOf')
VAR = r'_0x[0-9a-f]+'
REF = rf'\[{VAR}\((0x[0-9a-f]+)\)\]'
ALIAS = rf'(?:const {VAR}={VAR};)?'


def require(match, label):
    if not match:
        raise ValueError(f'Unsupported client syntax: {label}')
    return match


def aligned(source):
    # Locate just the indexed string array. Match known property names using
    # the client's case-swapped alphabet. Derive a unique circular shift from
    # independent getter shapes, then validate each body against a strict grammar.
    marker = require(re.search(rf"function {VAR}\(\)\{{const {VAR}=\['", source), 'table')
    end = source.index("'];", marker.end())
    strings = source[marker.end():end].split("','")
    bundle = source[:marker.start()]
    positions = {}
    for name in NAMES:
        encoded = b64encode(name.encode()).decode().rstrip('=').swapcase()
        positions[name] = strings.index(encoded)
    shape = 'get' + REF + r'\(\)\{' + ALIAS + r'(?:switch\(this\[|return 0x\w+={2,3}this\[)'
    refs = {int(n, 16) for n in re.findall(shape, bundle)}
    size = len(strings)
    votes = Counter((positions[name] - n) % size for name in GETTERS for n in refs)
    best = votes.most_common(2)
    if not best or best[0][1] != len(GETTERS) or (len(best) > 1 and best[0][1] == best[1][1]):
        raise ValueError('No unique client string-table alignment')
    return bundle, strings, best[0][0], positions


def identifiers(source):
    bundle, strings, shift, positions = aligned(source)
    size = len(strings)
    names = {(pos - shift) % size: name for name, pos in positions.items()}

    def resolve(m):
        name = names.get(int(m[1], 16) % size)
        return '.' + name if name else m[0]

    return re.sub(REF, resolve, bundle)


def decimal(text):
    return re.sub(r'\b0x[\da-f]+\b', lambda m: str(int(m[0], 16)), text)


def cases(body):
    """Return all alternatives. Require every switch arm to be understood."""
    rules = {}
    while body:
        match = require(re.match(
            r'((?:case \d+:)+)return (?:([0-9]+)===?this\.mst_id_before\?)?(\d+)(?::0)?;',
            body), 'switch case')
        if bool(match[2]) != match[0].endswith(':0;'):
            raise ValueError('Conditional without a zero alternative')
        for s in re.findall(r'case (\d+):', match[1]):
            if int(s) in rules:
                raise ValueError('Duplicate case')
            rules[int(s)] = (int(match[2] or 0), int(match[3]))
        body = body[match.end():]
    return rules


def getter(bundle, name):
    head = re.escape('get.' + name + '(){') + ALIAS
    direct = re.findall(head + r'return (0x[\da-f]+)===?this\.mst_id_after'
                        r'(?:&&(0x[\da-f]+)===?this\.mst_id_before)?\?(0x[\da-f]+):0x0;\}', bundle)
    switches = re.findall(head + r'switch\(this\.mst_id_after\)\{([^{}]*)default:return 0x0;\}\}', bundle)
    if len(direct) + len(switches) != 1:
        raise ValueError('Unknown or duplicate getter ' + name)
    if switches:
        return cases(decimal(switches[0]))
    target, origin, num = direct[0]
    return {int(target, 16): (int(origin or '0', 16), int(num, 16))}


def kit_method(bundle, name):
    pattern = re.escape('.' + name) + r'\(([\w,]+)\)\{' + ALIAS
    match = require(re.search(pattern + r'switch\((\w+)\)\{([^{}]*)default:return ([^;]+);\}\}', bundle), name)
    args = match[1].split(',')
    if args[0] != match[2]:
        raise ValueError('Unexpected remodel key')
    rules = cases(decimal(match[3]))
    if any(v[0] for v in rules.values()):
        raise ValueError('Unexpected conditional kit cost')
    default = decimal(match[4])
    if name == '_getRequiredDevkitNum':
        sid, drawing, steel = args
        expected = (f'0!={drawing}&&-1==this._USE_DEVKIT_GROUP_.indexOf({sid})||'
                    f'{steel}<4500?0:{steel}<5500?10:{steel}<6500?15:20')
    else:
        expected = '0'
    if default != expected:
        raise ValueError('Changed default kit cost')
    return {i: x[1] for i, x in rules.items()}


def extract(source):
    bundle = identifiers(source)
    group = require(re.search(r'this\._USE_DEVKIT_GROUP_=\[([0-9a-fx,]+)\]', bundle), 'group')
    return ({name: getter(bundle, name) for name in GETTERS},
            kit_method(bundle, '_getRequiredDevkitNum'), kit_method(bundle, '_getRequiredBuildKitNum'),
            {int(s, 16) for s in group[1].split(',')})


def additional(rules, sid, target, steel, drawings):
    getters, dev, build, group = rules
    default = 0 if drawings and sid not in group else (
        0 if steel < 4500 else 10 if steel < 5500 else 15 if steel < 6500 else 20)
    cost = {'devkit': dev.get(sid, default), 'buildkit': build.get(sid, 0)}
    for key, mapping in getters.items():
        origin, amount = mapping.get(target, (0, 0))
        if amount and origin in (0, sid):
            cost[key] = amount
    return cost
