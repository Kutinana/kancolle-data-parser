#!/usr/bin/env python3
"""Incrementally build ``kanmusu_series_data.lua`` from remodel chains.

The game raw data does not contain a ship-series table.  A series is derived
from ``api_mst_ship.api_aftershipid``: each directed remodel chain becomes one
series, with the Kcwiki IDs supplied by the normal ship-data mapping.

``kanmusu_series_data_origin.lua`` remains authoritative.  In particular,
manual/special entries (such as unknown IDs) and all existing symbols are
preserved. Extend a chain only after confirming its exact prefix and terminal
marker, including the return edge of reversible remodels.
"""

import copy


def derive_series(raw_ships, api_to_kc):
    """Return root Kcwiki ID -> remodel series derived from raw data.

    A few late remodels can be switched back and forth in-game. Raw data
    represents this as a directed cycle (normally ``A -> B -> A``). The Lua
    convention repeats the destination and marks the cycle edges with ``=>``.
    """
    next_ship = {}
    for ship_id, ship in raw_ships.items():
        try:
            after_id = int(ship.get("api_aftershipid") or 0)
        except (TypeError, ValueError):
            continue
        if ship_id in api_to_kc and after_id in api_to_kc:
            next_ship[ship_id] = after_id

    predecessors = set(next_ship.values())
    series = {}
    processed = set()
    roots = sorted(set(next_ship) - predecessors)
    # Defensive fallback for a possible component consisting solely of a cycle.
    roots.extend(ship_id for ship_id in sorted(next_ship) if ship_id not in roots)

    for root in roots:
        if root in processed:
            continue
        ship_id = root
        chain, markers, visited = [], [], {}
        while ship_id:
            if ship_id in visited:
                break
            visited[ship_id] = len(chain)
            processed.add(ship_id)
            chain.append(api_to_kc[ship_id])
            after_id = next_ship.get(ship_id, 0)
            if not after_id:
                markers.append("end")
                break
            if after_id in visited:
                cycle_start = visited[after_id]
                markers[cycle_start:] = ["\u21d2"] * (len(markers) - cycle_start)
                chain.append(api_to_kc[after_id])
                markers.extend(("\u21d2", "end"))
                break
            markers.append("\u2192")
            ship_id = after_id
        if len(chain) > 1:
            series[chain[0]] = {
                "\u7f16\u53f7": chain,
                "\u7b26\u53f7": markers,
            }
    return series


def merge_incrementally(origin, derived):
    """Keep origin values first and append a newly discovered chain suffix.

    Existing manual series data is authoritative. When raw data confirms that
    its IDs are an exact prefix of a longer chain, only the missing tail is
    appended; otherwise the origin entry remains untouched.
    """
    merged = copy.deepcopy(origin)
    id_key = "\u7f16\u53f7"
    marker_key = "\u7b26\u53f7"

    for root, derived_series in derived.items():
        existing = merged.get(root)
        if existing is None:
            merged[root] = derived_series
            continue
        if not isinstance(existing, dict):
            continue

        existing_ids = existing.get(id_key)
        existing_markers = existing.get(marker_key)
        derived_ids = derived_series.get(id_key, [])
        derived_markers = derived_series.get(marker_key, [])
        prefix_length = len(existing_ids) if isinstance(existing_ids, list) else 0

        if (
            prefix_length > 0
            and prefix_length < len(derived_ids)
            and existing_ids == derived_ids[:prefix_length]
            and isinstance(existing_markers, list)
            and len(existing_markers) == prefix_length
            and existing_markers[-1] == "end"
            and len(derived_markers) == len(derived_ids)
        ):
            # Replace only the old terminal marker with the raw continuation.
            existing[id_key] = existing_ids + derived_ids[prefix_length:]
            existing[marker_key] = existing_markers[:-1] + derived_markers[prefix_length - 1 :]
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
        items = list(value.items())
        lines = ["{\n"]
        for index, (key, item) in enumerate(items):
            comma = "," if index < len(items) - 1 else ""
            lines.append(f'{tabs}\t["{key}"] = {serialize_value(item, indent + 1)}{comma}\n')
        return "".join(lines) + f"{tabs}}}"
    raise TypeError(f"Unsupported Lua value: {type(value).__name__}")
