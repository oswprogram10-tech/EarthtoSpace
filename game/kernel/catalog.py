"""Definitions with permanent ids: goods, facilities, laws, scenarios, journal entries, ...

A ``Catalog`` holds the definitions of one kind. It never changes: adding or removing gives a new one. Ids are never reused for
something else; a renamed id stays reachable as an alias, so old data keeps its meaning.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from game.kernel.canon import plain_data_error
from game.kernel.errors import RegistrationError
from game.kernel.migrate import check_steps, migrate

ID = re.compile(r"[A-Za-z0-9_]+([.\-:][A-Za-z0-9_]+)*")
BASE = "base"  # owner of what the game itself defines


@dataclass(frozen=True)
class Definition:
    kind: str
    id: str
    data: Mapping[str, Any] = field(default_factory=dict)
    owner: str = BASE
    number: int | None = None  # the permanent number arrays and saves use for it, where the kind has one
    schema: int = 1  # version of the shape of ``data``

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.id}"


@dataclass(frozen=True)
class Schema:
    """What ``data`` of a kind must look like."""

    kind: str
    required: Mapping[str, type | tuple[type, ...]] = field(default_factory=dict)
    optional: Mapping[str, type | tuple[type, ...]] = field(default_factory=dict)
    version: int = 1
    steps: Mapping[int, Callable[[dict], dict]] = field(default_factory=dict)  # n -> data of schema n as n + 1
    open: bool = False  # True: further fields are allowed

    def __post_init__(self) -> None:
        check_steps(self.steps, self.version, f"schema {self.kind}")

    def admit(self, d: Definition) -> Definition:
        """The definition in the current shape, or RegistrationError."""
        if d.kind != self.kind:
            raise RegistrationError(f"{d.ref} is not of kind {self.kind}")
        try:
            data = migrate(dict(d.data), d.schema, self.version, self.steps, d.ref)
        except ValueError as exc:
            raise RegistrationError(str(exc)) from exc
        why = plain_data_error(data)
        missing = sorted(set(self.required) - set(data))
        unknown = [] if self.open else sorted(set(data) - set(self.required) - set(self.optional))
        fields = {**self.optional, **self.required}
        wrong = sorted(k for k, v in data.items() if k in fields and (not isinstance(v, fields[k])
                                                                     or (isinstance(v, bool) and fields[k] is not bool)))
        if why or missing or unknown or wrong:
            raise RegistrationError(f"{d.ref}: {why or ''} missing {missing}, unknown {unknown}, wrong type {wrong}")
        return replace(d, data=data, schema=self.version)


class Catalog:
    def __init__(self, schema: Schema, definitions: Iterable[Definition] = (), aliases: Mapping[str, str] | None = None) -> None:
        self.schema = schema
        self.kind = schema.kind
        by_id: dict[str, Definition] = {}
        numbers: dict[int, str] = {}
        for d in definitions:
            d = schema.admit(d)
            if not ID.fullmatch(d.id):
                raise RegistrationError(f"{d.ref}: not a usable id")
            if d.id in by_id:
                raise RegistrationError(f"{d.ref}: defined by {by_id[d.id].owner} and by {d.owner}")
            if d.number is not None and d.number in numbers:
                raise RegistrationError(f"{d.ref}: number {d.number} already belongs to {numbers[d.number]}")
            by_id[d.id] = d
            if d.number is not None:
                numbers[d.number] = d.id
        self._by_id = {k: by_id[k] for k in sorted(by_id)}
        self.aliases = dict(sorted((aliases or {}).items()))
        for old, new in self.aliases.items():
            if old in by_id or new not in by_id:
                raise RegistrationError(f"{self.kind}: alias {old} -> {new} hides or misses a definition")

    def __iter__(self) -> Iterator[Definition]:
        """In the order of the ids, whatever the order of registration was."""
        return iter(self._by_id.values())

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, key: str) -> bool:
        return self.aliases.get(key, key) in self._by_id

    def __getitem__(self, key: str) -> Definition:
        return self._by_id[self.aliases.get(key, key)]

    def plus(self, definitions: Iterable[Definition]) -> "Catalog":
        return Catalog(self.schema, [*self, *definitions], self.aliases)

    def without(self, owner: str) -> "Catalog":
        return Catalog(self.schema, [d for d in self if d.owner != owner], self.aliases)


@dataclass(frozen=True)
class Catalogs:
    """All kinds together. ``ref`` is ``"<kind>:<id>"``."""

    kinds: Mapping[str, Catalog]

    @classmethod
    def of(cls, *catalogs: Catalog) -> "Catalogs":
        kinds: dict[str, Catalog] = {}
        for c in catalogs:
            if c.kind in kinds:
                raise RegistrationError(f"catalog kind twice: {c.kind}")
            kinds[c.kind] = c
        return cls(kinds)

    def __contains__(self, ref: str) -> bool:
        kind, _, key = ref.partition(":")
        return kind in self.kinds and key in self.kinds[kind]

    def plus(self, definitions: Iterable[Definition]) -> "Catalogs":
        defs = list(definitions)
        unknown = sorted({d.kind for d in defs} - set(self.kinds))
        if unknown:
            raise RegistrationError(f"no such kind of definition: {unknown}")
        return Catalogs({k: c.plus([d for d in defs if d.kind == k]) if any(d.kind == k for d in defs) else c
                         for k, c in self.kinds.items()})
