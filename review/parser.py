"""Literal ship records and evidence-preserving ship edits."""

import re


class FastLuaParser:
    """Fast tokenizer & parser for Lua data tables like kanmusu_data.lua"""

    def __init__(self, text):
        self.text = text
        self.length = len(text)
        self.pos = 0

    def skip_whitespace_and_comments(self):
        while self.pos < self.length:
            c = self.text[self.pos]
            if c in ' \t\r\n':
                self.pos += 1
            elif c == '-' and self.pos + 1 < self.length and self.text[self.pos + 1] == '-':
                self.pos += 2
                if self.pos + 1 < self.length and self.text[self.pos : self.pos + 2] == '[[':
                    self.pos = self.text.find(']]', self.pos)
                    if self.pos == -1:
                        self.pos = self.length
                    else:
                        self.pos += 2
                else:
                    nl = self.text.find('\n', self.pos)
                    if nl == -1:
                        self.pos = self.length
                    else:
                        self.pos = nl + 1
            else:
                break

    def parse_string(self):
        quote = self.text[self.pos]
        self.pos += 1
        start = self.pos
        res = []
        while self.pos < self.length:
            c = self.text[self.pos]
            if c == '\\':
                res.append(self.text[start : self.pos])
                self.pos += 1
                nc = self.text[self.pos]
                if nc == 'n':
                    res.append('\n')
                elif nc == 't':
                    res.append('\t')
                elif nc == 'r':
                    res.append('\r')
                elif nc == '"':
                    res.append('"')
                elif nc == "'":
                    res.append("'")
                elif nc == '\\':
                    res.append('\\')
                else:
                    res.append(nc)
                self.pos += 1
                start = self.pos
            elif c == quote:
                res.append(self.text[start : self.pos])
                self.pos += 1
                return "".join(res)
            else:
                self.pos += 1
        res.append(self.text[start : self.pos])
        return "".join(res)

    def parse_number(self):
        start = self.pos
        if self.text[self.pos] == '-':
            self.pos += 1
        while self.pos < self.length and (self.text[self.pos].isdigit() or self.text[self.pos] == '.'):
            self.pos += 1
        num_str = self.text[start : self.pos]
        if '.' in num_str:
            return float(num_str)
        return int(num_str)

    def parse_value(self):
        self.skip_whitespace_and_comments()
        if self.pos >= self.length:
            return None
        c = self.text[self.pos]
        if c in '"\'':
            return self.parse_string()
        elif c == '{':
            return self.parse_table()
        elif c.isdigit() or (c == '-' and self.pos + 1 < self.length and self.text[self.pos + 1].isdigit()):
            return self.parse_number()
        elif self.text.startswith('true', self.pos):
            self.pos += 4
            return True
        elif self.text.startswith('false', self.pos):
            self.pos += 5
            return False
        elif self.text.startswith('nil', self.pos):
            self.pos += 3
            return None
        elif c.isalpha() or c == '_':
            start = self.pos
            while self.pos < self.length and (self.text[self.pos].isalnum() or self.text[self.pos] == '_'):
                self.pos += 1
            return self.text[start : self.pos]
        else:
            raise ValueError(f"Unexpected character '{c}' at position {self.pos}")

    def parse_table(self):
        assert self.text[self.pos] == '{'
        self.pos += 1

        is_dict = False
        dict_val = {}
        list_val = []
        implicit_key = 1

        while self.pos < self.length:
            self.skip_whitespace_and_comments()
            if self.pos >= self.length:
                break
            if self.text[self.pos] == '}':
                self.pos += 1
                return dict_val if is_dict else list_val

            key = None
            if self.text[self.pos] == '[':
                self.pos += 1
                self.skip_whitespace_and_comments()
                key = self.parse_value()
                self.skip_whitespace_and_comments()
                assert self.text[self.pos] == ']'
                self.pos += 1
                self.skip_whitespace_and_comments()
                assert self.text[self.pos] == '='
                self.pos += 1
                is_dict = True
            elif self.text[self.pos].isalpha() or self.text[self.pos] == '_':
                saved_pos = self.pos
                ident = self.parse_value()
                self.skip_whitespace_and_comments()
                if self.pos < self.length and self.text[self.pos] == '=':
                    self.pos += 1
                    key = ident
                    is_dict = True
                else:
                    self.pos = saved_pos
                    key = None

            val = self.parse_value()
            if is_dict:
                if key is None:
                    key = implicit_key
                    implicit_key += 1
                dict_val[key] = val
            else:
                list_val.append(val)

            self.skip_whitespace_and_comments()
            if self.pos < self.length and self.text[self.pos] in ',;':
                self.pos += 1

        return dict_val if is_dict else list_val


def natural_kc_sort_key(k):
    """Sort key function for natural sorting of Kcwiki IDs (e.g. '001', '001a', '002', '100', '630')"""
    m = re.match(r'^(\d+)(.*)$', str(k))
    if m:
        return (int(m.group(1)), m.group(2))
    return (999999, str(k))


AIRCRAFT_EQUIP_TYPES = {6, 7, 8, 9, 10, 11, 25, 26, 41, 45, 56, 57, 58, 59, 91, 94}

# Preserve renamed readings unless the game reading is known to apply.
VERIFIED_RENAMED_READINGS = {
    'UIT-24': 'コマンダンテ・カッペリーニ',
    '伊503': 'コマンダンテ・カッペリーニ',
}


def apply_origin_remodel_fallback(api_data, lua_data):
    """Keep a manually added remodel when the raw cache lacks its successor.

    A zero raw aftershipid must not erase a newer origin link to a ship that
    the cache has not published yet. Complete only that remodel's fields in
    memory; neither the downloaded raw file nor the origin table is mutated.
    Once raw data includes the successor, raw remodel values take precedence.
    """
    ships = {ship['api_id']: ship for ship in api_data.get('api_mst_ship', [])}
    upgrades = list(api_data.get('api_mst_shipupgrade', []))
    upgrade_ids = {item.get('api_current_ship_id') for item in upgrades}
    fallback_ids = []
    material_fields = {
        '改装设计图': 'api_drawing_count',
        '试制甲板用弹射器': 'api_catapult_count',
        '战斗详报': 'api_report_count',
        '新型航空兵装资材': 'api_aviation_mat_count',
        '新型兵装资材': 'api_arms_mat_count',
        '新型高温高压锅炉': 'api_boiler_count',
        '海外舰最新技术': 'api_tech_count',
    }
    for origin in lua_data.values():
        ship_id = origin.get('ID')
        current = ships.get(ship_id)
        remodel = origin.get('改造', {})
        successor = lua_data.get(str(remodel.get('改造后')), {})
        after_id = successor.get('ID', 0)
        if (
            not current
            or int(current.get('api_aftershipid', 0)) > 0
            or after_id <= 0
            or after_id in ships
            or remodel.get('等级', 0) <= 0
        ):
            continue
        ships[ship_id] = {
            **current,
            'api_aftershipid': str(after_id),
            'api_afterlv': remodel['等级'],
            'api_afterbull': remodel.get('弹药', 0),
            'api_afterfuel': remodel.get('钢材', 0),
        }
        if ship_id not in upgrade_ids:
            upgrade = {'api_id': after_id, 'api_current_ship_id': ship_id}
            for name, count in re.findall(r'(\S+)x(\d+)', remodel.get('图纸', '')):
                if name in material_fields:
                    upgrade[material_fields[name]] = int(count)
            upgrades.append(upgrade)
        fallback_ids.append(ship_id)
    if not fallback_ids:
        return api_data, []
    return {**api_data, 'api_mst_ship': list(ships.values()), 'api_mst_shipupgrade': upgrades}, fallback_ids


def check_ship_can_equip_aircraft(api_data, ship_id):
    """Check if a ship can equip any seaplanes, carrier planes, flying boats, or jets."""
    if not api_data or not ship_id:
        return False
    ships = {s['api_id']: s for s in api_data.get('api_mst_ship', [])}
    stypes = {st['api_id']: st for st in api_data.get('api_mst_stype', [])}
    equip_ships = api_data.get('api_mst_equip_ship', {})

    ship = ships.get(ship_id)
    if not ship:
        return False

    stype_id = ship.get('api_stype')
    stype_info = stypes.get(stype_id, {})
    stype_eq_type = stype_info.get('api_equip_type', {})

    # 1. Base stype allow
    for et_id in AIRCRAFT_EQUIP_TYPES:
        if stype_eq_type.get(str(et_id)) == 1 or stype_eq_type.get(et_id) == 1:
            return True

    # 2. Ship-specific override allow
    ship_eq_override = equip_ships.get(str(ship_id)) or equip_ships.get(ship_id)
    if ship_eq_override and isinstance(ship_eq_override, dict):
        eq_type_dict = ship_eq_override.get('api_equip_type', {})
        for et_id in AIRCRAFT_EQUIP_TYPES:
            if str(et_id) in eq_type_dict or et_id in eq_type_dict:
                return True

    return False


EQUIPMENT_REQUIREMENTS = [
    ('watchmanLvMax', '熟练瞭望员(★MAX)'),
    ('taikuDentanLv4', '21号对空电探(★+4以上)'),
    ('taisuijoDentanLv4', '22号对水上电探(★+4以上)'),
    ('radarAndPeriscope', '潜水艇搭载电探&防水式望远镜'),
    ('reishikiSuijokiLv4', '零式小型水上机(★+4以上)'),
    ('sanrensoukijuLv2', '25mm三连装机铳(★+2以上)'),
    ('rensohouTypeCKai2Lv4', '12.7cm连装炮C型改二(★+4以上)'),
    ('dentan13taikuLv8', '13号对空电探(★+8以上)'),
]


def format_kaisou(kaisou_data):
    result = {}
    key_name = [
        ("drawing", "改装设计图"),
        ("buildkit", "高速建造材"),
        ("devkit", "开发资材"),
        ("catapult", "试制甲板用弹射器"),
        ("report", "战斗详报"),
        ("aviation", "新型航空兵装资材"),
        ("hokoheso", "新型火炮兵装资材"),
        ("arms", "新型兵装资材"),
        ("boiler", "新型高温高压锅炉"),
        ("tech", "海外舰最新技术"),
        ("revkit", "改修资材"),
        ("arsenal", "工厂资源"),
    ] + EQUIPMENT_REQUIREMENTS

    for cur_ship_id, item in kaisou_data.items():
        msg = []
        for key, name in key_name:
            if key in item and item[key] > 0:
                msg.append(f'{name}x{item[key]}')
        if msg:
            result[cur_ship_id] = ' '.join(msg)

    return result


def repository_kaisou(remodel):
    """Use only the validated material counts in the pinned client and master."""
    names = {
        'newhokohesosizai': 'hokoheso',
        'arsenalmaterial': 'arsenal',
        'aviation_mat': 'aviation',
        'arms_mat': 'arms',
    }
    rows = {}
    for sid, edge in remodel.items():
        fields = {**edge['materials'], **edge['client']}
        rows[sid] = {names.get(k, k): v for k, v in fields.items() if type(v) is int and v > 0}
    return format_kaisou(rows)


def build_mappings(lua_data, json_ships):
    """Build api_id -> kcwiki_id and kcwiki_id -> api_id mappings, allocating new kcwiki_ids for new ships."""
    api_to_kc = {}
    kc_to_api = {}

    # 1. Existing mappings in Lua (preserve all existing entries)
    placeholder_keys = {}
    for kc_id, ship in lua_data.items():
        if isinstance(ship, dict) and 'ID' in ship:
            api_id = ship['ID']
            if api_id > 0:
                api_to_kc[api_id] = str(kc_id)
                kc_to_api[str(kc_id)] = api_id
            else:
                # Placeholder entries added before raw JSON update (ID == 0)
                placeholder_keys[str(kc_id)] = str(kc_id)
                if '图鉴号' in ship and ship['图鉴号'] > 0:
                    placeholder_keys[f"{ship['图鉴号']:03d}"] = str(kc_id)
                    placeholder_keys[str(ship['图鉴号'])] = str(kc_id)

    # Map previous ship IDs to figure out remodel chains
    prev_ship_map = {}
    for api_id, s in json_ships.items():
        after_id = s.get('api_aftershipid')
        if after_id and int(after_id) > 0:
            prev_ship_map[int(after_id)] = api_id

    # 2. Assign kcwiki_ids for new player ships in JSON (api_sortno > 0)
    # Use iterative multi-pass resolution so predecessors are mapped before successors regardless of api_id order
    unmapped_ids = set(
        aid for aid, s in json_ships.items() if s.get('api_sortno', 0) > 0 and aid not in api_to_kc
    )

    while unmapped_ids:
        progress = False
        # Select ships ready to resolve (sortno <= 1000 or no predecessor or predecessor already mapped)
        ready_ids = []
        for aid in sorted(unmapped_ids, key=lambda x: (json_ships[x].get('api_sortno', 9999), x)):
            sortno = json_ships[aid].get('api_sortno', 0)
            prev_id = prev_ship_map.get(aid)
            if sortno <= 1000 or (not prev_id) or (prev_id in api_to_kc):
                ready_ids.append(aid)

        if not ready_ids:
            ready_ids = sorted(unmapped_ids)

        for api_id in ready_ids:
            if api_id not in unmapped_ids:
                continue
            unmapped_ids.remove(api_id)
            progress = True

            s = json_ships[api_id]
            sortno = s.get('api_sortno')
            prev_id = prev_ship_map.get(api_id)

            candidate_base = f"{sortno:03d}" if sortno < 1000 else str(sortno)

            # Check placeholder match (e.g. ID == 0 in Lua)
            if candidate_base in placeholder_keys:
                target_key = placeholder_keys[candidate_base]
                api_to_kc[api_id] = target_key
                kc_to_api[target_key] = api_id
                continue

            # Rule A: Independent official picture book number (sortno <= 1000)
            if sortno <= 1000:
                candidate = candidate_base
                while candidate in kc_to_api and kc_to_api[candidate] != api_id:
                    candidate = f"{candidate}_new"
                new_kc_id = candidate
            else:
                # Rule B: Remodel with internal sort offset (sortno > 1000)
                if prev_id and prev_id in api_to_kc:
                    prev_kc = api_to_kc[prev_id]
                    m = re.match(r'^(\d+)([a-z]*)$', prev_kc)
                    if m:
                        base_num = m.group(1)
                        last_suffix = m.group(2)
                        if not last_suffix:
                            new_suffix = 'a'
                        else:
                            new_suffix = chr(ord(last_suffix[-1]) + 1)

                        candidate = f"{base_num}{new_suffix}"
                        suffix_code = ord('a')
                        while candidate in kc_to_api and kc_to_api[candidate] != api_id:
                            candidate = f"{base_num}{chr(suffix_code)}"
                            suffix_code += 1
                        new_kc_id = candidate
                    else:
                        new_kc_id = str(sortno)
                else:
                    new_kc_id = str(sortno)

            api_to_kc[api_id] = new_kc_id
            kc_to_api[new_kc_id] = api_id

        if not progress:
            break

    return api_to_kc, kc_to_api, prev_ship_map


def merge_paper_strings(existing_paper, computed_paper):
    """Merge two '材料名x数量' strings, keeping the larger count per material.

    Origin Lua may carry stale/partial remodel requirements (e.g. missing newly
    added items like 海外舰最新技术, or main.js-derived values when main.js is
    absent), while computed_kaisou reflects the current raw API data. Merging
    ensures neither source loses information.
    """
    costs = dict(re.findall(r'(\S+)x(\d+)', computed_paper or ''))

    def update(match):
        name, count = match.groups()
        key = '高速建造材' if name == '高速建造资材' else name
        fresh = costs.pop(key, None)
        if fresh is not None and int(fresh) > int(count):
            return name + 'x' + fresh
        return match.group()

    # Keep manual notes, separators, aliases and unrecognized requirements.
    text = re.sub(r'(\S+)x(\d+)(?=\s|$)', update, existing_paper or '')
    extra = ' '.join(f'{name}x{count}' for name, count in costs.items())
    return text + (' ' if text and extra else '') + extra


def update_and_merge(
    lua_data,
    json_ships,
    api_to_kc,
    kc_to_api,
    prev_ship_map,
    api_data=None,
    observed_stats=None,
    computed_kaisou=None,
    remodel_facts=None,
):
    """Merge JSON data into existing/new Lua ship structures."""
    result = {}
    observed_stats = observed_stats or {}
    if computed_kaisou is None:
        computed_kaisou = {}

    # Process all player ships in JSON or existing in Lua
    all_kc_ids = sorted(set(lua_data).union(api_to_kc.values()), key=natural_kc_sort_key)

    for kc_id in all_kc_ids:
        existing = lua_data.get(kc_id, {})
        api_id = kc_to_api.get(kc_id) or existing.get('ID')
        json_s = json_ships.get(api_id, {}) if api_id else {}
        observations = observed_stats.get(api_id, {})

        ship = dict(existing)

        # 1. ID
        ship['ID'] = api_id if api_id is not None else existing.get('ID', 0)

        # 2. 图鉴号
        ship['图鉴号'] = json_s.get('api_sortno', existing.get('图鉴号', 0))

        # 3. 日文名
        ship['日文名'] = existing.get('日文名') or json_s.get('api_name', '')

        # 4. 假名
        # A renamed ship can still have its original name in api_yomi.
        root = lua_data.get(existing.get('改造', {}).get('系列'), {})
        original_name = root.get('日文名')
        renamed = original_name and not ship['日文名'].startswith(original_name)
        yomi = json_s.get('api_yomi', '')
        if renamed and VERIFIED_RENAMED_READINGS.get(ship['日文名']) != yomi:
            yomi = ''
        ship['假名'] = existing.get('假名') or yomi

        # Translation is an editorial field, absent from the game data.
        ship['中文名'] = existing.get('中文名', '')

        # 6. 舰种
        ship['舰种'] = existing.get('舰种') or json_s.get('api_stype', 0)

        # 7. 级别 [class_name, class_num, optional_display_type]
        # Keep the ship's own display label verbatim; never infer or inherit it.
        ship['级别'] = list(existing.get('级别') or ['', 0])

        # 8. 数据
        ex_data = existing.get('数据', {})

        def resolve_stat_pair(stat_name, raw_key, min_key, max_key):
            old = ex_data.get(stat_name, [])
            if not isinstance(old, list):
                return old
            pair = old[:] + [-1] * (2 - len(old))
            values = json_s.get(raw_key)
            if not isinstance(values, list):
                values = [values]
            for idx, key in enumerate((min_key, max_key)):
                raw_value = values[idx] if idx < len(values) else None
                observed = observations.get(key)
                if type(raw_value) in (int, float) and raw_value >= 0:
                    pair[idx] = raw_value
                elif type(observed) is int and observed >= 0:
                    # Include measured zeroes. A missing bound never erases a manual value.
                    if idx == 0 and max_key not in observations:
                        continue
                    if type(pair[idx]) is int or pair[idx] is None:
                        pair[idx] = observed
            return pair

        taik = resolve_stat_pair('耐久', 'api_taik', 'hp', 'hp_max')
        houg = resolve_stat_pair('火力', 'api_houg', 'fire', 'fire_max')
        raig = resolve_stat_pair('雷装', 'api_raig', 'torpedo', 'torpedo_max')
        tyku = resolve_stat_pair('对空', 'api_tyku', 'aa', 'aa_max')
        souk = resolve_stat_pair('装甲', 'api_souk', 'armor', 'armor_max')
        tais = resolve_stat_pair('对潜', 'api_tais', 'asw', 'asw_max')
        kaih = resolve_stat_pair('回避', 'api_kaih', 'evasion', 'evasion_max')
        saku = resolve_stat_pair('索敌', 'api_saku', 'los', 'los_max')
        luck = resolve_stat_pair('运', 'api_luck', 'luck', 'luck_max')

        ship['数据'] = {
            **ex_data,
            '耐久': taik,
            '火力': houg,
            '雷装': raig,
            '对空': tyku,
            '装甲': souk,
            '对潜': tais,
            '回避': kaih,
            '索敌': saku,
            '运': luck,
            '速力': json_s.get('api_soku', ex_data.get('速力', 5)),
            '射程': json_s.get('api_leng', ex_data.get('射程', 0)),
            '稀有': json_s.get('api_backs', ex_data.get('稀有', 1)),
        }

        # 9. 装备
        ex_eq = existing.get('装备', {})
        slot_num = json_s.get('api_slot_num', ex_eq.get('格数', 0))
        raw_maxeq = json_s.get('api_maxeq', ex_eq.get('搭载', []))
        ex_maxeq = ex_eq.get('搭载', [])

        can_air = check_ship_can_equip_aircraft(api_data, api_id) if (api_data and api_id) else True

        if 'api_maxeq' in json_s and isinstance(raw_maxeq, list) and len(raw_maxeq) >= slot_num:
            raw_maxeq = raw_maxeq[:slot_num]
            maxeq = []
            for idx, val in enumerate(raw_maxeq):
                if val > 0:
                    maxeq.append(val)
                elif idx < len(ex_maxeq) and ex_maxeq[idx] in (-1, 0):
                    # The master data uses zero for both conventions.
                    maxeq.append(ex_maxeq[idx])
                else:
                    maxeq.append(0 if can_air else -1)
        else:
            maxeq = ex_maxeq

        init_eq = ex_eq.get('初期装备', [-1] * slot_num)
        if slot_num != ex_eq.get('格数', slot_num) and isinstance(init_eq, list):
            # Only discard empty trailing placeholders, never a real item or its stars.
            if any(v != -1 for v in init_eq[slot_num:]) or len(maxeq) != slot_num:
                slot_num, maxeq = ex_eq['格数'], ex_maxeq
            else:
                init_eq = init_eq[:slot_num] + [-1] * (slot_num - len(init_eq))
        ship['装备'] = {**ex_eq, '格数': slot_num, '搭载': maxeq, '初期装备': init_eq}

        # 10. 消耗
        ex_cost = existing.get('消耗', {})
        ship['消耗'] = {
            **ex_cost,
            '燃料': json_s.get('api_fuel_max', ex_cost.get('燃料', 0)),
            '弹药': json_s.get('api_bull_max', ex_cost.get('弹药', 0)),
        }

        # 11. 获得
        ex_get = existing.get('获得', {})
        buildtime = json_s.get('api_buildtime', ex_get.get('时间', 0))
        is_remodel = 1 if (prev_ship_map.get(api_id) or ex_get.get('改造') == 1) else 0

        # Calculate 建造 (Constructible)
        if '建造' in ex_get:
            calc_build = ex_get['建造']
        elif is_remodel == 1:
            calc_build = -1
        else:
            calc_build = -1

        ship['获得'] = {
            **ex_get,
            '掉落': ex_get.get('掉落', -1),
            '改造': ex_get.get('改造', is_remodel),
            '建造': calc_build,
            '时间': buildtime,
        }

        # 12. 改修 (powup)
        ex_powup = existing.get('改修', {})
        # Missing raw fields must preserve manually supplied ship yields.
        powup = json_s.get('api_powup', [])
        ship['改修'] = {
            **ex_powup,
            '火力': powup[0] if len(powup) > 0 else ex_powup.get('火力', 0),
            '雷装': powup[1] if len(powup) > 1 else ex_powup.get('雷装', 0),
            '对空': powup[2] if len(powup) > 2 else ex_powup.get('对空', 0),
            '装甲': powup[3] if len(powup) > 3 else ex_powup.get('装甲', 0),
        }

        # 13. 解体 (broken)
        ex_broken = existing.get('解体', {})
        broken = json_s.get('api_broken', [])
        ship['解体'] = {
            **ex_broken,
            '燃料': broken[0] if len(broken) > 0 else ex_broken.get('燃料', 0),
            '弹药': broken[1] if len(broken) > 1 else ex_broken.get('弹药', 0),
            '钢材': broken[2] if len(broken) > 2 else ex_broken.get('钢材', 0),
            '铝': broken[3] if len(broken) > 3 else ex_broken.get('铝', 0),
        }

        # 14. 改造 (remodel)
        ex_rem = existing.get('改造', {})
        after_ship_id = json_s.get('api_aftershipid')
        after_kc_id = ex_rem.get('改造后', -1)
        if after_ship_id and int(after_ship_id) > 0:
            after_kc_id = api_to_kc.get(int(after_ship_id), after_kc_id)
        elif after_ship_id in (0, '0') and str(after_kc_id) in kc_to_api:
            if kc_to_api[str(after_kc_id)] in json_ships:
                after_kc_id = -1

        prev_ship_id = prev_ship_map.get(api_id)
        prev_kc_id = api_to_kc.get(prev_ship_id) if prev_ship_id else -1

        # Series
        series = ex_rem.get('系列')
        if not series:
            m = re.match(r'^(\d+)', str(kc_id))
            series = m.group(1) if m else str(kc_id)

        rem_dict = {
            **ex_rem,
            '等级': json_s.get('api_afterlv', ex_rem.get('等级', 0)),
            '弹药': json_s.get('api_afterbull', ex_rem.get('弹药', 0)),
            '钢材': json_s.get('api_afterfuel', ex_rem.get('钢材', 0)),
        }

        # 图纸: merge preserved origin value with freshly computed kaisou requirements
        # (union of materials, keeping the larger count) so new items like
        # 海外舰最新技术 are not lost behind stale origin values.
        paper_val = ex_rem.get('图纸', '')
        if computed_kaisou and api_id in computed_kaisou:
            paper_val = merge_paper_strings(paper_val, computed_kaisou[api_id])
            if remodel_facts is not None:
                from .kcwiki_corrections import correct_materials

                paper_val = correct_materials(paper_val, computed_kaisou[api_id])

        if paper_val:
            rem_dict['图纸'] = paper_val

        rem_dict['改造前'] = ex_rem.get('改造前', prev_kc_id if prev_kc_id != -1 else -1)
        rem_dict['改造后'] = after_kc_id if after_kc_id != -1 else -1
        rem_dict['系列'] = series

        ship['改造'] = rem_dict

        # 15-18. Metadata fields
        ship['画师'] = existing.get('画师', '')
        ship['声优'] = existing.get('声优', '')
        ship['日文WIKI'] = existing.get('日文WIKI', '')
        ship['英文WIKI'] = existing.get('英文WIKI', '')

        result[kc_id] = ship

    if remodel_facts is not None:
        from .kcwiki_corrections import correct_ships

        correct_ships(lua_data, result, json_ships, remodel_facts)

    # Multi-pass metadata inheritance for new remodels (inheriting 级别, 画师, 声优, 改造.系列, Wiki, and Simplified Chinese names)
    for pass_num in range(5):
        for kc_id, ship in result.items():
            # Use the original name while waiting for an editorial translation.
            cn_name = ship.get('中文名', '')
            jp_name = ship.get('日文名', '')
            if not cn_name:
                ship['中文名'] = jp_name

            # 3. Inherit from predecessor ship
            prev_kc_id = ship.get('改造', {}).get('改造前')
            if prev_kc_id and str(prev_kc_id) != "-1" and str(prev_kc_id) in result:
                prev_s = result[str(prev_kc_id)]

                # Only class name/rank may be inherited. Preserve this ship's
                # third item (and any later manual fields), including its absence.
                level = ship['级别']
                prev_level = prev_s.get('级别')
                if (not level[:2] or level[:2] == ['', 0]) and prev_level and prev_level[:2] != ['', 0]:
                    ship['级别'] = list(prev_level[:2]) + level[2:]

                # Only carry credits between forms of the same named ship.
                same_name = prev_s.get('日文名') and jp_name.startswith(prev_s['日文名'])
                if same_name and not ship.get('画师') and prev_s.get('画师'):
                    ship['画师'] = prev_s['画师']

                # Inherit CV (声优)
                if same_name and not ship.get('声优') and prev_s.get('声优'):
                    ship['声优'] = prev_s['声优']

                # Inherit series (改造.系列)
                if not lua_data.get(kc_id, {}).get('改造', {}).get('系列') and prev_s.get('改造', {}).get(
                    '系列'
                ):
                    ship['改造']['系列'] = prev_s['改造']['系列']

                # Inherit Wiki
                if not ship.get('英文WIKI') and prev_s.get('英文WIKI'):
                    ship['英文WIKI'] = prev_s['英文WIKI']

    return result


def serialize_lua_value(val, indent=0):
    """Serialize Python values to Lua table syntax matching kanmusu_data.lua style."""
    tabs = '\t' * indent
    if val is None:
        return 'nil'
    elif isinstance(val, bool):
        return 'true' if val else 'false'
    elif isinstance(val, (int, float)):
        return str(val)
    elif isinstance(val, str):
        # Escape quotes/newlines if necessary
        escaped = val.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
        return f'"{escaped}"'
    elif isinstance(val, list):
        if len(val) == 0:
            return '{}'
        # Check if list elements are simple scalars
        is_simple = all(isinstance(x, (int, float, str, bool)) for x in val)
        if is_simple and len(val) <= 4:
            # Inline formatting for short scalar lists like [80, 94] or [3, 3, 3, 3]
            items = []
            for item in val:
                if isinstance(item, str):
                    items.append(f'"{item}"')
                else:
                    items.append(str(item))
            return '{\n' + f'{tabs}\t' + f',\n{tabs}\t'.join(items) + f'\n{tabs}' + '}'
        else:
            lines = ['{\n']
            for i, item in enumerate(val):
                comma = ',' if i < len(val) - 1 else ''
                if isinstance(item, dict):
                    # Initial equipment star dict like { ['id'] = 25, ['star'] = 3 }
                    dict_items = []
                    for k, v in item.items():
                        v_str = f'"{v}"' if isinstance(v, str) else str(v)
                        dict_items.append(f"['{k}'] = {v_str}")
                    lines.append(
                        f"{tabs}\t{{\n{tabs}\t\t"
                        + f",\n{tabs}\t\t".join(dict_items)
                        + f"\n{tabs}\t}}{comma}\n"
                    )
                else:
                    v_str = serialize_lua_value(item, indent + 1)
                    lines.append(f"{tabs}\t{v_str}{comma}\n")
            lines.append(f"{tabs}}}")
            return "".join(lines)
    elif isinstance(val, dict):
        if len(val) == 0:
            return '{}'
        lines = ['{\n']
        keys = list(val.keys())
        for i, k in enumerate(keys):
            v = val[k]
            comma = ',' if i < len(keys) - 1 else ''
            key_str = f'["{k}"]' if isinstance(k, str) else f'[{k}]'
            v_str = serialize_lua_value(v, indent + 1)
            lines.append(f'{tabs}\t{key_str} = {v_str}{comma}\n')
        lines.append(f'{tabs}}}')
        return "".join(lines)
    return str(val)
