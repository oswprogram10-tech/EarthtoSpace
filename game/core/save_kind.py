"""ETS-M5C-POST76-SAVE-REENTRY: what a save needs, said to the player, and which old file must not be written over.

Two opt-in settings (both OFF by default) change what a game is saved as:

    6            normal                                          opens everywhere
    5301(6)      supply contracts paid by delivery (D04)         ETS_M5C_DELIVERY_SETTLEMENT=1, same start
    5302(6)      2100 settlement record                          EARTHTOSPACE_ENDGAME_SETTLEMENT=1
    5302(5301(6)) both                                           both

This module only reads the marks of a file to explain it. It never decides whether a save may be opened: that stays with
``persistence.load_simulation`` and the rules of each envelope. Every other experiment's save is "not one of these" (None)
and is treated exactly as before. Nothing here writes a file, a contract, a payment or a record.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import msgpack
import zstandard as zstd

from game.core.experiment_save import ENDGAME_SAVE_FORMAT, ENDGAME_TAG, context_of
from game.economy import delivery_settlement as _delivery

ENDGAME_FLAG = "EARTHTOSPACE_ENDGAME_SETTLEMENT"
NORMAL_FORMATS = range(1, 7)
_HEAD = ("__save_format__", "__experiment__", "scenario_id", "start_year")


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


def read_kind(path: str | Path) -> SaveKind | None:
    """The kind a file says it is; None for no file, a damaged file or a save of any other experiment."""
    try:
        raw = zstd.ZstdDecompressor().decompress(Path(path).read_bytes())
        head, endgame = _head(raw, _HEAD), False
        if head.get("__save_format__") == ENDGAME_SAVE_FORMAT and head.get("__experiment__") == ENDGAME_TAG:
            endgame = True
            head = _head(_head(raw, ("inner",))["inner"], _HEAD)
        fmt, tag = head.get("__save_format__"), head.get("__experiment__")
        if type(fmt) is not int:
            return None
        if fmt == _delivery.EXPERIMENT_SAVE_FORMAT and tag == _delivery.EXPERIMENT_TAG:
            return SaveKind(True, endgame, _delivery.SCENARIOS.get(head.get("scenario_id"), 0))
        if fmt in NORMAL_FORMATS and tag is None:
            year = head.get("start_year")
            return SaveKind(False, endgame, year if type(year) is int else 0)
    except Exception:  # noqa: BLE001 - an explanation only: whatever cannot be read is explained by the loader itself
        pass
    return None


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
    if file is None or game is None or window is None:
        return ""
    lines = []
    if window.delivery and not game.delivery:
        lines.append("실인도 정산: 이 저장에는 계약 기록이 없어 이 게임에서는 꺼져 있습니다. 계약이나 지급을 새로 만들지 않습니다. "
                     f"{window.start_year}년 시작의 실인도 정산 저장은 이 창에서 그대로 다시 열 수 있습니다.")
    if game.endgame and not file.endgame:
        lines.append("2100 결산: 지금 주부터 기록합니다. 지나간 주는 채우지 않습니다. 이 게임을 저장하면 2100 결산이 든 새 형식이 되어 "
                     f"{ENDGAME_FLAG}=1 을 켠 게임에서만 열립니다. 연 파일은 바꾸지 않았으니 원래 설정에서도 계속 열립니다.")
    return "" if not lines else f"연 저장: {name} ({file.name_ko})\n\n" + "\n\n".join(lines)


def saved_text(game: SaveKind | None) -> str:
    """Added to "저장 완료": nothing for a normal save."""
    return "" if game is None or not game.flags else f" — {game.name_ko} 형식({', '.join(game.flags)} 을 켠 게임에서만 열림)"


def overwrite_refusal(path: str | Path, game: SaveKind | None) -> str:
    """Why the running game must not replace the file at ``path``: another set of settings would be needed afterwards, so the
    game or the record in it could no longer be opened the way it was ("" = write as always)."""
    old = None if game is None else read_kind(path)
    if old is None or old.settings == game.settings:
        return ""
    return (f"그 이름의 파일은 {old.name_ko} 저장이고 지금 게임은 {game.name_ko} 형식으로 저장됩니다. "
            "덮어쓰면 원래 저장을 되돌릴 수 없어 쓰지 않았습니다(기존 파일은 그대로). 다른 이름으로 저장하세요")


def free_name(path: str | Path, game: SaveKind) -> Path:
    """A name beside ``path`` that no file has yet, saying the kind."""
    p = Path(path)
    stem = p.stem + (game.file_suffix or "_일반")
    n, out = 1, p.with_name(stem + p.suffix)
    while out.exists():
        n += 1
        out = p.with_name(f"{stem}_{n}{p.suffix}")
    return out
