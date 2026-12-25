"""A sample for area E (languages, themes, mods): the kinds a data pack may fill. Definitions only, no code runs."""

from game.kernel.catalog import Definition, Schema
from game.kernel.modules import ModuleSpec, owned_by

ID = "ui.texts"
SPEC = ModuleSpec(
    id=ID, version=1, title="글과 색(시험)",
    kinds=(Schema("text", {"ko": str}, {"en": str}),
           # schema 1 had one colour; schema 2 has a pair, so an old pack still fits
           Schema("theme", {"ink": str, "paper": str}, {"large_text": bool}, version=2,
                  steps={1: lambda old: {"ink": old["color"], "paper": "#ffffff"}})),
    provides=owned_by(ID, Definition("text", "ui.save", {"ko": "저장", "en": "Save"})))
