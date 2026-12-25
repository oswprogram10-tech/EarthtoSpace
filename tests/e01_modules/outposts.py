"""A sample for area D (the solar system): places on a body, in orbit or adrift, and what is sent there.

It has no effect until somebody orders it. What it proves: owner, operator, right of use and sovereign are four answers, not one; a
place names its body by a permanent id; goods on the way and in the outpost stay in the closed total until they are used up."""

from __future__ import annotations

from game.core.constants import GOOD_ID_BY_CODE
from game.kernel.catalog import Definition, Schema
from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec, owned_by

ID = "space.outposts"
WATER = GOOD_ID_BY_CODE["local.water"]
USE_PER_WEEK = 0.5  # TODO(balance): sample number, not used by the game
WORLDS = (
    Definition("world", "sample.body", {"parent": "", "radius_km": 1000.0, "gravity": 1.6, "day_hours": 700.0}),
    Definition("world", "sample.moonlet", {"parent": "sample.body", "radius_km": 1.0, "gravity": 0.001, "day_hours": 9.0}),
)
PLACES = (
    Definition("place", "sample.base", {"world": "sample.body", "at": "surface", "weeks_away": 3, "crewed": True}),
    Definition("place", "sample.relay", {"world": "sample.moonlet", "at": "orbit", "weeks_away": 5, "crewed": False}),
)
ROLES = ("owner", "operator", "right_of_use", "sovereign")


def by_world(catalogs) -> dict:
    """An index kept outside the state; refuses a place on a world that does not exist."""
    worlds, places = catalogs.kinds["world"], catalogs.kinds["place"]
    out: dict[str, list[str]] = {d.id: [] for d in worlds}
    for p in places:
        out[p.data["world"]].append(p.id)
    return out


def check_found(ctx, country, args):
    if args["place"] not in ctx.catalogs.kinds["place"]:
        return "NO_SUCH_PLACE"
    return "TAKEN" if args["place"] in ctx.data["outposts"] else None


def found(ctx, country, args):
    code = str(ctx.state.country_idx_to_code[country])
    ctx.data["outposts"][args["place"]] = {"owner": code, "operator": code, "right_of_use": code, "sovereign": "", "store": 0.0}


def check_send(ctx, country, args):
    post = ctx.data["outposts"].get(args["place"])
    r = ctx.state.region_code_to_idx.get(args["region"], -1)
    if post is None or r < 0 or args["qty"] <= 0.0:
        return "NO_SUCH_PLACE"
    if int(ctx.state.region_owner_country_id[r]) != country:
        return "NOT_YOUR_REGION"
    return None if ctx.ledger.goods(("region", r), WATER) >= args["qty"] else "NOT_IN_STORE"


def send(ctx, country, args):
    ctx.ledger.ship(("region", ctx.state.region_code_to_idx[args["region"]]), ("own", ""), WATER, args["qty"])
    away = ctx.catalogs.kinds["place"][args["place"]].data["weeks_away"]
    ctx.data["on_the_way"].append({"place": args["place"], "qty": args["qty"], "lands": ctx.week + away})


def week(ctx) -> None:
    posts = ctx.data["outposts"]
    for cargo in [c for c in ctx.data["on_the_way"] if c["lands"] <= ctx.week]:
        posts[cargo["place"]]["store"] += cargo["qty"]
        ctx.report("SPACE_OUTPOSTS_LANDED", place=cargo["place"], qty=cargo["qty"])
    ctx.data["on_the_way"] = [c for c in ctx.data["on_the_way"] if c["lands"] > ctx.week]
    for place, post in sorted(posts.items()):
        used = min(post["store"], USE_PER_WEEK if ctx.catalogs.kinds["place"][place].data["crewed"] else 0.0)
        if used > 0.0:
            ctx.ledger.use(WATER, used)
            post["store"] -= used


def problems(st, data) -> list[str]:
    return [f"{p}: 소유·운영·사용권·주권 기록이 빠졌습니다" for p, post in data["outposts"].items() if not set(ROLES) <= set(post)]


SPEC = ModuleSpec(
    id=ID, version=1, title="무인·유인 거점(시험)",
    kinds=(Schema("world", {"parent": str, "radius_km": float, "gravity": float, "day_hours": float}),
           Schema("place", {"world": str, "at": str, "weeks_away": int, "crewed": bool})),
    provides=owned_by(ID, *WORLDS, *PLACES), needs=("good:local.water",), open=by_world, close=dict.clear,
    start=lambda ctx: {"outposts": {}, "on_the_way": []}, check=problems,
    steps=(StepSpec("week", "stage6.construction", week),),
    orders=(OrderSpec("found", {"place": str}, check_found, found, permission="perm.space_development_investment"),
            OrderSpec("send", {"place": str, "region": str, "qty": float}, check_send, send)),
    events=(EventSpec("SPACE_OUTPOSTS_LANDED", {"place": str, "qty": float}),),
    reasons={"NO_SUCH_PLACE": "없는 거점입니다", "TAKEN": "이미 있는 거점입니다", "NOT_YOUR_REGION": "우리 지역이 아닙니다",
             "NOT_IN_STORE": "창고에 물이 모자랍니다"})
