"""Patch literal data tables without reformatting the rest of a wiki module."""

import re

from .parser import FastLuaParser


TOKEN = re.compile(
    r'(?P<trivia>\s+|--(?:\[(?P<comment_level>=*)\[.*?\](?P=comment_level)\]|[^\r\n]*))'
    r'|(?P<long_string>\[(?P<string_level>=*)\[.*?\](?P=string_level)\])'
    r'|(?P<string>"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')'
    r'|(?P<name>[A-Za-z_][A-Za-z_0-9]*)'
    r'|(?P<number>-?[0-9]+(?:\.[0-9]+)?)'
    r'|(?P<symbol>.)',
    re.DOTALL,
)
DELIMITERS = {'{': '}', '[': ']', '(': ')'}


class UnsupportedLua(ValueError):
    """The source cannot be safely interpreted as a literal data table."""


def table_fields(tokens, opening):
    """Return half-open token ranges for fields, without consuming their source."""
    fields = []
    pending = []
    start = opening + 1
    for index in range(start, len(tokens)):
        token = tokens[index].group()
        if not pending and token in (',', ';', '}'):
            if start < index:
                fields.append((start, index))
            if token == '}':
                return fields, index
            start = index + 1
        elif token in DELIMITERS:
            pending.append(DELIMITERS[token])
        elif token in DELIMITERS.values():
            if not pending or pending.pop() != token:
                raise UnsupportedLua('Lua 表括号不匹配')
        elif not pending and token == 'function':
            raise UnsupportedLua('Lua 表含函数表达式')
    raise UnsupportedLua('Lua 表缺少结束括号')


def scalar(token):
    text = token.group()
    if token.lastgroup == 'string':
        escapes = re.findall(r'\\(.)', text, re.DOTALL)
        if all(escape in 'ntr"\'\\' for escape in escapes):
            return FastLuaParser(text).parse_string()
    if token.lastgroup == 'number':
        return float(text) if '.' in text else int(text)
    if text in ('true', 'false', 'nil'):
        return {'true': True, 'false': False, 'nil': None}[text]
    raise UnsupportedLua('Lua 值不是可识别的字面量')


def field_assignment(tokens, start, stop):
    """Return the literal key and start of its value, or an implicit field."""
    first = tokens[start]
    if first.group() == '[':
        if stop - start < 5 or [t.group() for t in tokens[start + 2 : start + 4]] != [']', '=']:
            raise UnsupportedLua('Lua 表使用了无法识别的键')
        key = scalar(tokens[start + 1])
        if type(key) not in (str, int, float):
            raise UnsupportedLua('Lua 表使用了无法识别的键')
        return key, start + 4
    if stop - start >= 3 and first.lastgroup == 'name' and tokens[start + 1].group() == '=':
        return first.group(), start + 2
    return None, start


def literal(tokens, start, stop):
    """Interpret only simple literals. Keep complex or ambiguous data as source."""
    if tokens[start].group() != '{':
        if start + 1 == stop:
            return scalar(tokens[start])
        raise UnsupportedLua('Lua 值含表达式')

    fields, close = table_fields(tokens, start)
    if close != stop - 1:
        raise UnsupportedLua('Lua 值含表达式')
    array, mapping = [], {}
    for first, end in fields:
        key, value_start = field_assignment(tokens, first, end)
        value = literal(tokens, value_start, end)
        if key is None:
            array.append(value)
        elif key not in mapping:
            mapping[key] = value
        else:
            raise UnsupportedLua(f'Lua 子表含重复键 {key}')
    if array and mapping:
        raise UnsupportedLua('Lua 子表混合了数组和键值')
    return mapping or array


class LuaTableSource:
    def __init__(self, source, table_name):
        self.source = source
        self.newline = '\r\n' if '\r\n' in source else '\n'
        self.tokens = [token for token in TOKEN.finditer(source) if token.lastgroup != 'trivia']
        marker = [t.group() for t in TOKEN.finditer(table_name) if t.lastgroup != 'trivia'] + ['=', '{']
        openings = [
            index + len(marker) - 1
            for index, token in enumerate(self.tokens)
            if token.group() == marker[0]
            and [t.group() for t in self.tokens[index : index + len(marker)]] == marker
        ]
        if len(openings) != 1:
            raise UnsupportedLua(f'无法唯一定位 {table_name} 表')
        self.table = table_fields(self.tokens, openings[0])

    def append_fields(self, edits, fields, close, rows, indent):
        if not rows:
            return
        if fields and fields[-1][1] == close:
            end = self.tokens[close - 1].end()
            edits.append((end, end, ','))

        closing_at = self.tokens[close].start()
        line_start = self.source.rfind('\n', 0, closing_at) + 1
        text = (',' + self.newline).join(rows) + self.newline
        if not self.source[line_start:closing_at].strip():
            edits.append((line_start, line_start, text))
        else:
            edits.append((closing_at, closing_at, self.newline + text + indent))

    def apply_edits(self, edits):
        chunks = []
        cursor = 0
        for start, end, replacement in sorted(edits, key=lambda edit: edit[0]):
            if start < cursor:
                raise UnsupportedLua('Lua 修改位置重叠')
            chunks.extend((self.source[cursor:start], replacement))
            cursor = end
        chunks.append(self.source[cursor:])
        return ''.join(chunks)

    def render_changes(self, original, merged, serialize_value):
        """Only descend into changed keys. Never delete or overwrite opaque fields."""
        edits = []

        def encode(value, depth):
            return serialize_value(value, depth).replace('\n', self.newline)

        def visit(table, old, new, depth):
            fields, close = table
            locations = {}
            for start, stop in fields:
                key, value = field_assignment(self.tokens, start, stop)
                if key is None:
                    raise UnsupportedLua('预期具名字段')
                locations.setdefault(key, []).append((value, stop))
            rows = []
            indent = '\t' * depth
            for key, value in new.items():
                if key in old and old[key] == value:
                    continue
                if key not in old and key not in locations:
                    rows.append(f'{indent}\t[{encode(key, 0)}] = {encode(value, depth + 1)}')
                    continue
                if key not in old or len(locations.get(key, ())) != 1:
                    raise UnsupportedLua(f'无法唯一定位修改字段 {key!r}')
                start, stop = locations[key][0]
                if isinstance(old[key], dict) and isinstance(value, dict):
                    nested = table_fields(self.tokens, start)
                    if self.tokens[start].group() != '{' or nested[1] != stop - 1:
                        raise UnsupportedLua(f'无法修改非字面量表 {key!r}')
                    visit(nested, old[key], value, depth + 1)
                else:
                    if literal(self.tokens, start, stop) != old[key]:
                        raise UnsupportedLua(f'原始字段校验失败 {key!r}')
                    if isinstance(value, list) and isinstance(old[key], list) and len(value) != len(old[key]):
                        first, end = self.tokens[start].start(), self.tokens[stop - 1].end()
                        segment = self.source[first:end]
                        if (
                            '\n' not in segment
                            and '--' not in segment
                            and all(type(x) in (str, int, float) for x in value + old[key])
                        ):
                            body = ', '.join(encode(x, depth + 2) for x in value)
                            if body and old[key]:
                                left = re.match(r'\{\s*', segment)[0]
                                right = re.search(r'[,;]?\s*\}\Z', segment)[0]
                                text = left + body + right
                            else:
                                text = '{ ' + body + ' }' if body else '{}'
                            edits.append((first, end, text))
                            continue
                        # Insert a citation before existing lines without rewriting punctuation.
                        if old[key] and len(value) > len(old[key]) and value[-len(old[key]) :] == old[key]:
                            at = self.tokens[start + 1].start()
                            lead = self.source[self.source.rfind('\n', 0, at) + 1 : at]
                            if not lead.strip():
                                text = ''.join(
                                    encode(v, depth + 2) + ',' + self.newline + lead
                                    for v in value[: -len(old[key])]
                                )
                                edits.append((at, at, text))
                                continue
                    if (
                        isinstance(value, list)
                        and isinstance(old[key], list)
                        and old[key]
                        and value[: len(old[key])] == old[key]
                    ):
                        # Preserve comments on existing class IDs and citations.
                        extra = [indent + '\t\t' + encode(v, depth + 2) for v in value[len(old[key]) :]]
                        self.append_fields(edits, *table_fields(self.tokens, start), extra, indent + '\t')
                        continue
                    # Preserve comments inside positional arrays when only the values change.
                    if (
                        isinstance(value, list)
                        and isinstance(old[key], list)
                        and len(value) == len(old[key])
                        and all(type(x) in (str, int, float) for x in value + old[key])
                    ):
                        fields2, _ = table_fields(self.tokens, start)
                        for (a, b), x, y in zip(fields2, old[key], value):
                            if x != y:
                                edits.append(
                                    (self.tokens[a].start(), self.tokens[b - 1].end(), encode(y, depth + 2))
                                )
                        continue
                    if isinstance(old[key], list) and any(
                        t.lastgroup == 'trivia' and t.group().startswith('--')
                        for t in TOKEN.finditer(
                            self.source, self.tokens[start].start(), self.tokens[stop - 1].end()
                        )
                    ):
                        raise UnsupportedLua('数组含内部注释，不能整段替换')
                    edits.append(
                        (self.tokens[start].start(), self.tokens[stop - 1].end(), encode(value, depth + 1))
                    )
            self.append_fields(edits, fields, close, rows, indent)

        visit(self.table, original, merged, 0)
        return self.apply_edits(edits)
