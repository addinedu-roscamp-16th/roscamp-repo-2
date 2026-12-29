# ---- 도킹 노드: /<podeN>/dock(Dock) 액션 서버 ----
# 단계 S4: 액션 연결(R1, R2, R9 ~ R12, R15). 도킹 동작은 fsm.py가 정하고, 이 노드는
#   영상 → 마커 자세(aruco.py) · odom을 받아 두고, 목표를 받으면 control_hz 주기로 fsm.step을 돌려
#   나온 속도를 cmd_vel로 낸다. dry_run:=true면 움직이지 않고 MEASURE만 한 뒤 그 값으로 결과를 낸다.
# cmd_vel은 목표 실행 중에만 낸다(R11). 노드가 켜져만 있을 때는 내지 않는다.
# 이름은 상대 이름만 쓴다(도킹 문서 4.2). 액션 이름은 contract.yaml에서 읽는다(IR-01).
from __future__ import annotations

import collections
import math
import os
import signal
import threading
import time
import traceback

import cv2
import numpy as np
import rclpy
from fleet_interfaces.action import Dock
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.exceptions import ParameterUninitializedException
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import (
    DurabilityPolicy,
    HistoryPolicy,
    QoSProfile,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from rclpy.signals import SignalHandlerOptions
from sensor_msgs.msg import CameraInfo, Image

from pode_dock import aruco
from pode_dock import fsm as F
from pode_dock.contract import default_contract_path, load_contract, robot_from_namespace
from pode_dock.params import DockParams, param_defaults

# 목록 밖 끝남(R9 코드 표에 없음): 로그에만 쓴다. 결과는 success=false
DIAG_ENV = "PODE_DOCK_DIAG_FILE"   # 진단 기록 파일 앞부분(없으면 꺼짐)
DIAG_MAX = 50000
EXCEPTION = "EXCEPTION"   # 제어 반복 안에서 예외
SHUTDOWN = "SHUTDOWN"     # 목표 중 노드가 꺼짐
WARN_PERIOD_S = 2.0


def stamp_seconds(stamp) -> float:
    return stamp.sec + stamp.nanosec * 1e-9


def yaw_from_quaternion(q) -> float:
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def image_to_bgr(msg):
    """sensor_msgs/Image(bgr8) → (h, w, 3) uint8 배열. 다른 인코딩이면 None."""
    if msg.encoding != "bgr8":
        return None
    rows = np.frombuffer(bytes(msg.data), np.uint8).reshape(msg.height, msg.step)
    return rows[:, : msg.width * 3].reshape(msg.height, msg.width, 3)


# cmd_vel: reliable · volatile · depth 1(사용자 결정 2026-12-13, 처리기록 30 · 31절).
# 받는 쪽(bringup · cmd_watchdog)이 reliable이라 best_effort는 연결이 안 된다. depth 1로 망이
# 끊겼다 이어질 때 다시 보내는 옛 명령을 마지막 1개로 줄인다(완전히 없애지는 못함).
CMD_VEL_QOS = QoSProfile(reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.VOLATILE,
                         history=HistoryPolicy.KEEP_LAST, depth=1)

class DockServer(Node):
    def __init__(self, **kwargs):
        super().__init__("dock_server", **kwargs)
        self.params = self._read_params()
        contract_file = self.declare_parameter("contract_file", "").value
        contract = load_contract(contract_file or default_contract_path())
        pods = contract.placeholders.get("pode", [])
        self.robot = robot_from_namespace(self.get_namespace(), pods)
        name = contract.name("dock", pode=self.robot)

        # ---- 받은 값: 최신 하나만, 잠금으로 ----
        self._data_lock = threading.Lock()
        self._odom: F.Odom | None = None
        self._frame: F.Frame | None = None
        self._camera = None                      # (행렬, 왜곡). camera_info 받기 전에는 None
        self._detector = aruco.Detector()
        self._warned: dict[str, float] = {}

        # ---- 목표 · 정지 ----
        self._goal_lock = F.GoalLock()           # R1
        self._pub_lock = threading.Lock()
        self._halted = False                     # 노드가 꺼지는 중: 0 아닌 명령을 더 내지 않음
        self._active = False                     # 목표 실행 중(cmd_vel을 낼 수 있는 때)
        self.last_result: F.Result | None = None  # 마지막 목표의 결과(사유 포함, 시험 · 진단용)

        # R15: 구독은 각각 MutuallyExclusive(서로 막지 않게), 액션은 Reentrant
        # 진단 기록(처리기록 35.19): 환경 변수 PODE_DOCK_DIAG_FILE이 있을 때만. 동작은 그대로이고
        # 영상마다 · 제어 주기마다 시각을 메모리에 모았다가 목표가 끝날 때 CSV로 덧붙여 쓴다
        self._diag_file = os.environ.get(DIAG_ENV) or None
        self._diag_frames = collections.deque(maxlen=DIAG_MAX)
        self._diag_ticks = collections.deque(maxlen=DIAG_MAX)
        on_image = self._on_image_diag if self._diag_file else self._on_image
        self.create_subscription(Image, "camera/image_raw", on_image,
                                 qos_profile_sensor_data,
                                 callback_group=MutuallyExclusiveCallbackGroup())
        self.create_subscription(CameraInfo, "camera/camera_info", self._on_info,
                                 qos_profile_sensor_data,
                                 callback_group=MutuallyExclusiveCallbackGroup())
        self.create_subscription(Odometry, "odom", self._on_odom, qos_profile_sensor_data,
                                 callback_group=MutuallyExclusiveCallbackGroup())
        # 발행자는 만들어 두지만 메시지는 목표 실행 중에만 낸다(R11)
        self._cmd_pub = self.create_publisher(Twist, "cmd_vel", CMD_VEL_QOS)
        self._debug_pub = (self.create_publisher(Image, "dock/debug_image", 1)
                           if self.params.debug_image else None)

        self._server = ActionServer(
            self, Dock, name,
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _h: CancelResponse.ACCEPT,  # R10: rclpy 기본값은 취소 거절
            callback_group=ReentrantCallbackGroup())
        self.get_logger().info(
            f"dock_server for {self.robot}: action {name}, dry_run={self.params.dry_run},"
            f" debug_image={self.params.debug_image},"
            f" side_approach={self.params.side_approach},"
            f" dock_markers={list(self.params.dock_markers)}")
        if self.params.dry_run:
            self.get_logger().warn(
                "dry_run: goals only MEASURE; cmd_vel carries zero velocity only")

    # ---- 파라미터: params.py 표 그대로 선언하고 DockParams로 검사 ----
    def _read_params(self) -> DockParams:
        values = {}
        for name, default in param_defaults().items():
            if isinstance(default, list):
                # 빈 목록은 형을 알 수 없으므로 형으로 선언한다. 값이 없으면 빈 목록
                self.declare_parameter(name, Parameter.Type.STRING_ARRAY)
                try:
                    value = self.get_parameter(name).value
                except ParameterUninitializedException:
                    value = None
                values[name] = [str(v) for v in value if str(v).strip()] if value else []
            else:
                values[name] = self.declare_parameter(name, default).value
        return DockParams(**values)

    def now(self) -> float:
        """노드 시계(s). 영상 header.stamp(같은 PC의 camera_rx 시계)와 바로 비교한다(R15)."""
        return self.get_clock().now().nanoseconds * 1e-9

    def _warn_throttled(self, key: str, text: str) -> None:
        t = time.monotonic()
        if t - self._warned.get(key, -math.inf) >= WARN_PERIOD_S:
            self._warned[key] = t
            self.get_logger().warn(text)

    # ================= 받기 =================
    def _on_info(self, msg: CameraInfo) -> None:
        camera = aruco.camera_from_info(msg.k, msg.d)
        with self._data_lock:
            self._camera = camera

    def _on_odom(self, msg: Odometry) -> None:
        # 끊김 판정은 받은 시각(노드 시계)으로 한다.
        # odom의 header.stamp는 로봇 시계라 PC와 다를 수 있다
        p, tw = msg.pose.pose, msg.twist.twist
        odom = F.Odom(self.now(), p.position.x, p.position.y, yaw_from_quaternion(p.orientation),
                      tw.linear.x, tw.angular.z)
        with self._data_lock:
            self._odom = odom

    def _on_image_diag(self, msg: Image, info) -> None:
        """진단용 등록(인자 2개면 rclpy가 MessageInfo를 넘긴다). 하는 일은 _on_image와 같다."""
        self._on_image(msg, info, time.time_ns())

    def _on_image(self, msg: Image, info=None, t_enter=0) -> None:
        # 검출은 목표 실행 중에만 한다(쉬는 동안 CPU를 쓰지 않음). debug_image면 늘 한다
        if not self._active and self._debug_pub is None:
            return
        with self._data_lock:
            camera = self._camera
        if camera is None:
            # camera_info 전에는 Frame을 만들지 않는다 → 목표는 R2 · R13에서 CAMERA_LOST
            self._warn_throttled("info", "camera/image_raw arrives but no camera/camera_info yet")
            return
        image = image_to_bgr(msg)
        if image is None:
            self._warn_throttled("encoding", f"image encoding is {msg.encoding!r}, expected bgr8")
            return
        t_det0 = time.time_ns() if t_enter else 0
        poses = aruco.detect_markers(image, camera[0], camera[1], aruco.MARKER_IDS,
                                     None, self._detector)
        t_det1 = time.time_ns() if t_enter else 0
        frame = F.Frame(stamp_seconds(msg.header.stamp), tuple(poses))
        with self._data_lock:
            used = self._frame is None or frame.stamp > self._frame.stamp
            if used:   # 늦게 온 옛 영상은 버림
                self._frame = frame
        if t_enter:
            self._diag_frames.append((
                msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec,
                info.get("source_timestamp", 0), info.get("received_timestamp", 0),
                t_enter, t_det0, t_det1, time.time_ns() if used else 0, len(poses)))
        if self._debug_pub is not None:
            self._publish_debug(msg, image, poses, camera[0])

    def _publish_debug(self, msg, image, poses, matrix) -> None:
        """검출한 마커 가운데에 점과 지금 코드의 글자를 그린 영상(돌리지 않음)."""
        out = image.copy()
        for i, pose in enumerate(poses):
            u = matrix[0, 0] * pose.x / pose.z + matrix[0, 2]
            v = matrix[1, 1] * pose.y / pose.z + matrix[1, 2]
            cv2.circle(out, (int(round(u)), int(round(v))), 6, (0, 0, 255), -1)
            cv2.putText(out, aruco.label(pose), (10, 25 + 22 * i), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, (0, 0, 255), 1)
        debug = Image()
        debug.header = msg.header
        debug.height, debug.width = out.shape[:2]
        debug.encoding = "bgr8"
        debug.step = debug.width * 3
        debug.data = out.tobytes()
        self._debug_pub.publish(debug)

    # ================= 내기 =================
    def _publish(self, cmd: F.Command) -> None:
        moving = cmd.v != 0.0 or cmd.w != 0.0
        if moving and self.params.dry_run:
            raise RuntimeError(f"dry_run must not send motion: {cmd}")
        with self._pub_lock:
            if moving and self._halted:
                return
            msg = Twist()
            msg.linear.x = float(cmd.v)
            msg.angular.z = float(cmd.w)
            self._cmd_pub.publish(msg)

    def _stop_motion(self) -> None:
        """0 속도 3번(제어 주기 간격). 예외 · 노드 종료 때 쓴다."""
        period = 1.0 / self.params.control_hz
        for i in range(F.STOP_REPEATS):
            if i:
                time.sleep(period)
            self._publish(F.ZERO)

    def halt(self) -> None:
        """노드가 꺼지기 전에 부른다.

        실행 중인 목표가 있으면 0 속도를 내고, 그 뒤 움직임을 막는다.
        """
        with self._pub_lock:
            was_active = self._active      # 켜기 전에 읽는다(실행 스레드가 먼저 끝날 수 있음)
            self._halted = True
        if was_active:
            self.get_logger().warn("shutting down during a goal: sending zero velocity")
            self._stop_motion()

    # ================= 목표 =================
    def _on_goal(self, request) -> GoalResponse:
        if self._halted:
            return GoalResponse.REJECT
        if not self._goal_lock.try_acquire():   # R1: 검사와 점유를 잠금 안에서 한 번에
            self.get_logger().warn(
                f"DOCK goal {request.dock_id!r} rejected: another goal is active")
            return GoalResponse.REJECT
        self.get_logger().info(f"DOCK goal accepted robot={self.get_namespace()}"
                               f" dock_id={request.dock_id} dry_run={self.params.dry_run}")
        return GoalResponse.ACCEPT

    def _execute(self, goal_handle):
        dock_id = goal_handle.request.dock_id
        robot = self.get_namespace()
        fsm = None
        result = None
        phase = None
        try:
            self._active = True
            fsm = F.DockFsm(self.params, dock_id, self.now())
            period = 1.0 / self.params.control_hz
            next_tick = time.monotonic()
            while result is None:
                if self._halted or not self.context.ok():
                    result = F.Result(False, 0.0, 0.0, 0.0, SHUTDOWN, fsm.phase)
                    if self.context.ok():
                        self._stop_motion()   # halt()도 내지만, 어느 쪽이 먼저든 0 속도가 나가게
                    break
                with self._data_lock:
                    odom, frame = self._odom, self._frame
                if self._diag_file:
                    self._diag_ticks.append((time.time_ns(), frame.stamp if frame else 0.0,
                                             fsm.phase))
                step = fsm.step(self.now(), odom, frame, goal_handle.is_cancel_requested)
                if step.cmd is not None:
                    self._publish(step.cmd)
                if step.phase != phase:                         # R12
                    phase = step.phase
                    goal_handle.publish_feedback(Dock.Feedback(phase=phase))
                    self.get_logger().info(f"DOCK phase={phase} robot={robot} dock_id={dock_id}")
                result = step.result
                if result is None:
                    next_tick += period
                    time.sleep(max(0.0, next_tick - time.monotonic()))
        except Exception:   # noqa: BLE001  제어 중 어떤 예외든 먼저 멈춘다
            self.get_logger().error(f"DOCK control loop error:\n{traceback.format_exc()}")
            try:
                self._stop_motion()
            except Exception:   # noqa: BLE001
                self.get_logger().error(f"zero velocity failed:\n{traceback.format_exc()}")
            result = F.Result(False, 0.0, 0.0, 0.0, EXCEPTION,
                              fsm.phase if fsm is not None else "")
        finally:
            self._active = False
            try:
                self._finish(goal_handle, result, robot, dock_id)
            finally:
                self._goal_lock.release()             # R1: 끝나면(어떻게 끝나든) 점유를 푼다
        return Dock.Result(success=bool(result.success), error_x_cm=float(result.error_x_cm),
                           error_y_cm=float(result.error_y_cm),
                           error_yaw_deg=float(result.error_yaw_deg))

    def _diag_dump(self, result) -> None:
        _diag_dump_impl(self, result)

    def _finish(self, goal_handle, result: F.Result, robot: str, dock_id: str) -> None:
        self.last_result = result
        if self._diag_file:
            self._diag_dump(result)
        if result.success:
            self.get_logger().info(
                f"DOCK_OK robot={robot} dock_id={dock_id} phase={result.phase}"
                f" error_x_cm={result.error_x_cm:+.2f} error_y_cm={result.error_y_cm:+.2f}"
                f" error_yaw_deg={result.error_yaw_deg:+.2f} dry_run={self.params.dry_run}")
            goal_handle.succeed()
            return
        self.get_logger().warn(                                            # R9
            f"DOCK_FAIL robot={robot} dock_id={dock_id} phase={result.phase}"
            f" reason={result.reason}")
        if result.reason == F.CANCELED and goal_handle.is_cancel_requested:
            goal_handle.canceled()                                         # R10
        else:
            goal_handle.abort()


def _diag_append(path, header, rows):
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(header + "\n")
        for r in rows:
            f.write(",".join(str(x) for x in r) + "\n")


def _diag_dump_impl(node, result) -> None:
    """진단 기록을 파일에 덧붙인다(목표가 끝난 뒤, 제어 반복 밖).

    실패해도 도킹 결과에는 영향 없음.
    """
    try:
        goal_end = time.time_ns()
        frames, ticks = list(node._diag_frames), list(node._diag_ticks)
        node._diag_frames.clear()
        node._diag_ticks.clear()
        base = node._diag_file
        _diag_append(base + "_frames.csv",
                     "stamp_ns,dds_source_ns,dds_received_ns,callback_enter_ns,aruco_start_ns,"
                     "aruco_end_ns,frame_set_ns,markers", frames)
        _diag_append(base + "_ticks.csv", "tick_ns,frame_stamp_s,phase", ticks)
        _diag_append(base + "_goals.csv", "end_ns,success,reason,phase",
                     [(goal_end, int(result.success), result.reason, result.phase)])
    except Exception:   # noqa: BLE001  진단 실패는 도킹에 영향을 주지 않는다
        node.get_logger().warn(f"diag dump failed:\n{traceback.format_exc()}")


def main(args=None):
    # rclpy의 신호 처리를 끈다: 켜 두면 Ctrl+C에 rclpy가 먼저 컨텍스트를 꺼서 0 속도를 낼 수 없다.
    # Ctrl+C(SIGINT) · SIGTERM은 KeyboardInterrupt로 받아 halt()로 0 속도를 낸 뒤 끈다.
    # SIGKILL · 전원 차단은 막을 수 없다(로봇 쪽 모터 watchdog이 필요, S5에서 확인).
    rclpy.init(args=args, signal_handler_options=SignalHandlerOptions.NO)

    def on_signal(_signum, _frame):
        raise KeyboardInterrupt

    # 셸 백그라운드로 띄우면 SIGINT가 '무시'로 물려받아져 파이썬이 Ctrl+C를 받지 않으므로 직접 건다
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    node = executor = None
    try:
        node = DockServer()
        executor = MultiThreadedExecutor(num_threads=6)
        executor.add_node(node)
        while rclpy.ok():
            executor.spin_once(timeout_sec=0.1)   # 짧게 돌아 신호를 바로 받는다
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.halt()
        if executor is not None:
            executor.shutdown(timeout_sec=1.0)
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
