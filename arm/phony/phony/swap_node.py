# ---- Phony(출고 팔, arm_ship) ROS 2 노드 ----
#
# 원본: 포니 담당 test_ros_pick_place.py (출고, 2026-12-04 우리 PC에서 .80으로 시험) + vision_exc.py (입고, 시험 중).
# 기준: 팀 dev 59e063b (contract 1.4, 통신 규칙 v1.11), 관제 개발 안내 2026-12-03 (SH-F · SH-S · SH-T 번호).
#
# 여는 인터페이스 (이름 · QoS는 contract.yaml에서 읽음, IR-01):
#   /arm_ship/swap_basket  SwapBasket 액션      take_full → put_empty 순서로 요청된 단계만 (SH-F4)
#   /arm_ship/state        ArmState 토픽 5 Hz   (SH-F3, IR-34)
#   /arm_ship/set_mode     SetMode 서비스       모드 받기 전 교환 거절 (IR-72, SH-F2)
#   /arm_ship/set_lock     SetLock 서비스       쥔 채 해제는 HOLDING_ITEM (SH-S4), 고장 복귀 (SH-F10)
#   /arm_ship/force        ForceInput 서비스    TEST 모드만 (IR-63, SH-F9)
#   /fleet/heartbeat       구독, 끊김 로그만    단절 시 동작은 SH-T4에서 정함
#   /safety/estop          구독                 비상정지 (contract 1.10, 7회차 RQ-S5, estop.py)
# 안 여는 것: fault_resolved (arm_ship에 없음 SH-F10).
#
# 비상정지는 이 노드만 안다. 신호 · 상태 · 새 작업 차단 · 중단 · 해제를 여기서 정하고(estop.py), 실제로 움직이는
# 모듈(remote.py 등)에는 공통 중단 요청 should_stop()만 넘긴다. 모듈은 멈춘 뒤 stopped · stop_confirmed · moved로 답한다.
# 모든 작업은 _begin(시작 검사) → _should_stop(도중) → _end(끝 처리)를 거치고, 한 번에 하나만 돈다.
#
# 원본(test_ros_pick_place.py)에서 바꾼 동작 — 2026-12-05 검토에서 나온 문제:
#   1. put_empty 목표도 찬 바구니 동작을 하던 것 → put_empty는 vision_exc 동작(빈 바구니를 Pode에 놓기)으로.
#   2. put_empty를 안 했는데 success=true → 요청한 단계를 모두 끝냈을 때만 true.
#   3. 모드를 받기 전에도 움직임 → MODE_MISMATCH로 실패 결과.
#   4. 모든 실패를 ERROR로 → 재시도 가능한 실패는 IDLE + 실패 결과(PICK_FAILED · RECOGNITION_ERROR).
#      ERROR는 바구니를 쥔 채 멈춘 경우처럼 사람이 치워야 할 때만. ERROR 중 목표는 NOT_READY 실패.
#   5. 상태 값 TAKE_WAITING → IDLE (SH-S2), 사유 ARM_FAULT(관제 보류 사유) → PICK_FAILED (SH-S3).
#   6. set_lock · force 서비스와 heartbeat 구독 추가 (원본은 lock을 늘 true로 보고).
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from fleet_interfaces.action import SwapBasket
from fleet_interfaces.msg import ArmState, EStop
from fleet_interfaces.srv import ForceInput, SetLock, SetMode
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import Header

from phony import remote
from phony.admin import MODES, NOT_STOPPED, UNKNOWN_TARGET, AdminState, Reply
from phony.contract import load_contract, to_ros_qos
from phony.estop import RELEASED, STOPPED, EstopGate
from phony.inbound_poses import POSES, build_plan

# ---- 사유 코드 (contract reason_codes에 있는 이름만, IR-05) ----
REASON_CANCELED = SwapBasket.Result.REASON_CANCELED   # "CANCELED"
REASON_ESTOP = SwapBasket.Result.REASON_ESTOP         # "ESTOP" 비상정지 중이거나 값을 모름 (IR-72)
MODE_MISMATCH = "MODE_MISMATCH"        # 모드 받기 전 (IR-72). 결과로 보낼지 접수 거절할지는 TODO(SH-T3)
LOCK_RELEASED = "LOCK_RELEASED"        # 락이 풀린 동안 (관리자가 손으로 정리 중)
NOT_READY = "NOT_READY"                # 다른 교환 중이거나 ERROR 중 (SH-F6)
INVALID_REQUEST = "INVALID_REQUEST"    # take_full · put_empty 둘 다 false
PICK_FAILED = "PICK_FAILED"            # 집기 · 놓기 · 이동 실패 (SH-S3)
RECOGNITION_ERROR = "RECOGNITION_ERROR"  # 빈 바구니 인식 실패 (SH-S3)
HOLDING_ITEM = "HOLDING_ITEM"          # 쥔 채 락 해제 + confirm_drop=false (SH-S4)
ARM_FAULT = "ARM_FAULT"                # ERROR 상태의 detail (사람이 치워야 하는 고장)

# feedback phase (SH-S2, 가짜 Phony와 같은 값. contract에 상수는 없음)
PHASE_TAKE_FULL = "TAKE_FULL"
PHASE_PUT_EMPTY = "PUT_EMPTY"

STATE_PERIOD_S = 0.2          # 약 5 Hz (IR-34)
HEARTBEAT_GAP_S = 1.5         # 로그만 남기는 기준 (IR-10 표의 값). 끊겼을 때 동작은 TODO(SH-T4)

# ---- HOME으로 돌아가기 전에 거칠 관절각 (return_home: true일 때만) ----
TAKE_FULL_HOME_VIA = []                # 출고대 위(OUTBOUND_ABOVE)에서 바로
PUT_EMPTY_HOME_VIA = []                # 입고 경로가 PINKY_ABOVE로 빠지며 끝나므로 바로


def pick_level_for(side, left_count, right_count, forced_level=0):
    """집을 단. 단 = 그쪽 바구니 수(forced_level > 0이면 그 단). 자세가 없는 단이면 None."""
    level = forced_level or (left_count if side == "LEFT" else right_count)
    return level if (side, level) in POSES else None


@dataclass
class Job:
    """받은 목표 하나."""
    handle: object
    stop_count: int               # 받은 때의 비상정지 번호 (estop.py)
    maybe_moving: bool = False    # 팔이 섰다는 답을 받지 못한 채 끝남
    away: bool = False            # HOME이 아닌 곳에서 끝남 (return_home일 때만)


class PhonyAdmin(AdminState):
    """팀 AdminState에 팔 전용 락 판단(쥔 채 해제 HOLDING_ITEM)과 비상정지 중 강제 입력 거절을 더한다."""

    def __init__(self, robot_id, boot_id, estop: EstopGate):
        super().__init__(robot_id, boot_id)
        self._estop = estop

    def force(self, request_id, robot_id, kind, key, value, now) -> Reply:
        # 순서: 대상 확인(UNKNOWN_TARGET, 팀 코드) → ESTOP(CLEAR도) → 모드 검사 (IR-72)
        if robot_id == self.robot_id and self._estop.engaged:
            return self._once(request_id, now,
                              lambda: Reply(False, REASON_ESTOP, "emergency stop"))
        return super().force(request_id, robot_id, kind, key, value, now)

    def set_lock_arm(self, request_id, robot_id, locked, confirm_drop, holding, busy, now) -> Reply:
        def judge() -> Reply:
            if robot_id != self.robot_id:
                return Reply(False, UNKNOWN_TARGET, f"this is {self.robot_id}")
            if bool(locked) == self.lock:          # 목표 값이 이미 그 값 (IR-21)
                return Reply(True)
            if busy:                                # 교환 중에는 바꾸지 않음 (팀 AdminState와 같음)
                return Reply(False, NOT_STOPPED, "swap is running")
            if not locked and holding and not confirm_drop:
                return Reply(False, HOLDING_ITEM, "holding a basket; set confirm_drop to release")
            self.lock = bool(locked)
            return Reply(True)
        return self._once(request_id, now, judge)


class PhonyNode(Node):
    def __init__(self):
        super().__init__("phony_arm_ship")
        # ---- 파라미터 (config/phony.yaml) ----
        self.arm_id = self.declare_parameter("arm_id", "arm_ship").value
        self.robot_host = self.declare_parameter("robot_host", "jetcobot@192.168.0.80").value
        # 원본 두 코드가 Pi에서 다른 python을 썼다. 둘 다 pymycobot이 있으면 하나로 맞춰도 된다.
        self.take_full_python = self.declare_parameter("take_full_python", "/usr/bin/python3").value
        self.put_empty_python = self.declare_parameter(
            "put_empty_python", "/home/jetcobot/venv/mycobot/bin/python").value
        self.robot_port = self.declare_parameter("robot_port", "/dev/ttyUSB0").value
        self.robot_baud = int(self.declare_parameter("robot_baud", 1000000).value)
        self.camera_port = int(self.declare_parameter("camera_port", 5003).value)
        self.target_side = str(self.declare_parameter("target_side", "LEFT").value).upper()
        self.fallback_to_other_side = bool(self.declare_parameter("fallback_to_other_side", True).value)
        # 0 = 인식한 바구니 수로 단을 고름. 1 · 2 = 그 단으로 고정(시험용)
        self.pick_level = int(self.declare_parameter("pick_level", 0).value)
        self.vision_timeout_s = float(self.declare_parameter("vision_timeout_s", 10.0).value)
        self.estop_required = bool(self.declare_parameter("estop_required", True).value)
        self.arm_lock_file = self.declare_parameter(
            "arm_lock_file", "/tmp/jetcobot_serial.lock").value
        # true면 단계마다 HOME에서 시작하고 HOME을 확인한 뒤 끝낸다(home.py). 실물에서 경로를 검증하기 전에는 false
        self.return_home = bool(self.declare_parameter("return_home", False).value)
        self.home = {"tolerance_deg": float(self.declare_parameter("home_tolerance_deg", 5.0).value),
                     "speed": int(self.declare_parameter("home_speed", 15).value)}
        self.unfinished_file = Path(str(self.declare_parameter(
            "unfinished_file", "~/.local/state/iponic/phony_unfinished").value)).expanduser()
        if self.arm_id != "arm_ship":
            raise ValueError("SwapBasket is contracted only for arm_ship")
        if self.target_side not in ("LEFT", "RIGHT"):
            raise ValueError(f"target_side must be LEFT or RIGHT, got {self.target_side}")
        if self.pick_level not in (0, 1, 2):
            raise ValueError(f"pick_level must be 0 (auto), 1 or 2, got {self.pick_level}")

        # ---- contract: fleet_interfaces 설치본의 contract.yaml (IR-01) ----
        contract_path = Path(get_package_share_directory("fleet_interfaces")) / "contract.yaml"
        contract = load_contract(contract_path)

        # ---- 상태 (IR-72: 켜질 때 mode=UNKNOWN, lock=true, forced=[], 새 boot_id) ----
        self._boot_id = str(uuid.uuid4())
        self._estop = EstopGate(self.estop_required)
        self._admin = PhonyAdmin(self.arm_id, self._boot_id, self._estop)
        self._lock = threading.RLock()
        self._alive = True
        self._busy = False
        self._goal_counts = {}         # 액션 목표 번호 → 받은 때의 비상정지 번호
        # 작업 중이거나 ERROR인 동안 있는 파일. 노드가 갑자기 죽었다 켜져도 팔 상태를 모른 채 새 작업을 받지 않는다.
        self._unfinished = self.unfinished_file.exists()
        self._state, self._detail = ((ArmState.STATE_ERROR, ARM_FAULT) if self._unfinished
                                     else (ArmState.STATE_IDLE, ""))
        if self._unfinished:
            self.get_logger().error("지난번에 작업 도중이거나 ERROR인 채로 노드가 끝났습니다. 팔과 바구니를 확인한 뒤 "
                                    "락 해제 → 잠금으로 푸세요")
        # 비상정지 값을 받기 전에는 정지 중으로 보고한다 (ArmState.msg STATE_ESTOP)
        if self._estop.engaged:
            self._state, self._detail = ArmState.STATE_ESTOP, ""
        self._order_id = ""
        self._holding = False
        self._gripper = ArmState.GRIPPER_OPEN
        self._camera = None            # 첫 put_empty 때 연다 (카메라 없이도 take_full은 되게)
        self._last_heartbeat = None
        self._heartbeat_ok = False

        admin_group = MutuallyExclusiveCallbackGroup()   # 상태 발행 · 관리 서비스 (IR-30)
        action_group = ReentrantCallbackGroup()          # 교환 실행은 오래 걸려서 따로

        self._state_pub = self.create_publisher(
            ArmState, contract.name("arm_state", arm=self.arm_id),
            to_ros_qos(contract.qos("arm_state")))
        self.create_timer(STATE_PERIOD_S, self._publish_state, callback_group=admin_group)
        self.create_subscription(
            Header, contract.name("heartbeat"), self._on_heartbeat,
            to_ros_qos(contract.qos("heartbeat")), callback_group=admin_group)
        self.create_timer(0.5, self._check_heartbeat, callback_group=admin_group)
        if self.estop_required:
            # admin_group이라 교환이 도는 중에도 받는다.
            self.create_subscription(EStop, contract.name("estop"), self._on_estop,
                                     to_ros_qos(contract.qos("estop")), callback_group=admin_group)
            self.get_logger().info("estop_required=true: /safety/estop에서 해제 값을 받기 전에는 움직이지 않음")
        else:
            self.get_logger().warning("estop_required=false: 비상정지를 보지 않습니다. 혼자 하는 시험에서만 쓰세요")
        self.create_service(SetMode, contract.name("robot_set_mode", robot=self.arm_id),
                            self._on_set_mode, callback_group=admin_group)
        self.create_service(SetLock, contract.name("robot_set_lock", robot=self.arm_id),
                            self._on_set_lock, callback_group=admin_group)
        self.create_service(ForceInput, contract.name("robot_force", robot=self.arm_id),
                            self._on_force, callback_group=admin_group)
        # 목표는 늘 접수하고, 못 하는 이유는 결과(success=false, reason)로 알린다.
        # 팀 pode_fsm · Phody(fleet_link.py)와 같은 방식. 접수 거절이면 관제에는 사유 없이 REJECTED만 간다.
        self._action_server = ActionServer(
            self, SwapBasket, contract.name("swap_basket", arm=self.arm_id),
            execute_callback=self._execute,
            goal_callback=lambda _goal: GoalResponse.ACCEPT,
            handle_accepted_callback=self._on_accepted,
            cancel_callback=lambda _handle: CancelResponse.ACCEPT,
            callback_group=action_group)

    # ---------------------------------------------------------------- 상태 · heartbeat
    def _publish_state(self):
        with self._lock:
            msg = ArmState(
                arm_id=self.arm_id, boot_id=self._boot_id, state=self._state, detail=self._detail,
                lock=self._admin.lock, last_request_id=self._admin.last_request_id,
                gripper=self._gripper, holding=self._holding, order_id=self._order_id,
                placed_total=0,                     # Phony는 늘 0 (교환 횟수를 넣지 않음)
                mode=self._admin.mode, forced=self._admin.forced,
                stamp=self.get_clock().now().to_msg())
        self._state_pub.publish(msg)

    def _set_state(self, state, detail=""):
        with self._lock:
            if self._estop.engaged:          # 비상정지 중에는 ESTOP을 덮어쓰지 않는다
                return
            self._state = state
            self._detail = detail

    def _set_unfinished(self, value):
        """끝나지 않은 작업이 있는지 파일로 남긴다. _lock을 쥐고 부른다."""
        self._unfinished = value
        try:
            if value:
                self.unfinished_file.parent.mkdir(parents=True, exist_ok=True)
                self.unfinished_file.touch()
            else:
                self.unfinished_file.unlink(missing_ok=True)
        except OSError as exc:
            self.get_logger().error(f"{self.unfinished_file}에 작업 상태를 남기지 못했습니다: {exc}")

    # ---------------------------------------------------------------- 비상정지
    def _on_estop(self, msg):
        with self._lock:
            unfinished = self._unfinished or self._busy or self._holding or self._state == ArmState.STATE_ERROR
            changed = self._estop.receive(msg.active, unfinished)
            if changed == STOPPED:
                cleared = self._admin.forced
                self._admin.forced_values.clear()
                self._state, self._detail = ArmState.STATE_ESTOP, ""
                busy = self._busy
            elif changed == RELEASED:
                # 하던 일을 잇지 않고 움직이지도 않는다. 정리할 것이 있으면 ERROR로 두고 사람을 기다린다.
                if self._estop.needs_cleanup:
                    self._set_unfinished(True)
                    self._state, self._detail = ArmState.STATE_ERROR, ARM_FAULT
                else:
                    self._state, self._detail = ArmState.STATE_IDLE, ""
                state = self._state
        # 멈추는 일은 작업 스레드가 한다(_should_stop을 0.1 s마다 봄).
        if changed == STOPPED:
            self.get_logger().error(
                f"비상정지 ({msg.source}): " + ("하던 작업을 멈춥니다" if busy else "하던 작업 없음"))
            if cleared:
                self.get_logger().warning(f"비상정지로 강제 값을 지웠습니다: {cleared}")
        elif changed == RELEASED:
            self.get_logger().info(f"비상정지 해제: 상태 {state}, 멈춘 작업은 이어서 하지 않습니다")

    def _on_accepted(self, handle):
        """받은 때의 비상정지 번호를 적어 둔다. 시작 전에 비상정지가 지나갔으면 그 목표는 버린다."""
        with self._lock:
            self._goal_counts[bytes(handle.goal_id.uuid)] = self._estop.count
        handle.execute()

    def _job(self, handle) -> Job:
        with self._lock:
            return Job(handle, self._goal_counts.pop(bytes(handle.goal_id.uuid)))

    def _stop_reason(self, job):
        """지금 멈춰야 하는 이유(REASON_ESTOP · REASON_CANCELED) 또는 None. 비상정지가 먼저다."""
        with self._lock:
            if self._estop.blocks(job.stop_count):
                return REASON_ESTOP
        if not self._alive or job.handle.is_cancel_requested:
            return REASON_CANCELED
        return None

    def _should_stop(self, job) -> bool:
        """움직이는 모듈에 넘기는 공통 중단 요청. 왜 멈추는지는 넘기지 않는다."""
        return self._stop_reason(job) is not None

    def _on_heartbeat(self, _msg):
        self._last_heartbeat = time.monotonic()

    def _check_heartbeat(self):
        # TODO(SH-T4): 끊겼을 때 Phony가 멈출지 · 계속할지 · detail에 무엇을 넣을지 정해지면 여기서 한다.
        # 지금은 끊김 · 다시 연결을 로그로만 남긴다.
        ok = self._last_heartbeat is not None and time.monotonic() - self._last_heartbeat <= HEARTBEAT_GAP_S
        if ok != self._heartbeat_ok:
            self._heartbeat_ok = ok
            if ok:
                self.get_logger().info("fleet heartbeat 받음")
            else:
                self.get_logger().warning(f"fleet heartbeat {HEARTBEAT_GAP_S:.1f} s 넘게 끊김 (동작은 그대로)")

    # ---------------------------------------------------------------- 관리 서비스
    @staticmethod
    def _fill(response, request_id, reply):
        response.accepted = reply.accepted
        response.reason = reply.reason
        response.detail = reply.detail
        response.request_id = request_id
        return response

    def _on_set_mode(self, request, response):
        with self._lock:
            reply = self._admin.set_mode(request.request_id, request.mode, time.monotonic())
        self.get_logger().info(f"set_mode {request.mode}: accepted={reply.accepted} {reply.reason}")
        return self._fill(response, request.request_id, reply)

    def _on_set_lock(self, request, response):
        with self._lock:
            was_locked = self._admin.lock
            reply = self._admin.set_lock_arm(
                request.request_id, request.robot_id, request.locked, request.confirm_drop,
                self._holding, self._busy, time.monotonic())
            # SH-F10: 관리자 락 해제 → 손으로 바구니 정리 → 락 잠금 = 고장에서 복귀.
            if reply.accepted and not was_locked and self._admin.lock and self._state == ArmState.STATE_ERROR:
                self._state = ArmState.STATE_IDLE
                self._detail = ""
                self._holding = False
                self._estop.cleaned()
                self._set_unfinished(False)
                self.get_logger().info("락 잠금: ERROR에서 IDLE로 복귀 (바구니는 관리자가 정리했다고 봄)")
        self.get_logger().info(
            f"set_lock locked={request.locked} confirm_drop={request.confirm_drop}: "
            f"accepted={reply.accepted} {reply.reason}")
        return self._fill(response, request.request_id, reply)

    def _on_force(self, request, response):
        # Phony에는 아직 강제 값으로 바꾸는 판단이 없다. forced 목록에 보이기만 한다.
        with self._lock:
            reply = self._admin.force(request.request_id, request.robot_id, request.kind,
                                      request.key, request.value, time.monotonic())
        return self._fill(response, request.request_id, reply)

    # ---------------------------------------------------------------- 모든 작업 공통
    def _begin(self, job, order_id, valid=True):
        """작업을 시작할 수 없는 이유 또는 None. 통과하면 busy로 만든다."""
        with self._lock:
            if self._estop.blocks(job.stop_count):       # 모드 검사보다 먼저 (IR-72)
                return REASON_ESTOP
            if not valid:
                return INVALID_REQUEST
            if self._admin.mode not in MODES:
                # IR-72: 모드를 받기 전 업무 목표는 MODE_MISMATCH.
                # TODO(SH-T3): 관제가 이 사유를 결과로 읽을지, 접수 거절(REJECTED)로 할지 확정되면 맞춘다.
                return MODE_MISMATCH
            if not self._admin.lock:
                return LOCK_RELEASED
            if self._busy or self._state == ArmState.STATE_ERROR:
                return NOT_READY
            self._busy = True
            self._order_id = order_id
            self._set_unfinished(True)
            return None

    def _end(self, job, reason, fault) -> str:
        """작업을 끝내고 알릴 사유를 돌려준다. fault: 사람이 정리해야 하는 상태로 끝났는가."""
        with self._lock:
            stopped = self._estop.blocks(job.stop_count)   # 마지막 동작을 끝낸 순간에 온 비상정지도 여기서 걸린다
            if self._estop.engaged:
                pass                            # ESTOP 유지. 정리 필요 여부는 정지를 받을 때 적었다
            elif fault or job.maybe_moving or job.away or stopped:
                # 멈추는 사이에 해제가 먼저 온 경우도 여기다: 도중에 멈췄으므로 사람이 정리한다.
                self._state, self._detail = ArmState.STATE_ERROR, ARM_FAULT
            else:
                self._state, self._detail = ArmState.STATE_IDLE, ""
                self._set_unfinished(False)
            self._order_id = ""
            self._busy = False
        if job.maybe_moving:
            self.get_logger().warning(
                "팔이 멈췄다는 답을 받지 못했습니다. 멈춘 것을 눈으로 확인하기 전에는 팔에 다가가지 마세요. "
                "확인한 뒤 락 해제 → 잠금으로 풀 때까지 새 작업을 받지 않습니다")
        elif job.away:
            self.get_logger().warning("팔이 HOME이 아닌 곳에 있습니다. 자동으로 돌아가지 않습니다. 확인한 뒤 "
                                      "ros2 run phony arm_home으로 HOME을 확인하고 락 해제 → 잠금으로 푸세요")
        return REASON_ESTOP if stopped else reason

    @staticmethod
    def _finish(handle, success, reason):
        if success:
            handle.succeed()
        elif reason == REASON_CANCELED and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()

    # ---------------------------------------------------------------- 교환 액션
    def _execute(self, handle):
        request = handle.request
        job = self._job(handle)
        self.get_logger().info(
            f"swap_basket order={request.order_id} pode={request.robot_id} station={request.station_id} "
            f"take_full={request.take_full} put_empty={request.put_empty}")
        problem = self._begin(job, request.order_id, request.take_full or request.put_empty)
        if problem is not None:
            self.get_logger().warning(f"교환 시작 안 함: {problem}")
            handle.abort()
            return SwapBasket.Result(success=False, took_full=False, put_empty_done=False, reason=problem)

        took_full = False
        put_empty_done = False
        reason = ""
        crashed = False
        try:
            if request.take_full:
                took_full, reason = self._take_full(job)
            if not reason and request.put_empty:
                put_empty_done, reason = self._put_empty(job)
        except Exception as exc:   # 노드 코드 오류 · ssh 실행 실패 등
            self.get_logger().error(f"교환 실행 중 예외: {exc!r}")
            reason = reason or PICK_FAILED
            crashed = True
        finally:
            # 실패했는데 바구니를 쥐고 있거나 예외면 사람이 봐야 함 → ERROR (SH-F6). 아니면 다시 IDLE.
            reason = self._end(job, reason, bool(reason) and (self._holding or crashed))

        # success는 요청한 단계를 모두 끝냈을 때만 (SH-F4). 실패 · 취소에도 끝낸 단계 플래그는 그대로 보냄.
        success = not reason
        result = SwapBasket.Result(success=success, took_full=took_full,
                                   put_empty_done=put_empty_done, reason=reason)
        self.get_logger().info(f"swap_basket 결과: success={success} took_full={took_full} "
                               f"put_empty_done={put_empty_done} reason={reason!r}")
        self._finish(handle, success, reason)
        return result

    def _run_pi(self, job, script, python, params, stage_handlers, home_via):
        """Pi 스크립트 실행. 돌려주는 값: (실패 사유 또는 "", 본 단계 표시들. HOME을 확인했으면 "HOME"도)."""
        seen = set()
        reason = self._stop_reason(job)        # 팔을 움직이기 직전에 한 번 더
        if reason:
            return reason, seen

        def on_line(line):
            self.get_logger().info(line)
            if line.startswith("[PHONY_STAGE] "):
                stage = line.split(" ", 1)[1].strip()
                seen.add(stage)
                if stage in stage_handlers:
                    with self._lock:
                        self._holding, self._gripper = stage_handlers[stage]

        params = dict(params, port=self.robot_port, baud=self.robot_baud, lock_file=self.arm_lock_file)
        if self.return_home:
            params["home"] = dict(self.home, via=home_via)
        run = remote.run(self.robot_host, python, script, params, on_line, lambda: self._should_stop(job))
        job.maybe_moving = run.maybe_moving
        job.away = self.return_home and run.moved and not run.home
        if run.home:
            seen.add("HOME")
        if run.stopped:
            return self._stop_reason(job) or REASON_CANCELED, seen
        if run.arm_in_use:
            self.get_logger().error("다른 프로그램이 팔을 쓰고 있거나 팔을 홈이 아닌 곳에 두어 움직이지 않았습니다. "
                                    "이유는 위의 [PHONY_ARM_IN_USE] 줄에 있습니다")
            return NOT_READY, seen
        if run.not_home:
            self.get_logger().error("팔이 HOME이 아니라서 움직이지 않았습니다. ros2 run phony arm_home으로 확인하세요")
            return NOT_READY, seen
        if run.code != 0:
            self.get_logger().error(f"{script} 실패: 종료 코드 {run.code}, 단계 {sorted(seen)}")
            return PICK_FAILED, seen
        return "", seen

    def _take_full(self, job):
        """찬 바구니: Pode → 출고대. 돌려주는 값: (took_full, 실패 사유 또는 "")."""
        stopped = self._stop_reason(job)
        if stopped:
            return False, stopped
        self._set_state(ArmState.STATE_TAKING_FULL)
        job.handle.publish_feedback(SwapBasket.Feedback(phase=PHASE_TAKE_FULL))
        reason, seen = self._run_pi(job, "take_full.py", self.take_full_python, {}, {
            "FULL_PICKED": (True, ArmState.GRIPPER_CLOSED),
            "FULL_PLACED": (False, ArmState.GRIPPER_OPEN),
        }, TAKE_FULL_HOME_VIA)
        placed = "FULL_PLACED" in seen
        if not reason and not placed:
            self.get_logger().error(f"take_full 실패: 끝까지 했지만 단계 {sorted(seen)}")
            reason = PICK_FAILED
        return placed, reason

    def _put_empty(self, job):
        """빈 바구니: 더미 맨 위 → Pode. 돌려주는 값: (put_empty_done, 실패 사유 또는 "")."""
        stopped = self._stop_reason(job)
        if stopped:
            return False, stopped
        self._set_state(ArmState.STATE_PUTTING_EMPTY)
        job.handle.publish_feedback(SwapBasket.Feedback(phase=PHASE_PUT_EMPTY))

        # 1) 카메라로 집을 더미 고르기 (vision_exc.py 인식, 시험 중)
        try:
            if self._camera is None:
                from phony.basket_vision import BasketCamera   # gi · cv2가 없어도 노드는 뜨게
                self._camera = BasketCamera(self.camera_port)
            detection = self._camera.detect(
                self.target_side, self.fallback_to_other_side, self.vision_timeout_s,
                should_stop=lambda: self._should_stop(job),
                log=self.get_logger().warning)
        except Exception as exc:
            self.get_logger().error(f"카메라 열기 · 인식 실패: {exc!r}")
            detection = None
        stopped = self._stop_reason(job)
        if stopped:
            return False, stopped
        if detection is None:
            return False, RECOGNITION_ERROR
        x, y, w, h = detection.box
        self.get_logger().info(
            f"[VISION] {detection.side} 맨 위 바구니 (LEFT={detection.left_count} RIGHT={detection.right_count}, "
            f"중심 픽셀 {x + w // 2},{y + h // 2}{', 반대쪽 자동 선택' if detection.fallback_used else ''})")

        # 2) 바구니 수로 단 고르기. 그 단의 자세가 없으면 팔을 움직이지 않는다
        level = pick_level_for(detection.side, detection.left_count, detection.right_count, self.pick_level)
        if level is None:
            self.get_logger().error("[VISION] 이 바구니 수에 맞는 자세가 없습니다 (inbound_poses.py POSES). "
                                    "팔을 움직이지 않습니다")
            return False, RECOGNITION_ERROR
        self.get_logger().info(f"[VISION] {detection.side} {level}단을 집습니다")

        # 3) Pi에서 집어 놓기. 순서와 자세는 inbound_poses.build_plan. HOME 이동은 home.py가 맡는다(return_home)
        params = {"side": detection.side, "level": level,
                  "plan": build_plan(detection.side, level, start_home=False)}
        reason, seen = self._run_pi(job, "put_empty_traj.py", self.put_empty_python, params, {
            "EMPTY_PICKED": (True, ArmState.GRIPPER_CLOSED),
            "EMPTY_PLACED": (False, ArmState.GRIPPER_OPEN),
        }, PUT_EMPTY_HOME_VIA)
        # 관제는 put_empty_done을 받으면 Pode를 출발시킨다. return_home이면 팔이 Pode 위를 떠나 HOME에 멈춘 뒤에만
        # true로 한다. 아니면 원본처럼 Pode 위에서 그리퍼를 연 순간을 완료로 본다 (SH-T7).
        placed = "EMPTY_PLACED" in seen and (not self.return_home or "HOME" in seen)
        if not reason and not placed:
            self.get_logger().error(f"put_empty 실패: 끝까지 했지만 단계 {sorted(seen)}")
            reason = PICK_FAILED
        return placed, reason

    def destroy_node(self):
        self._alive = False
        if self._camera is not None:
            self._camera.close()
        self._action_server.destroy()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = PhonyNode()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    node.get_logger().info(
        f"Phony 시작: {node.arm_id}, Pi {node.robot_host}, 카메라 UDP {node.camera_port}, "
        f"빈 바구니 {node.target_side} 우선, 단은 {node.pick_level or '바구니 수로'}. set_mode를 받기 전 교환은 MODE_MISMATCH")
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node._alive = False
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
