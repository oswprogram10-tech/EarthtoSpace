"""Read-only comparison against the shipped 1836 scenario and display layer."""
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from game.core.engine import SimulationCore
from game.geo.schema import load_geo
from game.geo.state_bindings import load_year_bindings
from game.geo.world1836 import load_world_layer
from game.geo.world_display import layer_for_year, load_world_display


def read(name):
    with (HERE / name).open(encoding="utf8") as stream:
        return list(csv.DictReader(stream))


def verify():
    geo, grid = load_geo(ROOT / "assets/maps/earth", check_pixels=True)
    layer = load_world_layer(geo, grid)
    display = load_world_display(layer, 1836)
    view = layer_for_year(layer, display, geo)
    state = SimulationCore.load_scenario(str(ROOT / "data/scenario_1836.json")).state
    codes = {c: int(state.region_uid[i]) for c, i in state.region_code_to_idx.items()}
    bindings = load_year_bindings(view, display, 1836, game_codes=codes,
                                 reserved_uids=set(codes.values()))
    active = {int(u) for u, r in zip(state.province_uid, state.province_region_id) if r >= 0}
    rows = read("pieces.csv")
    pop = read("population.csv")
    assert len(rows) == 332 and len(pop) == 6
    for key, count, main, kept, extra in [
        ("SAXONY", 83, 831, 64, 9), ("BADEN", 35, 819, 28, 86)
    ]:
        [target] = [s for s in bindings.states if s.entity_key == key]
        assert target.link == "readonly" and target.pieces == count
        years = [r for r in pop if r["entity"] == key]
        assert [r["year"] for r in years] == ["1834", "1836", "1837"]
        assert all((r["display_code"], int(r["display_uid"])) ==
                   (target.code, target.region_uid) for r in years)
        land = [(i, int(view.parent_uid[i]), bindings.states[j])
                for i, j in enumerate(bindings.state_of_dense) if j >= 0]
        parents = {u for i, u, s in land if s == target}
        assert len(parents) == 5 and parents.isdisjoint(active)
        expected = []
        for i, u, s in land:
            if u not in parents:
                continue
            p = geo.raw["provinces"][int(view.parent_dense[i])]
            expected.append(dict(target=key, base_uid=str(u), modern_adm0=p["adm0"],
                                 modern_name=p["name"], piece_uid=str(view.geo.province_uid[i]),
                                 entity=s.entity_key, display_code=s.code,
                                 display_uid=str(s.region_uid), link=s.link, active_parent=""))
        actual = [r for r in rows if r["target"] == key]
        assert sorted(expected, key=lambda r: (int(r["base_uid"]), int(r["piece_uid"]))) == actual
        core = [r for r in actual if int(r["base_uid"]) == main]
        assert sum(r["entity"] == key for r in core) == kept
        assert len(core) == kept + extra
        print(key, count, "target pieces,", len(actual), "rows verified")


if __name__ == "__main__":
    verify()
