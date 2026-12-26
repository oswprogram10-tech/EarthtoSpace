"""The smallest useful content module: a country puts money aside and gets it back. Printed in docs/dev/MODULES.md."""

from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec

FUND = ("own", "fund")


def check_save(ctx, country, args):
    if args["amount"] <= 0.0:
        return "NOTHING_TO_SAVE"
    return None if ctx.ledger.money(("treasury", country)) >= args["amount"] else "TREASURY_TOO_SMALL"


def save(ctx, country, args):
    code = str(ctx.state.country_idx_to_code[country])  # a permanent code is stored, never the row
    ctx.ledger.pay(("treasury", country), FUND, args["amount"])
    ctx.data["saved"][code] = ctx.data["saved"].get(code, 0.0) + args["amount"]


def pay_back(ctx):
    for code, amount in sorted(ctx.data["saved"].items()):
        ctx.ledger.pay(FUND, ("treasury", ctx.state.country_code_to_idx[code]), amount)
    ctx.data["saved"] = {}


def yearly(ctx):
    if ctx.week % 52 == 51 and ctx.data["saved"]:
        ctx.report("EXAMPLE_SAVINGS_PAID", countries=len(ctx.data["saved"]))
        pay_back(ctx)


SAVINGS = ModuleSpec(
    id="example.savings", version=1, title="저축 상자(예제)",
    start=lambda ctx: {"saved": {}},
    stop=pay_back,
    orders=(OrderSpec("save", {"amount": float}, check_save, save),),
    steps=(StepSpec("yearly", "country.balance", yearly),),
    events=(EventSpec("EXAMPLE_SAVINGS_PAID", {"countries": int}),),
    reasons={"NOTHING_TO_SAVE": "0보다 큰 금액이어야 합니다", "TREASURY_TOO_SMALL": "국고가 모자랍니다"},
)
