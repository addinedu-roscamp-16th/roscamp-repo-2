# ---- 관리 명령 상태: 락, 운영 모드, 강제 값, 요청 번호 기억 ----
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from pode_fsm.results import ERROR, ESTOP

# ---- 켜질 때 값, 모드, 거절 사유, 기억 한도 ----
BOOT_MODE = "UNKNOWN"
MODES = ("NORMAL", "TEST")
TEST_MODE = "TEST"
NOT_STOPPED = "NOT_STOPPED"
NOT_TEST_MODE = "NOT_TEST_MODE"
MODE_MISMATCH = "MODE_MISMATCH"
BATTERY_LOW = "BATTERY_LOW"
UNKNOWN_TARGET = "UNKNOWN_TARGET"
NOT_FOUND = "NOT_FOUND"
# ForceInput.srv의 kind 값
FORCE_CONDITION = "CONDITION"
FORCE_STATE = "STATE"
FORCE_CLEAR = "CLEAR"
# 강제 입력의 key: 상태 이름과 같은 ERROR, 이동 실패 횟수
NAV_FAIL = "nav_fail"
REMEMBER_COUNT = 32
REMEMBER_S = 60.0
CHARGE_END_MIN_PCT = 35.0


def _count(value: str) -> bool:
    return value.isascii() and value.isdigit() and int(value) >= 1


# ---- 강제 입력 키 표: key -> (kind, 값 검사). 가짜 Pode도 이 표를 쓴다 ----
KeyTable = dict[str, tuple[str, Callable[[str], bool]]]
PODE_KEYS: KeyTable = {NAV_FAIL: (FORCE_CONDITION, _count), ERROR: (FORCE_STATE, lambda _v: True)}


@dataclass(frozen=True)
class Reply:
    accepted: bool
    reason: str = ""
    detail: str = ""


# ---- 로봇 노드가 마지막으로 판단하는 관리 명령 ----
class AdminState:
    def __init__(self, robot_id: str, boot_id: str, estop_required: bool = False,
                 keys: KeyTable | None = PODE_KEYS):
        self.robot_id = robot_id
        self.boot_id = boot_id
        self.keys = keys  # None이면 kind만 본다(키 표가 없는 로봇)
        self.lock = True
        self.mode = BOOT_MODE
        self.forced_values: dict[str, str] = {}
        # 비상정지 값. None은 아직 모름(정지와 같음), 확인을 끄면 처음부터 False
        self.estop: bool | None = None if estop_required else False
        self._error_kept: str | None = None  # 비상정지 전부터 ERROR였던 사유
        self.last_request_id = ""
        self._seen: OrderedDict[str, tuple[float, Reply]] = OrderedDict()

    @property
    def forced(self) -> list[str]:
        """상태 forced 칸: 강제 중인 key 목록."""
        return list(self.forced_values)

    # ---- 비상정지(contract 1.10): 값을 모르면 정지와 같다 ----
    @property
    def estopped(self) -> bool:
        return self.estop is not False

    def set_estop(self, active: bool) -> bool:
        """받은 값을 넣고 바뀌었으면 True. 정지하면 강제 값을 모두 지운다."""
        if self.estop is bool(active):
            return False
        self.estop = bool(active)
        if self.estop:
            if ERROR in self.forced_values:
                self._error_kept = self.forced_values[ERROR]
            self.forced_values.clear()
        return True

    @property
    def error(self) -> str | None:
        """ERROR면 그 사유: 강제 값이나, 비상정지 전부터 ERROR였던 것. 아니면 None."""
        return self.forced_values.get(ERROR, self._error_kept)

    def _clear_forced(self, key: str = "") -> None:
        if key:
            self.forced_values.pop(key, None)
        else:
            self.forced_values.clear()
        if key in ("", ERROR):
            self._error_kept = None

    def _stopped_or_other(self, robot_id: str) -> Reply | None:
        """대상 확인 → 비상정지 차례로 본 거절. 모드는 그다음에 본다(IR-72)."""
        if robot_id != self.robot_id:
            return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
        if self.estopped:
            return Reply(False, ESTOP, "the emergency stop is on" if self.estop
                         else "no emergency stop value received yet")
        return None

    def set_lock(self, request_id: str, robot_id: str, locked: bool, stopped: bool,
                 now: float) -> Reply:
        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            if bool(locked) == self.lock:
                return Reply(True)
            if not stopped:
                return Reply(False, NOT_STOPPED, "the robot has a goal")
            self.lock = bool(locked)
            return Reply(True)
        return self._once(request_id, now, judge)

    def set_mode(self, request_id: str, mode: str, now: float) -> Reply:
        def judge() -> Reply:
            if mode not in MODES:
                return Reply(False, MODE_MISMATCH, f"unknown mode {mode!r}")
            self.mode = mode
            if mode != TEST_MODE:
                self._clear_forced()  # IR-63: 강제 값은 시험 모드에서만 산다
            return Reply(True)
        return self._once(request_id, now, judge)

    def charge_end(self, request_id: str, robot_id: str, battery_pct: float,
                   now: float) -> Reply:
        def judge() -> Reply:
            refused = self._stopped_or_other(robot_id)
            if refused is not None:
                return refused
            if self.mode != TEST_MODE:
                return Reply(False, NOT_TEST_MODE, f"mode is {self.mode}")
            if battery_pct < CHARGE_END_MIN_PCT:
                return Reply(False, BATTERY_LOW, f"battery {battery_pct:.0f}%")
            return Reply(True)
        return self._once(request_id, now, judge)

    # ---- IR-63: 시험 모드에서만 표에 있는 key → value 강제, CLEAR는 그 key(빈 key면 모두) 지움 ----
    def force(self, request_id: str, robot_id: str, kind: str, key: str, value: str,
              now: float) -> Reply:
        def judge() -> Reply:
            refused = self._stopped_or_other(robot_id)
            if refused is not None:
                return refused
            if not self._in_test():
                return Reply(False, NOT_TEST_MODE, f"mode is {self.mode}")
            if kind == FORCE_CLEAR:
                self._clear_forced(key)
            elif not self._known(kind, key, value):
                return Reply(False, NOT_FOUND, f"unknown {kind} {key}={value!r}")
            else:
                self.forced_values[key] = value
            self._on_forced(kind, key, value)
            return Reply(True)
        return self._once(request_id, now, judge)

    def _known(self, kind: str, key: str, value: str) -> bool:
        if self.keys is None:
            return kind in (FORCE_CONDITION, FORCE_STATE)
        entry = self.keys.get(key)
        return entry is not None and entry[0] == kind and entry[1](value)

    def _in_test(self) -> bool:
        return self.mode == TEST_MODE

    def _on_forced(self, kind: str, key: str, value: str) -> None:
        """받은 강제 입력을 로봇에 반영할 자리(가짜 팔이 쓴다)."""

    # ---- nav_fail: 이동을 시작할 때 하나 쓴다. 0이 되면 키를 지운다 ----
    def take_nav_fail(self) -> bool:
        left = int(self.forced_values.get(NAV_FAIL, "0"))
        if left <= 0:
            return False
        if left == 1:
            self.forced_values.pop(NAV_FAIL)
        else:
            self.forced_values[NAV_FAIL] = str(left - 1)
        return True

    # ---- IR-20 · IR-21: 같은 request_id는 한 번만 반영하고 같은 답 ----
    def _once(self, request_id: str, now: float, judge) -> Reply:
        self._forget(now)
        if request_id and request_id in self._seen:
            return self._seen[request_id][1]
        reply = judge()
        if request_id:
            self._seen[request_id] = (now, reply)
            while len(self._seen) > REMEMBER_COUNT:
                self._seen.popitem(last=False)
            if reply.accepted:
                self.last_request_id = request_id
        return reply

    def _forget(self, now: float) -> None:
        while self._seen and now - next(iter(self._seen.values()))[0] > REMEMBER_S:
            self._seen.popitem(last=False)
