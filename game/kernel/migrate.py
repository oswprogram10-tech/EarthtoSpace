"""Bringing saved data of an older version up to date, one version at a time."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping

from game.kernel.errors import RecordError, RegistrationError

Step = Callable[[dict], dict]


def check_steps(steps: Mapping[int, Step], version: int, what: str) -> None:
    """``steps[n]`` turns version n into n + 1. They must lead without a gap from the oldest supported version to ``version``."""
    if version < 1:
        raise RegistrationError(f"{what}: a version starts at 1, not {version}")
    if steps and sorted(steps) != list(range(min(steps), version)):
        raise RegistrationError(f"{what}: the version steps {sorted(steps)} do not lead to version {version} without a gap")
    if steps and min(steps) < 1:
        raise RegistrationError(f"{what}: there is no version {min(steps)}")


def migrate(data: dict, have: int, want: int, steps: Mapping[int, Step], what: str) -> dict:
    """``data`` of version ``have`` as version ``want``. The input is never changed; a failure leaves nothing half done."""
    if have == want:
        return data
    if have > want:
        raise RecordError(f"{what}: 이 게임보다 새로운 판({have})의 기록입니다(지원 {want} 이하)")
    if have not in steps:
        raise RecordError(f"{what}: 판 {have}에서 {want}(으)로 옮기는 방법이 없습니다")
    out = copy.deepcopy(data)
    for n in range(have, want):
        try:
            out = steps[n](out)
        except Exception as exc:  # noqa: BLE001 - old data can be anything; the save is refused, nothing is guessed
            raise RecordError(f"{what}: 판 {n}에서 {n + 1}(으)로 옮기지 못했습니다 ({type(exc).__name__}: {exc})") from exc
        if type(out) is not dict:
            raise RecordError(f"{what}: 판 {n}에서 {n + 1}(으)로 옮긴 결과가 사전이 아닙니다")
    return out
