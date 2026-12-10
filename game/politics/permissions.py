"""Economic action permissions (design v4.3 8.3.15): one canonical check for player, AI and UI commands.

The 16 x 5 matrix in data/politics/economic_permissions.json says, for each B01 economic system, how far
the state may act on the private economy: direct / induce / conditional / restricted.

M4-2 rule (user decision, option 가): only 'restricted' refuses. 'induce' and 'conditional' pass and are
reported as conditional until their detailed conditions exist. A country whose B01 is unset (the 1957,
2035 and M1 scenarios) is not checked, so those scenarios behave exactly as before.

Ownership decides which permission applies: a building owned by the acting country is a public asset
(public_investment, always direct); a building owned by pops, corporations or another country is private
from the acting state's point of view.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

from game.core.constants import LAW_SLOT_ECONOMIC_SYSTEM, LAW_VALUE_UNSET, OWNER_COUNTRY, decode_owner_entity_id
from game.politics.registry import DATA_DIR, PoliticsRegistryError, registry

DIRECT, INDUCE, CONDITIONAL, RESTRICTED = "direct", "induce", "conditional", "restricted"
LEVELS = (DIRECT, INDUCE, CONDITIONAL, RESTRICTED)
PERMISSION_COUNT = 16

PERM_NEW_CONSTRUCTION = "perm.new_construction"
PERM_PRIVATE_INVESTMENT_FUNDS = "perm.private_investment_funds"
PERM_PUBLIC_INVESTMENT = "perm.public_investment"
PERM_PRIVATE_PRODUCTION_METHOD = "perm.private_production_method"
PERM_PRODUCTION_TARGETS = "perm.production_targets"
PERM_IMPORT_EXPORT = "perm.import_export_decisions"


@dataclass(frozen=True, slots=True)
class Decision:
    permission: str
    level: str

    @property
    def allowed(self) -> bool:
        return self.level != RESTRICTED

    @property
    def reason(self) -> str:
        """Rejection code shown in command logs, e.g. PERMISSION_RESTRICTED:perm.production_targets."""
        return f"PERMISSION_RESTRICTED:{self.permission}"


@lru_cache(maxsize=1)
def matrix() -> dict[str, tuple[str, ...]]:
    doc = json.loads((DATA_DIR / "economic_permissions.json").read_text(encoding="utf-8"))
    b01 = registry().category(LAW_SLOT_ECONOMIC_SYSTEM)
    cols = [registry().option(o) for o in doc["columns"]]
    errors = []
    if [o.slot for o in cols] != [b01.slot] * len(b01.options) or sorted(o.value for o in cols) != sorted(o.value for o in b01.options):
        errors.append("columns must be the B01 options")
    out: dict[str, tuple[str, ...]] = {}
    for p in doc["permissions"]:
        levels = tuple(p["by_b01"])
        if len(levels) != len(cols) or any(lv not in LEVELS for lv in levels) or p["id"] in out:
            errors.append(f"bad permission row {p.get('id')}")
            continue
        # store by B01 value so the lookup never depends on column order
        by_value = [""] * (max(o.value for o in cols) + 1)
        for opt, lv in zip(cols, levels):
            by_value[opt.value] = lv
        out[str(p["id"])] = tuple(by_value)
    if len(out) != PERMISSION_COUNT:
        errors.append(f"{len(out)} permissions, contract says {PERMISSION_COUNT}")
    if errors:
        raise PoliticsRegistryError("economic_permissions.json: " + "; ".join(errors))
    return out


def decide(state, country_idx: int, permission: str) -> Decision | None:
    """None = not checked (B01 unset); otherwise the static legal level for this country."""
    b01 = int(state.country_laws[country_idx, LAW_SLOT_ECONOMIC_SYSTEM]) if state.country_laws.shape[1] > LAW_SLOT_ECONOMIC_SYSTEM else LAW_VALUE_UNSET
    if b01 == LAW_VALUE_UNSET:
        return None
    return Decision(permission, matrix()[permission][b01])


def is_public_asset(state, country_idx: int, bldg_idx: int) -> bool:
    etype, eidx = decode_owner_entity_id(int(state.bldg_owner_entity_id[bldg_idx]))
    return etype == OWNER_COUNTRY and eidx == country_idx


def building_action(state, country_idx: int, bldg_idx: int, private_permission: str) -> Decision | None:
    """Permission for a state command on one building: public assets are always direct."""
    if is_public_asset(state, country_idx, bldg_idx):
        return decide(state, country_idx, PERM_PUBLIC_INVESTMENT)
    return decide(state, country_idx, private_permission)
