# ---- fleet_core 값과 ROS 메시지·액션·서비스를 서로 변환 ----
from __future__ import annotations

import math

from action_msgs.msg import GoalStatus
from builtin_interfaces.msg import Time
from fleet_core.common.cancel_skip import NAV_CMD_LOST
from fleet_core.common.commands import (
    FSM_RESTARTED,
    START_POSE_RECOVERED,
    START_POSE_SUSPECT,
    OpenTripIn,
    OrderRecord,
)
from fleet_interfaces.action import Dock, FillBasket, MoveTo, Retreat, StandBox, SwapBasket
from fleet_interfaces.msg import (
    ArmState,
    Assignment,
    AssignmentArray,
    FleetEvent,
    OrderBoard,
    OrderItem,
    RobotStatus,
    RobotStatusArray,
    Segment,
    ZoneState,
    ZoneStateArray,
)
from fleet_interfaces.srv import (
    CheckClear,
    Hello,
    ListOpenTrips,
    ReportCommand,
    ReportEvent,
    ReportOrder,
    ReportTrip,
    TripCommand,
)
from geometry_msgs.msg import Pose, PoseStamped
from nav_msgs.msg import Path

# ---- 공통 상수와 시간·주문 품목 변환 ----
SOURCE = "fleet_manager"
REASON_OF_STATUS = {
    GoalStatus.STATUS_CANCELED: MoveTo.Result.REASON_CANCELED,
    GoalStatus.STATUS_ABORTED: "ABORTED",
}


def to_time(seconds: float) -> Time:
    sec, nanosec = divmod(round(seconds * 1e9), 1_000_000_000)
    return Time(sec=sec, nanosec=nanosec)


def to_order_items(items: dict[str, int]) -> list[OrderItem]:
    return [OrderItem(kind=kind, count=int(count)) for kind, count in items.items()]


def from_order_items(items) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + int(item.count)
    return counts


# ---- 코어 상태와 이벤트를 ROS 메시지로 변환 ----
def zones_to_msg(views, now: float) -> ZoneStateArray:
    zones = []
    for view in views:
        zone = ZoneState(zone_id=view.zone_id, holder=view.holder or "", queue=list(view.queue))
        if view.acquired_at is not None:
            zone.acquired_at = to_time(view.acquired_at)
        zones.append(zone)
    return ZoneStateArray(zones=zones, stamp=to_time(now))


def assignments_to_msg(views, now: float) -> AssignmentArray:
    items = [
        Assignment(robot_id=v.robot_id, order_id=v.order_id or "",
                   station_id=v.station_id or "", task_type=v.task_type)
        for v in views
    ]
    return AssignmentArray(assignments=items, stamp=to_time(now))


def event_to_msg(event, now: float) -> FleetEvent:
    return FleetEvent(
        level=event.level,
        source=event.robot or SOURCE,
        code=event.code,
        detail=event.detail,
        stamp=to_time(now),
    )


def _pode_status(v, state) -> RobotStatus:
    row = RobotStatus(robot_id=v.robot_id, fsm_state=v.fsm_state, task_type=v.task_type,
                      order_id=v.order_id, fault=v.fault, fault_reason=v.fault_reason,
                      wait_zone=v.wait_zone, wait_robots=list(v.wait_robots),
                      base=list(v.base), horizon=list(v.horizon), priority=int(v.priority),
                      battery=float(v.battery), x=float(v.x), y=float(v.y), yaw=float(v.yaw),
                      kind=RobotStatus.KIND_POD, lock=True)
    if state is not None:
        row.lock, row.mode, row.forced, row.boot_id = (
            bool(state.lock), state.mode, list(state.forced), state.boot_id)
    return row


def arm_status(arm: str, state, fresh: bool, phase: str = "", trip: str = "") -> RobotStatus:
    """phase · trip은 코어의 담기 진행."""
    row = RobotStatus(robot_id=arm, kind=RobotStatus.KIND_ARM, battery=-1.0,
                      fault=RobotStatus.FAULT_COMM_LOST, lock=True, task_type=phase,
                      order_id=trip)
    if state is None:
        return row
    row.fsm_state, row.fault_reason = state.state, state.detail
    row.lock, row.mode, row.forced, row.boot_id = (
        bool(state.lock), state.mode, list(state.forced), state.boot_id)
    if fresh:
        row.fault = (RobotStatus.FAULT_ERROR if state.state == ArmState.STATE_ERROR
                     else RobotStatus.FAULT_NONE)
    return row


def robots_to_msg(views, now: float, pode_states=None, arms=()) -> RobotStatusArray:
    pode_states = pode_states or {}
    robots = [_pode_status(v, pode_states.get(v.robot_id)) for v in views]
    robots += [arm_status(*row) for row in arms]
    return RobotStatusArray(robots=robots, stamp=to_time(now))


# ---- 로봇이 보낸 상태 메시지에서 값 추출 ----
def robot_report(msg) -> tuple[float, float, float, str, float]:
    return msg.pose.x, msg.pose.y, msg.pose.theta, msg.state, msg.battery


# ---- nav_goal 구간에서 로봇이 따라가는 길: 비면 구간이 끝남 ----
def move_plan(msg) -> tuple[str, int, list[tuple[float, float]]]:
    return msg.order_id, int(msg.seq_id), [(float(p.x), float(p.y)) for p in msg.points]


def costmap_runs(msg, lethal: int = 100) -> tuple:
    """OccupancyGrid -> (해상도, 원점 x, 원점 y, 폭, 높이, 치명 칸 [(첫 칸, 칸 수), ...]).
    원점 회전은 다루지 않는다(전역 비용 지도는 map 틀에 회전 없이 쓴다). 회전이 있거나 틀이 map이 아니면 ValueError."""
    # 칸 좌표를 map 틀로 쓴다: 다른 틀(odom, pode3/map 등)이면 받지 않는다(시뮬 · 실물 Nav2 global_frame은 map)
    if msg.header.frame_id not in ("map", "/map"):
        raise ValueError(f"costmap frame {msg.header.frame_id!r} is not map")
    info = msg.info
    q = info.origin.orientation
    if abs(q.z) > 1e-6 or abs(q.x) > 1e-6 or abs(q.y) > 1e-6:
        raise ValueError("a rotated costmap origin is not supported")
    runs, start, count = [], -1, 0
    for index, cost in enumerate(msg.data):
        if cost >= lethal:
            if count and start + count == index:
                count += 1
            else:
                if count:
                    runs.append((start, count))
                start, count = index, 1
    if count:
        runs.append((start, count))
    return (float(info.resolution), float(info.origin.position.x), float(info.origin.position.y),
            int(info.width), int(info.height), runs)


def robot_report_id(msg) -> str:
    return msg.robot_id


def robot_obstacle(msg) -> tuple[float, float, str]:
    if not msg.obstacle_kind:
        return math.nan, math.nan, ""
    return float(msg.obstacle_x), float(msg.obstacle_y), msg.obstacle_kind


def robot_local_yield(msg) -> str:
    return msg.local_yield


# ERROR일 때만 사유를 넘긴다(격리 사건 글, RQ-F3). 다른 상태의 detail은 빈 문자열
def robot_error_detail(msg) -> str:
    return msg.detail if msg.state == msg.STATE_ERROR else ""


# 명령 유실(H1 · H2) 사유 코드만 넘긴다. 다른 detail은 빈 문자열
def robot_lost_note(msg) -> str:
    detail = msg.detail
    # 명령 유실(H1 · H2), 시작 자리 확인(G11), 교착으로 다시 뜸 글만 넘긴다
    return detail if detail.startswith((NAV_CMD_LOST, START_POSE_SUSPECT, START_POSE_RECOVERED,
                                        FSM_RESTARTED)) else ""


# ---- CheckClear 요청과 답, 액션 결과와 feedback 변환 ----
def check_clear_request(command):
    return CheckClear.Request(x=float(command.x), y=float(command.y), r=float(command.radius_m))


def check_clear_answer(response) -> str:
    return response.answer


def goal_result(response):
    result = response.result
    if getattr(result, "reason", None) == "":
        result.reason = REASON_OF_STATUS.get(response.status, "")
    return result


def move_result(result) -> tuple[bool, str, int]:
    return result.success, result.reason, int(result.last_done_seq_id)


def move_feedback(feedback) -> tuple[int, bool, str, float]:
    return (int(feedback.last_done_seq_id), bool(feedback.waiting_at_base_end),
            feedback.horizon_warning, float(feedback.distance_remaining))


def fill_feedback(feedback) -> tuple[str, str, int, dict[str, int]]:
    # FillBasket feedback → FleetManager.on_fill_feedback의 (arm, phase, placed_total, placed)
    # placed는 이 목표에서 두 팔이 담은 종류별 누적 (contract 1.5). Phody가 아직 채우지 않아
    # 빈 목록이면 None이 아니라 {}를 넘긴다: 코어가 그것을 보고 FILL_PLACED_KINDS_MISSING을 낸다
    return (feedback.arm_id, feedback.phase, int(feedback.placed_total),
            from_order_items(feedback.placed))


def retreat_result(result) -> tuple[bool, str]:
    return result.success, result.reason


def dock_result(result) -> tuple[bool, float, float, float]:
    return result.success, result.error_x_cm, result.error_y_cm, result.error_yaw_deg


def fill_result(result) -> tuple[bool, dict[str, int], dict[str, int], str, dict[str, int],
                                 dict[str, int]]:
    return (result.success, from_order_items(result.placed), from_order_items(result.missing),
            result.reason, from_order_items(result.placed_confirmed),
            from_order_items(result.uncertain))


def swap_result(result) -> tuple[bool, bool, bool, str]:
    return result.success, result.took_full, result.put_empty_done, result.reason


def stand_result(result) -> tuple[bool, str, str, bool]:
    # StandBox 결과 → FleetManager.on_stand_result의 (success, reason, box_at, home_pending)
    return bool(result.success), result.reason, result.box_at, bool(result.home_pending)


# ---- 서비스 요청과 응답 변환 ----
def confirm_clear_args(request) -> tuple[str, list[str], str]:
    return request.robot_id, list(request.zone_ids), request.note


def confirm_clear_response(response, released: list[str] | None, reason: str = "",
                           request_id: str = ""):
    response.accepted = released is not None
    response.released_zones = list(released or [])
    response.reason = "" if released is not None else str(reason)
    response.request_id = str(request_id)
    return response


def reinstate_args(request) -> tuple[str, str, str]:
    return request.robot_id, request.basket, request.note


def reinstate_response(response, accepted: bool, reason: str = "", request_id: str = ""):
    response.accepted = bool(accepted)
    response.reason = "" if accepted else str(reason)
    response.request_id = str(request_id)
    return response


def force_ship_args(request: TripCommand.Request) -> str:
    return request.trip_id


def force_ship_response(response, accepted: bool, reason: str = "", request_id: str = ""):
    response.accepted = bool(accepted)
    response.reason = "" if accepted else str(reason)
    response.request_id = str(request_id)
    return response


# ---- 주문 보드 메시지 변환 ----
def order_board_mode(msg: OrderBoard) -> str:
    return msg.run_mode


def _board_items(items) -> dict[str, int]:
    counts = from_order_items(items)
    for item in items:
        if int(item.count) <= 0:
            counts[item.kind] = min(int(item.count), counts[item.kind])
    return counts


def order_board_orders(msg: OrderBoard) -> list[OrderRecord]:
    return [OrderRecord(o.order_id, _board_items(o.items)) for o in msg.orders]


# ---- 코어 명령을 액션 goal로 변환 ----
def _poses(path) -> list[Pose]:
    poses = []
    for x, y, yaw in path:
        pose = Pose()
        pose.position.x, pose.position.y = float(x), float(y)
        pose.orientation.z, pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        poses.append(pose)
    return poses


def move_goal(cmd) -> MoveTo.Goal:
    goal = MoveTo.Goal(target_id=cmd.target_id, final_goal=bool(cmd.final_goal))
    goal.target_pose.x = float(cmd.x)
    goal.target_pose.y = float(cmd.y)
    goal.target_pose.theta = float(cmd.yaw)
    goal.path = _poses(cmd.path)
    goal.mode = cmd.mode
    goal.priority = int(cmd.priority)
    return goal


def _stamped(x, y, yaw) -> PoseStamped:
    pose = PoseStamped()
    pose.header.frame_id = "map"
    pose.pose = _poses([(x, y, yaw)])[0]
    return pose


def _segment(seg) -> Segment:
    msg = Segment(seq_id=int(seg.seq_id), mode=seg.mode, controller_id=seg.controller_id,
                  end_node_id=seg.end_node, zone_ids=list(seg.zones))
    if seg.path:
        msg.path = Path(poses=[_stamped(*point) for point in seg.path])
        msg.path.header.frame_id = "map"
    if seg.mode == "nav_goal":
        msg.target_pose = _stamped(seg.x, seg.y, seg.yaw)
    return msg


def move_order_goal(cmd) -> MoveTo.Goal:
    goal = MoveTo.Goal(order_id=cmd.order_id, order_update_id=int(cmd.update_id),
                       stitch_node_id=cmd.stitch_node, base=[_segment(s) for s in cmd.base],
                       horizon=[_segment(s) for s in cmd.horizon],
                       priority=int(cmd.priority))
    if cmd.base:
        last = cmd.base[-1]
        goal.target_id = last.end_node
        end = (last.x, last.y, last.yaw) if last.mode == "nav_goal" else (
            tuple(last.path[-1]) if last.path else None)
        if end is not None:
            goal.target_pose.x, goal.target_pose.y, goal.target_pose.theta = map(float, end)
    return goal


def retreat_goal(cmd) -> Retreat.Goal:
    return Retreat.Goal(distance_m=float(cmd.distance_m), speed_mps=float(cmd.speed_mps),
                        path=_poses(cmd.path))


def dock_goal(cmd) -> Dock.Goal:
    return Dock.Goal(dock_id=cmd.dock_id)


def fill_goal(cmd) -> FillBasket.Goal:
    return FillBasket.Goal(order_id=cmd.order_id, robot_id=cmd.robot, station_id=cmd.station_id,
                           items=to_order_items(cmd.items))


def swap_goal(cmd) -> SwapBasket.Goal:
    return SwapBasket.Goal(order_id=cmd.order_id, robot_id=cmd.robot, station_id=cmd.station_id,
                           take_full=bool(cmd.take_full), put_empty=bool(cmd.put_empty))


def stand_goal(cmd, boot_id: str) -> StandBox.Goal:
    # request_id = trip_id#관제 boot_id.시도 번호(판단 7). 관제가 다시 켜지면 boot_id가 바뀌어 옛 번호와 겹치지 않는다
    return StandBox.Goal(request_id=f"{cmd.trip_id}#{boot_id}.{cmd.attempt}",
                         order_id=cmd.trip_id, kind=cmd.kind)


# ---- 주문 보고 서비스 변환 ----
def report_answer(response) -> tuple[bool, str]:
    return response.accepted, response.reason


def report_request(cmd) -> ReportOrder.Request:
    return ReportOrder.Request(
        order_id=cmd.order_id,
        robot_id=cmd.robot,
        status=cmd.status,
        hold_reason=cmd.hold_reason,
        placed=to_order_items(cmd.placed),
        missing=to_order_items(cmd.missing),
        detail=cmd.detail,
    )


# ---- 운반 건 보고(ReportTrip)의 상태와 사유: 밖으로는 CANCELLED ----
NOTHING_TO_FILL = "NOTHING_TO_FILL"


def trip_status(status: str, hold_reason: str = "", end_reason: str = "") -> tuple[str, str]:
    # 설계 5.3: 취소는 끝 사유가 있으면 그것(개발자 강제 종료), 없으면 NOTHING_TO_FILL.
    # 보류는 hold_reason. 그 밖의 끝 상태(SHIPPED · PARTIAL)는 end_reason을 그대로 사유로 씀
    if status == ReportOrder.Request.STATUS_CANCELED:
        return ReportTrip.Request.STATUS_CANCELLED, end_reason or NOTHING_TO_FILL
    if status == ReportOrder.Request.STATUS_HELD:
        return ReportTrip.Request.STATUS_HELD, hold_reason
    return status, end_reason


# ---- 켜질 때 인사와 운반 건 보고 변환 ----
def hello_request(boot_id: str) -> Hello.Request:
    return Hello.Request(node="fleet", boot_id=boot_id)


def hello_answer(response) -> tuple[bool, int]:
    return bool(response.accepted), int(response.epoch)


def list_open_trips_request(epoch: int) -> ListOpenTrips.Request:
    return ListOpenTrips.Request(epoch=int(epoch))


def list_open_trips_answer(response) -> tuple[bool, str, list]:
    return bool(response.accepted), str(response.reason), list(response.trips)


def open_trips_in(trips) -> tuple[OpenTripIn, ...]:
    """받은 순서(submitted_at 순) 그대로 코어 입력으로 바꾼다."""
    return tuple(
        OpenTripIn(
            trip_id=str(t.trip_id),
            status=str(t.status),
            reason=str(t.reason),
            robot_id=str(t.robot_id),
            items=from_order_items(t.items),
            placed=from_order_items(t.placed),
            missing=from_order_items(t.missing),
        )
        for t in trips
    )


def board_ids(msg: OrderBoard) -> frozenset[str]:
    """판정용 주문판의 order_id 집합(F-1)."""
    return frozenset(o.order_id for o in msg.orders)


def report_trip_request(report) -> ReportTrip.Request:
    return ReportTrip.Request(
        trip_id=report.trip_id,
        report_epoch=int(report.epoch),
        report_n=int(report.n),
        status=report.status,
        reason=report.reason,
        robot_id=report.robot,
        placed=to_order_items(report.placed),
        missing=to_order_items(report.missing),
        stamp=to_time(report.stamp),
    )


def report_trip_answer(response) -> tuple[bool, str]:
    return bool(response.accepted), str(response.result)


def report_command_request(report) -> ReportCommand.Request:
    return ReportCommand.Request(
        request_id=report.request_id,
        command=report.command,
        target=report.target,
        result=report.result,
        reason=report.reason,
        detail=report.detail,
        stamp=to_time(report.stamp),
    )


def report_command_accepted(response) -> bool:
    return bool(response.accepted)


def report_event_request(report) -> ReportEvent.Request:
    return ReportEvent.Request(
        event_id=report.event_id,
        level=report.level,
        source=report.source,
        code=report.code,
        robot_id=report.robot_id,
        trip_id=report.trip_id,
        detail=report.detail,
        stamp=to_time(report.stamp),
    )


def report_event_accepted(response) -> bool:
    return bool(response.accepted)
