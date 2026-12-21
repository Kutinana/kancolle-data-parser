import copy

RANGE_MAP = {1: "短", 2: "中", 3: "长", 4: "超长", 5: "超超长"}
STAT_FIELDS = (
    ("api_houg", "火力"),
    ("api_raig", "雷装"),
    ("api_baku", "爆装"),
    ("api_tyku", "对空"),
    ("api_souk", "装甲"),
    ("api_tais", "对潜"),
    ("api_houm", "命中"),
    ("api_raim", "雷击命中"),
    ("api_saku", "索敌"),
    ("api_houk", "回避"),
)


def make_new_entry(item):
    """Convert one raw enemy equipment record to the established Lua schema."""
    entry = {
        "日文名": item.get("api_name", ""),
        "中文名": "",
        "类型": item.get("api_type", [0, 0, 0, 0, 0]),
        "稀有度": item.get("api_rare", 0),
    }
    for api_field, lua_field in STAT_FIELDS:
        value = item.get(api_field, 0)
        if value:
            entry[lua_field] = value
    range_name = RANGE_MAP.get(item.get("api_leng", 0))
    if range_name:
        entry["射程"] = range_name
    return entry


def merge_incrementally(origin, raw_enemy):
    """The wiki references both old xxx IDs and current 1xxx IDs."""
    merged = copy.deepcopy(origin)
    for equip_id, item in raw_enemy.items():
        key = equip_id
        if key not in origin and 1500 <= int(key) < 2000:
            legacy = str(int(key) - 1000)
            if legacy in origin:
                # A conflicting historical ID needs manual review.
                if origin[legacy].get("日文名", "").strip() != item.get("api_name", "").strip():
                    continue
                key = legacy
        if key not in merged:
            merged[key] = make_new_entry(item)
        elif item.get("api_name") and merged[key].get("日文名", "").strip() == item["api_name"].strip():
            for api_field, lua_field in STAT_FIELDS:
                if item.get(api_field) and type(merged[key].get(lua_field, 0)) is int:
                    merged[key][lua_field] = item[api_field]
            if str(item.get("api_id")) == equip_id:
                # Numeric enemy rarity is direct metadata. A zero combat
                # stat, in contrast, is not evidence that a known bonus vanished.
                rare = item.get('api_rare')
                if (type(rare) is int and 0 <= rare <= 7
                        and type(merged[key].get('稀有度')) is int
                        and (rare or (key == equip_id and merged[key].get('类型') == item.get('api_type')
                                     and len(item.get('api_type', [])) == 5))):
                    merged[key]["稀有度"] = item["api_rare"]
                if len(item.get("api_type", [])) == 5 and isinstance(merged[key].get("类型"), list):
                    merged[key]["类型"] = item["api_type"]
                if item.get("api_leng", 0) > 0 and item["api_leng"] in RANGE_MAP:
                    if merged[key].get("射程") in RANGE_MAP.values():
                        merged[key]["射程"] = RANGE_MAP[item["api_leng"]]
    return merged


def serialize_value(value, indent=0):
    tabs = "\t" * indent
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "nil"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        if not value:
            return "{}"
        lines = ["{\n"]
        for index, item in enumerate(value):
            comma = "," if index < len(value) - 1 else ""
            lines.append(f"{tabs}\t{serialize_value(item, indent + 1)}{comma}\n")
        return "".join(lines) + f"{tabs}}}"
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = ["{\n"]
        for index, (key, item) in enumerate(value.items()):
            comma = "," if index < len(value) - 1 else ""
            key_text = f'["{key}"]' if isinstance(key, str) else f"[{key}]"
            lines.append(f"{tabs}\t{key_text} = {serialize_value(item, indent + 1)}{comma}\n")
        return "".join(lines) + f"{tabs}}}"
    raise TypeError(f"Unsupported Lua value: {type(value).__name__}")
