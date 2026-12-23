# ---- 상자 세우기 노드: fleet이 부르는 /arm_ship/stand_box 액션 서버 (contract 1.11) ----
#
# Phony(바구니 교환)와 따로 도는 노드다. 이름 · QoS는 contract.yaml에서 읽는다(IR-01).
# 한 회차: 시작 검사 → Pi 중계 켜고 확인(relay.py) → 세우기 프로세스(worker.py) → 중계 끄고 팔이 섰는지 확인
#
# Phony 상태(/arm_ship/state)는 보지 않는다(설계 6판 4-1 RL 운영: 그때 /arm_ship/state는 가짜 출고 팔 값).
#   - 운영 모드: /system/mode(LATCHED)를 직접 받는다. 받기 전 목표는 MODE_MISMATCH(IR-72).
#   - 락: /arm_ship/set_lock을 이 노드가 받는다(serve_set_lock). 켜질 때 잠김(IR-72). 풀려 있으면 시작하지 않고,
#     도중에 풀리면 멈춘다(LOCK_RELEASED). 실물 Phony 노드와 함께 켜지 않는다(설계 4-3).
#   - 실제 팔: probe_period_s마다 Pi 중계를 잠깐 켜서(팔은 움직이지 않음) Pi 잠금 · .hold · HOME · 멈춤을 보고,
#     카메라 장치가 있는지 본다. 결과를 /arm_ship/stand_state(ArmState)로 0.2 s마다 낸다(설계 5-4, IR-34).
#     온도는 준비 판정에 넣지 않는다. 회차 안의 온도 검사(시작 때 NOT_READY, 도중 ARM_FAULT)는 그대로다.
# 같은 팔을 쓰는 프로그램과 겹치지 않게 하는 것(뒷받침):
#   - Pi의 잠금 파일: 세우는 동안 교환이, 교환하는 동안 세우기가 시작되지 않는다.
#   - Pi의 <잠금 파일>.hold: 팔을 움직이면 생긴다. 있으면 교환도 세우기도 시작되지 않는다(--refuse-hold).
#     return_home이면 상자가 선 뒤 HOME에 돌아와 확인했을 때 지운다. 아니면 사람이 팔을 홈으로 옮기고 푼다.
# 비상정지(/safety/estop)는 받지 않는다(2026-12-16 정함). 멈추려면 관제가 액션을 취소한다.
#
# 기본(stand_only:=false)은 세우기 → (HOME 없이) 집기 → Pode 바구니에 싣기 → HOME(설계 N-3 ~ N-5, pick_load.py).
# 설정 [pick]의 영점 오프셋 · 녹화 자세 파일이 없으면 목표는 팔을 움직이지 않고 NOT_READY로 끝내고, stand_state는 IDLE이
# 되지 않는다(detail PICK_LOAD_NOT_READY). stand_only:=true는 세우기만 하는 시험용이다(관제와 함께 쓰지 않음).
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from fleet_interfaces.action import StandBox
from fleet_interfaces.msg import ArmState, SystemMode
from fleet_interfaces.srv import SetLock
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from arm_stand_box import client
from arm_stand_box import relay as relay_codes
from arm_stand_box.relay import READY, REFUSED, STOPPED, Relay
from arm_stand_box.robot import Robot, RobotError
from arm_stand_box.settings import (
    DEFAULT_CONFIG,
    PACKAGE,
    load_config,
    load_profile,
    pick_not_ready,
)

ARM = "arm_ship"
MODES = ("NORMAL", "TEST")
REMEMBERED = 32                   # 같은 request_id에 돌려줄 최근 결과 수(IR-21)
LOCK_REMEMBER_S = 60.0            # set_lock 요청 번호를 기억하는 시간(IR-21)
STATE_PERIOD_S = 0.2              # stand_state 주기(IR-34)
PROBE_WAIT_S = relay_codes.START_TIMEOUT_S + 10.0   # 목표가 도는 중인 점검을 기다리는 한도

R = StandBox.Result
CANCELED, NOT_READY, UNKNOWN_TARGET = R.REASON_CANCELED, R.REASON_NOT_READY, R.REASON_UNKNOWN_TARGET
MODE_MISMATCH, LOCK_RELEASED, ARM_FAULT = R.REASON_MODE_MISMATCH, R.REASON_LOCK_RELEASED, R.REASON_ARM_FAULT
STAND_FAILED, RECOGNITION_ERROR = R.REASON_STAND_FAILED, R.REASON_RECOGNITION_ERROR
PLATE, UNKNOWN, GRIPPER, BASKET = R.BOX_PLATE, R.BOX_UNKNOWN, R.BOX_GRIPPER, R.BOX_BASKET
BOX_PLACES = (PLATE, UNKNOWN, GRIPPER, BASKET)
STOPPED_BY_REQUEST = "STOPPED"    # 세우기 프로세스의 중단 끝(episode.STOPPED). 왜 멈췄는지는 이 노드가 안다

# ---- stand_state detail (사유 코드 표 밖의 자유 글, 설계 5-4) ----
NOT_CHECKED = "NOT_CHECKED"                 # 아직 점검하지 않음
CHECK_STALE = "CHECK_STALE"                 # 마지막 점검이 오래됨(점검이 꺼졌거나 멈춤)
REAL_NOT_ALLOWED = "REAL_NOT_ALLOWED"       # 설정의 robot.allow_real이 false(가짜 로봇도 아님)
CAMERA_DOWN = "CAMERA_DOWN"                 # 카메라 장치(또는 시험용 상자 자세 파일)가 없음
HOME_PENDING = "HOME_PENDING"               # 팔이 HOME 밖
MODE_UNKNOWN = "MODE_UNKNOWN"               # /system/mode를 아직 받지 못함
LOCK_OPEN = "LOCK_RELEASED"                 # 락이 풀려 있음(사람이 팔을 만지는 중)
PICK_LOAD_NOT_READY = "PICK_LOAD_NOT_READY"   # 집기 설정(영점 오프셋 · 녹화 자세)이 없음
# relay_codes.ARM_BUSY("ARM_IN_USE") · HOLD_FILE · ARM_MOVING · RELAY_DOWN도 detail로 쓴다


def load_contract() -> dict:
    path = Path(get_package_share_directory("fleet_interfaces"), "contract.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def contract_names(contract) -> dict:
    """→ {key: (이름, QoS 프로필 이름)}. 이 노드가 쓰는 것만."""
    entries = {e["key"]: e for e in contract["actions"] + contract["topics"] + contract["services"]}
    keys = {"stand_box": "arm", "stand_state": "arm", "system_mode": None, "robot_set_lock": "robot"}
    return {key: (entries[key]["name"].format(**({field: ARM} if field else {})), entries[key].get("qos"))
            for key, field in keys.items()}


def qos_of(contract, profile) -> QoSProfile:
    """contract의 QoS 프로필 → rclpy QoSProfile(IR-33)."""
    p = contract["qos_profiles"][profile]
    return QoSProfile(
        depth=p["depth"],
        reliability={"reliable": ReliabilityPolicy.RELIABLE, "best_effort": ReliabilityPolicy.BEST_EFFORT}[
            p["reliability"]],
        durability={"volatile": DurabilityPolicy.VOLATILE, "transient_local": DurabilityPolicy.TRANSIENT_LOCAL}[
            p["durability"]])


def relay_source() -> str:
    """Pi에 보낼 중계 코드. 설치본이면 share에서, 저장소에서 바로 돌리면 소스 폴더에서 읽는다."""
    path = PACKAGE.parent / "pi" / "jetcobot_relay.py"
    if not path.is_file():
        path = Path(get_package_share_directory("arm_stand_box"), "pi", "jetcobot_relay.py")
    return path.read_text(encoding="utf-8")


class Quiet:
    """점검 때 중계가 내는 줄은 debug로만 남긴다(5 s마다 쌓이지 않게)."""

    def __init__(self, log):
        self._log = log

    def info(self, text):
        self._log.debug(text)

    def error(self, text):
        self._log.debug(text)

    warning = error


class StandBoxNode(Node):
    def __init__(self):
        super().__init__("stand_box")

        def parameter(name, default):
            return self.declare_parameter(name, default).value

        self.robot = {"host": parameter("robot_host", "jetcobot@192.168.0.80"),
                      "python": parameter("relay_python", "/home/jetcobot/venv/mycobot/bin/python"),
                      "serial": parameter("robot_port", "/dev/ttyUSB0"),
                      "baud": int(parameter("robot_baud", 1000000)),
                      "lock_file": parameter("arm_lock_file", "/tmp/jetcobot_serial.lock"),
                      "port": int(parameter("relay_port", 5099)),
                      "idle_exit_s": float(parameter("relay_idle_s", 30.0)),
                      "dry_run": bool(parameter("dry_run", False)),
                      "return_home": bool(parameter("return_home", False)),
                      "refuse_hold": True}
        self.worker_python = parameter("worker_python", "~/venv/stand_box/bin/python")
        self.config_file = parameter("config_file", "") or str(DEFAULT_CONFIG)
        self.timeout_s = float(parameter("timeout_s", 280.0))
        self.kinds = [k for k in parameter("stand_kinds", ["box_blue"]) if k]
        self.stand_only = bool(parameter("stand_only", False))
        self.probe_period_s = float(parameter("probe_period_s", 5.0))
        self.probe_valid_s = float(parameter("probe_valid_s", 30.0))
        serve_set_lock = bool(parameter("serve_set_lock", True))
        config = load_config(self.config_file)             # 설정이 틀렸으면 여기서 바로 멈춘다
        self.allow_real = config.robot.allow_real
        self.box_source = config.box
        self.camera = config.camera
        profile = load_profile(config.profile)
        self.robot["max_step_deg"] = profile.step["max_step_deg"]
        self.home_tol_deg = profile.run.home_tol_deg
        self.relay_source = relay_source()
        self.pick = config.pick

        self.lock = threading.Condition()
        self.busy = False                                  # 세우기 회차가 도는 중
        self.probing = False                               # 점검이 중계를 쥐고 있음
        self.closing = False
        self.answers = OrderedDict()                       # request_id → (success, reason, box_at, home_pending)
        self.lock_answers = OrderedDict()                  # set_lock request_id → (받은 때, accepted, reason, detail)
        self.mode = "UNKNOWN"                              # IR-72: 받기 전에는 모름
        self.locked = True                                 # IR-72: 잠김으로 시작
        self.readiness = (NOT_CHECKED, None)               # (detail, 점검한 때). detail ""이면 준비됨
        self.order_id = ""
        self.last_request_id = ""
        self.boot_id = str(uuid.uuid4())
        self.probe_now = threading.Event()

        contract = load_contract()
        names = contract_names(contract)
        self.create_subscription(SystemMode, names["system_mode"][0], self.on_mode,
                                 qos_of(contract, names["system_mode"][1]),
                                 callback_group=MutuallyExclusiveCallbackGroup())
        self.state_pub = self.create_publisher(ArmState, names["stand_state"][0],
                                               qos_of(contract, names["stand_state"][1]))
        self.create_timer(STATE_PERIOD_S, self.publish_state, callback_group=MutuallyExclusiveCallbackGroup())
        if serve_set_lock:
            self.create_service(SetLock, names["robot_set_lock"][0], self.on_set_lock,
                                callback_group=MutuallyExclusiveCallbackGroup())
        else:
            self.get_logger().warning("serve_set_lock=false: 락을 받지 않아 늘 잠김으로 봅니다. 혼자 하는 시험에서만 쓰세요")
        # 목표는 늘 접수하고, 못 하는 이유는 결과(success=false, reason)로 알린다(교환과 같은 방식).
        self.server = ActionServer(
            self, StandBox, names["stand_box"][0], execute_callback=self.execute,
            goal_callback=lambda _goal: GoalResponse.ACCEPT,
            cancel_callback=lambda _handle: CancelResponse.ACCEPT,
            callback_group=ReentrantCallbackGroup())
        self.prober = None
        if self.probe_period_s > 0:
            self.prober = threading.Thread(target=self.probe_loop, daemon=True)
            self.prober.start()
        robot = ("가짜 로봇" if self.robot["dry_run"] else
                 "실물" if self.allow_real else "실물 금지: 모두 NOT_READY")
        problem = "" if self.stand_only else pick_not_ready(self.pick)
        work = ("세우기만(시험용)" if self.stand_only else
                f"세우기 · 집기 · 적재(집기 준비 안 됨: 모두 NOT_READY, {problem})" if problem else "세우기 · 집기 · 적재")
        self.get_logger().info(f"상자 세우기를 받습니다 ({robot}, {work}, 설정 {self.config_file})")

    # ---------------------------------------------------------------- 모드 · 락
    def on_mode(self, msg):
        if msg.mode != self.mode:
            self.get_logger().info(f"운영 모드 {msg.mode}")
        self.mode = msg.mode

    def on_set_lock(self, request, response):
        """IR-20 · IR-21: 목표 값, 같은 번호는 한 번만 반영하고 같은 답."""
        now = time.monotonic()
        with self.lock:
            for key in [k for k, v in self.lock_answers.items() if now - v[0] > LOCK_REMEMBER_S]:
                del self.lock_answers[key]
            known = self.lock_answers.get(request.request_id) if request.request_id else None
            if known is None:
                if request.robot_id != ARM:
                    known = (now, False, UNKNOWN_TARGET, f"this is {ARM}")
                else:
                    if bool(request.locked) != self.locked:
                        self.get_logger().warning(f"락 {'잠금' if request.locked else '해제'}")
                    self.locked = bool(request.locked)
                    known = (now, True, "", "")
                if request.request_id:
                    self.lock_answers[request.request_id] = known
                    while len(self.lock_answers) > REMEMBERED:
                        self.lock_answers.popitem(last=False)
                    self.last_request_id = request.request_id
        _, response.accepted, response.reason, response.detail = known
        response.request_id = request.request_id
        return response

    # ---------------------------------------------------------------- 준비 상태(stand_state)
    def state_now(self):
        """→ (state, detail)."""
        if self.busy:
            return ArmState.STATE_PICKING, ""
        detail, at = self.readiness
        if detail == "" and (at is None or time.monotonic() - at > self.probe_valid_s):
            detail = CHECK_STALE
        if detail == "" and self.mode not in MODES:
            detail = MODE_UNKNOWN
        if detail == "" and not self.locked:
            detail = LOCK_OPEN
        if detail == "" and not self.stand_only and pick_not_ready(self.pick):
            detail = PICK_LOAD_NOT_READY
        return (ArmState.STATE_IDLE, "") if detail == "" else (ArmState.STATE_ERROR, detail)

    def publish_state(self):
        state, detail = self.state_now()
        self.state_pub.publish(ArmState(
            arm_id=ARM, boot_id=self.boot_id, state=state, detail=detail, lock=self.locked,
            last_request_id=self.last_request_id, gripper="", holding=False, order_id=self.order_id,
            placed_total=0, mode=self.mode, forced=[], stamp=self.get_clock().now().to_msg()))

    def probe_loop(self):
        while not self.closing:
            self.probe_now.wait(self.probe_period_s)
            self.probe_now.clear()
            if self.closing:
                return
            with self.lock:
                if self.busy:
                    continue
                self.probing = True
            try:
                detail = self.probe()
            except Exception as exc:                       # 점검이 죽으면 준비 안 됨으로 남긴다
                self.get_logger().error(f"팔 점검 중 예외: {exc!r}")
                detail = relay_codes.RELAY_DOWN
            with self.lock:
                self.probing = False
                self.lock.notify_all()
            self.set_readiness(detail)

    def set_readiness(self, detail):
        before = self.readiness[0]
        self.readiness = (detail, time.monotonic())
        if detail != before and detail == "":
            self.get_logger().info("팔 점검: 준비됨")
        elif detail != before:
            self.get_logger().warning(f"팔 점검: {detail}")

    def camera_ready(self) -> bool:
        if self.box_source.source == "replay":
            return Path(self.box_source.replay_file).expanduser().is_file()
        return all(Path(p).exists() for p in (self.camera.left, self.camera.right))

    def probe(self) -> str:
        """실제 팔을 직접 본다. 팔에 움직임 명령은 보내지 않는다. → stand_state detail("" = 준비됨)."""
        if not (self.robot["dry_run"] or self.allow_real):
            return REAL_NOT_ALLOWED
        if not self.camera_ready():
            return CAMERA_DOWN
        relay = Relay(self.relay_source, log=Quiet(self.get_logger()), **self.robot)
        try:
            started = relay.start(lambda: self.closing)
            if started == STOPPED:
                return NOT_CHECKED
            if started == REFUSED:
                return relay.refused_by
            if relay.hold:
                return relay_codes.HOLD_FILE
            robot = Robot(*relay.address[:2])
            try:
                angles = robot.call("get_angles")["angles"]
            finally:
                robot.close()
            if max(abs(a) for a in angles) > self.home_tol_deg:
                return HOME_PENDING
            return ""
        except RobotError:
            return relay_codes.RELAY_DOWN
        finally:
            if not relay.close():
                self.get_logger().error("점검 뒤 중계가 팔이 섰다고 답하지 않았습니다")

    # ---------------------------------------------------------------- 시작 검사와 멈춤
    def refusal(self, kind):
        """시작할 수 없는 이유 또는 None. 순서: 대상 → 모드 → 락 → 바쁨 · 미구현(IR-72)."""
        if kind not in self.kinds:
            return UNKNOWN_TARGET
        if self.mode not in MODES:
            return MODE_MISMATCH
        if not self.locked:
            return LOCK_RELEASED
        if self.busy or self.probing:
            return NOT_READY
        if not self.stand_only and pick_not_ready(self.pick):
            return NOT_READY                               # 집기 설정(영점 오프셋 · 녹화 자세)이 없음
        return None

    def stop_reason(self, handle):
        """도중에 멈춰야 하는 이유 또는 None."""
        if not self.locked:
            return LOCK_RELEASED                           # 사람이 팔에 손을 대려고 락을 풀었다
        return CANCELED if handle.is_cancel_requested or self.closing else None

    # ---------------------------------------------------------------- 한 회차
    def execute(self, handle):
        goal = handle.request
        request_id = goal.request_id
        with self.lock:
            known = self.answers.get(request_id) if request_id else None
            if known is None:                              # 도는 점검이 있으면 끝날 때까지 기다린다
                self.lock.wait_for(lambda: not self.probing or self.closing, PROBE_WAIT_S)
                problem = self.refusal(goal.kind)
                if problem is None:
                    self.busy = True
                    self.order_id = goal.order_id
            if request_id:
                self.last_request_id = request_id
        if known is not None:                              # 같은 번호는 다시 실행하지 않고 처음 답(IR-20)
            return self.finish(handle, *known)
        if problem is not None:                            # 시작하지 않은 번호는 적지 않는다: 다시 보내면 다시 판단한다
            self.get_logger().warning(f"세우기 시작 안 함: {problem} (kind={goal.kind!r})")
            return self.finish(handle, False, problem, PLATE, False)
        answer = (False, ARM_FAULT, UNKNOWN, True)
        try:
            answer = self.stand(handle)
        except Exception as exc:
            self.get_logger().error(f"세우기 실행 중 예외: {exc!r}")
        if answer[3]:
            self.set_readiness(HOME_PENDING)               # 다음 점검이 실제 팔을 볼 때까지
        with self.lock:
            self.busy = False
            self.order_id = ""
            if request_id:
                self.answers[request_id] = answer
                while len(self.answers) > REMEMBERED:
                    self.answers.popitem(last=False)
        self.probe_now.set()
        return self.finish(handle, *answer)

    def stand(self, handle) -> tuple:
        """세우기(stand_only) 또는 세우기 → 집기 · 적재 · HOME. → (success, reason, box_at, home_pending)"""
        log = self.get_logger()
        if not (self.robot["dry_run"] or self.allow_real):
            log.error("설정의 robot.allow_real이 false라 실물 중계를 켜지 않습니다")
            return False, NOT_READY, PLATE, False
        relay = Relay(self.relay_source, log=log, **self.robot)
        confirmed = False
        try:
            started = relay.start(lambda: self.stop_reason(handle) is not None)
            if started == STOPPED:
                return False, self.stop_reason(handle) or CANCELED, PLATE, False
            if started != READY:
                return False, NOT_READY, PLATE, False
            result = client.run(
                client.worker_command(self.worker_python, self.config_file, relay=relay.address,
                                      return_home=self.robot["return_home"],
                                      pick_load=not self.stand_only),
                lambda event: self.feedback(handle, event),
                lambda: self.stop_reason(handle) is not None, self.timeout_s, on_log=log.warning)
            log.info(f"stand_box 결과: {result}")
            moved = bool(result["moved"])
            home_pending = moved and not result.get("home")
            if home_pending:
                log.warning("팔이 HOME이 아닌 곳에 있습니다. 팔을 HOME으로 옮긴 뒤 ros2 run phony arm_home으로 확인하거나 "
                            f"Pi에서 {self.robot['lock_file']}.hold를 지우세요. 그때까지 교환 · 세우기가 시작되지 않습니다")
            if result["stopped"] or result["reason"] == STOPPED_BY_REQUEST:
                reason = self.stop_reason(handle) or CANCELED
            else:
                reason = result["reason"] if not result["success"] else ""
            if result.get("picked"):                        # 집기 단계까지 갔다: 단계가 판단한 자리(pick_load.py)
                box_at = result.get("box_at") if result.get("box_at") in BOX_PLACES else UNKNOWN
            else:
                # 세우기 단계에서 끝남: 상자는 작업판 위에 있다. 움직인 뒤 다른 까닭으로 끝나면 어디 있는지 모른다
                box_at = PLATE if (not moved or reason in ("", STAND_FAILED, RECOGNITION_ERROR)) else UNKNOWN
            return not reason, reason, box_at, home_pending
        finally:
            # 어떻게 끝났든 중계가 "팔이 섰다"고 답하고 끝나야 안전한 끝이다.
            try:
                confirmed = relay.close()
            finally:
                if not confirmed:
                    log.error("팔이 멈췄다는 답을 받지 못했습니다. 멈춘 것을 눈으로 확인하기 전에는 팔에 다가가지 마세요")

    @staticmethod
    def feedback(handle, event):
        if event["event"] == "phase":
            handle.publish_feedback(StandBox.Feedback(phase=event["phase"]))

    @staticmethod
    def finish(handle, success, reason, box_at, home_pending):
        if success:
            handle.succeed()
        elif reason == CANCELED and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        return StandBox.Result(success=success, reason=reason, box_at=box_at, home_pending=home_pending)

    def close(self):
        """main()이 끝날 때. 도는 회차가 있으면 로봇을 멈추고 중계를 끈 뒤 끝난다."""
        self.closing = True
        self.probe_now.set()
        with self.lock:
            self.lock.notify_all()
        if self.prober is not None:
            self.prober.join(timeout=relay_codes.START_TIMEOUT_S + 10)


def main():
    rclpy.init()
    node = StandBoxNode()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.close()
        executor.shutdown(timeout_sec=client.STOP_GRACE_S + 10)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
