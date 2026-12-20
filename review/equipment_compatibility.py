"""Normal-slot and land-base permissions from the game client and master data.

Ship/slot-specific exclusions and extra-slot permissions are separate from the
ship-level applicability list produced here.
"""

from collections import defaultdict


# main.js SlotitemMstModel.equipTypeSp and SlotUtil.isEquipAbleSlot.
# Keep raw api_type unchanged: these are permission-query types only.
NORMAL_SLOT_EQUIP_TYPE_OVERRIDES = {
    128: 38,
    281: 38,
    465: 38,
    142: 93,
    460: 93,
    151: 94,
    561: 91,
    467: 95,
}

# main.js AirUnitUtil.getEquipTypes: union of its five selection categories.
LAND_BASE_EQUIP_TYPES = frozenset(
    {
        6,
        7,
        8,
        9,
        10,
        11,
        25,
        26,
        41,
        45,
        47,
        48,
        49,
        53,
        56,
        57,
        58,
        59,
        91,
        94,
    }
)


class EquipmentFitDataError(ValueError):
    """Master data is incomplete or cannot be interpreted reliably."""


def normal_slot_equip_type(slotitem):
    api_type = slotitem.get('api_type')
    if not isinstance(api_type, list) or len(api_type) < 3:
        raise EquipmentFitDataError('装备缺少有效的 api_type')
    return NORMAL_SLOT_EQUIP_TYPE_OVERRIDES.get(slotitem['api_id'], api_type[2])


def _type_map(value, context):
    if not isinstance(value, dict):
        raise EquipmentFitDataError(f'{context} 缺少有效的 api_equip_type')
    try:
        return {int(key): rule for key, rule in value.items()}
    except (TypeError, ValueError) as exc:
        raise EquipmentFitDataError(f'{context} 的装备类型键无效') from exc


class EquipmentFitResolver:
    """Resolve per-ship permissions before summarizing them as ship types.

    EquipModelHolder.get uses a ship record as a complete replacement for its
    stype record. Missing keys in that replacement deny permission; null values
    allow the whole type and lists allow only their equipment IDs.
    """

    def __init__(self, api_data):
        for key in ('api_mst_ship', 'api_mst_stype', 'api_mst_equip_ship'):
            if key not in api_data:
                raise EquipmentFitDataError(f'缺少 {key}')
        if not api_data['api_mst_ship'] or not api_data['api_mst_stype']:
            raise EquipmentFitDataError('舰娘或舰种主数据为空')
        overrides = api_data['api_mst_equip_ship']
        if not isinstance(overrides, dict):
            raise EquipmentFitDataError('api_mst_equip_ship 必须是逐舰装备表')

        self.ships = {
            ship['api_id']: ship for ship in api_data['api_mst_ship'] if ship.get('api_sortno', 0) > 0
        }
        if not self.ships:
            raise EquipmentFitDataError('主数据中没有玩家舰娘')
        self.stype_rules = {
            stype['api_id']: _type_map(stype.get('api_equip_type'), f"舰种 {stype['api_id']}")
            for stype in api_data['api_mst_stype']
        }
        override_rules = {}
        for ship_id, record in overrides.items():
            rules = _type_map(record.get('api_equip_type'), f'舰娘 {ship_id}')
            if any(rule is not None and not isinstance(rule, list) for rule in rules.values()):
                raise EquipmentFitDataError(f'舰娘 {ship_id} 的装备许可格式无效')
            override_rules[int(ship_id)] = rules

        self.ships_by_stype = defaultdict(list)
        self.ship_rules = {}
        for ship_id, ship in sorted(self.ships.items()):
            stype_id = ship.get('api_stype')
            if stype_id not in self.stype_rules:
                raise EquipmentFitDataError(f'舰娘 {ship_id} 的舰种主数据缺失')
            self.ships_by_stype[stype_id].append(ship_id)
            if ship_id in override_rules:
                self.ship_rules[ship_id] = override_rules[ship_id]
            else:
                self.ship_rules[ship_id] = {
                    type_id: None for type_id, allowed in self.stype_rules[stype_id].items() if allowed == 1
                }

    def allowed_ship_ids(self, slotitem):
        type_id = normal_slot_equip_type(slotitem)
        equip_id = slotitem['api_id']
        return {
            ship_id
            for ship_id, rules in self.ship_rules.items()
            if type_id in rules and (rules[type_id] is None or equip_id in rules[type_id])
        }

    def extra_slot_levels(self, api):
        """Return {ship ID: {equipment ID: minimum stars}} for reinforcement slots.

        SlotUtil.isEquipAbleSlot checks the ship's type set, not the normal
        per-item whitelist. getExSlotEquipTypes removes per-ship exceptions
        from the generic list. Explicit equipment grants remain independent.
        """
        generic = api.get('api_mst_equip_exslot')
        limits = api.get('api_mst_equip_limit_exslot')
        grants = api.get('api_mst_equip_exslot_ship')
        items = api.get('api_mst_slotitem')
        if not (
            isinstance(generic, list) and isinstance(limits, dict) and isinstance(grants, dict) and items
        ):
            raise EquipmentFitDataError('补强增设主数据不完整')
        by_type = defaultdict(list)
        for item in items:
            if item.get('api_sortno', 0) > 0:
                by_type[normal_slot_equip_type(item)].append(item['api_id'])
        result = {}
        for sid, ship in self.ships.items():
            types = self.ship_rules[sid]
            free = set(generic).difference(limits.get(str(sid), ()))
            allowed = result[sid] = {}
            for kind in types:
                for eid in by_type[kind]:
                    if kind in free:
                        allowed[eid] = 0
                        continue
                    rule = grants.get(str(eid))
                    if not rule:
                        continue
                    stypes = rule.get('api_stypes') or {}
                    if (
                        str(sid) in (rule.get('api_ship_ids') or {})
                        or str(ship.get('api_ctype')) in (rule.get('api_ctypes') or {})
                        or str(ship['api_stype']) in stypes
                        or '99' in stypes
                    ):
                        level = rule.get('api_req_level')
                        if type(level) is not int or not 0 <= level <= 10:
                            raise EquipmentFitDataError(f'增设装备 {eid} 的改修等级无效')
                        allowed[eid] = level
        return result

    def summarize(self, slotitem, stype_names, ship_name):
        """Return types only when the base type and every current member allow it."""
        type_id = normal_slot_equip_type(slotitem)
        allowed = self.allowed_ship_ids(slotitem)
        covered = set()
        result = []
        for stype_id, members in sorted(self.ships_by_stype.items()):
            name = stype_names.get(stype_id)
            if (
                name
                and self.stype_rules[stype_id].get(type_id) == 1
                and all(ship_id in allowed for ship_id in members)
            ):
                if name not in result:
                    result.append(name)
                covered.update(members)
        for ship_id in sorted(allowed - covered):
            name = ship_name(ship_id, self.ships[ship_id])
            if name not in result:
                result.append(name)
        if type_id in LAND_BASE_EQUIP_TYPES:
            result.append('基地航空队')
        return result
