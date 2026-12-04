
import base64
import queue
import shlex
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

# 이 파일은 jetcobot_ws 루트에서 직접 실행하므로 저장소 패키지 경로를 추가한다.
REPO_ROOT = Path(__file__).resolve().parent / "scr" / "roscamp-repo-2"
if not REPO_ROOT.is_dir():
    raise RuntimeError(f"저장소 경로를 찾을 수 없습니다: {REPO_ROOT}")
sys.path.insert(0, str(REPO_ROOT / "pc" / "fleet_core"))
sys.path.insert(0, str(REPO_ROOT / "pode" / "pode_fsm"))

import rclpy
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_interfaces.action import SwapBasket
from fleet_interfaces.msg import ArmState
from fleet_interfaces.srv import SetMode
from pode_fsm.admin import AdminState
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

# ==========================================
# 1. PC SSH 설정
# ==========================================

ROBOT_HOST = "jetcobot@192.168.0.80"
ROBOT_PYTHON = "/usr/bin/python3"

# ==========================================
# 2. Raspberry Pi robot code
# ==========================================

ROBOT_CODE = r'''
import time
from pymycobot.mycobot280 import MyCobot280

# ==========================================
# 로봇 연결
# ==========================================

print("[CONNECT] Connecting...", flush=True)

mc = MyCobot280('/dev/ttyUSB0', 1000000)
mc.thread_lock = True

time.sleep(1)

print("[CONNECTED]", flush=True)

# ==========================================
# 설정
# ==========================================

SPEED = 50

GRIPPER_SPEED = 80
GRIPPER_WAIT = 0.5

# 도착 판정
POSITION_TOLERANCE = 15
ANGLE_TOLERANCE = 5

CHECK_INTERVAL = 0.05
STABLE_COUNT = 2
MOVE_TIMEOUT = 30

# ==========================================
# 좌표
# ==========================================

AMR_ABOVE = [
    207.6, 11.6, 177.5,
    169.93, 4.12, -176.87
]

AMR_PICK = [
    220.6, 25.0, 89.1,
    172.1, -2.48, -178.83
]

OUTBOUND_ABOVE = [
    17.6, 191.6, 219.6,
    167.96, 6.98, -87.96
]

OUTBOUND_PLACE = [
    7.7, 229.5, 147.3,
    171.02, -6.13, -89.27
]

# ==========================================
# 각도 오차 계산
# ==========================================

def angle_difference(current, target):

    return abs(
        (current - target + 180) % 360 - 180
    )


# ==========================================
# 좌표 이동
# ==========================================

def move_coords(name, target):

    print(f"\n[MOVE] {name}", flush=True)

    mc.send_coords(target, SPEED, 1)

    print(f"[COMMAND SENT] {name}", flush=True)

    start = time.monotonic()
    stable = 0
    last_print = 0

    while time.monotonic() - start < MOVE_TIMEOUT:

        current = mc.get_coords()

        if current is None or len(current) != 6:
            time.sleep(CHECK_INTERVAL)
            continue

        # XYZ 오차
        position_error = max(
            abs(current[i] - target[i])
            for i in range(3)
        )

        # 자세 오차
        angle_error = max(
            angle_difference(current[i], target[i])
            for i in range(3, 6)
        )

        elapsed = time.monotonic() - start

        # 도착 범위 확인
        if (
            position_error <= POSITION_TOLERANCE
            and angle_error <= ANGLE_TOLERANCE
        ):
            stable += 1
        else:
            stable = 0

        # 2회 연속 도착 확인
        if stable >= STABLE_COUNT:

            print(
                f"[ARRIVED] {name} "
                f"({elapsed:.2f}s)",
                flush=True
            )

            return

        # 1초마다 상태 출력
        if elapsed - last_print >= 1:

            print(
                f"[MOVING] {name} "
                f"XYZ Error={position_error:.1f}mm "
                f"Angle Error={angle_error:.1f}deg",
                flush=True
            )

            last_print = elapsed

        time.sleep(CHECK_INTERVAL)

    raise RuntimeError(
        f"{name} 이동 시간 초과"
    )


# ==========================================
# 그리퍼
# ==========================================

def gripper_open():

    print("\n[GRIPPER] OPEN", flush=True)

    mc.set_gripper_state(0, GRIPPER_SPEED)

    time.sleep(GRIPPER_WAIT)


def gripper_close():

    print("\n[GRIPPER] CLOSE", flush=True)

    mc.set_gripper_state(1, GRIPPER_SPEED)

    time.sleep(GRIPPER_WAIT)


# ==========================================
# 픽앤플레이스
# ==========================================

try:

    print(
        "\n========== START ==========",
        flush=True
    )

    # 1. 그리퍼 열기
    gripper_open()

    # 2. AMR 위 안전 위치
    move_coords("AMR_ABOVE", AMR_ABOVE)

    # 3. 바구니 접근
    move_coords("AMR_PICK", AMR_PICK)

    # 4. 바구니 잡기
    gripper_close()
    print("[PHONY_STAGE] FULL_PICKED", flush=True)

    # 5. 바구니 들어 올리기
    move_coords("AMR_ABOVE_LIFT", AMR_ABOVE)

    # 6. 출고 위치 위쪽으로 이동
    move_coords("OUTBOUND_ABOVE", OUTBOUND_ABOVE)

    # 7. 바구니 내려놓기
    move_coords("OUTBOUND_PLACE", OUTBOUND_PLACE)

    # 8. 바구니 놓기
    gripper_open()
    print("[PHONY_STAGE] FULL_PLACED", flush=True)

    # 9. 안전 위치로 상승
    move_coords("OUTBOUND_RETREAT", OUTBOUND_ABOVE)

    print(
        "\n========== COMPLETE ==========",
        flush=True
    )


except KeyboardInterrupt:

    print("\n[STOP] Keyboard interrupt", flush=True)

    try:
        mc.stop()
    except:
        pass
    raise


except Exception as e:

    print(f"\n[ERROR] {e}", flush=True)

    try:
        mc.stop()
    except:
        pass
    raise


finally:

    try:
        print(
            "[FINAL COORDS]",
            mc.get_coords(),
            flush=True
        )
    except:
        pass

    print("[FINALIZED]", flush=True)

'''

STATE_PERIOD_S = 0.2
STATE_TAKE_WAITING = ArmState.STATE_TAKE_WAITING
STATE_TAKING_FULL = ArmState.STATE_TAKING_FULL
STATE_ERROR = ArmState.STATE_ERROR
REASON_ARM_FAULT = "ARM_FAULT"
REASON_CANCELED = SwapBasket.Result.REASON_CANCELED


class RosPickPlaceNode(Node):
    """실물 Phony의 현재 test_pick_place 동작을 ROS 액션으로 제공한다.

    이 복사본은 채워진 바구니를 AMR에서 출고 위치로 옮기는 take_full만 수행한다.
    빈 바구니를 다시 AMR 트레이에 놓는 put_empty 동작은 원본에 없어 목표를 거절한다.
    """

    def __init__(self):
        super().__init__("test_ros_pick_place_arm_ship")
        self.declare_parameter("arm_id", "arm_ship")
        self.declare_parameter("robot_host", ROBOT_HOST)
        self.declare_parameter("robot_python", ROBOT_PYTHON)
        self.arm_id = str(self.get_parameter("arm_id").value)
        self.robot_host = str(self.get_parameter("robot_host").value)
        self.robot_python = str(self.get_parameter("robot_python").value)
        if self.arm_id != "arm_ship":
            raise ValueError("SwapBasket is contracted only for arm_ship")

        contract_path = REPO_ROOT / "interfaces" / "fleet_interfaces" / "contract.yaml"
        self._contract = load_contract(contract_path)
        self._boot_id = str(uuid.uuid4())
        self._admin = AdminState(self.arm_id, self._boot_id)
        self._lock = threading.RLock()
        self._alive = True
        self._busy = False
        self._state = STATE_TAKE_WAITING
        self._detail = ""
        self._order_id = ""
        self._holding = False
        self._gripper = ArmState.GRIPPER_OPEN

        self._state_pub = self.create_publisher(
            ArmState,
            self._contract.name("arm_state", arm=self.arm_id),
            to_ros_qos(self._contract.qos("arm_state")),
        )
        self.create_timer(STATE_PERIOD_S, self._publish_state)
        self._mode_srv = self.create_service(
            SetMode,
            self._contract.name("robot_set_mode", robot=self.arm_id),
            self._on_set_mode,
        )
        self._action_server = ActionServer(
            self,
            SwapBasket,
            self._contract.name("swap_basket", arm=self.arm_id),
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _handle: CancelResponse.ACCEPT,
            callback_group=ReentrantCallbackGroup(),
        )

    def _on_set_mode(self, request, response):
        with self._lock:
            reply = self._admin.set_mode(request.request_id, request.mode, time.monotonic())
        response.accepted = reply.accepted
        response.reason = reply.reason
        response.detail = reply.detail
        response.request_id = request.request_id
        return response

    def _on_goal(self, request):
        if not request.take_full or request.put_empty:
            self.get_logger().warning(
                "이 사본은 take_full=true, put_empty=false 목표만 지원합니다"
            )
            return GoalResponse.REJECT
        with self._lock:
            if self._busy:
                return GoalResponse.REJECT
            self._busy = True
        return GoalResponse.ACCEPT

    def _publish_state(self):
        with self._lock:
            mode = self._admin.mode
            last_request_id = self._admin.last_request_id
            msg = ArmState(
                arm_id=self.arm_id,
                boot_id=self._boot_id,
                state=self._state,
                detail=self._detail,
                lock=True,
                last_request_id=last_request_id,
                gripper=self._gripper,
                holding=self._holding,
                order_id=self._order_id,
                placed_total=0,
                mode=mode,
                forced=self._admin.forced,
                stamp=self.get_clock().now().to_msg(),
            )
        self._state_pub.publish(msg)

    def _remote_command(self):
        encoded = base64.b64encode(ROBOT_CODE.encode("utf-8")).decode("ascii")
        remote_code = "import base64; exec(base64.b64decode(" + repr(encoded) + "))"
        return [
            "ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            self.robot_host,
            self.robot_python + " -c " + shlex.quote(remote_code),
        ]

    def _stop_remote(self, proc):
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.write("\x03")
                proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def _run_remote(self, handle):
        proc = subprocess.Popen(
            self._remote_command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        lines = queue.Queue()

        def read_output():
            try:
                for line in proc.stdout:
                    lines.put(line.rstrip())
            finally:
                lines.put(None)

        threading.Thread(target=read_output, daemon=True).start()
        picked = False
        placed = False
        output_done = False
        while proc.poll() is None or not output_done:
            if not self._alive or handle.is_cancel_requested:
                self._stop_remote(proc)
                return proc.returncode, picked, placed, True
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                output_done = True
                continue
            if line == "[PHONY_STAGE] FULL_PICKED":
                picked = True
                with self._lock:
                    self._holding = True
                    self._gripper = ArmState.GRIPPER_CLOSED
            elif line == "[PHONY_STAGE] FULL_PLACED":
                placed = True
                with self._lock:
                    self._holding = False
                    self._gripper = ArmState.GRIPPER_OPEN
            self.get_logger().info(line)
        return proc.returncode, picked, placed, False

    def _execute(self, handle):
        request = handle.request
        with self._lock:
            self._order_id = request.order_id
            self._state = STATE_TAKING_FULL
            self._detail = ""
        handle.publish_feedback(SwapBasket.Feedback(phase="TAKE_FULL"))

        try:
            return_code, _picked, placed, canceled = self._run_remote(handle)
            if canceled:
                reason = REASON_CANCELED
                success = False
            elif return_code == 0 and placed:
                reason = ""
                success = True
            else:
                reason = REASON_ARM_FAULT
                success = False

            result = SwapBasket.Result(
                success=success,
                took_full=placed,
                put_empty_done=False,
                reason=reason,
            )
            with self._lock:
                self._state = STATE_ERROR if not success and not canceled else STATE_TAKE_WAITING
                self._detail = REASON_ARM_FAULT if not success and not canceled else ""
                self._order_id = ""
                if placed:
                    self._holding = False
                    self._gripper = ArmState.GRIPPER_OPEN
            if handle.is_cancel_requested:
                handle.canceled()
            elif success:
                handle.succeed()
            else:
                handle.abort()
            return result
        except Exception as exc:
            self.get_logger().error(f"pick-and-place 실행 실패: {exc}")
            with self._lock:
                self._state = STATE_ERROR
                self._detail = REASON_ARM_FAULT
                self._order_id = ""
            result = SwapBasket.Result(
                success=False, took_full=False, put_empty_done=False,
                reason=REASON_ARM_FAULT,
            )
            handle.abort()
            return result
        finally:
            with self._lock:
                self._busy = False

    def destroy_node(self):
        self._alive = False
        self._action_server.destroy()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = RosPickPlaceNode()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        node.get_logger().info(
            "실물 Phony ROS 서버 시작: TAKE_FULL만 지원, PUT_EMPTY 목표는 거절"
        )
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
