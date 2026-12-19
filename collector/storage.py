"""Deterministic, line-oriented JSON files."""
import json

from .sources import canonical


def read(folder, name, default=None):
    f = folder / (name + '.json')
    return json.loads(f.read_bytes()) if f.is_file() else default


def render(obj):
    # One ID per line for code review and small incremental Git objects.
    parts = ('  ' + json.dumps(str(k)) + ': ' + canonical(v).decode() for k, v in obj.items())
    return ('{\n' + ',\n'.join(parts) + '\n}\n').encode()


def save(folder, files):
    folder.mkdir(exist_ok=True, parents=True)
    for name, body in files.items():
        path = folder / (name + '.json')
        if path.exists() and path.read_bytes() == body:
            continue
        tmp = path.with_suffix('.part')
        tmp.write_bytes(body)
        tmp.replace(path)
