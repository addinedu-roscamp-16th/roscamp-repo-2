"""가짜 로봇 쪽 관리 명령 서버: set_lock · force · charge_end · fault_resolved (IR-21 · IR-61).

pode_fsm.admin.AdminState(강제 입력 포함)에 팔 락과 장애 처리 완료를 더한다.
최근 32건의 request_id를 60초 기억하고 같은 답을 준다. mount()로 Pode든 팔이든 어느 노드에나 붙인다.
keys를 주면 강제 입력은 그 표의 키 · 값만 받는다(요청서 2-1 · 2-2, RQ-F4).
"""
from __future__ import annotations

import time
from collections.abc import Callable

from fleet_interfaces.srv import ForceInput, RobotCommand, SetLock
from pode_fsm.admin import (
    FORCE_CLEAR,
    FORCE_CONDITION,
    FORCE_STATE,
    MODE_MISMATCH,
    MODES,
    NOT_FOUND,
    NOT_TEST_MODE,
    TEST_MODE,
    UNKNOWN_TARGET,
    AdminState,
    Reply,
)

HOLDING_ITEM = "HOLDING_ITEM"
NAV_FAIL = "nav_fail"
ERROR = "ERROR"
SWAP_FAIL = "swap_fail"
SWAP_STEPS = ("TAKE_FULL", "PUT_EMPTY")


def _count(value: str) -> bool:
    return value.isascii() and value.isdigit() and int(value) >= 1


# ---- 강제 입력 키 표: key -> (kind, 값 검사) ----
PODE_KEYS = {NAV_FAIL: (FORCE_CONDITION, _count), ERROR: (FORCE_STATE, lambda _v: True)}
PAIR_ARM_KEYS = {ERROR: (FORCE_STATE, lambda _v: True)}
SHIP_ARM_KEYS = {SWAP_FAIL: (FORCE_CONDITION, lambda v: v in SWAP_STEPS)}


class FakeAdmin(AdminState):
    def __init__(self, robot_id: str, boot_id: str, keys: dict | None = None,
                 testing: Callable[[], bool] | None = None,
                 on_force: Callable[[str, str, str], None] | None = None):
        super().__init__(robot_id, boot_id)
        self.keys = keys  # None이면 kind만 본다(옛 동작)
        self._testing = testing  # 시험 모드 판단을 바꾼다(양팔: 두 팔 모두 TEST)
        self._on_force = on_force  # 받은 강제 값 반영: (kind, key, value)

    def set_mode(self, request_id: str, mode: str, now: float) -> Reply:
        """NORMAL로 바뀌면 강제 값을 모두 지운다(C-1). 같은 번호면 다시 지우지 않는다."""
        def judge() -> Reply:
            if mode not in MODES:
                return Reply(False, MODE_MISMATCH, f"unknown mode {mode!r}")
            self.mode = mode
            if mode != TEST_MODE:
                self.forced_values.clear()
            return Reply(True)
        return self._once(request_id, now, judge)

    def force(self, request_id: str, robot_id: str, kind: str, key: str, value: str,
              now: float) -> Reply:
        if self.keys is None:
            return super().force(request_id, robot_id, kind, key, value, now)

        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            testing = self._testing() if self._testing else self.mode == TEST_MODE
            if not testing:
                return Reply(False, NOT_TEST_MODE, f"mode is {self.mode}")
            if kind == FORCE_CLEAR:
                if key:
                    self.forced_values.pop(key, None)
                else:
                    self.forced_values.clear()
            else:
                entry = self.keys.get(key)
                if entry is None or entry[0] != kind or not entry[1](value):
                    return Reply(False, NOT_FOUND, f"unknown {kind} {key}={value!r}")
                self.forced_values[key] = value
            if self._on_force is not None:
                self._on_force(kind, key, value)
            return Reply(True)
        return self._once(request_id, now, judge)

    def take_nav_fail(self) -> bool:
        """nav_fail이 남았으면 하나 쓰고 True. 0이 되면 키를 지운다."""
        left = int(self.forced_values.get(NAV_FAIL, "0"))
        if left <= 0:
            return False
        if left == 1:
            self.forced_values.pop(NAV_FAIL)
        else:
            self.forced_values[NAV_FAIL] = str(left - 1)
        return True

    def set_lock_held(self, request_id, robot_id, locked, confirm_drop, stopped, holding,
                      now) -> Reply:
        """팔: 쥔 상품이 있으면 confirm_drop 없이는 풀지 않는다."""
        if not locked and holding and not confirm_drop and self.lock:
            return self._once(request_id, now, lambda: Reply(
                False, HOLDING_ITEM, "holding an item, confirm_drop first"))
        return self.set_lock(request_id, robot_id, locked, stopped, now)

    def fault_resolved(self, request_id, robot_id, now, clear: Callable | None = None) -> Reply:
        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            if clear is not None:
                clear()
            return Reply(True)
        return self._once(request_id, now, judge)


def _answer(response, request_id, reply: Reply):
    response.accepted, response.reason = reply.accepted, reply.reason
    response.request_id, response.detail = request_id, reply.detail
    return response


def mount(node, contract, admin: FakeAdmin, lock, group, stopped: Callable[[], bool],
          battery: Callable[[], float] | None = None, holding: Callable[[], bool] | None = None,
          on_fault_resolved: Callable[[], None] | None = None) -> list:
    """admin.robot_id 이름으로 계약의 로봇 쪽 관리 서버를 연다. 만든 서비스를 돌려준다."""
    rid = admin.robot_id

    def instances(key, field):
        entry = contract.entries[key]
        return entry.instances.get(field, contract.placeholders.get(field, []))

    def on_set_lock(request, response):
        with lock:
            reply = admin.set_lock_held(request.request_id, request.robot_id, request.locked,
                                        request.confirm_drop, stopped(),
                                        bool(holding and holding()), time.monotonic())
        return _answer(response, request.request_id, reply)

    def on_charge_end(request, response):
        with lock:
            reply = admin.charge_end(request.request_id, request.robot_id, float(battery()),
                                     time.monotonic())
        return _answer(response, request.request_id, reply)

    def on_fault(request, response):
        with lock:
            reply = admin.fault_resolved(request.request_id, request.robot_id, time.monotonic(),
                                         on_fault_resolved)
        return _answer(response, request.request_id, reply)

    services = []
    if rid in instances("robot_set_lock", "robot"):
        services.append(node.create_service(
            SetLock, contract.name("robot_set_lock", robot=rid), on_set_lock,
            callback_group=group))
    if rid in instances("robot_force", "robot"):
        services.append(mount_force(node, contract, admin, lock, group))
    if battery is not None and rid in instances("pode_charge_end", "pode"):
        services.append(node.create_service(
            RobotCommand, contract.name("pode_charge_end", pode=rid), on_charge_end,
            callback_group=group))
    if rid in instances("arm_fault_resolved", "arm"):
        services.append(node.create_service(
            RobotCommand, contract.name("arm_fault_resolved", arm=rid), on_fault,
            callback_group=group))
    return services


def mount_force(node, contract, admin: FakeAdmin, lock, group=None):
    """/{robot}/force 서버 하나를 연다."""
    def on_force(request, response):
        with lock:
            reply = admin.force(request.request_id, request.robot_id, request.kind, request.key,
                                request.value, time.monotonic())
        return _answer(response, request.request_id, reply)

    return node.create_service(ForceInput, contract.name("robot_force", robot=admin.robot_id),
                               on_force, callback_group=group)
