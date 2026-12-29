# ---- FleetManager: 세 코어를 만들고 입력을 넣고 명령을 전달하는 매니저 ----
from __future__ import annotations

import math
from dataclasses import asdict, is_dataclass

from fleet_core.arm.jobs import ArmJobs
from fleet_core.common.cancel_skip import NAV_CMD_LOST, CancelSkip
from fleet_core.common.commands import (
    FILL,
    FORCE_NOT_IMPLEMENTED,
    FORCE_UNKNOWN_ORDER,
    FSM_RESTARTED,
    LOCAL_YIELD_STEPS,
    OBSTACLE_KINDS,
    REJECT_LOCK_RELEASED,
    REJECT_NOT_FOUND,
    REJECT_NOT_READY,
    REJECT_NOT_STOPPED,
    REJECT_ORDER_STATE,
    REJECT_UNKNOWN_TARGET,
    RESULT_ESTOP,
    START_POSE_RECOVERED,
    START_POSE_SUSPECT,
    SWAP,
    DockCmd,
    EventOut,
    FillCmd,
    MoveCmd,
    MoveOrderCmd,
    ReportOrderCmd,
    ReportTripCmd,
    RetreatCmd,
    SwapCmd,
)
from fleet_core.common.validate import (
    checked,
    clear_problem,
    force_ship_problem,
    obstacle_of,
    plan_problem,
    pose_problem,
    reported_id_problem,
    robot_problem,
    run_mode_problem,
    text,
)
from fleet_core.manager_record import ManagerRecord
from fleet_core.manager_route import ManagerRoute
from fleet_core.manager_views import ManagerViews
from fleet_core.orders.orchestrator import OrderOrchestrator
from fleet_core.orders.validate import orders_problem, recover_problem, reinstate_problem
from fleet_core.traffic.mission import LOCALIZING, OUT_OF_SERVICE
from fleet_core.traffic.modes import build_traffic

# 로봇이 보고하는 경로(move_plan)의 점 수 상한. 로봇은 40개까지 줄여 보낸다
MOVE_PLAN_MAX_POINTS = 200
# [다시 투입]의 두 길 (C-01 F-18)
_ISOLATED = "isolated"
_BASKET_CHECK = "basket_check"


# ---- FleetManager 생성: 교통, 주문, 팔 작업 코어 구성 ----
# switch_waits의 까닭 가운데 "같은 묶음에서 막 생긴 주문 보고가 아직 tick()에 남음"(노드가 짧게는 경고하지 않음)
SWITCH_WAIT_REPORTS = "order reports not taken out yet"

class FleetManager(ManagerRoute, ManagerViews, ManagerRecord):
    def __init__(self, site, params, robots, clock, cleaners=()):
        self.site = site
        self.params = params
        self._clock = clock
        self._time = clock()
        self._write = None
        self._fed = False
        self._goal_seq = 0
        # 청소 로봇은 교통 층만 알고, 주문 코어와 팔 작업에는 운반 로봇만 넘긴다
        self.cleaners = tuple(dict.fromkeys(cleaners))
        self.traffic = build_traffic(site, params, robots, self._frozen, self._next_goal_id,
                                     self.cleaners)
        transports = [name for name in robots if name not in self.cleaners]
        self.orchestrator = OrderOrchestrator(site.stations, params, transports, self._frozen)
        self.arm = ArmJobs(site.stations, params, transports, self._frozen, self._next_goal_id)
        self._work = next(s.id for s in site.stations.values() if s.action == FILL)
        self._outbound = next(s.id for s in site.stations.values() if s.action == SWAP)
        self._out: list = []
        self._cancel_skip = CancelSkip()
        self._bounds = site.bounds()
        self._board: list = []
        self._rejecting: set = set()
        self._dispatch_gate: frozenset = frozenset()  # 배정을 닫은 이유. 비면 열림 (RQ-F2)
        self.last_clear_reason = ""
        self.last_clear_code = ""
        self.last_reinstate_reason = ""
        self.last_reinstate_code = ""
        self._manual_waiting: dict = {}  # 로봇 -> 교환이 끝나길 기다리는 Pode 풀기 명령
        self._manual_order: dict = {}  # 로봇 -> 수동 출고를 받을 때 묶여 있던 건
        self._manual_done: dict = {}  # 로봇 -> 풀어 준 수동 출고의 건들

    # ---- 읽기 전용 속성 ----
    @property
    def zones(self):
        return self.traffic.zones

    @property
    def shipped(self) -> int:
        return self.orchestrator.shipped

    # ---- 로봇 상태 입력 검사 후 교통 코어에 전달 ----
    def on_robot_state(self, robot, x, y, yaw, state, battery=0.0, robot_id="",
                       obstacle_x=math.nan, obstacle_y=math.nan, obstacle_kind="",
                       local_yield="", detail="") -> None:
        no_id = isinstance(robot_id, str) and text(robot_id) == ""
        seen = [obstacle_x, obstacle_y, obstacle_kind]
        no_obstacle = all(isinstance(v, float) and math.isnan(v) for v in seen[:2]) and (
            isinstance(obstacle_kind, str) and text(obstacle_kind) == "")
        no_step = isinstance(local_yield, str) and text(local_yield) == ""
        no_detail = isinstance(detail, str) and text(detail) == ""
        tail = [] if no_obstacle and no_step and no_detail else [robot_id, *seen]
        if not (no_step and no_detail):
            tail.append(local_yield)
        if not no_detail:
            tail.append(detail)
        self._input("on_robot_state", robot, x, y, yaw, state, battery,
                    *(tail or ([] if no_id else [robot_id])))
        localizing = isinstance(state, str) and text(state) == LOCALIZING
        problem = checked(lambda: robot_problem(robot, self.traffic.robots)
                          or reported_id_problem(robot, robot_id)
                          or ("" if localizing else pose_problem(
                              x, y, yaw, self._bounds, self.params.input_pose_margin_m)))
        if self._topic_rejected(("robot_state", text(robot)), problem, "robot state dropped",
                                robot):
            return
        try:
            obstacle = obstacle_of(obstacle_x, obstacle_y, obstacle_kind, self._bounds,
                                   self.params.input_pose_margin_m, OBSTACLE_KINDS)
        except Exception:
            obstacle = None
        step = text(local_yield) if isinstance(local_yield, str) else ""
        note = text(detail) if isinstance(detail, str) else ""
        self.traffic.on_robot_state(robot, x, y, yaw, text(state), battery, obstacle,
                                    step if step in LOCAL_YIELD_STEPS else "", note)
        self._pump()

    # ---- 막힘 지점 확인 답, 주문판, 이동, 도킹 등 외부 입력을 받아 코어에 전달 ----
    def on_clear_check(self, robot, check_id, answer) -> None:
        self._input("on_clear_check", robot, check_id, answer)
        if not self._robot_refused("clear check", robot):
            self.traffic.on_clear_check(robot, check_id, text(answer))
            self._pump()

    def on_order_board(self, run_mode, orders) -> bool:
        """주문까지 받아들였으면 True. run_mode나 주문이 검사에 걸리면 False(노드가 판정용 주문판으로 쓰지 않는다)."""
        self._input("on_order_board", run_mode, orders)
        mode_problem = checked(run_mode_problem, run_mode)
        if mode_problem:
            self._topic_rejected(("order_board",), mode_problem, "order board dropped")
            return False
        taken = not self._topic_rejected(("order_board",), checked(orders_problem, orders),
                                         f"run_mode {text(run_mode)} taken, orders kept as they were")
        if taken:
            self._board = list(orders)
        self.traffic.on_run_mode(run_mode)
        self.traffic.on_work_seen(bool(self._board))
        self.arm.on_run_mode(run_mode)
        self.orchestrator.on_order_board(run_mode, self._board)
        self._pump()
        return taken

    # ---- clean_avoid: 청소 로봇 전역 비용 지도의 치명 칸(줄 단위 묶음) ----
    def on_costmap(self, robot, res, ox, oy, width, height, runs) -> None:
        self._input("on_costmap", robot, res, ox, oy, width, height, runs)
        if self._robot_refused("costmap", robot):
            return
        on_costmap = getattr(self.traffic, "on_costmap", None)
        if on_costmap is None:
            return
        from fleet_core.traffic.zone.clean_avoid import LethalMap
        try:
            lmap = LethalMap.from_runs(res, ox, oy, width, height, runs, self._time)
        except (TypeError, ValueError) as error:
            self._topic_rejected(("costmap", text(robot)), str(error), "costmap dropped", robot)
            return
        if lmap.res <= 0 or lmap.width <= 0 or lmap.height <= 0:
            self._topic_rejected(("costmap", text(robot)), "bad grid size", "costmap dropped", robot)
            return
        self._topic_rejected(("costmap", text(robot)), "", "costmap dropped", robot)
        on_costmap(robot, lmap)
        self._pump()

    def on_move_result(self, robot, goal_id, success, reason, last_done_seq=0) -> None:
        self._input("on_move_result", robot, goal_id, success, reason, last_done_seq)
        if not self._robot_refused("move result", robot):
            self.traffic.on_move_result(robot, goal_id, success, reason, last_done_seq)
            self._pump()

    # ---- 로봇이 알린 명령 유실(H1 · H2)과 시작 자리 의심(G11): 사건만 남기고 주행은 그대로 ----
    # 시작 자리 의심 로봇은 LOCALIZING을 보고하므로 교통 층이 goal을 주지 않는다
    def on_robot_note(self, robot, detail) -> None:
        self._input("on_robot_note", robot, detail)
        if self._robot_refused("robot note", robot):
            return
        if not isinstance(detail, str):
            return
        if detail.startswith(NAV_CMD_LOST):
            self._out.append(EventOut("WARN", NAV_CMD_LOST, detail, robot))
        elif detail.startswith(START_POSE_SUSPECT):
            self._out.append(EventOut("ERROR", START_POSE_SUSPECT,
                                      f"{detail}; no goals until it is placed right", robot))
        elif detail.startswith(START_POSE_RECOVERED):
            self._out.append(EventOut("WARN", START_POSE_RECOVERED, detail, robot))
        elif detail.startswith(FSM_RESTARTED):
            self._out.append(EventOut("WARN", FSM_RESTARTED, detail, robot))

    def on_move_feedback(self, robot, goal_id, last_done_seq, waiting_at_base_end,
                         horizon_warning="", distance_remaining=None) -> None:
        distance = () if distance_remaining is None else (distance_remaining,)
        self._input("on_move_feedback", robot, goal_id, last_done_seq, waiting_at_base_end,
                    horizon_warning, *distance)
        if not self._robot_refused("move feedback", robot):
            self.traffic.on_move_feedback(robot, goal_id, last_done_seq, waiting_at_base_end,
                                          horizon_warning, distance_remaining)
            self._pump()

    def on_move_plan(self, robot, order_id, seq_id, points) -> None:
        """로봇이 nav_goal 조각에서 따라가는 실제 경로(줄인 점들). 빈 목록은 그 조각이 끝났다는 뜻이다."""
        self._input("on_move_plan", robot, order_id, seq_id, points)
        if self._robot_refused("move plan", robot):
            return
        problem = checked(plan_problem, order_id, seq_id, points, self._bounds,
                          self.params.input_pose_margin_m, MOVE_PLAN_MAX_POINTS)
        if not self._topic_rejected(("move_plan", text(robot)), problem, "move plan dropped",
                                    robot):
            self.traffic.on_move_plan(robot, order_id, seq_id, [tuple(p) for p in points])
            self._pump()

    def on_goal_rejected(self, robot, goal_id) -> None:
        self._input("on_goal_rejected", robot, goal_id)
        if not self._robot_refused("goal rejection", robot):
            self.traffic.on_goal_rejected(robot, goal_id)
            self._pump()

    def on_goal_not_sent(self, robot, goal_id) -> None:
        self._input("on_goal_not_sent", robot, goal_id)
        if not self._robot_refused("goal not sent", robot):
            self.traffic.on_goal_not_sent(robot, goal_id)
            self._pump()

    def on_goal_lost(self, robot, goal_id) -> None:
        self._input("on_goal_lost", robot, goal_id)
        if not self._robot_refused("goal lost", robot):
            self.traffic.on_goal_lost(robot, goal_id)
            self._pump()

    def on_dock_feedback(self, robot, goal_id, phase) -> None:
        self._input("on_dock_feedback", robot, goal_id, phase)
        if not self._robot_refused("dock feedback", robot):
            self.traffic.on_dock_feedback(robot, goal_id, str(phase))
            self._pump()

    def on_dock_result(self, robot, goal_id, success, error_x_cm=0.0, error_y_cm=0.0,
                       error_yaw_deg=0.0) -> None:
        self._input("on_dock_result", robot, goal_id, success, error_x_cm, error_y_cm,
                    error_yaw_deg)
        if not self._robot_refused("dock result", robot):
            self.traffic.on_dock_result(robot, goal_id, success, error_x_cm, error_y_cm,
                                        error_yaw_deg)
            self._pump()

    def on_retreat_result(self, robot, goal_id, success, reason="") -> None:
        self._input("on_retreat_result", robot, goal_id, success, reason)
        if not self._robot_refused("retreat result", robot):
            self.traffic.on_retreat_result(robot, goal_id, success, reason)
            self._pump()

    # ---- 팔 작업 결과 입력 전달 ----
    def on_fill_result(self, goal_id, success, placed, missing, reason="",
                       placed_confirmed=None, uncertain=None) -> None:
        self._input("on_fill_result", goal_id, success, placed, missing, reason,
                    placed_confirmed, uncertain)
        self.arm.on_fill_result(goal_id, success, placed, missing, reason, placed_confirmed,
                                uncertain)
        self._pump()

    # ---- 팔 상태 입력: ERROR로 바뀌면 하던 작업을 팔 고장으로 넘긴다 ----
    def on_arm_state(self, arm, state, detail="", holding=False, boot_id="", lock=True) -> None:
        self._input("on_arm_state", arm, state, detail, holding, boot_id, lock)
        self.arm.on_arm_state(text(arm), text(state), text(detail), bool(holding), text(boot_id),
                              bool(lock))
        self._pump()

    # ---- 팔 상태가 끊김: 상태 모름, 그 작업대 배차를 막음 (팔 관제 합의 ⑥) ----
    def on_arm_state_lost(self, arm) -> None:
        self._input("on_arm_state_lost", arm)
        self.arm.on_arm_state_lost(text(arm))
        self._pump()

    # ---- 팔 모드가 시스템 모드와 다름: 그 작업대 배차를 막음 (D-14 ③) ----
    def set_arm_mode_blocked(self, arm, blocked, detail="") -> None:
        self._input("set_arm_mode_blocked", arm, blocked, detail)
        self.arm.on_arm_mode_blocked(text(arm), bool(blocked), text(detail))
        self._pump()

    # ---- 담기 진행: 담은 수가 바뀌면 운반 건 진행 보고 ----
    #   placed: 종류별 담은 수 (contract 1.5). None이면 옛 기록 · 옛 호출: 앞에서부터 채움
    #   None과 {}는 다르다: {}는 1.5 노드가 받은 빈 목록이라 코어가 경고를 낸다 (ArmJobs.on_fill_feedback)
    def on_fill_feedback(self, goal_id, arm, phase, placed_total, placed=None) -> None:
        # 입력 기록에 placed도 싣는다(JSON dict 또는 null). 1.4 때의 기록은 4인자라 None으로 재생된다
        self._input("on_fill_feedback", goal_id, arm, phase, placed_total, placed)
        if placed is not None:
            placed = {text(k): int(v) for k, v in placed.items()}
        self.arm.on_fill_feedback(goal_id, text(arm), text(phase), int(placed_total), placed)
        self._pump()

    # ---- 관리자 [복구]: (RESUME_SET_PAUSE_OFF | RESUME_REFILL, "") 또는 ("", 거절 사유) ----
    def on_resume_arm(self, target) -> tuple[str, str]:
        self._input("on_resume_arm", target)
        answer = self.arm.on_resume_arm(text(target))
        self._pump()
        return answer

    # ---- RL 세우기 입력 (RL 계획 2): 노드의 stand_state · StandBox feedback · 결과 · [RL 바구니 준비] ----
    def on_stand_ready(self, ready) -> None:
        self._input("on_stand_ready", ready)
        self.orchestrator.on_stand_ready(bool(ready))
        self._pump()

    def on_stand_feedback(self, trip_id, attempt, phase) -> None:
        self._input("on_stand_feedback", trip_id, attempt, phase)
        self.orchestrator.on_stand_feedback(text(trip_id), attempt, text(phase))
        self._pump()

    def on_stand_result(self, trip_id, attempt, success, reason, box_at, home_pending) -> None:
        self._input("on_stand_result", trip_id, attempt, success, reason, box_at, home_pending)
        self.orchestrator.on_stand_result(text(trip_id), attempt, bool(success), text(reason),
                                          text(box_at), bool(home_pending))
        self._pump()

    # ---- 관리자 [RL 바구니 준비]: (받음, 거절 코드, 까닭). 늘 받는다 ----
    def on_rl_basket_ready(self) -> tuple[bool, str, str]:
        self._input("on_rl_basket_ready")
        answer = self.orchestrator.on_rl_basket_ready()
        self._pump()
        return answer

    # ---- 상태판 팔 줄: (진행 단계, 담는 운반 건) ----
    def arm_task(self, arm) -> tuple[str, str]:
        return self.arm.arm_task(text(arm))

    def on_swap_result(self, goal_id, success, took_full, put_empty_done, reason="") -> None:
        self._input("on_swap_result", goal_id, success, took_full, put_empty_done, reason)
        self.arm.on_swap_result(goal_id, success, took_full, put_empty_done, reason)
        self._pump()

    # ---- 운영자 조작: 치운 로봇의 구역 풀기와 다시 투입 ----
    def confirm_clear(self, robot, zone_ids, note="") -> list[str] | None:
        self._input("confirm_clear", robot, zone_ids, note)
        released = self.traffic.confirm_clear(robot, zone_ids, note)
        self.last_clear_reason = self.traffic.clear_reason
        self.last_clear_code = "" if released is not None else self._clear_code(robot, zone_ids)
        if released is not None:
            self.traffic.set_manual_hold(robot, False)  # 치운 Pode는 수동 출고 승인을 더 기다리지 않는다
        if released is not None and robot not in self.cleaners:
            self.orchestrator.on_robot_removed(robot)
        self._pump()
        return released

    def reinstate(self, robot, basket, note="") -> bool:
        """[다시 투입]. 격리 길(OUT_OF_SERVICE · 쥔 구역 없음)은 로봇 객체를 새로 만들고, 바구니 확인
        대기 길(C-01 F-18)은 길 · 목표 · 점유를 그대로 둔 채 표시만 푼다. 기록 한 줄로 두 길이 재생된다.

        어느 길인지는 _reinstate_problem이 가른다. 격리 길로 풀 수 있는지를 먼저 본다.
        - 격리 길: 교통 층 reinstate → 붙잡기 해제 → 주문 코어에 바구니 내용(basket) 알림.
          Pode는 다음 보고 때 지도에 다시 올라온다.
        - 확인 대기 길: 주문 코어에 바구니 확인 결과(basket)를 넣고 → 확인 대기 표시를 끈다.
          하던 goal · 쥔 구역은 그대로라 Pode가 멈추지 않고, 이후 새 호출을 다시 받는다.
        거절하면 last_reinstate_code · last_reinstate_reason에 계약 거절 코드와 까닭을 둔다(노드가 응답에 씀).
        """
        self._input("reinstate", robot, basket, note)
        code, problem, path = self._reinstate_problem(robot, basket)
        self.last_reinstate_reason, self.last_reinstate_code = problem, code
        # 격리 길은 교통 층이 받아들인 뒤에만 이어 간다
        if not problem and path == _ISOLATED and not self.traffic.reinstate(text(robot)):
            code = REJECT_NOT_READY
            problem = self.traffic.reinstate_refusal(text(robot)) or "the traffic layer refused it"
            self.last_reinstate_reason, self.last_reinstate_code = problem, code
        if problem:
            self._reject(f"reinstate refused: {problem}: {text(note)}", robot)
            return False
        name, basket = text(robot), text(basket)
        if path == _BASKET_CHECK:
            # 공개 입력 on_basket_checked를 부르면 재생 때 두 번 들어가므로 주문 코어를 바로 부른다
            self.orchestrator.on_basket_checked(name, basket)
            self.traffic.set_basket_check(name, False)
            detail = f"basket check cleared, basket {basket}, keeps its route: {text(note)}"
        else:
            self.traffic.set_manual_hold(name, False)  # 다시 넣은 Pode는 붙잡지 않는다
            if name not in self.cleaners:
                self.orchestrator.on_robot_reinstated(name, basket)
            detail = f"basket {basket}, on the map at its next report: {text(note)}"
        self._out.append(EventOut("INFO", "ROBOT_REINSTATED", detail, name))
        self._pump()
        return True

    def _clear_code(self, robot, zone_ids) -> str:
        if checked(robot_problem, robot, self.traffic.robots):
            return REJECT_UNKNOWN_TARGET
        if checked(clear_problem, robot, zone_ids, self.traffic.robots,
                   lambda zone: zone in self.site.zones):
            return REJECT_NOT_FOUND
        return REJECT_NOT_STOPPED if self.traffic.clear_moving else REJECT_NOT_READY

    def _reinstate_problem(self, robot, basket) -> tuple[str, str, str]:
        """(계약 거절 코드, 까닭, 길). 받아들이면 코드 · 까닭은 빈 값, 길은 격리 · 확인 대기 가운데 하나.

        검사 순서: 모르는 로봇 → 입력 값 → 락 풀림 → 되살린 보류 · ESTOP 보류가 남음 → 격리된 채 주문이 묶임 →
        격리 길로 풀 수 있나 → 확인 대기 길로 풀 수 있나. 둘 다 안 되면 더 알맞은 쪽의 까닭을 보인다.
        """
        problem = checked(robot_problem, robot, self.traffic.robots)
        if problem:
            return REJECT_UNKNOWN_TARGET, problem, ""
        problem = checked(reinstate_problem, robot, basket, self.traffic.robots)
        if problem:
            return REJECT_ORDER_STATE, problem, ""
        name = text(robot)
        if self.traffic.lock_released(name):
            return REJECT_LOCK_RELEASED, f"{name} has its lock released, lock it first", ""
        # 되살린 보류 · ESTOP 보류가 끝난 뒤에만 다시 넣는다. 두 길 공통(RQ-F3, R2-09)
        if self.has_revived_hold(name):
            return (REJECT_ORDER_STATE, f"{name} still has a revived or estop hold, finish it first",
                    "")
        # 격리된 채 주문이 묶여 있으면 [치움]으로 먼저 판단한다(최종 리뷰 I2)
        order = "" if name in self.cleaners else self.orchestrator.bound_order_while_isolated(name)
        if order:
            return (REJECT_ORDER_STATE, f"{name} is isolated with {order} bound, clear it first",
                    "")
        isolated = self.traffic.reinstate_refusal(name)
        if not isolated:
            return "", "", _ISOLATED
        waiting = self.traffic.basket_check_refusal(name)
        if not waiting:
            return "", "", _BASKET_CHECK
        # 확인 대기 표시가 있고 아직 운행 제외가 아니면 확인 대기의 까닭을, 아니면 격리 길의 까닭을 보인다.
        # 확인 대기 까닭 가운데 "움직이는 중"만 NOT_STOPPED(멈춘 뒤 다시 누르면 됨), 나머지는 NOT_READY.
        # 이미 치운(OUT_OF_SERVICE) Pode는 확인 대기 표시가 남아 있어도 격리를 푸는 쪽 까닭이 맞다(Ruling F5)
        view = self.traffic.robot_view(name)
        if view.get("basket_check") and view.get("fault") != OUT_OF_SERVICE:
            code = REJECT_NOT_STOPPED if self.traffic.basket_check_moving else REJECT_NOT_READY
            return code, waiting, ""
        return REJECT_NOT_READY, isolated, ""

    # ---- 락이 풀린 Pode는 새 운반 건에서 뺀다 (W-34) ----
    def set_lock_released(self, robot, released, detail="") -> None:
        self._input("set_lock_released", robot, released, detail)
        if self._robot_refused("lock release", robot):
            return
        name = text(robot)
        if not self.traffic.set_lock_released(name, bool(released)):
            return
        if released:
            why = f"{text(detail)}; " if text(detail) else ""
            self._out.append(EventOut("WARN", "ROBOT_LOCK_RELEASED",
                                      f"{why}no new trips until it is locked", name))
        else:
            self._out.append(EventOut("INFO", "ROBOT_LOCKED", "takes new trips again", name))
        self._pump()

    # ---- [충전 끝내기](시험): 로봇이 받아들이면 충전 칸에서 다시 일을 받는다 ----
    def end_charge(self, robot, detail="") -> None:
        self._input("end_charge", robot, detail)
        if self._robot_refused("charge end", robot):
            return
        if self.traffic.end_charge(text(robot)):
            self._pump()

    # ---- 배정 열림: 이유가 하나라도 있으면 열린 호출에 응할 로봇을 고르지 않는다 (RQ-F2, IR-73) ----
    @property
    def dispatch_gate(self) -> frozenset:
        return self._dispatch_gate

    def set_dispatch_gate(self, reasons) -> None:
        names = sorted(reasons) if isinstance(reasons, (list, tuple, set, frozenset)) else None
        self._input("set_dispatch_gate", names if names is not None else reasons)
        if names is None or not all(isinstance(r, str) and r for r in names):
            self._reject(f"dispatch gate refused: reasons must be names, not {reasons!r}")
            return
        self._dispatch_gate = frozenset(names)
        self.traffic.set_dispatch_open(not self._dispatch_gate)
        self.orchestrator.on_dispatch_gate(self._dispatch_gate)
        self._pump()

    # ---- 비상정지 값 (ES-09): True 정지 · None 값 모름 · False 해제. 기록 한 줄로 재생된다 ----
    def set_estop(self, active) -> None:
        """비상정지 값을 넣는다. 노드가 /estop 값(또는 값 모름)을 받을 때 부른다.

        - True(정지): 주문 코어가 진행 중 운반 건을 정지에 걸고(on_estop) → 교통 층이 모든 goal을 거두고
          새 goal을 막은 뒤 → 아직 tick()이 내보내지 않은 goal을 버린다(_drop_unsent_goals, Critical 1).
        - None(값 모름): 교통 층 막음 → 주문 코어 막음. 팔 goal(담기 · 교환)도 묻지 않는다(Critical 1).
          하던 goal은 거두지 않고, 주문을 보류로 바꾸지도 않는다(규칙 1 · 2).
        - False(해제): 막음을 푼다. 바구니 확인 대기 Pode는 제자리에서 기다리므로, 확인 대기로 둘 Pode는
          이 입력보다 먼저 set_basket_check(True)로 표시해야 한다(Task 7 RELEASE 순서).
        그 밖의 값은 거절하고 아무것도 바꾸지 않는다.
        """
        self._input("set_estop", active)
        if not (active is True or active is False or active is None):
            self._reject(f"estop refused: active must be true, false or null, not {active!r}")
            return
        if active:
            self.orchestrator.on_estop()
            self.traffic.set_estop_hold(True, stop=True)
            self._pump()
            self._drop_unsent_goals()
        elif active is None:
            self.traffic.set_estop_hold(True)
            self.orchestrator.on_estop_block(True)
            self._pump()
        else:
            self.traffic.set_estop_hold(False)
            self.orchestrator.on_estop_block(False)
            self._pump()

    def _drop_unsent_goals(self) -> None:
        """정지 전에 만들고 아직 tick()이 내보내지 않은 goal을 버린다(Critical 1).

        로봇 goal(이동 · order · 도킹 · 물러나기)은 교통 층이 이미 거두어 잊었으므로 빼기만 한다. 그 id의
        CancelCmd는 남겨도 노드에서 보낸 적 없는 goal이라 아무 일도 없다. 팔 goal(담기 · 교환)은 팔 작업
        층에 사유 ESTOP 결과로 끝내어, 주문 코어가 정지 판단(_estop_report)을 하게 한다.
        같은 입력 안의 일이라 기록 · 재생 결과가 같다.
        """
        robot_goals = (MoveCmd, MoveOrderCmd, DockCmd, RetreatCmd)
        while True:
            dropped = [c for c in self._out if isinstance(c, (*robot_goals, FillCmd, SwapCmd))]
            if not dropped:
                return
            self._out = [c for c in self._out if not any(c is d for d in dropped)]
            for c in dropped:
                if isinstance(c, FillCmd):
                    self.arm.on_fill_result(c.goal_id, False, {}, {}, RESULT_ESTOP)
                elif isinstance(c, SwapCmd):
                    self.arm.on_swap_result(c.goal_id, False, False, False, RESULT_ESTOP)
            self._pump()

    # ---- 해제 때 바구니 확인 대기로 둘 Pode: ESTOP 보류의 Pode와 판단 전 Pode (Critical 3). 조회만 ----
    def hold_robots(self) -> frozenset:
        return frozenset(self.orchestrator.estop_hold_robots())

    # ---- 모드 전환 리셋을 미룰 까닭. 없으면 "" (Critical 2). 조회만 ----
    def switch_waits(self) -> str:
        """정지 판단이 팔 답을 기다리는 Pode가 있거나, RL 세우기 작업이 결과를 기다리거나, 아직 tick()이
        내보내지 않은 주문 보고가 남았으면 그 까닭(영어 로그 글). 모두 없으면 빈 글."""
        undecided = self.orchestrator.estop_undecided()
        if undecided:
            return f"estop hold waits for the arm answer on {', '.join(undecided)}"
        if self.orchestrator.stand_busy():
            return "stand box job running"
        if any(isinstance(c, (ReportOrderCmd, ReportTripCmd)) for c in self._out):
            return SWITCH_WAIT_REPORTS
        return ""

    # ---- 다시 켠 뒤 열린 운반 건 되살리기 · 주문 리셋 (C-01) ----
    def recover_trips(self, board_ids, trips) -> bool:
        """재시작 뒤 central에서 받은 열린 운반 건으로 주문 상태를 되살린다 (C-01 RQ-F1).

        board_ids: 목록을 요청할 때 묶은 판정용 주문판의 order_id 집합. 이 안에 있는데 trips에 없는
        주문은 꺼진 사이 끝난 건으로 본다(F-1). trips: OpenTripIn 묶음(submitted_at 순).
        받아들였으면 True, 검사에 걸려 거절했으면 False(노드가 배정을 닫아 둔다, Ruling F11).
        """
        recorded_ids = board_ids
        if isinstance(board_ids, (set, frozenset)):
            try:
                recorded_ids = sorted(board_ids)
            except TypeError:  # 섞인 종류는 순서를 못 매기니 repr 순으로 기록하고 곧 거절된다
                recorded_ids = sorted(board_ids, key=repr)
        recorded_trips = ([asdict(t) if is_dataclass(t) and not isinstance(t, type) else t
                           for t in trips]
                          if isinstance(trips, (list, tuple)) else trips)
        self._input("recover_trips", recorded_ids, recorded_trips)
        problem = checked(recover_problem, board_ids, trips)
        if problem:
            self._reject(f"recover_trips refused: {problem}")
            return False
        self.orchestrator.on_recover(frozenset(board_ids), tuple(trips))
        self._pump()
        return True

    def reset_orders(self) -> None:
        self._input("reset_orders")
        self.orchestrator.on_reset()
        self._pump()

    def has_revived_hold(self, robot) -> bool:
        if checked(robot_problem, robot, self.traffic.robots) or text(robot) in self.cleaners:
            return False
        return self.orchestrator.has_revived_hold(text(robot))

    # ---- 재시작 뒤 바구니 확인 대기 표시: 새 호출만 받지 않는다 (C-01 F-18). 운반 Pode만 ----
    def set_basket_check(self, robot, on) -> None:
        """노드가 재시작 복구 끝에 켠다. 표시된 Pode는 바구니 내용을 사람이 확인하기 전까지 새 운반 건을
        받지 않는다. 하던 goal · 쥔 구역은 그대로다. 끄는 것은 [다시 투입]의 확인 대기 길이 한다.
        청소 로봇은 바구니가 없어 거절한다. 기록 한 줄로 재생된다."""
        self._input("set_basket_check", robot, on)
        if self._robot_refused("basket check", robot):
            return
        name = text(robot)
        if name in self.cleaners:
            self._reject(f"basket check refused: {name} is a cleaner, not a transport Pode", name)
            return
        self._mark_basket_check(name, bool(on))

    def _mark_basket_check(self, name: str, on: bool) -> None:
        self.traffic.set_basket_check(name, on)
        self.orchestrator.on_basket_check(name, on)  # 확인 대기 Pode는 빈 바구니도 받으러 가지 않는다
        self._pump()

    def _check_estop_holds(self) -> None:
        """막음이 없을 때 ESTOP 보류 · 판단 전 Pode가 확인 대기가 아니면 확인 대기로 둔다(TT-120 검토 4-1).

        보통은 풂(RELEASE) 때 노드가 이 Pode들을 확인 대기로 두므로(release_checks) 할 일이 없다. fleet
        정지 없이 사유 ESTOP 팔 결과만 온 경우(팔이 스스로 멈춤 · 정지 값을 놓침)에는 풂이 오지 않아
        Pode가 [다시 투입]도 [수동 출고 완료]도 못 하는 채 작업대를 막으므로, 같은 원칙으로 확인 대기에
        둔다. 상태에서만 나오는 일이라 기록 · 재생 결과가 같다(입력 줄을 따로 남기지 않음)."""
        if self.orchestrator._estop_block:
            return
        for name in sorted(self.orchestrator.estop_hold_robots()):
            if name not in self.orchestrator._checking and name not in self.cleaners:
                self._mark_basket_check(name, True)

    # ---- 로봇 모드가 맞기 전에는 그 Pode에 새 goal을 내지 않는다 (RQ-F2, IR-72) ----
    def set_mode_wait(self, robot, waiting) -> None:
        self._input("set_mode_wait", robot, waiting)
        if self._robot_refused("mode wait", robot):
            return
        if self.traffic.set_mode_wait(text(robot), bool(waiting)):
            self._pump()

    # ---- 노드가 팔 목표를 모드 보고까지 들고 있음 · 보냄: 들고 있는 동안 시간 초과를 세지 않는다 (RQ-F2) ----
    def on_arm_goal_held(self, goal_id, held) -> None:
        self._input("on_arm_goal_held", goal_id, held)
        if not isinstance(goal_id, int) or isinstance(goal_id, bool):
            self._reject(f"arm goal hold refused: goal id {goal_id!r} is not a number")
            return
        self.arm.hold_goal(goal_id, bool(held))

    # ---- 운영 모드가 다른 Pode는 새 운반 건에서 뺀다 (IR-73) ----
    def set_mode_blocked(self, robot, blocked, detail="") -> None:
        self._input("set_mode_blocked", robot, blocked, detail)
        if self._robot_refused("mode block", robot):
            return
        name = text(robot)
        if not self.traffic.set_mode_blocked(name, bool(blocked)):
            return
        if blocked:
            self._out.append(EventOut("WARN", "ROBOT_MODE_MISMATCH",
                                      f"{text(detail)}; no new trips until it matches", name))
        else:
            self._out.append(EventOut("INFO", "ROBOT_MODE_MATCHED", "takes new trips again", name))
        self._pump()

    # ---- 운영자 조작: 팔 고장으로 보류된 주문의 강제 출고 ----
    def force_ship(self, order_id) -> tuple[bool, str]:
        self._input("force_ship", order_id)
        problem = checked(force_ship_problem, order_id)
        if problem:
            self._reject(f"force_ship refused: {problem}")
            return False, FORCE_UNKNOWN_ORDER
        accepted, reason = self.orchestrator.on_force_ship(text(order_id))
        if not accepted:
            self._reject(f"force_ship refused: {text(order_id)} {reason}")
        self._pump()
        return accepted, reason

    # ---- 관리자 [수동 출고 완료] (RQ-F8): (받음, 거절 코드, 까닭) ----
    def on_manual_ship(self, robot) -> tuple[bool, str, str]:
        """출고 쪽 Pode의 건을 주문 쪽에 넘기고 그 Pode의 교환을 멈춘다.

        Pode 풀기는 주문 쪽이 끝 보고 승인 뒤 ManualShipReleaseCmd로 알린다(manager_route).
        주문 쪽에 on_manual_ship이 없으면 NOT_IMPLEMENTED.
        """
        self._input("on_manual_ship", robot)
        code, detail = self._manual_ship_problem(robot)
        if code == FORCE_NOT_IMPLEMENTED:
            return False, code, detail
        if code:
            self._reject(f"manual_ship refused: {detail}", robot)
            return False, code, detail
        name = text(robot)
        order = self.orchestrator.order_of(name)
        accepted, reason, detail = self.orchestrator.on_manual_ship(name)
        if not accepted:
            self._reject(f"manual_ship refused: {name} {reason} {detail}", robot)
            self._pump()
            return False, reason, detail
        self._manual_order[name] = order
        self.arm.stop_swap(name)
        # 승인을 기다리는 동안 도크로 가지 않고 지금 자리에 선다. 풀기(manager_route)가 거둔다
        self.traffic.set_manual_hold(name, True)
        self._pump()
        return True, "", detail

    def _manual_ship_problem(self, robot) -> tuple[str, str]:
        if checked(robot_problem, robot, self.traffic.robots) or text(robot) in self.cleaners:
            return REJECT_UNKNOWN_TARGET, f"{robot!r} is not a transport robot"
        if getattr(self.orchestrator, "on_manual_ship", None) is None:
            return FORCE_NOT_IMPLEMENTED, "주문 쪽 미구현"
        name, station = text(robot), self.site.stations[self._outbound]
        node = self.traffic.robot_view(name).get("node") or ""
        if node not in (station.dock, *station.queue):
            return REJECT_ORDER_STATE, (f"{name} is at {node or 'no node'}, not at the "
                                        f"{self._outbound} dock or queue")
        return self.arm.manual_ship_refusal(name)

    # ---- 끝 보고 승인 입력: 브리지가 받아들인 TRIP 답 (C-05) ----
    def on_report_applied(self, order_id, result) -> None:
        self._input("on_report_applied", order_id, result)
        handler = getattr(self.orchestrator, "on_report_applied", None)
        if handler is not None:
            handler(text(order_id), text(result))
        self._pump()

    # ---- 운영자 조작: 운반 건 명령 (resume_fill 등). 판단은 주문 쪽 몫 ----
    def on_trip_command(self, command, trip_id, mark_missing=None) -> tuple[bool, str, str]:
        """(받음, 거절 코드, 까닭). 주문 쪽에 on_trip_command가 없으면 NOT_IMPLEMENTED."""
        mark_missing = dict(mark_missing or {})
        self._input("on_trip_command", command, trip_id, mark_missing)
        handler = getattr(self.orchestrator, "on_trip_command", None)
        if handler is None:
            return False, FORCE_NOT_IMPLEMENTED, "주문 쪽 미구현"
        accepted, reason, detail = handler(text(command), text(trip_id), mark_missing)
        if not accepted:
            self._reject(f"{text(command)} refused: {text(trip_id)} {reason}")
        self._pump()
        return accepted, reason, detail

    # ---- 주기 처리: 코어를 순서대로 진행하고 나온 출력 반환 ----
    def tick(self) -> list:
        self._input("tick")
        self._check_estop_holds()
        traffic = self.traffic
        now = self._time
        everyone_here = traffic.tick_begin(now)
        self._pump()
        self.arm.check_timeouts(now)
        self._pump()
        # RL 세우기는 Pode 반복 밖: Pode가 다 오기 전에도 진행한다(RL 계획 2)
        self.orchestrator.step_stand(now)
        self._pump()
        stopped = traffic.tick_progress(now)
        self._pump()
        # 서비스 정지(PAUSE): 대기 주문 배차는 막고 하던 이동은 마침. 새 일은 주문 코어가 막는다 (팔 관제 합의 ⑦)
        # 주문 코어가 service_paused를 아직 안 두면 정지 중 이동도 하지 않는다(지금까지와 같음)
        pausing = bool(getattr(self.orchestrator, "service_paused", False))
        if everyone_here and (traffic.running or pausing):
            # 정지 중에는 모두 멈춘 로봇으로 넘겨 새 호출을 받지 않고, 빈 로봇은 대기 자리로 보낸다
            traffic.tick_pick(stopped if traffic.running else frozenset(traffic.robots))
            self._pump()
            for robot in traffic.robots:
                if not traffic.available(robot) or robot in stopped:
                    continue
                if robot in self.cleaners:
                    traffic.step(robot)
                    self._pump()
                else:
                    self._step_robot(robot)
        out, self._out = self._out, []
        out = self._cancel_skip.apply(out, self.params.skip_cancel_before_move)
        for item in out:
            self._note("out", item)
        return out

    # ---- 현재 시각과 목표 번호 발급 ----
    def _frozen(self) -> float:
        return self._time

    def _next_goal_id(self) -> int:
        self._goal_seq += 1
        return self._goal_seq
