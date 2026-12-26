"""QThread simulation worker separating Numba nogil=True ticks from PySide6 GUI loop."""

from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from game.ai import evaluate_all_ai_countries
from game.content.scenarios import DEFAULT_FILE
from game.core.commands import (
    AckJournalCommand,
    BuildModuleCommand,
    CancelReliefOrderCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    Command,
    CustomsUnionActionCommand,
    DeliveryContractCommand,
    LaunchMissionCommand,
    ModuleCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    PlaceReliefOrderCommand,
    ProposeBillCommand,
    ProposeCustomsUnionCommand,
    ProposeTreatyCommand,
    ReleaseRegionCommand,
    RenameRegionCommand,
    ResolveIndependenceCommand,
    RespondMovementCommand,
    SelectTechCommand,
    SetTaxRateCommand,
    SettlementCommand,
    SplitRegionCommand,
    StartLawCommand,
    TreatyActionCommand,
    WithdrawBillCommand,
)
from game.economy import farm_pilot as _farm
from game.core.blocks import state_blocks
from game.core.buildings import build_reject_text
from game.core.engine import SimulationCore
from game import atomic_io
from game.core import save_kind
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import StateDiff, build_state_diff
from game.ui.scenario_meta import scenario_meta_from_snapshot


# E02-SESSION-TAX-R1: orders the window stamps with the load generation of the game on its screen (MainWindow.
# _enqueue_ui_command) and the worker drops once a successful load replaced that game, with their names for the player.
# The orders with a filter of their own below (construction, release, relief, ...) are not listed again.
GAME_ORDER_KO: dict[type[Command], str] = {
    SetTaxRateCommand: "세율·건설 중단 설정",
    StartLawCommand: "법 제정",
    SelectTechCommand: "연구 착수",
    ChangePMCommand: "생산 방식",
    OpenTradeRouteCommand: "교역로 개설",
    CloseTradeRouteCommand: "교역로 폐쇄",
    LaunchMissionCommand: "발사 임무",
    NegotiateLeaseCommand: "발사장 임대",
    ProposeBillCommand: "법안 발의",
    WithdrawBillCommand: "법안 철회",
    ProposeTreatyCommand: "조약 제안",
    TreatyActionCommand: "조약 절차",
    ProposeCustomsUnionCommand: "관세 동맹 제안",
    CustomsUnionActionCommand: "관세 동맹 절차",
    RespondMovementCommand: "시민 운동 답변",
}


def _stamp_timeline(diff: StateDiff, timeline: int) -> StateDiff:
    """ETS-M5A-CIVIL-JOURNAL-R2: put the worker's load generation into the journal view (OFF: diff unchanged).
    ETS-M5B-SHACKLETON-SUPPLY-R1: the same into the supply view, so its weekly readings restart after a load.
    ETS-M5B-FIRST-SETTLEMENT-R2: the same for the settlement view. ETS-M45-CIVIL-CLOSEOUT-R3: likewise into the
    relief view; ETS-M45-R7-LOAD-BOUNDARY: into the region edit windows' facts (each OFF: view unchanged).
    ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R2: always into the diff itself, so a screen knows which game it shows."""
    import dataclasses

    diff = dataclasses.replace(diff, timeline=int(timeline))
    if getattr(diff, "supply", None) is not None:
        diff = dataclasses.replace(diff, supply=dataclasses.replace(diff.supply, timeline=int(timeline)))
    if getattr(diff, "journal", None) is not None:
        diff = dataclasses.replace(diff, journal=dataclasses.replace(diff.journal, timeline=int(timeline)))
    if getattr(diff, "settlement", None) is not None:
        diff = dataclasses.replace(diff, settlement=dataclasses.replace(diff.settlement, timeline=int(timeline)))
    if getattr(diff, "relief", None) is not None:
        diff = dataclasses.replace(diff, relief=dataclasses.replace(diff.relief, timeline=int(timeline)))
    if getattr(diff, "edit_facts", None) is not None:  # ETS-M45-R7-LOAD-BOUNDARY: the region edit windows' screen
        diff = dataclasses.replace(diff, edit_facts=dataclasses.replace(diff.edit_facts, timeline=int(timeline)))
    return diff
from game.space.tech import TECH_INDEX_BY_ID, TECH_REJECT_REASON_TEXT, TECH_SPECS, missing_tech_prerequisites


SPEED_DELAY_MS: dict[int, float] = {
    0: 100.0,
    1: 900.0,
    2: 450.0,
    3: 200.0,
    5: 40.0,
}


log = logging.getLogger(__name__)
STOP_WAIT_MS = 3000  # longest wait of one stop(); normally one paused poll (40 ms) or one week


class SimWorker(QThread):
    """Background worker owning SimulationCore and executing AI + weekly ticks off the UI thread."""

    state_diff_ready = Signal(object)
    status_message = Signal(str)
    # A later order of the player was taken: an older refusal (last_refusal) still on the status line is out of date
    refusal_over = Signal()
    save_finished = Signal(str)
    load_finished = Signal(object)
    # ETS-M4-6: a Belgium pilot save restored its own player (row); emitted after load_finished so the window can
    # show the same initial detail as a game started directly as that country
    pilot_player_restored = Signal(int)
    load_failed = Signal(str)
    # ETS-M5C-POST76 R2: (path, reason) nothing was written because of what is at that name; the window asks for another name.
    # Not sent once a stop was asked. Either way it stays in take_refused_saves() until the window has taken it
    save_refused = Signal(str, str)
    load_explained = Signal(str)  # ETS-M5C-POST76: after load_finished, only if a setting is off or newly on in that game
    # M42-010: the map's static facts (names, markers, capitals) of the game now running, sent after a
    # load and whenever the number of countries changes (independence); emitted before the state diff.
    scenario_meta_changed = Signal(object)
    # ETS-M5B-LOAD-CONSTRUCTION-R4: the new load generation after a successful load, emitted right after the swap and
    # before the loaded game's first state diff, so the window stamps later clicks with the game they were made on
    timeline_changed = Signal(int)

    def __init__(
        self,
        scenario_path: str | Path = DEFAULT_FILE,
        player_country_id: int = 0,
        enable_m3: bool | None = None,
        parent=None,
        start_variant: str = "",
        modules=None,  # ETS-20-E01: content modules of this window (game.kernel.modules.ModuleSet), None = as shipped
    ) -> None:
        super().__init__(parent)
        from game.space.settlement import site_of_variant  # ETS-M5B test starts (explicit only)

        if start_variant and site_of_variant(start_variant) is None:
            raise ValueError(f"알 수 없는 시작 방식입니다: {start_variant!r}")
        self._core = SimulationCore.load_scenario(scenario_path, m3_override=enable_m3,
                                                  m5b_settlement=start_variant or None, modules=modules)
        from game.core.experiment_save import context_of

        self._started = context_of(self._core)  # ETS-M5C-POST76: what this window was started with; never changes
        self._player_country_id = int(player_country_id)
        self._cmd_queue: queue.Queue[Command] = queue.Queue()
        self._control_lock = threading.Lock()
        # Guards every access to self._core that can overlap a tick or a core swap. Lock order: when both
        # are needed, _core_lock is taken first, then _control_lock (never the other way round).
        self._core_lock = threading.RLock()
        self._paused: bool = True
        self._speed: int = 1
        self._step_once_budget: int = 0
        self._stop_requested: bool = False
        self._ending: bool = False  # ``stop`` was called: the game is not taken up again after the thread has ended
        self._pending_save_paths: list[str] = []  # accepted manual saves, in the order accepted, each written once
        # ETS-M5C-POST76 R2: accepted saves whose name was free when it was chosen: they may only create that file. Kept until it is
        # written, so also a retry never replaces a file that somebody else made meanwhile
        self._new_only: set[str] = set()
        self._refused: list[tuple[str, str]] = []  # (path, reason) refused saves the player has not been asked about yet
        self._saving: bool = False  # a taken save has not finished yet (written or failed)
        # paths of the batch being written: no week runs while a batch is written, so a request for one of them asks for the very
        # snapshot already being (or just) written and is coalesced; a request after the batch (a week may have run) is a new save
        self._batch_paths: set[str] = set()
        self._pending_load_path: str | None = None
        # ETS-QUEUED-SAVE-ON-CLOSE-R1: a manual save accepted before the stop is written before the thread ends. A failure of
        # that save (nothing is replaced: the old file stays) is kept here for the window to show BEFORE it closes.
        self._final_save_errors: list[tuple[str, str]] = []  # (path, reason) of saves that failed once a stop was asked
        self._meta_n_countries = int(self._core.state.country_id.shape[0])
        # ETS-M5A-CIVIL-JOURNAL-R2: load generation ("timeline"), +1 on every successful load. Journal "확인",
        # settlement orders (M5B R2), construction orders from the window (M5B R4), region releases and independence
        # crisis answers from the window (M5C) and the window's GAME_ORDER_KO orders (E02) carry it; commands without
        # one (-1: AI, tools, tests) keep their existing queue semantics.
        self._timeline = 0
        self.last_refusal = ""  # the last "... 거부 — ..." text sent through status_message

    @property
    def player_country_id(self) -> int:
        return self._player_country_id

    def set_player_country(self, country_id: int) -> None:
        with self._control_lock:
            self._player_country_id = int(country_id)

    def read_snapshot(self):
        """A read-only StateSnapshot taken between ticks (never during a tick or a load swap)."""
        with self._core_lock:
            return self._core.create_snapshot()

    def enqueue_command(self, cmd: Command) -> None:
        self._cmd_queue.put(cmd)

    def set_paused(self, paused: bool) -> None:
        with self._control_lock:
            self._paused = bool(paused)

    def set_speed(self, speed: int) -> None:
        with self._control_lock:
            self._speed = int(speed) if int(speed) in SPEED_DELAY_MS else 1
            self._paused = self._speed == 0

    def request_step_once(self) -> None:
        with self._control_lock:
            self._step_once_budget += 1

    def request_initial_snapshot(self) -> StateDiff:
        return _stamp_timeline(build_state_diff(
            self._core,
            player_country_id=self._player_country_id,
            paused=self._paused,
            speed=self._speed,
        ), self._timeline)

    @property
    def timeline(self) -> int:
        return self._timeline

    def _drop_stale_journal_acks(self, cmds: list[Command]) -> list[Command]:
        """ETS-M5A-CIVIL-JOURNAL-R2: a journal "확인" clicked on a timeline that a successful load has since replaced
        is dropped (and reported), never applied to the loaded game. Every other command is kept as before."""
        stale = [c for c in cmds if isinstance(c, AckJournalCommand) and int(c.timeline) != self._timeline]
        if stale:
            self.status_message.emit(f"불러오기 전 화면에서 누른 역사 저널 '확인' {len(stale)}건은 적용하지 않았습니다"
                                     " — 불러온 게임에서 다시 누르세요")
        # ETS-M5B-FIRST-SETTLEMENT-R2: a settlement order (dispatch / withdraw / cancel) made on a game that a
        # successful load has since replaced never reaches the loaded game. A failed load keeps the timeline, so
        # its orders go ahead; orders made on the loaded game carry its timeline and go ahead as usual.
        old_settle = [c for c in cmds if isinstance(c, SettlementCommand) and int(c.timeline) != self._timeline]
        if old_settle:
            from game.space.settlement import site_spec

            name = site_spec(self._core.state).name_ko
            self.status_message.emit(f"불러오기 전 게임에서 낸 {name} 정착 명령 {len(old_settle)}건은 불러온 게임에 적용하지 "
                                     "않았습니다 — 필요하면 불러온 게임에서 다시 내리세요")
        # ETS-M5B-LOAD-CONSTRUCTION-R4: the same boundary for construction orders the window stamped (-1 = not from the
        # window: AI and tools keep their existing semantics). (main #22 _drop_stale_upgrades below applies the same
        # rule afterwards; it finds nothing left to drop here, so the player sees one message.)
        old_build = [c for c in cmds if isinstance(c, BuildModuleCommand) and int(c.timeline) >= 0
                     and int(c.timeline) != self._timeline]
        if old_build:
            self.status_message.emit(f"불러오기 전 게임에서 낸 건설 주문 {len(old_build)}건은 불러온 게임에 적용하지 않았습니다"
                                     " — 필요하면 불러온 게임에서 다시 주문하세요")
        if not stale and not old_settle and not old_build:
            return cmds
        drop = {id(c) for c in stale + old_settle + old_build}
        return [c for c in cmds if id(c) not in drop]

    def _drop_stale_upgrades(self, cmds: list[Command]) -> list[Command]:
        """Discard only inspector orders from a game replaced by a successful load."""
        keep = [
            c for c in cmds
            if not (isinstance(c, BuildModuleCommand) and c.timeline >= 0 and c.timeline != self._timeline)
        ]
        if len(keep) != len(cmds):
            self.status_message.emit(
                f"불러오기 전 게임에서 낸 건설 주문 {len(cmds) - len(keep)}건은 불러온 게임에 적용하지 않았습니다"
                " — 필요하면 불러온 게임에서 다시 주문하세요"
            )
        return keep

    def _drop_stale_relief_commands(self, cmds: list[Command]) -> list[Command]:
        """ETS-M45-CIVIL-CLOSEOUT-R3: a relief order or cancel clicked on the screen of a game that a successful load
        has since replaced (its timeline is older) is dropped and reported, never applied to the loaded game (where
        the same order number can be a different order). A failed load changes no timeline, so the running game's
        clicks are kept; commands without a timeline (-1: not from the window) and every other command are kept as
        before."""

        def stale(c: Command) -> bool:
            return isinstance(c, (PlaceReliefOrderCommand, CancelReliefOrderCommand)) \
                and int(c.timeline) >= 0 and int(c.timeline) != self._timeline

        n = sum(1 for c in cmds if stale(c))
        if not n:
            return cmds
        self.status_message.emit(f"불러오기 전 화면에서 누른 구호 발주·취소 {n}건은 적용하지 않았습니다"
                                 " — 불러온 게임에서 다시 확인하세요")
        return [c for c in cmds if not stale(c)]

    def _drop_stale_edit_commands(self, cmds: list[Command]) -> list[Command]:
        """ETS-M45-R7-LOAD-BOUNDARY: a rename or split sent from an edit window opened on the screen of a game that a
        successful load has since replaced (its timeline is older) is dropped and reported, never applied to the loaded
        game (where the same region uid, name and provinces can belong to another game). A failed load changes no
        timeline, so the running game's windows and queued requests are kept; commands without a timeline (-1: not
        from a window) and every other command are kept as before."""

        def stale(c: Command) -> bool:
            return isinstance(c, (RenameRegionCommand, SplitRegionCommand)) \
                and int(c.timeline) >= 0 and int(c.timeline) != self._timeline

        n = sum(1 for c in cmds if stale(c))
        if not n:
            return cmds
        self.status_message.emit(f"불러오기 전 화면에서 연 주 편집(이름 변경·분할) 요청 {n}건은 적용하지 않았습니다"
                                 " — 불러온 게임에서 창을 다시 여세요")
        return [c for c in cmds if not stale(c)]

    def _drop_stale_independence_commands(self, cmds: list[Command]) -> list[Command]:
        """ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1: a region release or independence crisis answer ordered in a game that a
        successful load has since replaced (its timeline is older) is dropped and reported, never applied to the loaded
        game (where the same region number can be another region). A failed or cancelled load changes no timeline, so the
        running game's orders are kept; commands without a timeline (-1: not from the window) and every other command
        are kept as before."""

        def stale(c: Command) -> bool:
            return isinstance(c, (ReleaseRegionCommand, ResolveIndependenceCommand)) \
                and int(c.timeline) >= 0 and int(c.timeline) != self._timeline

        n = sum(1 for c in cmds if stale(c))
        if not n:
            return cmds
        self.status_message.emit(f"불러오기 전 게임에서 낸 해방·독립 협상 명령 {n}건은 불러온 게임에 적용하지 않았습니다"
                                 " — 필요하면 불러온 게임에서 다시 내리세요")
        return [c for c in cmds if not stale(c)]

    def _drop_stale_delivery_commands(self, cmds: list[Command]) -> list[Command]:
        """ETS-M5C-D04-SETTLEMENT-A: a supply contract signed or ended on the screen of a game that a successful load has
        since replaced is dropped and reported (contract numbers of the loaded game may name another contract)."""
        keep = [c for c in cmds if not (isinstance(c, DeliveryContractCommand) and int(c.timeline) >= 0
                                        and int(c.timeline) != self._timeline)]
        if len(keep) != len(cmds):
            self.status_message.emit(f"불러오기 전 화면에서 낸 공급 계약 명령 {len(cmds) - len(keep)}건은 적용하지 않았습니다"
                                     " — 불러온 게임에서 다시 확인하세요")
        return keep

    def _drop_stale_game_orders(self, cmds: list[Command]) -> list[Command]:
        """E02-SESSION-TAX-R1: an order of GAME_ORDER_KO given on the screen of a game that a successful load has since
        replaced is dropped and reported, never applied to the loaded game (its own tax rate, treasury and saved
        construction stay as saved). A failed or cancelled load changes no timeline, so the running game's orders stay
        queued and are applied once, in their order; orders without a timeline (-1: not from the window) are kept."""
        stale = [c for c in cmds if type(c) in GAME_ORDER_KO and 0 <= int(c.timeline) != self._timeline]
        if not stale:
            return cmds
        names = ", ".join(dict.fromkeys(GAME_ORDER_KO[type(c)] for c in stale))
        self.status_message.emit(f"불러오기 전 게임에서 낸 명령 {len(stale)}건({names})은 불러온 게임에 적용하지 않았습니다"
                                 " — 필요하면 불러온 게임에서 다시 내리세요")
        drop = {id(c) for c in stale}
        return [c for c in cmds if id(c) not in drop]

    def game_save_kind(self):
        """ETS-M5C-POST76: what the running game would be saved as (``save_kind.SaveKind``; None for another experiment)."""
        with self._core_lock:
            return save_kind.kind_of(self._core)

    def request_save(self, path: str | Path, new_only: bool | None = None) -> bool:
        """Queue a manual save (written after the step in progress, once, in the order accepted). The same path asked again
        before it is written stays one request; a different path is a second request and is also written. False: the thread
        is already stopping, so the request is refused openly instead of being dropped silently.

        ``new_only`` (R2) is what the player saw: True = no such file, it may only be created; False = replacing the file was
        agreed to; None = as it is at this moment."""
        free = save_kind.is_absent(path) if new_only is None else bool(new_only)
        with self._control_lock:
            if self._stop_requested:
                return False
            p = str(path)
            if p in self._batch_paths:
                # queued in the batch, being written or successfully written (a failed path is removed from it at once): the very
                # snapshot that has, or will have, its own terminal outcome - one replace, one completion
                return True
            if p not in self._pending_save_paths:
                self._pending_save_paths.append(p)
            elif new_only is None:
                return True  # the same request again: what was seen the first time stays
            (self._new_only.add if free else self._new_only.discard)(p)
            return True

    def save_outstanding(self) -> bool:
        """An accepted save is queued or being written, or was refused and nobody has been asked yet (R2): closing must wait."""
        with self._control_lock:
            return bool(self._pending_save_paths) or self._saving or bool(self._refused)

    def take_final_save_errors(self) -> list[tuple[str, str]]:
        """(path, reason) of the saves that failed after a stop was asked; each is returned once."""
        with self._control_lock:
            out, self._final_save_errors = self._final_save_errors, []
            return out

    @property
    def final_save_error(self) -> str | None:
        with self._control_lock:
            return self._final_save_errors[-1][1] if self._final_save_errors else None

    def request_stop(self) -> None:
        """Ask the thread to end after the step in progress and every accepted save, without waiting (the window stays alive and
        answers while a long save finishes; ``finished`` tells when the thread has ended)."""
        with self._control_lock:
            self._stop_requested = True

    def take_refused_saves(self) -> list[tuple[str, str]]:
        """R2: (path, reason) of saves that need another name; each is returned once, to whoever asks the player about it: the
        window's question while playing, or the question of a window that is closing."""
        with self._control_lock:
            out, self._refused = self._refused, []
            return out

    def retry_saves(self, paths: list[str], new_files: tuple[str, ...] = ()) -> None:
        """Retry only the writes that failed at close: the stop stays asked, so the thread (started anew if it ended) takes them and
        ends again without running a week, an AI step or a load. The game stays exactly as it was when they failed.
        ``new_files`` (R2): names just proposed as free; the others keep what was seen when they were asked for."""
        with self._control_lock:
            self._final_save_errors = []
            self._new_only.update(new_files)
            for p in paths:
                if p not in self._pending_save_paths:
                    self._pending_save_paths.append(str(p))
            self._stop_requested = True
        if not self.isRunning():
            self.start()

    def resume_after_refused_close(self) -> None:
        """The window refused to close after a failed final save: run again (start the thread anew if it has ended)."""
        with self._control_lock:
            self._stop_requested = self._ending = False
            self._final_save_errors = []
        if not self.isRunning():
            self.start()

    def request_load(self, path: str | Path) -> None:
        with self._control_lock:
            self._pending_load_path = str(path)

    def stop(self) -> bool:
        """Ask the thread to end after its current step (a week, a save, a load) and wait up to STOP_WAIT_MS for it.

        True: it has ended, or never ran. False: it is still busy with that step. It is never killed, so this object
        must then be kept until ``wait()`` returns: Qt aborts the program when a running QThread is deleted. Safe to
        call again."""
        with self._control_lock:
            self._ending = True
        self.request_stop()
        ended = bool(self.wait(STOP_WAIT_MS))
        if ended:  # also when the thread never ran, or left the game open for a retry of a failed save
            with self._core_lock:
                self._close_game(self._core)
        else:
            log.warning("시뮬레이션 스레드가 %.1f초 안에 끝나지 않았습니다 — 하던 일(주 계산·저장·불러오기)을 마치면 끝납니다",
                        STOP_WAIT_MS / 1000)
        return ended

    @staticmethod
    def _close_game(core: SimulationCore) -> None:
        """A game that is over. A module that cannot free what it opened stops neither the thread nor the window."""
        try:
            core.close()
        except Exception:  # noqa: BLE001 - every other module was closed; nothing is left to undo
            log.exception("게임을 닫는 중 추가 모듈에서 오류가 났습니다")

    def _drain_commands(self) -> list[Command]:
        cmds: list[Command] = []
        while True:
            try:
                cmds.append(self._cmd_queue.get_nowait())
            except queue.Empty:
                break
        return cmds

    def _execute_one_week(self, paused: bool, speed: int, p_cid: int) -> StateDiff:
        with self._core_lock:
            return self._execute_one_week_locked(paused, speed, p_cid)

    def _execute_one_week_locked(self, paused: bool, speed: int, p_cid: int) -> StateDiff:
        self._core.set_player_country(p_cid)  # region split / rename commands are honoured for this country only
        # both orders kept: journal acks -> construction orders (main #22/#24), then relief -> region edits (M4-5)
        player_cmds = self._drop_stale_journal_acks(self._drain_commands())
        player_cmds = self._drop_stale_upgrades(player_cmds)
        player_cmds = self._drop_stale_edit_commands(self._drop_stale_relief_commands(player_cmds))
        player_cmds = self._drop_stale_independence_commands(player_cmds)
        player_cmds = self._drop_stale_delivery_commands(player_cmds)
        player_cmds = self._drop_stale_game_orders(player_cmds)
        if player_cmds:
            self._core.enqueue_commands(player_cmds)

        # AI drives all non-player countries
        n_c = int(self._core.state.country_id.shape[0])
        ai_ids = [cid for cid in range(n_c) if cid != p_cid]
        if ai_ids:
            snap = self._core.create_snapshot()
            ai_cmds = evaluate_all_ai_countries(snap, ai_ids)
            if ai_cmds:
                self._core.enqueue_commands(ai_cmds)

        self._core.step_week()
        if not self._report_player_rejections(p_cid) and player_cmds:
            self.refusal_over.emit()
        for ev in self._core.last_week_events:
            if ev.get("type") == "SUBJECT_RELEASED" and ev.get("play_as"):
                p_cid = int(ev["new_country_id"])
                with self._control_lock:
                    self._player_country_id = p_cid
        return _stamp_timeline(build_state_diff(
            self._core,
            player_country_id=p_cid,
            paused=paused,
            speed=speed,
        ), self._timeline)

    def _say_refused(self, text: str) -> None:
        self.last_refusal = text
        self.status_message.emit(text)

    def _report_player_rejections(self, p_cid: int) -> bool:
        """Tell the player why one of their orders was refused (D01; tech reasons in Korean); True if one was."""
        refused = False
        for cmd, reason in self._core.last_command_rejections:
            if int(getattr(cmd, "country_id", -1)) != int(p_cid):
                continue
            refused = True
            if str(reason).startswith("M43C_") or (
                    isinstance(cmd, SelectTechCommand) and self._core.state.m43_farm
                    and cmd.tech_id == _farm.PILOT_TECH.tech_id):
                # ETS-M43-C farm pilot (research and farm method refusals, Korean text)
                what = "연구 착수 거부 — " + _farm.PILOT_TECH.name if isinstance(cmd, SelectTechCommand) else "농장 생산 방식 거부"
                text = _farm.REASON_KO.get(str(reason), TECH_REJECT_REASON_TEXT.get(str(reason), str(reason)))
                self._say_refused(f"{what}: {text}")
            elif isinstance(cmd, SelectTechCommand):
                tid = TECH_INDEX_BY_ID.get(cmd.tech_id, -1)
                name = TECH_SPECS[tid].name if tid >= 0 else cmd.tech_id
                text = TECH_REJECT_REASON_TEXT.get(reason, reason)
                if reason == "TECH_PREREQ_MISSING" and tid >= 0:
                    text += ": " + ", ".join(missing_tech_prerequisites(self._core.state, int(p_cid), tid))
                self._say_refused(f"연구 착수 거부 — {name}: {text}")
            elif type(cmd).__name__ in ("ProposeBillCommand", "WithdrawBillCommand") or reason == "R01_USE_BILL":
                from game.politics.bills import REASON_KO  # M4-2.1C: the same text the panel shows

                self._say_refused(f"법안 명령 거부 — {REASON_KO.get(str(reason), reason)}")
            elif str(reason).startswith(("M44A_", "M44CU_")):
                from game.diplomacy.treaties import REASON_KO as _TREATY_KO  # the same text the treaty tab shows

                self._say_refused(f"조약 명령 거부 — {_TREATY_KO.get(str(reason), reason)}")
            elif type(cmd).__name__ in ("PlaceReliefOrderCommand", "CancelReliefOrderCommand") \
                    or str(reason).startswith("M45_"):
                from game.economy.relief_pilot import REASON_KO as _RELIEF_KO  # the same text the relief tab shows

                self._say_refused(f"구호 조달 명령 거부 — {_RELIEF_KO.get(str(reason), reason)}")
            elif type(cmd).__name__ == "AckJournalCommand" or str(reason).startswith("M5A_"):
                from game.history.civil_journal import REASON_KO as _JOURNAL_KO  # the same text the journal tab shows

                self._say_refused(f"역사 저널 확인 거부 — {_JOURNAL_KO.get(str(reason), reason)}")
            elif type(cmd).__name__ == "SettlementCommand" or str(reason).startswith("M5B_"):
                from game.space import settlement as _settle  # the same rule and text the settlement tab shows

                site_ko = _settle.site_spec(self._core.state).name_ko
                text = _settle.reason_text(str(reason), site_ko)
                if str(reason) == "M5B_SUPPORT":
                    text += ": " + " / ".join(_settle.support_failures(
                        _settle.support_gates(self._core.state, int(getattr(cmd, "count", 0)))))
                self._say_refused(f"{site_ko} 정착 명령 거부 — {text}")
            elif str(reason).startswith("LAW_") and type(cmd).__name__ == "StartLawCommand":
                from game.politics import law_gate as _law_gate  # ETS-M5C gate: the same rule the law list uses

                self._say_refused(
                    f"법 제정 거부 — {_law_gate.law_name(cmd.law_id)}: {_law_gate.reason_text(str(reason))}")
            elif str(reason).startswith("REGION_EDIT_"):
                from game.ui.panels.region_edit_dialog import reason_text

                self._say_refused(f"주 편집 거부 — {reason_text(str(reason))}")
            elif isinstance(cmd, DeliveryContractCommand):
                from game.economy.delivery_settlement import REASON_KO as _DELIVERY_KO  # the text the window shows

                self._say_refused(f"공급 계약 명령 거부 — {_DELIVERY_KO.get(str(reason), reason)}")
            elif isinstance(cmd, ModuleCommand):
                text = self._core.modules.reason_text(cmd.module_id, str(reason)) if self._core.modules is not None else str(reason)
                self._say_refused(f"명령 거부 — {cmd.module_id}: {text}")
            elif isinstance(cmd, BuildModuleCommand):
                self._say_refused(f"증설 거부 — {build_reject_text(str(reason))}")
            else:
                self._say_refused(f"명령 거부 — {type(cmd).__name__}: {reason}")
        return refused

    def _try_load(self, load_p: str, p_cid: int, speed: int) -> int | None:
        """Load a save beside the running game and swap only if every check passes (D02).

        On failure the running core, its week and the paused/running state are untouched, the reason
        is sent through load_failed/status_message, and None is returned. On success the new player
        country id is returned and the game is paused.
        """
        new_core = None
        try:
            from game.core.experiment_save import session_context

            with self._core_lock:  # ETS-M421BC-FIX P0: only an opted-in 1836 session may open an experimental save
                ctx = session_context(self._started, self._core)
            new_core = load_simulation(load_p, experiment=ctx)
            from game.history import belgium_pilot as _bp

            # ETS-M4-6: the same pilot contract the core loader applied (scenario, flag, canonical country UIDs and a
            # restored player); a game with BEL that fails it never replaces the running one
            _bp.check_loaded(new_core, ctx)
            pilot = _bp.state_has_pilot(new_core.state)
            n_c_new = int(new_core.state.country_id.shape[0])
            if pilot or (state_blocks().any_on(new_core.state) and new_core.player_country_id >= 0):
                new_pcid = int(new_core.player_country_id)  # restored by permanent UID, never by row index
            else:
                new_pcid = p_cid if 0 <= p_cid < n_c_new else 0
            new_timeline = self._timeline + 1  # only this thread changes it
            new_diff = _stamp_timeline(build_state_diff(new_core, player_country_id=new_pcid, paused=True, speed=speed),
                                       new_timeline)
            new_meta = scenario_meta_from_snapshot(new_core.create_snapshot())
            explained = save_kind.opened_text(Path(load_p).name, save_kind.read_kind(load_p), save_kind.kind_of(new_core),
                                              save_kind.session_kind(self._started))
        except Exception as exc:
            if new_core is not None:  # it was opened but does not replace the running game
                self._close_game(new_core)
            reason = str(exc) if isinstance(exc, SaveLoadError) else f"예상치 못한 오류 ({type(exc).__name__}: {exc})"
            more = save_kind.missing_settings_text(save_kind.read_kind(load_p), save_kind.session_kind(self._started))
            self.load_failed.emit(reason + more)
            self.status_message.emit(f"불러오기 실패: {reason} — 현재 게임은 그대로입니다")
            return None
        with self._core_lock, self._control_lock:
            old_core, self._core = self._core, new_core
            self._timeline = new_timeline  # journal "확인" clicks made before this load are now stale
            self._player_country_id = new_pcid
            self._paused = True
            self._meta_n_countries = n_c_new
        self._close_game(old_core)
        # Deliver the generation on the GUI thread before the new game is displayed.
        self.timeline_changed.emit(new_timeline)
        self.scenario_meta_changed.emit(new_meta)
        self.state_diff_ready.emit(new_diff)
        self.load_finished.emit(new_diff)
        if pilot:
            self.pilot_player_restored.emit(new_pcid)
        notes = list(new_core.load_warnings)
        note = (f" — {notes[0]}" + (f" 외 {len(notes) - 1}건" if len(notes) > 1 else "")) if notes else ""
        self.status_message.emit(f"불러오기 완료: {Path(load_p).name}{note}")
        if explained:
            self.load_explained.emit(explained)
        return new_pcid

    def _write_save(self, save_p: str, p_cid: int) -> None:
        with self._control_lock:
            new_only = save_p in self._new_only
        new_only = new_only or save_kind.is_absent(save_p)  # free when this write began: also then only created
        try:
            with self._core_lock:
                self._core.set_player_country(p_cid)  # an experimental save records the player by UID
                kind = save_kind.kind_of(self._core)
                # ETS-M5C-POST76: the window asks first; this is the last word, at the moment the finished file takes its name
                with atomic_io.placed_by(save_kind.placement(kind, new_only)):
                    out = save_simulation(self._core, save_p)
            with self._control_lock:
                self._new_only.discard(save_p)
            self.save_finished.emit(str(out))
            self.status_message.emit(f"저장 완료: {out.name}{save_kind.saved_text(kind)}")
        except Exception as exc:
            with self._control_lock:
                # a failed path has no write behind it: it leaves the batch BEFORE anything is announced, so a request for it from
                # now on (also one made from a slot of the failure signal) is a new save, never "already covered"
                self._batch_paths.discard(save_p)
                refused, stopping = isinstance(exc, save_kind.SaveRefused), self._stop_requested
                if stopping:  # the window is waiting for this outcome (also when the stop came during the write)
                    self._final_save_errors.append((save_p, f"{exc}"))
                if refused:
                    self._refused.append((save_p, f"{exc}"))
            log.error("저장 실패(기존 파일은 그대로): %s", exc)
            self.status_message.emit(f"저장 실패: {exc}")
            if refused and not stopping:
                self.save_refused.emit(save_p, str(exc))

    def run(self) -> None:
        # Emit immediate initial state so HUD populates on startup
        self.state_diff_ready.emit(self.request_initial_snapshot())

        while True:
            with self._control_lock:
                stopping = self._stop_requested
                # accepted saves are consumed exactly once, also when the stop came first (they were queued before the stop)
                save_ps, self._pending_save_paths = self._pending_save_paths, []
                self._saving = bool(save_ps)
                self._batch_paths = set(save_ps)
                if stopping:
                    if self._pending_load_path is not None:
                        log.warning("종료 중이라 대기 중이던 불러오기 요청은 실행하지 않습니다")
                    self._pending_load_path = None
                    load_p = None
                    paused, speed, p_cid, do_step = True, 0, self._player_country_id, False
                else:
                    load_p = self._pending_load_path
                    self._pending_load_path = None
                if not stopping:
                    paused = self._paused
                    speed = self._speed
                    p_cid = self._player_country_id
                    do_step = self._step_once_budget > 0
                    if do_step:
                        self._step_once_budget -= 1

            while save_ps:
                for save_p in save_ps:
                    self._write_save(save_p, p_cid)
                # a stop that arrived while the saves were being written is seen NOW (not at the next loop top): saves accepted
                # before it are still written, but no load and no further week follows
                with self._control_lock:
                    save_ps, self._pending_save_paths = self._pending_save_paths, []
                    self._saving = bool(save_ps)
                    self._batch_paths = set(save_ps)
                    if self._stop_requested and not stopping:
                        stopping = True
                        self._pending_load_path = None
                        load_p = None
                        do_step = False

            if stopping:
                with self._control_lock:  # a failed save may be tried again, or the player goes on with this very game
                    over = self._ending or not (self._final_save_errors or self._refused)
                if over:
                    with self._core_lock:
                        self._close_game(self._core)
                break

            if load_p is not None:
                loaded_pcid = self._try_load(load_p, p_cid, speed)
                if loaded_pcid is not None:
                    p_cid = loaded_pcid
                    paused = True

            if (not paused and speed > 0) or do_step:
                t_start = time.perf_counter()
                diff = self._execute_one_week(paused=paused, speed=speed, p_cid=p_cid)
                n_c = int(self._core.state.country_id.shape[0])
                if n_c != self._meta_n_countries:  # a new country (independence) needs its name on the map
                    self._meta_n_countries = n_c
                    self.scenario_meta_changed.emit(scenario_meta_from_snapshot(self._core.create_snapshot()))
                self.state_diff_ready.emit(diff)
                elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                target_ms = SPEED_DELAY_MS.get(speed, 450.0)
                rem_ms = max(5.0, target_ms - elapsed_ms) if not do_step else 10.0
                self.msleep(int(rem_ms))
            else:
                # Apply queued UI commands immediately even while paused if needed? Keep queued for next tick
                self.msleep(40)
