import copy

SPEED_MAP = {0: "陆上单位", 5: "低速", 10: "高速", 15: "高速+"}
STYPE_CATEGORY = {
    1: "海防舰",
    2: "驱逐舰",
    3: "轻巡洋舰",
    4: "重雷装巡洋舰",
    5: "重巡洋舰",
    6: "航空巡洋舰",
    7: "轻型航母",
    8: "战列巡洋舰",
    9: "战列舰",
    10: "航空战列舰",
    11: "正规空母",
    12: "超弩级战列舰",
    13: "潜艇",
    14: "航空潜艇",
    15: "补给舰",
    16: "水上机母舰",
    17: "登陆突击舰",
    18: "装甲航母",
    19: "维修舰",
    20: "潜艇补给舰",
    21: "练习巡洋舰",
    22: "舰队油船",
}


def make_placeholder(raw_ship):
    """Create a safe, explicitly incomplete record for a future new abyss ship."""
    slot_count = raw_ship.get("api_slot_num", 0)
    return {
        "日文名": raw_ship.get("api_name", ""),
        "中文名": "",
        "kcwiki分类": STYPE_CATEGORY.get(raw_ship.get("api_stype"), ""),
        "属性": {
            "耐久": 0,
            "装甲": 0,
            "火力": 0,
            "雷装": 0,
            "对潜": 0,
            "对空": 0,
            "回避": 0,
            "索敌": 0,
            "运": 0,
            "速力": SPEED_MAP.get(raw_ship.get("api_soku"), ""),
            "射程": "",
        },
        "装备": {
            "格数": slot_count,
            "搭载": [0] * slot_count,
            "装备": [-1] * slot_count,
        },
    }


def merge_incrementally(origin, raw_ships):
    """Correct exact-ID master speed and extend only empty loadouts."""
    merged = copy.deepcopy(origin)
    for ship_id, raw_ship in raw_ships.items():
        if ship_id not in merged:
            merged[ship_id] = make_placeholder(raw_ship)
            continue
        entry = merged[ship_id]
        stats = entry.get("属性", {})
        speed = SPEED_MAP.get(raw_ship.get("api_soku"))
        same = (
            str(raw_ship.get("api_id")) == ship_id
            and raw_ship.get("api_name")
            and entry.get("日文名", "").strip() == raw_ship["api_name"].strip()
        )
        if speed and (
            stats.get("速力") in (None, "", "未知", "?") or (same and stats.get("速力") in SPEED_MAP.values())
        ):
            stats["速力"] = speed
        # Some enemies actually carry more equipment than api_slot_num.
        # Only extend entirely empty placeholders and never shrink a loadout.
        slots = entry.get("装备", {})
        old_count, count = slots.get("格数"), raw_ship.get("api_slot_num")
        if (
            isinstance(old_count, int)
            and isinstance(count, int)
            and count > old_count >= 0
            and slots.get("搭载") == [0] * old_count
            and slots.get("装备") == [-1] * old_count
        ):
            slots.update({"格数": count, "搭载": [0] * count, "装备": [-1] * count})
    return merged


def serialize_value(value, indent=0):
    tabs = "\t" * indent
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "nil"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        if not value:
            return "{}"
        values = value.items() if isinstance(value, dict) else enumerate(value, 1)
        values = list(values)
        lines = ["{\n"]
        for index, (key, item) in enumerate(values):
            comma = "," if index < len(values) - 1 else ""
            key_text = (
                f'["{key}"] = '
                if isinstance(value, dict) and isinstance(key, str)
                else (f"[{key}] = " if isinstance(value, dict) else "")
            )
            lines.append(f"{tabs}\t{key_text}{serialize_value(item, indent + 1)}{comma}\n")
        return "".join(lines) + f"{tabs}}}"
    raise TypeError(f"Unsupported Lua value: {type(value).__name__}")
