"""ETS-M5C-POST76-SAVE-REENTRY: what a save needs, said to the player, and which old file must not be written over.

Two opt-in settings (both OFF by default) change what a game is saved as:

    6            normal                                          opens everywhere
    5301(6)      supply contracts paid by delivery (D04)         ETS_M5C_DELIVERY_SETTLEMENT=1, same start
    5302(6)      2100 settlement record                          EARTHTOSPACE_ENDGAME_SETTLEMENT=1
    5302(5301(6)) both                                           both

This module only reads the marks of a file to explain it. It never decides whether a save may be opened: that stays with
``persistence.load_simulation`` and the rules of each envelope. Every other experiment's save is "not one of these" (None)
and is treated exactly as before. Nothing here writes a contract, a payment or a record.

R2: "no file", "a file that cannot be read now" and "a file that is no whole save" are three different answers (``look``). Only
the first lets a name count as free; the other two are never written over. ``placement`` is the last word at the moment a
finished save takes its name: a name that was free when it was chosen is only ever created, never replaced.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import msgpack
import zstandard as zstd

from game import atomic_io
from game.core.experiment_save import ENDGAME_SAVE_FORMAT, ENDGAME_TAG, context_of
from game.core.persistence import SaveLoadError
from game.economy import delivery_settlement as _delivery

ENDGAME_FLAG = "EARTHTOSPACE_ENDGAME_SETTLEMENT"
NORMAL_FORMATS = range(0, 7)  # 0: the oldest saves carry no number
_HEAD = ("__save_format__", "__experiment__", "scenario_id", "start_year", "current_week")

ABSENT, SAVE, OTHER, UNREADABLE, DAMAGED = "absent", "save", "other", "unreadable", "damaged"
MSG_TAKEN = ("그 이름의 저장이 방금 다른 곳에서 만들어졌습니다. 그 파일은 그대로 두었고 지금 게임은 아직 저장되지 않았습니다. "
             "새 이름으로 저장하세요")


class SaveRefused(SaveLoadError):
    """Nothing was written because of what is at the chosen name; another name would do."""


@dataclass(frozen=True)
class SaveKind:
    delivery: bool = False
    endgame: bool = False
    start_year: int = 0  # 0 = the file does not say

    @property
    def settings(self) -> tuple[bool, bool]:
        return self.delivery, self.endgame

    @property
    def name_ko(self) -> str:
        parts = [n for on, n in ((self.endgame, "2100 결산"), (self.delivery, "실인도 정산")) if on]
        return " + ".join(parts) if parts else "일반"

    @property
    def flags(self) -> tuple[str, ...]:
        return tuple(f"{f}=1" for on, f in ((self.endgame, ENDGAME_FLAG), (self.delivery, _delivery.ENV_FLAG)) if on)

    @property
    def file_suffix(self) -> str:
        return "" if self.settings == (False, False) else "_" + self.name_ko.replace(" ", "").replace("+", "_")


@dataclass(frozen=True)
class Found:
    """What is at a path right now."""

    state: str
    kind: SaveKind | None = None  # only for SAVE
    endgame: bool = False  # OTHER: another experiment's save with a 2100 record around it
    why: str = ""  # UNREADABLE: the reason the system gave

    @property
    def absent(self) -> bool:
        return self.state == ABSENT


def _head(raw: bytes, want: tuple[str, ...]) -> dict:
    """The wanted top-level values of a packed map; the large values in between are skipped, not decoded."""
    u = msgpack.Unpacker(raw=False, max_buffer_size=max(len(raw), 1))
    u.feed(raw)
    out: dict = {}
    for _ in range(u.read_map_header()):
        key = u.unpack()
        if key in want:
            out[key] = u.unpack()
        else:
            u.skip()
    return out


def _classify(raw: bytes) -> Found:
    head, endgame = _head(raw, _HEAD), False
    if head.get("__save_format__") == ENDGAME_SAVE_FORMAT and head.get("__experiment__") == ENDGAME_TAG:
        endgame = True
        head = _head(_head(raw, ("inner",))["inner"], _HEAD)
    tag = head.get("__experiment__")
    fmt = head.get("__save_format__", 0 if "current_week" in head else None)
    if type(fmt) is not int:
        return Found(DAMAGED)
    if tag is None:
        year = head.get("start_year")
        return Found(SAVE, SaveKind(False, endgame, year if type(year) is int else 0)) if fmt in NORMAL_FORMATS else Found(DAMAGED)
    if (fmt == _delivery.EXPERIMENT_SAVE_FORMAT) != (tag == _delivery.EXPERIMENT_TAG) \
            or fmt in NORMAL_FORMATS or fmt == ENDGAME_SAVE_FORMAT or tag == ENDGAME_TAG or not isinstance(tag, str):
        return Found(DAMAGED)  # the mark and the number do not belong together
    if tag == _delivery.EXPERIMENT_TAG:
        return Found(SAVE, SaveKind(True, endgame, _delivery.SCENARIOS.get(head.get("scenario_id"), 0)))
    return Found(OTHER, endgame=endgame)


def look(path: str | Path) -> Found:
    """What is at ``path``. Only "there is no such file" is ABSENT; every other failure says that something may be there."""
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return Found(ABSENT)
    except (OSError, MemoryError) as exc:
        return Found(UNREADABLE, why=str(getattr(exc, "strerror", None) or type(exc).__name__))
    try:
        return _classify(zstd.ZstdDecompressor().decompress(data))
    except MemoryError as exc:
        return Found(UNREADABLE, why=type(exc).__name__)
    except Exception:  # noqa: BLE001 - whatever the bytes are, they are no whole save
        return Found(DAMAGED)


def read_kind(path: str | Path) -> SaveKind | None:
    """The kind a file says it is, to explain it; None if there is none to tell. Never a reason to write: that is ``look``."""
    return look(path).kind


def kind_of(core) -> SaveKind | None:
    """What the running game would be saved as; None while another experiment runs."""
    ctx = context_of(core)
    if ctx.opt_in and ctx.kind != _delivery.CONTEXT_KIND:
        return None
    return SaveKind(_delivery.is_on(core.state), core.endgame is not None, int(core.state.start_year))


def session_kind(ctx) -> SaveKind | None:
    """What the window was started with (its ``ExperimentContext``); None for another experiment."""
    if ctx.opt_in and ctx.kind != _delivery.CONTEXT_KIND:
        return None
    return SaveKind(ctx.opt_in, ctx.endgame, _delivery.SCENARIOS.get(ctx.scenario_id, 0))


def missing_settings_text(file: SaveKind | None, window: SaveKind | None) -> str:
    """After a refusal: what the file needs that this window was not started with ("" if that is not the reason)."""
    if file is None or window is None:
        return ""
    other_start = file.delivery and window.delivery and file.start_year != window.start_year
    if not other_start and not (file.delivery > window.delivery or file.endgame > window.endgame):
        return ""
    start = f", {file.start_year}년 시작" if file.start_year else ""
    how = " 과 ".join(file.flags)
    where = f"{file.start_year}년 시나리오로 시작한 창" if file.delivery and file.start_year else "창"
    return (f"\n\n이 저장: {file.name_ko}{start}\n지금 창: {window.name_ko}"
            + (f", {window.start_year}년 시작" if window.delivery and window.start_year else "")
            + f"\n여는 방법: 게임을 끄고 {how} 을 켠 다음 {where}에서 여세요. 저장 파일은 바꾸지 않았습니다.")


def opened_text(name: str, file: SaveKind | None, game: SaveKind | None, window: SaveKind | None) -> str:
    """After a successful load: what is off or new in the loaded game compared with the file and the window ("" = nothing)."""
    if game is None or window is None:
        return ""
    lines = []
    if window.delivery and not game.delivery:
        lines.append("실인도 정산: 이 저장에는 계약 기록이 없어 이 게임에서는 꺼져 있습니다. 계약이나 지급을 새로 만들지 않습니다. "
                     f"{window.start_year}년 시작의 실인도 정산 저장은 이 창에서 그대로 다시 열 수 있습니다.")
    if file is None and game.endgame:  # opened, but its kind could not be read again: only what is true either way
        lines.append(f"2100 결산: 이 게임을 저장하면 2100 결산이 든 형식이 되어 {ENDGAME_FLAG}=1 을 켠 게임에서만 열립니다.")
    elif game.endgame and not file.endgame:
        lines.append("2100 결산: 지금 주부터 기록합니다. 지나간 주는 채우지 않습니다. 이 게임을 저장하면 2100 결산이 든 새 형식이 되어 "
                     f"{ENDGAME_FLAG}=1 을 켠 게임에서만 열립니다. 연 파일은 바꾸지 않았으니 원래 설정에서도 계속 열립니다.")
    return "" if not lines else f"연 저장: {name} ({file.name_ko if file else '종류를 다시 읽지 못함'})\n\n" + "\n\n".join(lines)


def saved_text(game: SaveKind | None) -> str:
    """Added to "저장 완료": nothing for a normal save."""
    return "" if game is None or not game.flags else f" — {game.name_ko} 형식({', '.join(game.flags)} 을 켠 게임에서만 열림)"


def refusal_of(found: Found, game: SaveKind | None) -> str:
    """Why the running game must not replace what was found ("" = write as always): it is, or may be, a save that needs other
    settings, so the game or the record in it could no longer be opened the way it was."""
    if game is None or found.absent:
        return ""
    if found.state == UNREADABLE:
        return (f"그 이름의 파일이 있지만 지금 읽을 수 없어({found.why}) 어떤 저장인지 확인하지 못했습니다. 다른 프로그램이 쓰고 있거나 "
                "권한이 없을 수 있습니다. 덮어쓰지 않았고 기존 파일은 그대로입니다. 잠시 뒤 다시 시도하거나 다른 이름으로 저장하세요")
    if found.state == DAMAGED:
        return ("그 이름의 파일은 게임 저장으로 읽을 수 없습니다(손상되었거나, 더 새로운 판이거나, 다른 종류의 파일). "
                "덮어쓰지 않았고 기존 파일은 그대로입니다. 다른 이름으로 저장하세요")
    if found.state == OTHER:
        if not found.endgame:
            return ""  # another experiment's save: as before
        name = "2100 결산이 든 다른 시험"
    elif found.kind.settings == game.settings:
        return ""
    else:
        name = found.kind.name_ko
    return (f"그 이름의 파일은 {name} 저장이고 지금 게임은 {game.name_ko} 형식으로 저장됩니다. "
            "덮어쓰면 원래 저장을 되돌릴 수 없어 쓰지 않았습니다(기존 파일은 그대로). 다른 이름으로 저장하세요")


def overwrite_refusal(path: str | Path, game: SaveKind | None) -> str:
    return "" if game is None else refusal_of(look(path), game)


def is_absent(path: str | Path) -> bool:
    """Whether the name is free. A name that cannot be looked at is not."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def placement(game: SaveKind | None, new_only: bool) -> Callable[[str, Path], None]:
    """How a finished save takes its name (``atomic_io.placed_by``). ``new_only``: the name was free when it was chosen, so a
    file that is there now is somebody else's. Otherwise the player agreed to replace the file: what is there is judged now,
    not earlier, and if it has gone meanwhile the save is created like any new one."""

    def place(tmp: str, dest: Path) -> None:
        found = None if new_only or game is None else look(dest)
        if not new_only and not (is_absent(dest) if found is None else found.absent):
            reason = "" if found is None else refusal_of(found, game)
            if reason:
                raise SaveRefused(reason)
            os.replace(tmp, dest)
            return
        try:
            atomic_io.create_new(tmp, dest)
        except FileExistsError as exc:
            raise SaveRefused(MSG_TAKEN) from exc

    return place


def free_name(path: str | Path, game: SaveKind | None) -> Path:
    """A name beside ``path`` that no file has now, saying the kind. Only a proposal: the write itself makes sure."""
    p = Path(path)
    suffix = (game.file_suffix if game is not None else "") or "_일반"
    stem = re.sub(re.escape(suffix) + r"(_\d+)?$", "", p.stem) + suffix
    out = p.with_name(stem + p.suffix)
    for n in range(2, 1000):
        if out != p and is_absent(out):
            break
        out = p.with_name(f"{stem}_{n}{p.suffix}")
    return out
