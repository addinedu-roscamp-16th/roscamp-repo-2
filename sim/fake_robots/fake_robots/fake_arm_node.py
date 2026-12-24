"""FakeArm: 출고 팔. 트레이의 찬 바구니를 내리고 빈 바구니를 올린다.

stand_box_enabled(기본 true)이면 RL 상품 상자 세우기 · 적재(StandBox, contract 1.11)와 준비 상태
/arm_ship/stand_state도 연다(설계 6판 9장). 교환과 바쁨을 함께 쓴다. RL 운영에서는 실물 세우기 노드가 이 이름을
열므로 false로 켠다(설계 4-3). home_pending 뒤의 막힘 흉내와 강제 입력 키는 없다.
"""
from __future__ import annotations

import random
import threading
import time
import uuid

import rclpy
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.action import StandBox, SwapBasket
from fleet_interfaces.msg import ArmState
from fleet_interfaces.srv import SetMode
from pode_fsm.admin import BOOT_MODE, MODE_MISMATCH
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from fake_robots.common import (
    ScenarioClock,
    load_contract_param,
    load_scenario_param,
    load_site_param,
    node_name,
    station_with_action,
)
from fake_robots.fake_admin import SHIP_ARM_KEYS, SWAP_FAIL, FakeAdmin, mount_force
from fake_robots.motion import ArmFaults, abort_at_shutdown, finish_action

ERROR_HOLD_S = 2.0
REASON_ARM_FAULT = "ARM_FAULT"
REASON_PUT_EMPTY = "PUT_EMPTY_FAILED"
REASON_CANCELED = "CANCELED"
STATE_IDLE = "IDLE"
STATE_SWAPPING = "SWAPPING"
STATE_ERROR = "ERROR"
# 강제 swap_fail의 단계별 사유(요청서 2-2)
FORCED_REASONS = {"TAKE_FULL": "PICK_FAILED", "PUT_EMPTY": "RECOGNITION_ERROR"}
STATE_PERIOD_S = 0.2  # IR-34: 초당 5번
RESULT_FIRST_S = 0.1  # 실제 초. 고장 결과가 관제에 먼저 닿은 뒤 ERROR를 보인다
STAND_KINDS = ("box_blue",)
STAND_REMEMBERED = 32  # 같은 request_id에 돌려줄 최근 결과 수(실제 세우기 노드와 같음)
SB = StandBox.Result
STAND_PHASES = ("DETECTING", "STANDING", "VERIFYING", "PICKING", "LOADING", "RETURNING")
# 결과 값 → (실패하는 단계(None = 끝까지), reason, box_at, home_pending)
STAND_ENDS = {
    "ok": (None, "", SB.BOX_BASKET, False),
    "RECOGNITION_ERROR": ("DETECTING", SB.REASON_RECOGNITION_ERROR, SB.BOX_PLATE, False),
    "STAND_FAILED": ("VERIFYING", SB.REASON_STAND_FAILED, SB.BOX_PLATE, True),
    "PICK_FAILED": ("PICKING", SB.REASON_PICK_FAILED, SB.BOX_PLATE, True),
    "LOAD_MISS": ("LOADING", SB.REASON_PICK_FAILED, SB.BOX_UNKNOWN, True),
    "HELD_IN_GRIPPER": ("LOADING", SB.REASON_ARM_FAULT, SB.BOX_GRIPPER, True),
    "ARM_FAULT": ("STANDING", SB.REASON_ARM_FAULT, SB.BOX_UNKNOWN, True),
    "HOME_FAIL": ("RETURNING", "", SB.BOX_BASKET, True),  # 적재는 됨, HOME 확인 못 함
}


class FakeArmNode(Node):
    def __init__(self, parameter_overrides=None, **kwargs):
        super().__init__(node_name("fake_arm", "arm_id", parameter_overrides),
                         parameter_overrides=parameter_overrides, **kwargs)
        self.declare_parameter("arm_id", "arm_ship")
        self.arm_id = self.get_parameter("arm_id").value
        contract = load_contract_param(self)
        site = load_site_param(self)
        scenario = load_scenario_param(self, site)
        if self.arm_id not in station_with_action(site, "swap").arms:
            raise ValueError(f"{self.arm_id} does not swap baskets, FakeWorkcell runs the others")
        self._cfg = scenario.arm
        self._faults = ArmFaults(scenario.faults)
        self._rng = random.Random(f"{scenario.seed}-{self.arm_id}")
        self._sc = ScenarioClock(self)
        self._lock = threading.Lock()
        self._alive = True
        self._busy = False
        self._state, self._error_until = STATE_IDLE, 0.0
        self._boot_id = str(uuid.uuid4())
        self._order_id = ""
        self._standing = False
        self._stand_answers = {}  # request_id → Result (끝난 목표만, 순서대로 STAND_REMEMBERED개)
        self._stand_next = 0  # 다음에 쓸 stand_outcomes 번호
        # pode_fsm과 같은 규칙의 운영 모드와 요청 번호 기억(IR-72), 강제 입력 swap_fail
        self._admin = FakeAdmin(self.arm_id, self._boot_id, keys=SHIP_ARM_KEYS)
        self.create_service(SetMode, contract.name("robot_set_mode", robot=self.arm_id),
                            self._on_set_mode)
        mount_force(self, contract, self._admin, self._lock)
        self._state_pub = self.create_publisher(
            ArmState, contract.name("arm_state", arm=self.arm_id),
            to_ros_qos(contract.qos("arm_state")))
        self.create_timer(STATE_PERIOD_S, self._publish_state)

        self._server = ActionServer(
            self, SwapBasket, contract.name("swap_basket", arm=self.arm_id),
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _gh: CancelResponse.ACCEPT,
            callback_group=ReentrantCallbackGroup())
        self.create_timer(0.5, self._tick)

        self.declare_parameter("stand_box_enabled", True)
        self._stand_server = None
        if self.get_parameter("stand_box_enabled").value:
            self._stand_pub = self.create_publisher(
                ArmState, contract.name("stand_state", arm=self.arm_id),
                to_ros_qos(contract.qos("stand_state")))
            self.create_timer(STATE_PERIOD_S, self._publish_stand_state)
            self._stand_server = ActionServer(
                self, StandBox, contract.name("stand_box", arm=self.arm_id),
                execute_callback=self._execute_stand,
                goal_callback=lambda _request: GoalResponse.ACCEPT,  # 못 하면 결과로 알린다(실제 노드와 같음)
                cancel_callback=lambda _gh: CancelResponse.ACCEPT,
                callback_group=ReentrantCallbackGroup())

    def stop(self) -> None:
        self._alive = False

    def destroy_node(self):
        self.stop()
        self._server.destroy()
        if self._stand_server is not None:
            self._stand_server.destroy()
        return super().destroy_node()

    def _running(self) -> bool:
        return self._alive and rclpy.ok()

    def _on_goal(self, _request):
        with self._lock:
            if self._busy:
                return GoalResponse.REJECT
            self._busy = True
        return GoalResponse.ACCEPT

    def _tick(self) -> None:
        if self._state == STATE_ERROR and self._sc.now() >= self._error_until:
            self._state = STATE_IDLE

    def _on_set_mode(self, request, response):
        with self._lock:
            reply = self._admin.set_mode(request.request_id, request.mode, time.monotonic())
        response.accepted = reply.accepted
        response.reason = reply.reason
        response.detail = reply.detail
        response.request_id = request.request_id
        return response

    def _show_error(self) -> None:
        self._error_until = self._sc.now() + ERROR_HOLD_S
        self._state = STATE_ERROR

    def _publish_state(self) -> None:
        # Phony는 락이 없어 lock은 늘 true, 모드는 set_mode 전까지 UNKNOWN(IR-72)
        state = self._state
        with self._lock:
            a = self._admin
            mode, last_id, forced = a.mode, a.last_request_id, a.forced
        self._state_pub.publish(ArmState(
            arm_id=self.arm_id, boot_id=self._boot_id, state=state,
            detail=REASON_ARM_FAULT if state == STATE_ERROR else "", lock=True,
            gripper=ArmState.GRIPPER_OPEN, order_id=self._order_id, mode=mode,
            last_request_id=last_id, forced=forced, stamp=self.get_clock().now().to_msg()))

    def _mode_mismatch(self, handle):
        """모드를 받기 전 교환 목표는 팔을 움직이지 않고 MODE_MISMATCH로 끝낸다(IR-72)."""
        with self._lock:
            self._busy = False
        if self._running():
            handle.abort()
        else:
            abort_at_shutdown(handle)
        return SwapBasket.Result(success=False, took_full=False, put_empty_done=False,
                                 reason=MODE_MISMATCH)

    def _failure_step(self, steps: list[str]) -> tuple[str | None, str]:
        """이 목표에서 실패할 단계와 이유. swap_partial은 항상 빈 바구니 단계를 친다."""
        with self._lock:
            forced = self._admin.forced_values.get(SWAP_FAIL)
        if forced in steps:
            return forced, FORCED_REASONS[forced]  # 지울 때까지 매번 실패
        if "PUT_EMPTY" in steps and self._faults.take_swap_partial(self._sc.now()):
            return "PUT_EMPTY", REASON_PUT_EMPTY
        if steps and self._rng.random() < self._cfg.fail_rate:
            return self._rng.choice(steps), REASON_ARM_FAULT
        return None, ""

    def _execute(self, handle):
        with self._lock:
            unknown = self._admin.mode == BOOT_MODE
        if unknown:
            return self._mode_mismatch(handle)
        req = handle.request
        self._order_id = req.order_id
        steps = (["TAKE_FULL"] if req.take_full else []) + (["PUT_EMPTY"] if req.put_empty else [])
        failing, fail_reason = self._failure_step(steps)
        done, reason = set(), ""
        step_s = self._cfg.swap_seconds / 2

        def keep_going():
            return self._running() and not handle.is_cancel_requested

        forced = failing is not None and fail_reason == FORCED_REASONS.get(failing)
        for step in steps:
            if not keep_going():
                reason = REASON_CANCELED
                break
            if forced and step == failing == "TAKE_FULL":
                reason = fail_reason  # 강제 TAKE_FULL: 팔이 움직이지 않는다
                break
            self._state = STATE_SWAPPING
            handle.publish_feedback(SwapBasket.Feedback(phase=step))
            if not self._sc.sleep_until(self._sc.now() + step_s, keep_going):
                reason = REASON_CANCELED
                break
            if step == failing:
                reason = fail_reason
                break
            done.add(step)
        self._state = STATE_IDLE
        success = not reason
        result = SwapBasket.Result(
            success=success, took_full="TAKE_FULL" in done, put_empty_done="PUT_EMPTY" in done,
            reason=reason)
        self._order_id = ""
        with self._lock:
            self._busy = False
        if self._running():
            finish_action(handle, success)
        else:
            abort_at_shutdown(handle)
        if failing is not None and reason == fail_reason and not forced:
            # 재시도할 고장으로 받도록 결과가 나간 뒤 ERROR를 보인다
            timer = threading.Timer(RESULT_FIRST_S, self._show_error)
            timer.daemon = True
            timer.start()
        return result


    # ---------------------------------------------------------------- StandBox (1.11)
    def _publish_stand_state(self) -> None:
        """실제 세우기 노드의 stand_state를 흉내: 바쁘지 않고 모드를 받았으면 IDLE."""
        with self._lock:
            mode, last_id, busy, standing = self._admin.mode, self._admin.last_request_id, self._busy, self._standing
        if standing:
            state, detail = ArmState.STATE_PICKING, ""
        elif busy:
            state, detail = STATE_SWAPPING, ""
        elif mode == BOOT_MODE:
            state, detail = STATE_ERROR, "MODE_UNKNOWN"
        else:
            state, detail = STATE_IDLE, ""
        self._stand_pub.publish(ArmState(
            arm_id=self.arm_id, boot_id=self._boot_id, state=state, detail=detail, lock=True,
            gripper="", order_id=self._order_id if standing else "", mode=mode,
            last_request_id=last_id, forced=[], stamp=self.get_clock().now().to_msg()))

    def _stand_refusal(self, goal):
        if goal.kind not in STAND_KINDS:
            return SB.REASON_UNKNOWN_TARGET
        if self._admin.mode == BOOT_MODE:
            return SB.REASON_MODE_MISMATCH
        if self._busy:
            return SB.REASON_NOT_READY
        return None

    def _end_stand(self, handle, result):
        if not self._running():
            abort_at_shutdown(handle)
        elif result.success:
            handle.succeed()
        elif result.reason == SB.REASON_CANCELED and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        return result

    def _execute_stand(self, handle):
        goal = handle.request
        with self._lock:
            known = self._stand_answers.get(goal.request_id) if goal.request_id else None
            problem = None if known else self._stand_refusal(goal)
            if known is None and problem is None:
                self._busy = self._standing = True
                self._order_id = goal.order_id
                outcomes = self._cfg.stand_outcomes
                outcome = outcomes[self._stand_next] if self._stand_next < len(outcomes) else "ok"
                self._stand_next += 1
        if known is not None:  # 끝난 번호는 처음 결과(IR-20)
            return self._end_stand(handle, known)
        if problem is not None:  # 시작하지 않은 번호는 기억하지 않는다
            return self._end_stand(handle, SB(success=False, reason=problem, box_at=SB.BOX_PLATE,
                                              home_pending=False))
        failing, reason, box_at, home_pending = STAND_ENDS[outcome]
        step_s = self._cfg.stand_seconds / len(STAND_PHASES)

        def keep_going():
            return self._running() and not handle.is_cancel_requested

        canceled_at = None
        for phase in STAND_PHASES:
            handle.publish_feedback(StandBox.Feedback(phase=phase))
            if not self._sc.sleep_until(self._sc.now() + step_s, keep_going):
                canceled_at = phase
                break
            if phase == failing:
                break
        if canceled_at is not None:  # 움직이기 시작한 뒤면 팔은 그 자리에 멈춤
            moved = canceled_at != "DETECTING"
            result = SB(success=False, reason=SB.REASON_CANCELED,
                        box_at=SB.BOX_UNKNOWN if moved else SB.BOX_PLATE, home_pending=moved)
        else:
            result = SB(success=not reason, reason=reason, box_at=box_at, home_pending=home_pending)
        with self._lock:
            self._busy = self._standing = False
            self._order_id = ""
            if goal.request_id:
                self._stand_answers[goal.request_id] = result
                while len(self._stand_answers) > STAND_REMEMBERED:
                    del self._stand_answers[next(iter(self._stand_answers))]
        return self._end_stand(handle, result)


def main(args=None):
    rclpy.init(args=args)
    node = FakeArmNode()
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
