"""Gazebo 3대 시뮬 전용 노드 둘. 실물에서는 쓰지 않는다.
sim_stand_in: 로봇마다 실제 위치 중계(/sim/truth/{pode}), 시뮬 배터리(/{pode}/sim/battery), 선택적으로 도크 대역과 peer_obstacles 노드를 둔다.
  도크 대역은 주차 칸 마커 도킹 동안에만 /{pode}/cmd_vel을 낸다.
  그동안 pode_fsm의 dock은 dock_fsm으로 비켜 있고 Nav2 goal은 없다.
wait_ready: 모든 로봇의 /{pode}/state가 IDLE로 1 s 이어지면 0으로 끝난다(ready.py). timeout_s(벽시계) 안에 안 되면 1.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time
from pathlib import Path

import rclpy
from fake_robots.battery import Battery
from fake_robots.common import (
    TRUTH_TOPIC,
    load_contract_param,
    load_site_param,
)
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.action import Dock
from fleet_interfaces.msg import EStop, RobotState
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rcl_interfaces.msg import SetParametersResult
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import BatteryState

from fleet_gz_sim.dock_stand_in import (
    BODY_RADIUS_M,
    PARK_LIMIT_S,
    ClockWatch,
    body_gaps,
    dock_done,
    dock_outcome,
    dock_phase,
    park_feedback,
    park_plan,
    park_step,
    require_dock_stub_allowed,
    stub_may_answer,
)
from fleet_gz_sim.fleet_setup import stand_in_inputs
from fleet_gz_sim.launch_parts import BATTERY_TOPIC
from fleet_gz_sim.quaternion import yaw_of
from fleet_gz_sim.ready import everyone_idle

READY_HOLD_S = 1.0
REPORT_FRESH_S = 0.5  # pode_fsm은 state를 5 Hz로 낸다
CLOCK_STALL_S = 5.0  # Gazebo 시각이 이만큼(wall 초) 안 움직이면 도크 실패
BATTERY_PERIOD_S = 0.5  # 배터리를 내는 간격(Gazebo 시간)
STAND_STILL_M = 0.01  # 한 간격 동안 이보다 덜 움직였으면 서 있다
TRUTH_STALE_S = 1.0  # 주차 도킹 중 실제 위치가 이만큼(Gazebo 초) 안 오면 멈추고 실패


class SimStandIn(Node):
    def __init__(self, **kwargs):
        super().__init__("sim_stand_in", **kwargs)
        self.declare_parameter("robots", ["pode1", "pode2", "pode3"])
        stub = bool(self.declare_parameter("dock_stub", False).value)
        self.declare_parameter("peer_obstacles", False)  # main이 읽는다(peer_nodes)
        self.declare_parameter("peer_standing_shape", "disc")
        self.declare_parameter("peer_lane_robots", "")
        self.declare_parameter("peer_lane_m", 0.0)
        self.declare_parameter("plan_keep_nodes", False)  # main()이 읽는다
        self.declare_parameter("plan_keep_skip", "")  # 길 유지 노드를 두지 않을 로봇(쉼표)
        # 비상정지 확인(contract 1.10): 켜면 /safety/estop의 active=false를 받기 전까지 도킹하지 않는다
        estop_required = bool(self.declare_parameter("estop_required", False).value)
        self._estop: bool | None = None if estop_required else False  # None은 아직 모름
        if stub:  # 무엇보다 먼저: 격리된 Gazebo 실행 밖에서는 도크를 받지 않는다
            require_dock_stub_allowed(bool(self.get_parameter("use_sim_time").value),
                                      os.environ, rmw=rclpy.get_rmw_implementation_identifier(),
                                      workdir=Path.cwd())
            self.add_on_set_parameters_callback(self._keep_sim_time)
        contract = load_contract_param(self)
        self._site = load_site_param(self)
        path = self.declare_parameter("scenario_file", "").value
        seed = int(self.declare_parameter("scenario_seed", -1).value)
        if stub and not path:
            raise ValueError("parameter scenario_file is required with dock_stub")
        scenario = stand_in_inputs(path, None if seed < 0 else seed) if path else None
        self._duration = scenario.dock_s if stub else 0.0
        self._lock = threading.Lock()
        self._pose: dict[str, tuple[float, float, float]] = {}
        self._pose_at: dict[str, float] = {}  # 로봇마다 실제 위치를 받은 Gazebo 시각
        self._batteries: dict[str, tuple[Battery, object]] = {}  # 로봇: (모형, 발행자)
        self._battery_at: dict[str, tuple[float, float]] = {}  # 지난 배터리 계산 때 자리
        self._turn: dict[str, int] = {}  # 로봇마다 마지막으로 받은 도크 목표 번호
        self._cmd: dict[str, object] = {}  # 로봇마다 바퀴 명령 발행자(주차 칸 도킹 동안만 낸다)
        qos = to_ros_qos(contract.qos("robot_state"))
        group = ReentrantCallbackGroup()
        if estop_required:
            self.create_subscription(EStop, contract.name("estop"), self._on_estop,
                                     to_ros_qos(contract.qos("estop")), callback_group=group)
        self.dock_servers = []
        for robot in self.get_parameter("robots").value:
            pub = self.create_publisher(RobotState, TRUTH_TOPIC.format(robot=robot), qos)
            self.create_subscription(Odometry, f"/{robot}/sim/truth",
                                     lambda msg, r=robot, p=pub: self._on_truth(r, p, msg), 10)
            if scenario is not None:
                spots = [self._site.node_pose(w) for w in self._site.parking]
                mine = [f for f in scenario.faults if f.get("robot") == robot]
                self._batteries[robot] = (Battery(mine, spots), self.create_publisher(
                    BatteryState, BATTERY_TOPIC.format(robot=robot), qos_profile_sensor_data))
            if not stub:
                continue
            self._cmd[robot] = self.create_publisher(Twist, f"/{robot}/cmd_vel", 10)
            self.dock_servers.append(ActionServer(
                self, Dock, contract.name("dock", pode=robot),
                execute_callback=lambda handle, r=robot: self._dock(r, handle),
                goal_callback=lambda _goal: GoalResponse.ACCEPT,
                cancel_callback=lambda _handle: CancelResponse.ACCEPT,
                callback_group=group))
        if self._batteries:
            self.create_timer(BATTERY_PERIOD_S, self._publish_batteries)
        robots = self.get_parameter("robots").value
        what = "SIM DOCK STUB and truth" if stub else "truth (dock left to pode_fsm)"
        self.get_logger().info(f"sim stand-in: {what} for {robots},"
                               f" estop_required={str(estop_required).lower()}")

    def _on_estop(self, msg: EStop) -> None:
        if self._estop is not msg.active:
            self._estop = msg.active
            self.get_logger().warn(f"ESTOP {'on' if msg.active else 'released'}"
                                   f" (source {msg.source})")

    def _estopped(self) -> bool:
        return self._estop is not False

    @staticmethod
    def _keep_sim_time(params) -> SetParametersResult:
        for param in params:
            if param.name == "use_sim_time" and param.value is not True:
                return SetParametersResult(successful=False,
                                           reason="the dock stub runs only on Gazebo time")
        return SetParametersResult(successful=True)

    def _on_truth(self, robot: str, pub, msg: Odometry) -> None:
        p = msg.pose.pose
        pose = (p.position.x, p.position.y, yaw_of(p.orientation))
        with self._lock:
            self._pose[robot] = pose
            self._pose_at[robot] = self._now()
        out = RobotState(robot_id=robot, state=RobotState.STATE_IDLE, stamp=msg.header.stamp)
        out.pose.x, out.pose.y, out.pose.theta = pose
        pub.publish(out)

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _publish_batteries(self) -> None:
        now = self._now()
        if now <= 0.0:
            return  # /clock를 아직 못 받았다
        for robot, (battery, pub) in self._batteries.items():
            with self._lock:
                pose = self._pose.get(robot)
            if pose is None:
                continue  # 실제 위치를 아직 모른다
            x, y = pose[0], pose[1]
            before = self._battery_at.get(robot)
            self._battery_at[robot] = (x, y)
            standing = before is not None and math.dist(before, (x, y)) < STAND_STILL_M
            level = battery.percent(now, x, y, standing)
            msg = BatteryState(percentage=level / 100.0, present=True)
            msg.header.stamp = self.get_clock().now().to_msg()
            pub.publish(msg)

    def _dock(self, robot: str, handle):
        with self._lock:
            turn = self._turn[robot] = self._turn.get(robot, 0) + 1
        if not stub_may_answer(self.get_clock().ros_time_is_active, self._now()):
            self.get_logger().warn(f"{robot}: no Gazebo time, dock fails")
            handle.abort()
            return Dock.Result(success=False)
        if self._estopped():
            self.get_logger().warn(f"{robot}: ESTOP, dock fails")
            handle.abort()
            return Dock.Result(success=False)
        station = self._site.stations.get(handle.request.dock_id)
        if station is None:
            plan = park_plan(self._site, handle.request.dock_id)
            if plan is not None:
                return self._park(robot, handle, turn, plan)
            self.get_logger().warn(f"{robot}: dock {handle.request.dock_id!r} is not a station")
            handle.abort()
            return Dock.Result(success=False)
        target = self._site.node_pose(station.dock)
        start, phase = self._now(), ""
        watch = ClockWatch(CLOCK_STALL_S)
        while rclpy.ok():
            stopped = self._stopped(robot, turn, handle, watch)
            if stopped is not None:
                return stopped[0]
            elapsed = self._now() - start
            now_phase = dock_phase(elapsed, self._duration)
            if now_phase != phase:
                phase = now_phase
                handle.publish_feedback(Dock.Feedback(phase=phase))
            if dock_done(elapsed, self._duration):
                break
            time.sleep(0.02)
        return self._judge(robot, handle, target)

    def _stopped(self, robot: str, turn: int, handle, watch: ClockWatch):
        """비상정지, 취소, 새 목표, Gazebo 시각 멈춤이면 목표를 끝내고 (결과, 까닭). 아니면 None."""
        with self._lock:
            replaced = self._turn[robot] != turn
        if self._estopped():
            self.get_logger().warn(f"{robot}: ESTOP, dock fails")
            handle.abort()
            return Dock.Result(success=False), "estop"
        if handle.is_cancel_requested:
            handle.canceled()
            return Dock.Result(success=False), "canceled"
        if replaced:  # 새 목표가 오면 이전 목표는 실패로 끝난다(FakePode와 같다)
            handle.abort()
            return Dock.Result(success=False), "replaced"
        if watch.stalled(self._now(), time.monotonic()):
            self.get_logger().warn(f"{robot}: Gazebo time stopped, dock fails")
            handle.abort()
            return Dock.Result(success=False), "gazebo time stopped"
        return None

    def _park(self, robot: str, handle, turn: int, plan):
        """주차 칸 마커 도킹: 실제 위치를 보며 다가가기, 제자리 180° 회전, 후진으로 칸에 세운다.
        회전과 후진 동안 몸과 진열대 · 벽 사이 최소 틈을 재서 PARK_DOCK 줄로 남긴다.
        틈은 기록 전용이고 판정에는 쓰지 않는다."""
        pub = self._cmd[robot]
        start, phase, step = self._now(), "", "approach"
        watch = ClockWatch(CLOCK_STALL_S)
        gaps = [math.inf, math.inf]  # 회전 · 후진 동안 (진열대, 벽) 최소 틈
        why = ""  # 비지 않으면 그 까닭으로 실패
        try:
            while rclpy.ok():
                stopped = self._stopped(robot, turn, handle, watch)
                if stopped is not None:  # 끊긴 도킹도 그때까지의 틈을 남긴다
                    with self._lock:
                        pose = self._pose.get(robot)
                    if pose is not None:
                        self._park_record(robot, handle.request.dock_id, False,
                                          dock_outcome(pose, plan.end), gaps, stopped[1])
                    return stopped[0]
                with self._lock:
                    pose, seen = self._pose.get(robot), self._pose_at.get(robot)
                if pose is None:
                    break  # _judge가 실패로 끝낸다
                if seen is None or self._now() - seen > TRUTH_STALE_S:
                    why = f"no truth pose for {TRUTH_STALE_S:.1f} s"
                    break
                step, v, w = park_step(plan, step, pose)
                if step in ("turn", "reverse", "done"):
                    gaps = [min(a, b) for a, b in zip(gaps, body_gaps(self._site, pose[:2]),
                                                      strict=True)]
                now_phase = park_feedback(step)
                if now_phase != phase:
                    phase = now_phase
                    handle.publish_feedback(Dock.Feedback(phase=phase))
                if step == "done":
                    break
                if self._now() - start > PARK_LIMIT_S:
                    why = f"not done in {PARK_LIMIT_S:.0f} s ({step})"
                    break
                cmd = Twist()
                cmd.linear.x, cmd.angular.z = v, w
                if self._estopped():
                    continue  # 내기 직전에 다시 본다. 다음 바퀴의 _stopped가 끝낸다
                pub.publish(cmd)
                time.sleep(0.02)
        finally:
            pub.publish(Twist())  # 어떻게 끝나든 바퀴를 세운다
        return self._judge(robot, handle, plan.end, gaps=gaps, why=why)

    def _park_record(self, robot: str, dock_id: str, ok: bool, outcome, gaps, why: str) -> None:
        """주차 도킹 결과 줄과, 판 폴더 로그에서 grep PARK_DOCK으로 모을 key=value 줄."""
        ex, ey = outcome[1], outcome[2]
        self.get_logger().info(
            f"{robot}: dock {dock_id} {'ok' if ok else 'FAILED'} ({ex:.1f}, {ey:.1f}) cm, "
            f"min gap shelf {gaps[0]:.3f} m wall {gaps[1]:.3f} m" + (f": {why}" if why else ""))
        self.get_logger().info(
            f"PARK_DOCK robot={robot} dock={dock_id} ok={int(ok)} ex_cm={ex:.1f} "
            f"ey_cm={ey:.1f} min_shelf_m={gaps[0]:.3f} min_wall_m={gaps[1]:.3f} "
            f"body_r_m={BODY_RADIUS_M} why={why.replace(' ', '_') or '-'}")

    def _judge(self, robot: str, handle, target, gaps=None, why=""):
        with self._lock:
            pose = self._pose.get(robot)
        if pose is None:
            self.get_logger().warn(f"{robot}: no truth pose yet, dock fails")
            handle.abort()
            return Dock.Result(success=False)
        outcome = dock_outcome(pose, target)
        ok, ex, ey, eyaw = outcome
        ok = ok and not why
        if gaps is None:
            self.get_logger().info(f"{robot}: dock {handle.request.dock_id} "
                                   f"{'ok' if ok else 'FAILED'} ({ex:.1f}, {ey:.1f}) cm")
        else:
            self._park_record(robot, handle.request.dock_id, ok, outcome, gaps, why)
        handle.succeed() if ok else handle.abort()
        return Dock.Result(success=ok, error_x_cm=ex, error_y_cm=ey, error_yaw_deg=eyaw)


def peer_nodes(node) -> list:
    """peer_obstacles가 참이면 로봇마다의 pode_peer_obstacles 노드들, 아니면 빈 목록."""
    if not node.get_parameter("peer_obstacles").value:
        return []
    from pode_peer_obstacles.node import make_fleet
    robots = ",".join(node.get_parameter("robots").value)
    return make_fleet(robots, node.get_parameter("use_sim_time").value, node.context,
                      standing_shape=node.get_parameter("peer_standing_shape").value,
                      lane_robots=node.get_parameter("peer_lane_robots").value,
                      lane_m=float(node.get_parameter("peer_lane_m").value))


def plan_keep_nodes(node) -> list:
    """node의 plan_keep_nodes가 참이면 로봇마다의 길 유지 노드(pode_plan_keep), 아니면 빈 목록.
    plan_keep_skip에 적은 로봇(길 유지를 끈 청소 로봇)은 뺀다."""
    if not node.get_parameter("plan_keep_nodes").value:
        return []
    from pode_plan_keep.node import make_fleet
    skip = set(filter(None, node.get_parameter("plan_keep_skip").value.split(",")))
    robots = [r for r in node.get_parameter("robots").value if r not in skip]
    return make_fleet(robots, True,
                      node.get_parameter("use_sim_time").value, node.context)


def main(args=None):
    rclpy.init(args=args)
    node = SimStandIn()
    keepers = plan_keep_nodes(node)
    peers = peer_nodes(node) + keepers
    # 길 유지 노드가 있으면: 도크 대역과 길 유지 노드의 실행 콜백은 끝날 때까지 스레드를 쥔다.
    # 로봇마다 도크 하나와 길 유지 요청 둘(pode_plan_keep MAX_RUNNING)이 쥐어도 응답과 취소
    # 콜백이 돌 스레드가 남게 한다(CPU 수로 정하는 기본값은 작을 수 있다). 없으면 main과 같다
    robots = len(node.get_parameter("robots").value)
    executor = (MultiThreadedExecutor(num_threads=robots * 3 + 4) if keepers
                else MultiThreadedExecutor())
    for each in (node, *peers):
        executor.add_node(each)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()  # 돌던 콜백이 끝난 뒤에 노드를 지운다
        for each in (node, *peers):
            each.destroy_node()
        rclpy.try_shutdown()


def wait_ready(args=None):
    rclpy.init(args=args)
    node = Node("wait_ready")
    node.declare_parameter("robots", ["pode1", "pode2", "pode3"])
    node.declare_parameter("timeout_s", 180.0)
    contract = load_contract_param(node)
    robots = list(node.get_parameter("robots").value)
    timeout = float(node.get_parameter("timeout_s").value)
    last: dict[str, tuple[str, float]] = {}  # 로봇마다 (상태, 받은 벽시계 시각)
    for robot in robots:
        node.create_subscription(
            RobotState, contract.name("robot_state", pode=robot),
            lambda msg, r=robot: last.__setitem__(r, (msg.state, time.monotonic())),
            to_ros_qos(contract.qos("robot_state")))
    deadline, since, code = time.monotonic() + timeout, None, 1
    try:
        while rclpy.ok() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
            ready = everyone_idle(last, robots, time.monotonic(), REPORT_FRESH_S)
            since = (since or time.monotonic()) if ready else None
            if since is not None and time.monotonic() - since >= READY_HOLD_S:
                node.get_logger().info(f"all robots IDLE: {robots}")
                code = 0
                break
        else:
            states = {r: last[r][0] for r in last}
            node.get_logger().error(f"robots not IDLE after {timeout:.0f} s: {states}")
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
    sys.exit(code)
