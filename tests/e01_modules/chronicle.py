"""A sample for area C (politics and history): journal entries that happen because of the state of a country, never because of a date.

Entries are definitions with a condition in data, so a data pack can add one. An entry changes nothing in the game: it is written
down once per country, in the week it became true, and reported."""

from __future__ import annotations

from game.content.readers import READERS
from game.kernel.catalog import Definition, Schema
from game.kernel.errors import RegistrationError
from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec, owned_by
from game.kernel.triggers import condition_error, date_alone

ID = "history.chronicle"
ENTRIES = (
    Definition("journal_entry", "chronicle.great_power", {"title": "강국의 자리", "scope": "country", "when": {"all": [
        {"read": "country.prestige", "is": ">=", "value": 40.0}, {"read": "country.population", "is": ">", "value": 0}]}}),
    Definition("journal_entry", "chronicle.rocket", {"title": "다단 로켓", "scope": "country", "when": {"all": [
        {"read": "date.year", "is": ">=", "value": 1950},
        {"read": "country.technology", "of": {"id": "tech.multistage_rockets"}, "is": "==", "value": True}]}}),
)


def read_entries(catalogs) -> list[Definition]:
    """Every entry of the game and its packs, checked once per game: readable, and not forced by the calendar."""
    out = list(catalogs.kinds["journal_entry"])
    for d in out:
        why = condition_error(d.data["when"], READERS) or ("날짜만으로 일어나는 조건입니다" if date_alone(d.data["when"], READERS) else "")
        if why:
            raise RegistrationError(f"{d.ref}: {why}")
    return out


def look(ctx) -> None:
    written = ctx.data["written"]
    for entry in ctx.handle:
        seen = written.setdefault(entry.id, {})
        for c, code in enumerate(ctx.state.country_idx_to_code):
            if code not in seen and ctx.holds(entry.data["when"], c):
                seen[str(code)] = {"week": ctx.week, "read": False}
                ctx.report("HISTORY_CHRONICLE_ENTRY", entry=entry.id, country=str(code))


def _note(ctx, country, args):
    return ctx.data["written"].get(args["entry"], {}).get(ctx.state.country_idx_to_code[country])


def check_read(ctx, country, args):
    note = _note(ctx, country, args)
    return "NOT_WRITTEN" if note is None else "ALREADY_READ" if note["read"] else None


SPEC = ModuleSpec(
    id=ID, version=1, title="연대기(시험)", kinds=(Schema("journal_entry", {"title": str, "scope": str, "when": dict}),),
    provides=owned_by(ID, *ENTRIES), needs=("tech:tech.multistage_rockets",),
    open=read_entries, start=lambda ctx: {"written": {}},
    steps=(StepSpec("look", "era.calendar", look),),
    orders=(OrderSpec("read", {"entry": str}, check_read, lambda ctx, c, args: _note(ctx, c, args).update(read=True)),),
    events=(EventSpec("HISTORY_CHRONICLE_ENTRY", {"entry": str, "country": str}),),
    reasons={"NOT_WRITTEN": "아직 쓰이지 않은 항목입니다", "ALREADY_READ": "이미 읽었습니다"})
