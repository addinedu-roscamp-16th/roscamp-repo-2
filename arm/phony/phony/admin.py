# ---- 팀 코드 사본 (수정하지 않음) ----
# 원본: addinedu-roscamp-16th/roscamp-repo-2 origin/dev 59e063b (2026-12-03)
#       pode/pode_fsm/pode_fsm/admin.py
# 락 · 모드 · 강제 값 · request_id 중복 기억(IR-20 · IR-21 · IR-63)을 Pode와 같게 쓰려고 복사했다.
# 바구니를 쥔 채 락 해제(HOLDING_ITEM)는 이 파일에 없어서 swap_node.py에서 먼저 확인한다.

# ---- 관리 명령 상태: 락, 운영 모드, 강제 값, 요청 번호 기억 ----
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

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
REMEMBER_COUNT = 32
REMEMBER_S = 60.0
CHARGE_END_MIN_PCT = 35.0


@dataclass(frozen=True)
class Reply:
    accepted: bool
    reason: str = ""
    detail: str = ""


# ---- 로봇 노드가 마지막으로 판단하는 관리 명령 ----
class AdminState:
    def __init__(self, robot_id: str, boot_id: str):
        self.robot_id = robot_id
        self.boot_id = boot_id
        self.lock = True
        self.mode = BOOT_MODE
        self.forced_values: dict[str, str] = {}
        self.last_request_id = ""
        self._seen: OrderedDict[str, tuple[float, Reply]] = OrderedDict()

    @property
    def forced(self) -> list[str]:
        """상태 forced 칸: 강제 중인 key 목록."""
        return list(self.forced_values)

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
            return Reply(True)
        return self._once(request_id, now, judge)

    def charge_end(self, request_id: str, robot_id: str, battery_pct: float,
                   now: float) -> Reply:
        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            if self.mode != TEST_MODE:
                return Reply(False, NOT_TEST_MODE, f"mode is {self.mode}")
            if battery_pct < CHARGE_END_MIN_PCT:
                return Reply(False, BATTERY_LOW, f"battery {battery_pct:.0f}%")
            return Reply(True)
        return self._once(request_id, now, judge)

    # ---- IR-63: 시험 모드에서만 key → value 강제, CLEAR는 그 key(빈 key면 모두) 지움 ----
    def force(self, request_id: str, robot_id: str, kind: str, key: str, value: str,
              now: float) -> Reply:
        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            if self.mode != TEST_MODE:
                return Reply(False, NOT_TEST_MODE, f"mode is {self.mode}")
            if kind == FORCE_CLEAR:
                if key:
                    self.forced_values.pop(key, None)
                else:
                    self.forced_values.clear()
            elif kind in (FORCE_CONDITION, FORCE_STATE):
                self.forced_values[key] = value
            else:
                return Reply(False, NOT_FOUND, f"unknown kind {kind!r}")
            return Reply(True)
        return self._once(request_id, now, judge)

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
