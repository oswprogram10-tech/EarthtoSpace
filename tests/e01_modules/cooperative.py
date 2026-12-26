"""A sample for area B (economy and ownership): a cooperative with members' shares, a fund and a dividend.

It has no effect until somebody orders it. What it proves: every unit of money leaves one purse and enters another, shares are whole
numbers that add up, a rate moves in steps of 1%, the state permission is asked before the module, and player and AI give one order."""

from __future__ import annotations

from game.kernel.catalog import Definition, Schema
from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec, owned_by
from tests.e01_modules import households

ID, FUND = "economy.cooperative", ("own", "fund")
FORMS = ("cooperative", "mixed", "private", "state", "trust")


def _code(ctx, country: int) -> str:
    return str(ctx.state.country_idx_to_code[country])


def check_buy(ctx, country, args):
    if args["shares"] <= 0:
        return "NO_SHARES"
    return None if ctx.ledger.money(("treasury", country)) >= args["shares"] * ctx.data["price"] else "TOO_EXPENSIVE"


def buy(ctx, country, args):
    ctx.ledger.pay(("treasury", country), FUND, args["shares"] * ctx.data["price"])
    held = ctx.data["shares"]
    held[_code(ctx, country)] = held.get(_code(ctx, country), 0) + args["shares"]


def check_rate(ctx, country, args):
    if ctx.data["shares"].get(_code(ctx, country), 0) * 2 <= sum(ctx.data["shares"].values()):
        return "NO_MAJORITY"
    return None if 0 <= args["percent"] <= 100 else "BAD_RATE"


def dividend(ctx):
    """``rate`` percent of the fund to the holders by share; what the last one gets is the rest, so the sum is exact."""
    held, fund = ctx.data["shares"], ctx.ledger.money(FUND)
    total, left = sum(held.values()), fund * ctx.data["rate"] / 100
    if not total or left <= 0.0:
        return
    paid = left
    for i, (code, n) in enumerate(sorted(held.items())):
        part = left if i == len(held) - 1 else min(left, paid * n / total)
        if part > 0.0:
            ctx.ledger.pay(FUND, ("treasury", ctx.state.country_code_to_idx[code]), part)
            left -= part
    adults = sum(a["adult"] for a in ctx.other(households.ID)["regions"].values())
    ctx.report("ECONOMY_COOPERATIVE_DIVIDEND", paid=paid, holders=len(held), adults=adults)


def dissolve(ctx):
    ctx.data["rate"] = 100
    dividend(ctx)


def problems(st, data) -> list[str]:
    unknown = sorted(set(data["shares"]) - set(st.country_code_to_idx))
    return [f"없는 나라의 지분: {', '.join(unknown)}"] if unknown else []


SPEC = ModuleSpec(
    id=ID, version=2, title="협동조합(시험)", requires=(households.ID,), needs=("law:law.space_state_monopoly", "good:goods.fish"),
    kinds=(Schema("ownership_form", {"votes_by": str}),),
    provides=owned_by(ID, *(Definition("ownership_form", f, {"votes_by": "member" if f == "cooperative" else "share"}) for f in FORMS)),
    start=lambda ctx: {"shares": {}, "price": 10.0, "rate": 0}, stop=dissolve, check=problems,
    migrations={1: lambda old: {"shares": {c: round(x) for c, x in old["shares"].items()}, "price": old["price"], "rate": 0}},
    orders=(
        OrderSpec("buy", {"shares": int}, check_buy, buy, permission="perm.private_investment_funds"),
        OrderSpec("set_rate", {"percent": int}, check_rate, lambda ctx, c, args: ctx.data.update(rate=args["percent"])),
        OrderSpec("rename", {"name": str}, lambda ctx, c, args: None, lambda ctx, c, args: ctx.data.update(name=args["name"]),
                  player_only=True)),
    steps=(StepSpec("dividend", "country.balance", dividend),),
    events=(EventSpec("ECONOMY_COOPERATIVE_DIVIDEND", {"paid": float, "holders": int, "adults": int}),),
    reasons={"NO_SHARES": "지분은 1주부터입니다", "TOO_EXPENSIVE": "국고가 모자랍니다", "NO_MAJORITY": "지분이 과반이 아닙니다",
             "BAD_RATE": "0~100% 사이의 정수여야 합니다"})
