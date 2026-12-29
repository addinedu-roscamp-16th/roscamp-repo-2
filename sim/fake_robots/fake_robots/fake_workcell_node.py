"""FakeWorkcell: arm_left, arm_right를 뒤에 둔 fill_basket 서버.

요청한 물건은 그 종류의 재고가 있는 팔에 간다. 두 팔이 동시에 집지만
잠금 하나로 바구니 공간(PLACING)에는 한 팔만 들어간다.

강제 입력(명세 4.4 끝)은 받은 팔에만 걸린다. 받는 조건은 두 팔 모두 TEST다.
- ERROR: 그 팔이 쥔 채 ERROR로 멈추고 담기 목표는 CANCELED. 다른 팔은 취소 때처럼 하던 것만 놓고 멈춘다.
  지운 뒤 fault_resolved로 풀린다.
- PAUSED: 그 팔이 PAUSED로 멈추고 담기 목표는 남는다. 다른 팔은 제 몫을 계속한다.
  지운 뒤 [복구](set_pause false)로 남은 상품을 담고, 멈출 때 쥐고 있던 상품은 uncertain이 된다.
- hide_kind: 그 팔이 그 종류를 못 본다. 다른 팔로도 모자라면 하나도 집지 않고 RECOGNITION_ERROR로 끝낸다.

실물 Phody와 다른 점: 실물은 강제 값과 멈춤이 두 팔 공용이고, 움직이던 중 멈추면 [복구] 전에 fault_resolved가 필요하다.
[복구]는 실물처럼 어느 팔로 받아도 멈춘 팔을 모두 푼다.
"""
from __future__ import annotations

import json
import math
import random
import threading
import time
import uuid
from collections import Counter
from functools import partial

import rclpy
from fleet_core.common.commands import REJECT_NOT_READY
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.action import FillBasket
from fleet_interfaces.msg import ArmState, OrderItem
from fleet_interfaces.srv import RobotCommand, SetMode, SetPause
from pode_fsm.admin import FORCE_STATE, MODE_MISMATCH, NOT_STOPPED
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from fake_robots.fake_admin import (
    ERROR,
    HIDE_KIND,
    PAIR_ARM_KEYS,
    PAUSED,
    FakeAdmin,
    Reply,
    answer,
    mount_force,
)
from fake_robots.common import (
    STOCK_TOPIC,
    ScenarioClock,
    load_contract_param,
    load_scenario_param,
    load_site_param,
    station_with_action,
)
from fake_robots.motion import ArmFaults, abort_at_shutdown, finish_action

ERROR_HOLD_S = 2.0
REASON_ARM_FAULT = "ARM_FAULT"
REASON_CANCELED = "CANCELED"
REASON_OPERATOR_ABORT = "OPERATOR_ABORT"
REASON_RECOGNITION = "RECOGNITION_ERROR"
LOCK_POLL_S = 0.01
STATE_IDLE = "IDLE"
STATE_PICKING = "PICKING"
STATE_PLACING = "PLACING"
STATE_ERROR = "ERROR"
RESUME_SAME_PRESS_S = 2.0  # 실제 초. 두 팔에 나눠 온 같은 [복구]
STATE_PERIOD_S = 0.2  # IR-34: 초당 5번
RESULT_FIRST_S = 0.1  # 실제 초. 고장 결과가 관제에 먼저 닿은 뒤 ERROR를 보인다
ERROR_FIRST_S = 0.5  # 실제 초. 강제 ERROR는 상태가 관제에 먼저 닿은 뒤 결과를 낸다

STOCK_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)


def order_items(counts: Counter) -> list[OrderItem]:
    return [OrderItem(kind=kind, count=count) for kind, count in sorted(counts.items()) if count]


class _Run:
    """팔 스레드가 처리하는 동안의 채움 목표 하나."""

    def __init__(self, handle):
        self.handle = handle
        self.placed: Counter = Counter()
        self.uncertain: Counter = Counter()  # 놓다가 끊겨 쥔 채 남은 상품
        self.errored: list[str] = []  # 이 목표에서 고장 난 팔
        self.fault = threading.Event()
        self.abort = threading.Event()  # 운영자 강제 종료: 두 팔 모두 멈추고 팔은 ERROR가 아니다
        self.halt = threading.Event()  # 강제 ERROR: 목표는 CANCELED
        self.stopped: set[str] = set()  # 강제 ERROR를 받아 쥔 채 멈추는 팔
        self.dropped = False  # 멈출 때 쥐고 있던 상품을 [복구]가 내려놓았다
        self.lock = threading.Lock()


class FakeWorkcellNode(Node):
    def __init__(self, parameter_overrides=None, **kwargs):
        super().__init__("fake_workcell", parameter_overrides=parameter_overrides, **kwargs)
        # true면 실물 Phody처럼 두 팔 모드가 UNKNOWN이거나 서로 다를 때
        # 담기를 MODE_MISMATCH로 끝낸다(IR-72)
        self.declare_parameter("mode_gate", True)
        self._mode_gate = bool(self.get_parameter("mode_gate").value)
        contract = load_contract_param(self)
        site = load_site_param(self)
        scenario = load_scenario_param(self, site)
        self._arms = list(station_with_action(site, "fill").arms)
        self._cfg = scenario.arm
        self._faults = ArmFaults(scenario.faults)
        self._rng = random.Random(f"{scenario.seed}-workcell")
        self._sc = ScenarioClock(self)
        self._stock = {arm: Counter(scenario.stock.get(arm, {})) for arm in self._arms}
        self._stock_lock = threading.Lock()
        self._busy_lock = threading.Lock()
        self._busy = False
        self._alive = True
        # 실제 서버도 지킬 규칙: 이 잠금을 쥔 쪽만 PLACING이 될 수 있다.
        self._basket_space = threading.Lock()
        self._state_lock = threading.Lock()
        self._state = dict.fromkeys(self._arms, STATE_IDLE)
        self._error_until = dict.fromkeys(self._arms, 0.0)
        self._resolved_n = dict.fromkeys(self._arms, 0)  # fault_resolved로 ERROR를 푼 횟수
        self._forced_err: set[str] = set()  # 강제 ERROR로 멈춘 팔. fault_resolved까지 남는다
        self._paused: set[str] = set()  # PAUSED로 멈춘 팔. [복구]까지 남는다
        self._resumed_at = -math.inf
        self._holding = dict.fromkeys(self._arms, False)  # 강제 ERROR · PAUSED로 쥔 채 멈췄다
        self._run: _Run | None = None
        self._cancel_at: float | None = None
        self._boot_id = str(uuid.uuid4())
        self._order_id = ""
        self._placed = dict.fromkeys(self._arms, 0)
        # 팔마다 pode_fsm과 같은 규칙의 운영 모드와 요청 번호 기억(IR-72).
        # 강제 값은 팔마다 따로이고 두 팔이 모두 TEST일 때만 받는다
        self._admin = {arm: FakeAdmin(arm, self._boot_id, keys=PAIR_ARM_KEYS,
                                      testing=self._both_test,
                                      on_force=partial(self._on_force, arm))
                       for arm in self._arms}
        self._admin_lock = threading.Lock()
        for arm in self._arms:
            self.create_service(SetMode, contract.name("robot_set_mode", robot=arm),
                                lambda req, res, a=arm: self._on_set_mode(a, req, res))
            mount_force(self, contract, self._admin[arm], self._admin_lock)
            # [장애 처리 완료]: ERROR를 푼다
            self.create_service(RobotCommand, contract.name("arm_fault_resolved", arm=arm),
                                lambda req, res, a=arm: self._on_fault_resolved(a, req, res))
            self.create_service(SetPause, contract.name("arm_set_pause", arm=arm),
                                lambda req, res, a=arm: self._on_set_pause(a, req, res))
        self._state_pubs = {
            arm: self.create_publisher(ArmState, contract.name("arm_state", arm=arm),
                                       to_ros_qos(contract.qos("arm_state")))
            for arm in self._arms}
        self.create_timer(STATE_PERIOD_S, self._publish_states)

        self._stock_pubs = {
            arm: self.create_publisher(String, STOCK_TOPIC.format(arm=arm), STOCK_QOS)
            for arm in self._arms}
        self._server = ActionServer(
            self, FillBasket, contract.name("fill_basket"),
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=self._on_cancel,
            callback_group=ReentrantCallbackGroup())
        self.create_timer(0.5, self._tick)
        for arm in self._arms:
            self._publish_stock(arm)

    def stop(self) -> None:
        self._alive = False

    def destroy_node(self):
        self.stop()
        self._server.destroy()
        return super().destroy_node()

    def _running(self) -> bool:
        return self._alive and rclpy.ok()

    # ---- 상태와 재고 ----

    def _set_state(self, arm: str, state: str) -> None:
        with self._state_lock:
            if arm not in self._forced_err:
                self._state[arm] = state

    def _tick(self) -> None:
        t = self._sc.now()
        for arm in self._arms:
            if self._state[arm] == STATE_ERROR and t >= self._error_until[arm]:
                self._set_state(arm, STATE_IDLE)

    def _on_set_mode(self, arm, request, response):
        with self._admin_lock:
            reply = self._admin[arm].set_mode(request.request_id, request.mode,
                                              time.monotonic())
        return answer(response, request.request_id, reply)

    def _both_test(self) -> bool:
        """두 팔 모두 TEST인가. _admin_lock 안에서 불린다."""
        return all(self._admin[arm].mode == "TEST" for arm in self._arms)

    def _on_force(self, arm: str, kind: str, key: str, _value: str) -> None:
        """강제 ERROR · PAUSED: 받은 팔만 쥔 채 멈춘다. 지워도 fault_resolved · [복구]까지 남는다."""
        if kind != FORCE_STATE:
            return
        with self._state_lock:
            if key == PAUSED:
                self._paused.add(arm)
                return
            self._forced_err.add(arm)
            self._error_until[arm] = math.inf
            self._state[arm] = STATE_ERROR
            if self._run is not None:  # 결과 직전 _run 비우기와 같은 잠금
                self._run.stopped.add(arm)
                self._run.halt.set()

    def _on_set_pause(self, arm, request, response):
        judge = self._pause_all if request.paused else self._resume_all
        with self._admin_lock:
            reply = self._admin[arm].set_pause(request.request_id, time.monotonic(), judge)
        response.accepted, response.reason = reply.accepted, reply.reason
        response.request_id, response.detail = request.request_id, reply.detail
        return response

    def _pause_all(self) -> Reply:
        with self._state_lock:
            self._paused.update(self._arms)
        return Reply(True)

    def _resume_all(self) -> Reply:
        """[복구]: 멈춘 팔을 모두 푼다. 관제가 두 팔에 보내므로 2초 안의 둘째는 같은 것으로 본다."""
        if any(PAUSED in admin.forced_values for admin in self._admin.values()):
            return Reply(False, REJECT_NOT_READY, "forced PAUSED; clear first")
        with self._state_lock:
            if self._forced_err:
                return Reply(False, REJECT_NOT_READY,
                             "forced ERROR; clear it, then fault_resolved")
            now = time.monotonic()
            if not self._paused:
                if now - self._resumed_at < RESUME_SAME_PRESS_S:
                    return Reply(True, "", "resume already requested by the other arm")
                return Reply(False, NOT_STOPPED, "no arm is paused")
            self._resumed_at = now
            for arm in self._paused:
                self._holding[arm] = False
                if self._state[arm] != STATE_ERROR:
                    self._state[arm] = STATE_IDLE
            self._paused.clear()
        return Reply(True)

    def _modes_match(self) -> bool:
        with self._admin_lock:
            modes = {self._admin[arm].mode for arm in self._arms}
        return len(modes) == 1 and "UNKNOWN" not in modes

    def _show_errors(self, arms: list[str], resolved: dict | None = None) -> None:
        # error_until_resolved면 실물처럼 fault_resolved까지 ERROR
        hold = math.inf if self._cfg.error_until_resolved else ERROR_HOLD_S
        for arm in arms:
            with self._state_lock:
                if resolved is not None and self._resolved_n[arm] != resolved[arm]:
                    continue  # 고장 뒤 보이기 전에 fault_resolved가 왔다
                self._error_until[arm] = self._sc.now() + hold
                self._state[arm] = STATE_ERROR

    def _on_fault_resolved(self, arm, request, response):
        response.request_id = request.request_id
        with self._admin_lock:
            forced = ERROR in self._admin[arm].forced_values
        if forced:
            # 실물 Phody처럼 강제 ERROR 키가 남아 있으면 풀지 않고 팔 상태도 그대로 둔다(F-25)
            response.accepted = False
            response.reason = REJECT_NOT_READY
            response.detail = "forced ERROR; clear first"
            return response
        with self._state_lock:
            self._resolved_n[arm] += 1
            self._error_until[arm] = 0.0
            self._forced_err.discard(arm)
            self._holding[arm] = False
            if self._state[arm] == STATE_ERROR:
                self._state[arm] = STATE_IDLE
        response.accepted = True
        response.request_id = request.request_id
        return response

    def _publish_states(self) -> None:
        # 두 팔 모두 락 잠김, 모드는 set_mode 전까지 UNKNOWN(IR-72). 놓는 동안 상품을 쥐고 있다
        stamp = self.get_clock().now().to_msg()
        for arm in self._arms:
            with self._state_lock:
                state = self._state[arm]
                holding = state == STATE_PLACING or self._holding[arm]
                if arm in self._paused and state != STATE_ERROR:
                    state = PAUSED
            with self._admin_lock:
                admin = self._admin[arm]
                mode, last_id, forced = admin.mode, admin.last_request_id, admin.forced
            detail = REASON_ARM_FAULT if state == STATE_ERROR else ""
            if state == PAUSED and PAUSED in forced:
                detail = "FORCED"
            self._state_pubs[arm].publish(ArmState(
                arm_id=arm, boot_id=self._boot_id, state=state,
                detail=detail, lock=True,
                gripper=ArmState.GRIPPER_CLOSED if holding else ArmState.GRIPPER_OPEN,
                holding=holding, order_id=self._order_id, placed_total=self._placed[arm],
                mode=mode, last_request_id=last_id, forced=forced, stamp=stamp))

    def _publish_stock(self, arm: str) -> None:
        with self._stock_lock:
            data = json.dumps({k: c for k, c in self._stock[arm].items() if c > 0})
        self._stock_pubs[arm].publish(String(data=data))

    def _change_stock(self, arm: str, kind: str, delta: int) -> None:
        with self._stock_lock:
            self._stock[arm][kind] += delta
        self._publish_stock(arm)

    # ---- 계획 ----

    def _plan(self, items, hidden: dict[str, str]) -> tuple[dict[str, list[str]], Counter]:
        """요청한 물건을 그 종류가 가장 많은 팔에 준다. 나머지는 missing이다. hidden은 못 보는 종류다."""
        with self._stock_lock:
            left = {arm: Counter(self._stock[arm]) for arm in self._arms}
        for arm, kind in hidden.items():
            left[arm][kind] = 0
        units: dict[str, list[str]] = {arm: [] for arm in self._arms}
        missing: Counter = Counter()
        for item in items:
            for _ in range(max(item.count, 0)):
                arm = max(self._arms, key=lambda a: left[a][item.kind])
                if left[arm][item.kind] <= 0:
                    missing[item.kind] += 1
                    continue
                left[arm][item.kind] -= 1
                units[arm].append(item.kind)
        return units, missing

    def _hidden(self) -> dict[str, str]:
        """강제 hide_kind를 받은 팔과 그 팔이 못 보는 종류."""
        with self._admin_lock:
            return {arm: admin.forced_values[HIDE_KIND] for arm, admin in self._admin.items()
                    if HIDE_KIND in admin.forced_values}

    def _plan_aborts(self, units: dict[str, list[str]]) -> dict[str, tuple[int, bool]]:
        """이 목표에서 강제 종료로 멈출 팔과 (몇 번째 물건 전인지, 집은 채인지)."""
        t = self._sc.now()
        aborts = {}
        for arm in self._arms:
            at = self._faults.take_operator_abort(arm, t, len(units[arm]))
            if at is not None:
                aborts[arm] = at
        return aborts

    def _plan_failures(self, units: dict[str, list[str]]) -> dict[str, int]:
        """이 목표에서 실패할 팔과, 그 팔의 몇 번째 물건 전인지."""
        t = self._sc.now()
        fail_at = {}
        for arm in self._arms:
            at = self._faults.take_arm_fail(arm, t, len(units[arm]))
            if at is not None:
                fail_at[arm] = at
        planned = [(arm, i) for arm in self._arms for i in range(len(units[arm]))]
        if planned and self._rng.random() < self._cfg.fail_rate:
            arm, i = self._rng.choice(planned)
            fail_at[arm] = min(i, fail_at.get(arm, i))
        return fail_at

    # ---- 목표 ----

    def _on_goal(self, _request):
        with self._busy_lock:
            if self._busy:
                return GoalResponse.REJECT
            self._busy = True
        return GoalResponse.ACCEPT

    def _on_cancel(self, _handle):
        if self._cancel_at is None:
            self._cancel_at = self._sc.now()
        return CancelResponse.ACCEPT

    def _refuse(self, handle, reason: str, missing: Counter | None = None):
        """하나도 집지 않고 끝낸다. missing이 없으면 요청한 전부다."""
        if missing is None:
            missing = Counter()
            for item in handle.request.items:
                missing[item.kind] += max(item.count, 0)
        with self._busy_lock:
            self._busy = False
        if self._running():
            handle.abort()
        else:
            abort_at_shutdown(handle)
        return FillBasket.Result(success=False, placed=[], missing=order_items(missing),
                                 reason=reason, placed_confirmed=[], uncertain=[])

    def _execute(self, handle):
        if self._mode_gate and not self._modes_match():
            return self._refuse(handle, MODE_MISMATCH)
        with self._state_lock:
            paused = bool(self._paused)
        if paused:
            return self._refuse(handle, REJECT_NOT_READY)
        hidden = self._hidden()
        units, missing = self._plan(handle.request.items, hidden)
        if any(missing[kind] for kind in hidden.values()):
            return self._refuse(handle, REASON_RECOGNITION, missing)
        self._cancel_at = None
        self._order_id = handle.request.order_id
        self._placed = dict.fromkeys(self._arms, 0)
        fail_at = self._plan_failures(units)
        abort_at = self._plan_aborts(units)
        run = _Run(handle)
        with self._state_lock:
            self._run = run
            if self._forced_err:
                run.stopped.update(self._forced_err)
                run.halt.set()  # 강제 ERROR 중에 온 목표는 담지 않는다
        workers = [threading.Thread(target=self._work,
                                    args=(run, arm, units[arm], fail_at.get(arm),
                                          abort_at.get(arm)), daemon=True)
                   for arm in self._arms if units[arm]]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        if handle.is_cancel_requested and self._cancel_at is not None:
            # 실제 팔은 멈추는 데 시간이 걸리고 그동안 서버는 바쁘다.
            self._sc.sleep_until(self._cancel_at + self._cfg.cancel_seconds, self._running)
        with self._state_lock:
            self._run = None  # 이 뒤에 온 강제 ERROR는 끝난 목표 뒤의 일이다
        if run.halt.is_set():
            time.sleep(ERROR_FIRST_S)  # ERROR를 본 관제에는 늦은 결과다

        planned = sum(len(u) for u in units.values())
        complete = sum(run.placed.values()) == planned
        dropped = run.dropped and sum((run.placed + run.uncertain).values()) == planned
        success = complete and not run.fault.is_set()
        reason = ""
        if run.abort.is_set():
            reason = REASON_OPERATOR_ABORT  # 강제 종료 > 팔 고장 > 취소
            success = False
        elif run.fault.is_set():
            reason = REASON_ARM_FAULT
        elif dropped and not run.halt.is_set():
            success = False  # 모두 처리했지만 [복구]가 내려놓은 것이 있다. 실물처럼 사유는 비운다
        elif not complete or run.halt.is_set():
            reason = REASON_CANCELED  # 강제 ERROR로 멈춘 목표도 취소다
            success = False
        # `missing`은 서버가 시도를 마쳤을 때만 확정이다. 재시도하면 다시 계산한다.
        result = FillBasket.Result(
            success=success, placed=order_items(run.placed),
            missing=order_items(missing) if success else [], reason=reason,
            placed_confirmed=order_items(run.placed), uncertain=order_items(run.uncertain))
        self._order_id = ""
        with self._busy_lock:
            self._busy = False
        if self._running():
            finish_action(handle, success)
        else:
            abort_at_shutdown(handle)
        if run.errored:
            # 재시도할 고장으로 받도록 결과가 나간 뒤 ERROR를 보인다
            timer = threading.Timer(RESULT_FIRST_S, self._show_errors,
                                    (run.errored, dict(self._resolved_n)))
            timer.daemon = True
            timer.start()
        return result

    def _go_on(self, run: _Run) -> bool:
        return (self._running() and not run.fault.is_set() and not run.abort.is_set()
                and not run.halt.is_set() and not run.handle.is_cancel_requested)

    def _work(self, run: _Run, arm: str, kinds: list[str], fail_at: int | None,
              abort: tuple[int, bool] | None = None) -> None:
        half = self._cfg.seconds_per_item / 2
        for i, kind in enumerate(kinds):
            if not self._go_on(run):
                break
            if abort is not None and abort[0] == i and not abort[1]:
                run.abort.set()  # 놓은 것만 남기고 두 팔이 함께 멈춘다. 팔은 idle로 돌아간다
                break
            if fail_at == i:
                run.fault.set()
                run.errored.append(arm)
                return
            if not self._pick(run, arm, half):
                break
            self._change_stock(arm, kind, -1)
            if abort is not None and abort[0] == i:
                with run.lock:
                    run.uncertain[kind] += 1  # 집은 채 멈췄다
                run.abort.set()
                break
            if not self._enter_basket_space(run, arm):
                if arm not in run.stopped and not self._is_paused(arm) and not self._go_on(run):
                    self._change_stock(arm, kind, +1)  # 바구니에 못 닿았으니 선반으로 되돌린다
                    break
                if self._hold(run, arm, kind):
                    continue
                return
            try:
                self._set_state(arm, STATE_PLACING)
                def free():
                    return (self._running() and arm not in run.stopped
                            and not self._is_paused(arm))
                # sleep_until은 때가 된 뒤 다시 보지 않으므로 끝에 한 번 더 본다
                placed = self._sc.sleep_until(self._sc.now() + half, free) and free()
                # 바구니 위에서 멈췄으면 [복구]까지 바구니 공간을 비우지 않는다
                resumed = placed or self._hold(run, arm, kind)
                self._set_state(arm, STATE_IDLE)
            finally:
                self._basket_space.release()
            if not placed:
                if resumed:
                    continue
                return
            with run.lock:
                run.placed[kind] += 1
                total = sum(run.placed.values())
                snapshot = Counter(run.placed)  # 두 팔 합친 종류별 누적. 잠금 밖에서 읽지 않는다
            self._placed[arm] += 1
            # contract 1.5: placed = 이 목표의 종류별 누적(두 팔 합, 0인 종류 뺌, 합 = placed_total).
            # 실물 Phody와 같은 모양이라 fleet은 이 값을 담기 진행 · 팔 재시작 기록에 그대로 쓴다
            run.handle.publish_feedback(FillBasket.Feedback(
                arm_id=arm, phase="PLACED", placed_total=total,
                placed=order_items(snapshot)))
        self._set_state(arm, STATE_IDLE)

    def _is_paused(self, arm: str) -> bool:
        with self._state_lock:
            return arm in self._paused

    def _pick(self, run: _Run, arm: str, seconds: float) -> bool:
        """하나를 집는다. 집는 중 PAUSED면 [복구] 뒤 처음부터 다시 집는다. 목표가 끝나면 False."""
        while self._go_on(run):
            self._set_state(arm, STATE_PICKING)
            if self._sc.sleep_until(self._sc.now() + seconds,
                                    lambda: self._go_on(run) and not self._is_paused(arm)):
                return True
            self._wait_resume(run, arm)
        return False

    def _wait_resume(self, run: _Run, arm: str) -> bool:
        while self._go_on(run) and self._is_paused(arm):
            time.sleep(LOCK_POLL_S)
        return self._go_on(run)

    def _hold(self, run: _Run, arm: str, kind: str) -> bool:
        """쥔 채 멈춘다: 그 상품은 uncertain. PAUSED면 [복구]를 기다려 이어 갈 수 있으면 True."""
        with run.lock:
            run.uncertain[kind] += 1
        with self._state_lock:
            # 그새 풀렸으면 쥔 것으로 남기지 않는다
            if arm in self._forced_err or arm in self._paused:
                self._holding[arm] = True
        if arm in run.stopped or not self._wait_resume(run, arm):
            return False
        run.dropped = True
        return True

    def _enter_basket_space(self, run: _Run, arm: str) -> bool:
        while self._go_on(run) and not self._is_paused(arm):
            if self._basket_space.acquire(timeout=LOCK_POLL_S):
                return True
        return False


def main(args=None):
    rclpy.init(args=args)
    node = FakeWorkcellNode()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    except Exception:  # SIGINT가 메시지 수신 중에 떨어질 수 있다. 진짜 오류면 ROS가 아직 살아 있다
        if rclpy.ok():
            raise
    finally:
        node.stop()
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
