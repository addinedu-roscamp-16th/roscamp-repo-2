"""시나리오 설정값: 상수, 기본값, 설정 클래스와 ScenarioError."""
from __future__ import annotations

from dataclasses import dataclass, field

ORDER_RESULTS = ("SHIPPED", "PARTIAL", "CANCELED", "HELD", "OVER_CAPACITY")
HOLD_REASONS = ("ROBOT_FAULT", "ARM_FAULT")
ROBOT_FAULTS = ("comm_loss", "nav_abort", "stuck", "operator_remove", "blocked", "drift",
                "operator_reinstate", "obstacle_behind", "low_battery", "no_plan")
# operator_fault_resolved: 운영자의 [장애 처리 완료]. /fleet/fault_resolved를 그 팔로 부른다
ARM_FAULTS = ("arm_fail", "swap_partial", "operator_fault_resolved", "operator_abort")
# no_plan: Nav2가 길을 못 만든다(nav_goal 조각). own_cell이면 로봇이 선 칸이 막힌 것이라 0.08 m 벗어나면 풀린다
# 로봇에 묶이지 않는 고장. object: 지도에 없는 물체가 (x, y)에 duration_s 동안 있다. 관제는 모른다
WORLD_FAULTS = ("object",)
# operator_force: 운영자의 강제 입력. /fleet/force_input으로 robot(Pode나 팔)에 kind · key · value를 넣는다
OPERATOR_FAULTS = ("operator_force",)
FORCE_KINDS = ("CONDITION", "STATE", "CLEAR")
FAULT_TYPES = ROBOT_FAULTS + ARM_FAULTS + WORLD_FAULTS + OPERATOR_FAULTS
# 이 고장이 난 로봇은 돌아오지 않으므로 주차를 기다리지 않는다.
GONE_FAULTS = ("stuck", "operator_remove")
OBJECT_RADIUS_M = 0.10  # object 고장의 기본 반지름: 사람 다리나 작은 상자
OBJECT_KEYS = ("x", "y", "radius_m")
OBJECT_MAP_MARGIN_M = 1.0  # 물체는 지도 범위에서 이만큼 안에 있어야 한다(오타 막기)
REINSTATE_BASKETS = ("EMPTY", "NONE")  # operator_reinstate가 관리자 대신 알리는 바구니
EXPECT_DEFAULTS = {
    "all_orders_finished": True,
    "orders_shipped": None,  # None은 검사 안 함, 숫자는 정확히 일치해야 함
    "orders_partial": None,
    "orders_held": None,  # 지금 보류 중인 주문 수(끝난 것은 뺀다)
    "orders_canceled": None,
    "robots_isolated": None,  # ROBOT_ISOLATED 이벤트 수. null이면 안 봄
    "orders_shipped_min": 0,
    "fifo_violations": 0,
    "zone_holder_max": 1,
    "released_without_position_check": 0,
    "unheld_zone_pose": 0,
    "direct_returns_min": 0,
    "parked_while_backlog": 0,  # null이면 안 봄(충전하러 가는 로봇은 주문이 밀려도 WAIT로 간다)
    "timed_out": False,  # 시간 초과가 목적인 시나리오에서만 true
    "unexpected_errors": 0,  # 코드가 events_include나 event_counts에 없는 ERROR 이벤트
    "bound_after_reinstate_min": 0,  # 다시 투입한 로봇이 그 뒤에 묶은 주문 수
    "shipped_after_reinstate_min": 0,  # 그중 되돌려지지 않고 출고까지 간 주문 수
    "order_results": {},  # 주문 id: SHIPPED, PARTIAL, CANCELED, HELD(아직 보류), OVER_CAPACITY
    "hold_reasons": {},  # 주문 id: 보류됐던 사유(ROBOT_FAULT, ARM_FAULT)
    "events_include": [],
    "event_counts": {},  # 코드: 정확히 몇 번 나와야 하는지
    "shipped_before_operator_min": 0,  # 격리 뒤 confirm_clear 전 출고
    "detours_around_isolated_min": 0,  # 격리된 로봇이 서 있는 동안의 REROUTE(치우기 전)
    "released_while_off_lane": 0,  # drift로 레인 밖이라 보고하는 동안 그 로봇이 놓은 구역 수
    "path_not_connected": 0,  # 관제가 처리한 PATH_NOT_CONNECTED 실패 수. null이면 안 봄
    "robot_idle": 0,  # ROBOT_IDLE 이벤트 수(오탐 검사). 정상이면 0, null이면 안 봄
    "fill_dispatch_while_arm_error": None,  # 작업대 팔이 ERROR인 동안 새 TO_WORK 배차 수. null이면 안 봄
    "fill_dispatch_after_resolved_min": 0,  # [장애 처리 완료] 뒤 팔이 ERROR를 벗어나고 나서 TO_WORK 배차 수
    "forced_keys_seen": {},  # 로봇: 상태 forced 칸에 한 번이라도 보인 key 목록(정확히 일치)
}
TOP_LEVEL_KEYS = {"seed", "speed_factor", "timeout_s", "stock", "inventory", "orders", "robots",
                  "arm", "dock", "faults", "expect", "map", "random", "force_ship_after_s",
                  "plan_fail_retry"}
RANDOM_KEYS = {"order_gap_s", "low_battery"}
LOW_BATTERY_KEYS = {"from_s", "to_s", "charge_s"}

class ScenarioError(ValueError):
    """시나리오 파일이 잘못됐다."""


@dataclass(frozen=True)
class RobotCfg:
    start: str  # 지도의 지점
    speed_mps: float  # speed_scale x 단일 출처의 최고 속도(nav_speed.py). 읽을 때 정한다
    speed_scale: float = 1.0  # 0 초과 1 이하. 시나리오 파일은 nav_speed.SCALE_RANGE 안
    pose_noise_m: float = 0.0
    report_delay_s: float = 0.0  # 측정하고 이만큼 지난 뒤에 보고가 나간다
    stop_error_m: float = 0.0  # 축마다 표준편차: 이동이 목표 주변 어디서 끝나는지
    localizing_s: float = 0.0  # 시작하고 이만큼 LOCALIZING으로 보고한다(계약 3절 6번)


# 가짜 출고 팔 stand_box의 결과(설계 6판 9장). 순서 목록으로 목표마다 하나씩 쓰고, 다 쓰면 ok
STAND_OUTCOMES = ("ok", "RECOGNITION_ERROR", "STAND_FAILED", "PICK_FAILED", "LOAD_MISS", "HELD_IN_GRIPPER",
                  "ARM_FAULT", "HOME_FAIL")


@dataclass(frozen=True)
class ArmCfg:
    seconds_per_item: float = 4.0
    swap_seconds: float = 8.0
    fail_rate: float = 0.0
    cancel_seconds: float = 0.0  # 가짜 작업셀: 취소부터 결과까지 걸리는 시간(서버는 바쁨)
    error_until_resolved: bool = False  # true면 arm_fail의 ERROR가 fault_resolved까지 남음
    stand_seconds: float = 20.0  # 가짜 출고 팔: StandBox 한 번(6단계 합)
    stand_outcomes: tuple = ()  # STAND_OUTCOMES 값의 순서 목록


@dataclass(frozen=True)
class DockCfg:
    duration_s: float = 3.0
    error_cm: float = 1.0
    fails: dict = field(default_factory=dict)  # 로봇 -> {dock_id: 처음 실패할 도킹 수} (S7-6)


@dataclass(frozen=True)
class OrderCfg:
    at_s: float
    id: str
    items: dict


@dataclass(frozen=True)
class Fault:
    at_s: float
    robot: str = ""  # 로봇 고장의 대상
    type: str = ""
    duration_s: float = 0.0
    count: int = 1
    arm: str = ""  # arm_fail · operator_abort의 대상
    after_items: int = 0  # arm_fail · operator_abort: 한 목표에서 몇 개를 놓은 뒤 실패(멈춤)하는지
    holding: bool = False  # operator_abort: true면 그 물건을 집어 놓는 도중에 멈춰 uncertain이 된다
    start: str | None = None  # operator_reinstate: 로봇을 다시 놓는 지점
    basket: str = "EMPTY"  # operator_reinstate: 관리자가 알리는 바구니
    target: str = ""  # nav_abort: 이 지점으로 가는 목표만 중단. 비면 모든 목표
    offset_m: float = 0.0  # drift: 보고 위치를 진행 방향 왼쪽으로 미는 거리(음수면 오른쪽)
    distance_m: float = 0.0  # obstacle_behind: 로봇 뒤 물체까지(path를 따라). 후진을 막는다
    x: float = 0.0  # object: 물체 중심(맵 좌표, m)
    y: float = 0.0
    radius_m: float = OBJECT_RADIUS_M  # object: 물체 반지름
    # 사건으로 시작·끝(AFTER_EVENT_FAULTS, UNTIL_EVENT_FAULTS). 사건은 /central/events이고 출처가 그 로봇이거나 설명에 robot=<로봇>이 있어야 한다
    after_event: str = ""  # 이 사건이 처음 난 뒤 at_s초에 시작한다(at_s는 시각이 아니라 지연)
    after_detail: str = ""  # after_event의 설명에 이 글이 있어야 한다
    until_event: str = ""  # 시작한 뒤 이 사건이 나면 끝난다(duration_s는 상한)
    kind: str = ""  # operator_force: CONDITION · STATE · CLEAR
    key: str = ""  # operator_force: 강제 키
    value: str = ""  # operator_force: 강제 값
    own_cell: bool = False  # no_plan: 통로가 아니라 로봇이 선 칸이 막혔다


# 사건 고장을 받는 종류
AFTER_EVENT_FAULTS = ("stuck", "blocked", "operator_remove", "operator_fault_resolved",
                      "operator_force", "no_plan")
UNTIL_EVENT_FAULTS = ("blocked",)


@dataclass(frozen=True)
class Expect:
    all_orders_finished: bool = True
    orders_shipped: int | None = None
    orders_partial: int | None = None
    orders_held: int | None = None
    orders_canceled: int | None = None
    robots_isolated: int | None = None
    orders_shipped_min: int = 0
    fifo_violations: int = 0
    zone_holder_max: int = 1
    released_without_position_check: int = 0
    unheld_zone_pose: int = 0
    direct_returns_min: int = 0
    parked_while_backlog: int | None = 0
    timed_out: bool = False
    unexpected_errors: int = 0
    bound_after_reinstate_min: int = 0
    shipped_after_reinstate_min: int = 0
    order_results: dict = field(default_factory=dict)
    hold_reasons: dict = field(default_factory=dict)
    events_include: list = field(default_factory=list)
    event_counts: dict = field(default_factory=dict)
    shipped_before_operator_min: int = 0
    detours_around_isolated_min: int = 0
    released_while_off_lane: int = 0
    path_not_connected: int = 0
    robot_idle: int | None = 0
    fill_dispatch_while_arm_error: int | None = None
    fill_dispatch_after_resolved_min: int = 0
    forced_keys_seen: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Scenario:
    seed: int
    speed_factor: float
    timeout_s: float
    stock: dict
    inventory: dict
    orders: list  # 등록 순서
    robots: dict
    arm: ArmCfg
    dock: DockCfg
    faults: list
    expect: Expect
    # central이 ARM_FAULT 보류를 받고 이만큼 뒤에 /fleet/force_ship을 부른다. None이면 안 부른다
    force_ship_after_s: float | None = None
    plan_fail_retry: bool = False  # 실물 pode_fsm의 plan_fail_retry 스위치

    @property
    def order_ids(self) -> list[str]:
        return [o.id for o in self.orders]

    @property
    def gone_robots(self) -> set[str]:
        """끝까지 돌아오지 않는 로봇. 마지막 치우기 뒤에 다시 투입하면 빠진다."""
        gone = set()
        for f in sorted(self.faults, key=lambda f: f.at_s):  # 안정 정렬: 같은 시각은 파일 순서
            if f.type in GONE_FAULTS:
                gone.add(f.robot)
            elif f.type == "operator_reinstate":
                gone.discard(f.robot)
        return gone
