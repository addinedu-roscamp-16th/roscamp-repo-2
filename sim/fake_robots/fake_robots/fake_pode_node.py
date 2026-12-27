"""FakePode: robot_state, move_to, dock을 가진 가짜 이동 로봇. 일정대로 고장을 낸다.

retreat는 보는 방향 그대로 뒤로 가고, 뒤에 물체가 있으면 서서 OBSTACLE_BEHIND로 끝낸다.
MoveTo mode가 nav_goal이면 path 없이 스스로 길을 짠다(nav_goal_drive.py).
"""
from __future__ import annotations

import math
import random
import threading
import time
import uuid
from dataclasses import fields

import rclpy
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.action import Dock, MoveTo, Retreat
from fleet_interfaces.msg import EStop, FleetEvent, RobotState
from fleet_interfaces.srv import SetMode
from rclpy.action import ActionServer
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import Header

from fake_robots import fake_admin
from fake_robots.ahead import seen, where_now, yields
from fake_robots.battery import Battery
from fake_robots.beat_watch import BeatWatch
from fake_robots.common import (
    TRUTH_TOPIC,
    ScenarioClock,
    load_contract_param,
    load_params_param,
    load_scenario_param,
    load_site_param,
    node_name,
)
from fake_robots.dock_front import dock_way
from fake_robots.motion import DelayLine, FaultSchedule, Motion
from fake_robots.no_plan import NoPlan
from fake_robots.pode_goal import NAV_ABORT_DELAY_S, _Goal
from fake_robots.pode_goals import PodeGoals
from fake_robots.pode_order import RETREAT, PodeOrder
from fake_robots.pode_report import PodeReport
from fake_robots.pode_retreat import PodeRetreat
from fake_robots.recovery import ObstacleRecovery, RecoveryParams
from fake_robots.world.free_space import FreeSpace

OFF_COURSE_M = 1.0  # 운영자가 치운 로봇이 가는 곳(지도 모서리 밖)
CONTROL_RATE_HZ = 20.0
# 도킹 마커 표가 있는 도크(S7-2): 도크 자리 · 앞 자리에 섰다고 보는 거리, 마커가 보이는 방향 차이
DOCK_AT_M = 0.05
FRONT_AT_M = 0.05
MARKER_SEEN_RAD = math.radians(15.0)


class FakePodeNode(PodeGoals, PodeOrder, PodeRetreat, PodeReport, Node):
    def __init__(self, parameter_overrides=None, **kwargs):
        super().__init__(node_name("fake", "robot_id", parameter_overrides),
                         parameter_overrides=parameter_overrides, **kwargs)
        self.declare_parameter("robot_id", "pode1")
        self.declare_parameter("state_rate_hz", 5.0)
        self.declare_parameter("heartbeat_timeout_s", -1.0)  # <0: 파일 값, 0: 안 멈춤
        # 비상정지 확인(contract 1.10): 켜면 /safety/estop의 active=false를 받기 전까지 선다
        estop_required = bool(self.declare_parameter("estop_required", False).value)
        self.robot_id = self.get_parameter("robot_id").value
        contract = load_contract_param(self)
        site = load_site_param(self)
        scenario = load_scenario_param(self, site)
        cfg = scenario.robots[self.robot_id]
        self._cfg, self._dock_cfg = cfg, scenario.dock
        # 스테이션(dock_id)마다 처음 실패할 도킹 수
        self._dock_fails_left = dict(scenario.dock.fails.get(self.robot_id, {}))
        self._rng = random.Random(f"{scenario.seed}-{self.robot_id}")
        self._faults = FaultSchedule(scenario.faults, self.robot_id)
        # 충전 자리는 주차 지점이다. low_battery가 없으면 늘 90
        self._battery = Battery([f for f in scenario.faults if f.robot == self.robot_id],
                                [site.node_pose(n) for n in site.parking])
        x, y = site.node_pose(cfg.start)
        self._motion = Motion(x, y)
        self._reports = DelayLine(cfg.report_delay_s)
        x0, y0, _, _ = site.bounds()
        self._off_course = (x0 - OFF_COURSE_M, y0 - OFF_COURSE_M)
        self._site = site
        self._removed = False
        # 앞 물체와 자기 복구. 값은 노드 파라미터로 바꾼다(recovery_attempts 0: 복구 없음)
        self._recovery = ObstacleRecovery(RecoveryParams(**{
            f.name: self.declare_parameter(f.name, f.default).value
            for f in fields(RecoveryParams)}))
        self._space = FreeSpace(site, self._recovery.p.robot_radius_m)  # nav_goal 모드의 길 찾기
        self._no_plan = NoPlan(scenario.plan_fail_retry)
        self._others = {}  # 다른 로봇의 진실 자세와 받은 때, 속도(ahead.seen)
        self._sc = ScenarioClock(self)
        self._lock = threading.RLock()
        self._alive = True
        self._active: _Goal | None = None
        self._goals: dict[bytes, _Goal] = {}
        self._rest = RobotState.STATE_IDLE
        # 락 · 모드 · 요청 번호 · 강제 입력(nav_fail · ERROR)
        self._admin = fake_admin.FakeAdmin(self.robot_id, str(uuid.uuid4()),
                                           keys=fake_admin.PODE_KEYS,
                                           estop_required=estop_required)
        self._estop_heard: EStop | None = None  # 통신이 끊긴 동안 온 값은 돌아온 뒤 반영한다
        self._last_t = self._sc.now()
        params = load_params_param(self)
        timeout = float(self.get_parameter("heartbeat_timeout_s").value)
        self._beat_timeout = timeout if timeout >= 0 else float(params["heartbeat_timeout_s"])
        # path가 로봇 자리에서 이보다 멀면 따라가지 않는다(관제 lane_error_warn_m)
        self._connect_tolerance = float(params["lane_error_warn_m"])
        # 실물 Pode처럼: 다음 조각을 받았으면 nav_goal 끝 노드 이만큼 앞에서 넘어가고(pode_fsm
        # pass_m), 아니면 끝에 서서 이 각속도로 목표 방향으로 돈다(RPP). 값은 관제 파일에서 읽는다
        self._pass_m = float(params["nav_pass_m"])
        self._turn_rps = float(params["nav_turn_rps"])
        self._beats = BeatWatch(self._beat_timeout, time.monotonic())

        self._state_pub = self.create_publisher(
            RobotState, contract.name("robot_state", pode=self.robot_id),
            to_ros_qos(contract.qos("robot_state")))
        self._truth_pub = self.create_publisher(
            RobotState, TRUTH_TOPIC.format(robot=self.robot_id),
            to_ros_qos(contract.qos("robot_state")))
        self.create_subscription(
            Header, contract.name("heartbeat"), self._on_heartbeat,
            to_ros_qos(contract.qos("heartbeat")))
        if estop_required:
            self.create_subscription(EStop, contract.name("estop"), self._on_estop,
                                     to_ros_qos(contract.qos("estop")))
        if any(f.robot == self.robot_id and (f.after_event or f.until_event)
               for f in scenario.faults):
            # 사건으로 시작하거나 끝나는 고장만 관제 사건을 듣는다(scenario_cfg.Fault)
            self.create_subscription(
                FleetEvent, contract.name("events"), self._on_event,
                to_ros_qos(contract.qos("events")))
        for other in scenario.robots:
            if other != self.robot_id:
                self.create_subscription(
                    RobotState, TRUTH_TOPIC.format(robot=other), self._on_other,
                    to_ros_qos(contract.qos("robot_state")))
        group = ReentrantCallbackGroup()
        self._move_server = self._server(
            MoveTo, contract.name("move_to", pode=self.robot_id), "move", group)
        self._dock_server = self._server(
            Dock, contract.name("dock", pode=self.robot_id), "dock", group)
        self._retreat_server = self._server(
            Retreat, contract.name("retreat", pode=self.robot_id), "retreat", group)
        self.create_service(
            SetMode, contract.name("robot_set_mode", robot=self.robot_id), self._on_set_mode,
            callback_group=group)
        # 관리 명령: set_lock · force · charge_end (상태 칸 lock · forced에 실린다)
        fake_admin.mount(self, contract, self._admin, self._lock, group, self._stopped,
                         battery=self._battery_now)
        self.create_timer(1.0 / CONTROL_RATE_HZ, self._tick)
        self.create_timer(1.0 / float(self.get_parameter("state_rate_hz").value),
                          self._publish_state)
        self.get_logger().info(f"fake pode {self.robot_id} ready,"
                               f" estop_required={str(estop_required).lower()}")

    def _server(self, action_type, name, kind, group):
        return ActionServer(
            self, action_type, name,
            execute_callback=lambda gh: self._execute(gh, action_type),
            goal_callback=lambda _req: self._goal_policy(),
            cancel_callback=lambda _gh: self._cancel_policy(),
            handle_accepted_callback=lambda gh: self._accepted(gh, kind),
            callback_group=group)

    # ---- 수명주기 ----

    def stop(self) -> None:
        self._alive = False

    def destroy_node(self):
        self.stop()
        self._move_server.destroy()
        self._dock_server.destroy()
        self._retreat_server.destroy()
        return super().destroy_node()

    def _running(self) -> bool:
        return self._alive and rclpy.ok()

    def _on_other(self, msg: RobotState) -> None:
        self._others[msg.robot_id] = seen(
            self._others.get(msg.robot_id), msg.pose.x, msg.pose.y, self._sc.now())

    def _on_event(self, msg) -> None:
        with self._lock:
            self._faults.on_event(self._sc.now(), msg.source, msg.code, msg.detail)

    # ---- 비상정지: 틱을 기다리지 않고 그 자리에서 멈춘다 ----

    def _on_estop(self, msg: EStop) -> None:
        with self._lock:
            self._estop_heard = msg
            self._take_estop()

    def _take_estop(self) -> None:
        msg = self._estop_heard
        if msg is None or self._unreachable():
            return
        self._estop_heard = None
        forced = dict(self._admin.forced_values)
        if not self._admin.set_estop(msg.active):
            return
        if not msg.active:
            self.get_logger().info(f"ESTOP released (source {msg.source})")
            return
        goal = self._active
        if goal is not None and not goal.done.is_set():
            self._end(goal, False, MoveTo.Result.REASON_ESTOP)
        self._motion.clear_target()
        self._recovery.restart()
        cleared = f", forced values cleared: {forced}" if forced else ""
        self.get_logger().warn(f"ESTOP on (source {msg.source}){cleared}")

    # ---- 하트비트 ----

    def _on_set_mode(self, request, response):
        with self._lock:
            reply = self._admin.set_mode(request.request_id, request.mode, time.monotonic())
        return fake_admin.answer(response, request.request_id, reply)

    def _stopped(self) -> bool:
        return self._active is None or self._active.done.is_set()

    def _battery_now(self) -> float:
        return self._battery.percent(self._sc.now(), self._motion.x, self._motion.y,
                                     not self._motion.moving)

    def _on_heartbeat(self, _msg) -> None:
        if not self._faults.comms_down(self._sc.now()):
            self._beats.beat(time.monotonic())

    def _heartbeat_lost(self) -> bool:
        """실제 시계. 프로세스를 감시하는 것이고, 부하가 걸리면 시뮬 시간이 앞서가기 때문이다."""
        return self._beats.lost(time.monotonic())

    # ---- 목표 처리 ----

    def _others_discs(self) -> list[tuple[float, float, float]]:
        radius = self._recovery.p.robot_radius_m
        t = self._sc.now() + 1.0 / CONTROL_RATE_HZ
        return [(*where_now(view, t), radius) for view in list(self._others.values())]

    def _yields(self, t: float) -> bool:
        first = [view for name, view in list(self._others.items()) if name < self.robot_id]
        return yields(self._motion.x, self._motion.y, first, t)

    # ---- 시뮬레이션 ----

    def _tick(self) -> None:
        with self._lock:
            self._beats.tick(time.monotonic())
            t = self._sc.now()
            dt, self._last_t = t - self._last_t, t
            goal = self._active
            if self._faults.removed(t):
                self._remove(goal)
                return
            if self._removed:
                self._put_back(self._faults.put_back(t))
            self._take_estop()
            if self._admin.estopped:
                return  # 비상정지: 바퀴를 돌리지 않는다. 목표는 받을 때 이미 끝냈다
            if self._admin.error is not None:
                return  # 강제 ERROR: 바퀴만 멈춘다. 목표 취소는 관제 격리가 한다
            # order는 조각을 달릴 때만 가는 중이다(base 끝 대기는 서 있는 로봇). 물체 자리는
            # 조각을 시작할 때 잡는다(pode_order._start_segment)
            moving = (goal is not None and not goal.done.is_set() and goal.kind == "move"
                      and goal.seg_mode != RETREAT
                      and (goal.order is None or goal.order.sub is not None))
            self._recovery.watch(t, self._faults.obstacle(t), moving, self._motion)
            if dt <= 0 or goal is None or goal.done.is_set() or self._faults.stuck(t):
                return
            if self._heartbeat_lost():
                self._end(goal, False, MoveTo.Result.REASON_HEARTBEAT_LOST)
                return
            if goal.kind == "move" and goal.order is not None:
                self._order_step(t, dt, goal)
            elif goal.kind == "move":
                out = self._move_step(t, dt, goal)
                if out is not None:
                    self._end(goal, *out)
            elif goal.kind == "retreat":
                self._retreat_step(t, dt, goal)
            else:
                self._dock_step(t, goal)

    # ---- 도킹: 앞 자리에서 마커를 봤으면 도크 자리로 옮기고, 끝날 때 성공 여부 ----
    def _dock_way(self, dock_id: str):
        """(시작 자세, 끝 자세, 마커 못 봄). 마커 표가 없거나 이미 도크 자리면 옮기지 않는다."""
        m = self._motion
        to, blind = dock_way(self._site, dock_id, m.x, m.y, m.yaw)
        return ((m.x, m.y, m.yaw) if to is not None else None), to, blind

    def _dock_step(self, t: float, goal) -> None:
        fails = self._dock_fails_left.get(goal.target_id, 0) > 0
        if goal.dock_to is not None and not fails and not goal.handle.is_cancel_requested:
            share = min(1.0, (t - goal.start_at) / max(self._dock_cfg.duration_s, 1e-6))
            (x0, y0, a0), (x1, y1, a1) = goal.dock_from, goal.dock_to
            m = self._motion
            m.x, m.y = x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
            m.yaw = a0 + math.remainder(a1 - a0, math.tau) * share
        if t < goal.end_at or goal.handle.is_cancel_requested:
            return  # 취소를 받은 도킹은 실행 쪽이 CANCELED로 끝낸다(실패 수를 쓰지 않음)
        e = self._dock_cfg.error_cm
        goal.error = (self._rng.gauss(e, 0.1 * e), self._rng.gauss(e, 0.1 * e),
                      self._rng.gauss(0.5, 0.1))
        if fails:
            self._dock_fails_left[goal.target_id] -= 1
        self._end(goal, not fails and not goal.dock_blind)

    def _move_step(self, t: float, dt: float, goal: _Goal):
        """이동 한 틱. 끝나면 (성공, 이유), 아니면 None. order 조각도 이것으로 달린다."""
        others = self._others_discs()
        if goal.nav is not None:
            m, np = self._motion, self._no_plan
            if np.holds(t, dt, goal.nav, m):
                m.clear_target()
                return None
            fault = self._faults.no_plan(t)
            if not np.active(fault, (m.x, m.y)):
                fault = None
            if goal.nav.update(t, m, others, fault is not None) or (
                    goal.nav.planned is not None
                    and np.planned(t, goal.nav, m, goal.nav.planned, fault)):
                return False, MoveTo.Result.REASON_NAV_ABORTED
        if goal.abort_at is not None and t >= goal.abort_at:
            if self._recovery.nav_aborted(t, self._motion, self._faults.behind(t)):
                return False, MoveTo.Result.REASON_NAV_ABORTED
            # 시도를 시작했다. 고장은 이미 났으니 취소돼도 돌려주지 않는다
            goal.abort_at, goal.abort_from, goal.aborting = None, None, True
        if (goal.aborting and goal.abort_at is None
                and not self._recovery.backing_up):
            goal.abort_at = t + NAV_ABORT_DELAY_S  # 다시 보낸 FollowPath도 중단된다
        # 물체가 있으면 선다. 시도가 남았으면 후진하고 다시 가 보고, 없으면 BLOCKED.
        # 앞에 다른 로봇이 있어도 선다. drive는 속도 0으로 불러 물체 앞에서 센 시간과 후진을 잇는다
        clear = self._nothing_ahead(goal, t, self._cfg.speed_mps * dt, others)
        self._recovery.drive(t, dt, self._motion, self._cfg.speed_mps if clear else 0.0,
                             others, self._faults.behind(t))
        if not self._motion.moving and (goal.nav is None or goal.nav.has_way):
            # Nav2 goal 끝, 그리고 다음 조각이 없는 고정 경로 끝에서 끝 방향으로 돈다(RPP)
            ends = goal.nav is not None or (goal.line is not None and not (
                goal.order is not None and goal.order.queue))
            if (ends and goal.end_yaw is not None and self._turn_rps > 0.0
                    and not self._motion.turn(goal.end_yaw, self._turn_rps, dt)):
                return None
            self._recovery.succeeded()
            return True, ""
        return None

    def _remove(self, goal: _Goal | None) -> None:
        """운영자가 로봇을 코스에서 들어내 전원을 껐다."""
        if self._removed:
            return
        self._removed = True
        if goal is not None and not goal.done.is_set():
            self._end(goal, False, MoveTo.Result.REASON_NAV_ABORTED)
        self._motion.clear_target()
        self._motion.x, self._motion.y = self._off_course
        self._recovery.forget()  # 앞 물체는 들어낸 자리에 두고 간다

    def _put_back(self, node) -> None:
        """운영자가 로봇을 이 지점에 다시 놓고 켰다. 바구니는 시나리오가 정한 대로다."""
        self._removed = False
        self._motion.clear_target()
        self._motion.x, self._motion.y = self._site.node_pose(node)
        self._rest = RobotState.STATE_IDLE
        self._reports.clear()


def main(args=None):
    rclpy.init(args=args)
    node = FakePodeNode()
    executor = MultiThreadedExecutor(num_threads=8)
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
