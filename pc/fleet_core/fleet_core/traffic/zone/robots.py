# ---- 로봇별 관제 기록 자료형 ----
from __future__ import annotations

from dataclasses import dataclass, field

from fleet_core.traffic.mission import IDLE

from .episodes import BlockedEpisode, Episode, WaitEpisode


# ---- 로봇에게 낸 goal 기록 ----
@dataclass
class Goal:
    kind: str
    id: int
    edges: int = 0
    end: str = ""
    mode: str = ""
    phase: str = ""  # 도킹 goal의 마지막 진행 단계


# ---- order 모델 주문 기록 ----
ORDER = "order"


@dataclass
class LeftReport:
    seq: int
    m: float
    at: float
    jumped_at: float | None = None


@dataclass
class MoveOrder:
    id: str
    cuts: list
    given: int = 0
    done_seq: int = 0
    update: int = 0
    waiting: bool = False
    waited: bool = False
    before: tuple | None = None
    before_lost: int | None = None  # 결과를 잃은 이전 goal id. 되살리면 결과 모름(IR-62)
    asked_at: float = 0.0
    broken: bool = False
    horizon_at: float = 0.0
    warned: bool = False
    overrun: bool = False
    left: LeftReport | None = None


# ---- 로봇이 보고한 nav_goal 조각의 실제 경로 ----
@dataclass
class MovePlan:
    order_id: str
    seq: int
    points: tuple
    at: float


# ---- 지금 조각의 남은 거리 기록(결정에 쓰지 않는다) ----
@dataclass(frozen=True)
class LegLeft:
    robot: str
    order_id: str
    seq: int
    mode: str
    straight_m: float  # 끝점을 잇는 직선(지금 ETA와 같은 거리)
    path_m: float | None  # 보고받은 경로 또는 edge 꺾은선. 쓸 것이 없으면 None
    source: str  # path, edge, line
    left_m: float
    straight_s: float
    eta_s: float
    # 끝 보정(nav_goal만): 다음 조각을 보냈으면 -nav_pass_m 만큼의 시간, 아니면 끝에서 도는 시간
    end_s: float = 0.0
    done_m: float = 0.0  # 조각을 끝냈다고 알릴 때까지 남은 거리(left_m - 넘어가는 거리)
    done_s: float = 0.0  # eta_s + end_s (0 아래로 내려가지 않는다)


# ---- 배차 기록 ----
@dataclass
class Dispatch:
    goal_id: int
    station_id: str


# ---- 로봇이 보고한 상태 ----
@dataclass
class Report:
    robot_state: str = ""
    battery: float = 0.0
    charge: bool = False
    last_seen: float = 0.0
    local_yield: str = ""
    obstacle: tuple | None = None


# ---- 고장, 통신, 자세 의심 상태 ----
@dataclass
class Health:
    fault: str = ""
    fault_reason: str = ""
    fault_xy: tuple | None = None
    pose_doubt: bool = False
    comm: str = ""
    recover_at: float = 0.0
    pose_at: float | None = None
    suspect_quiet_until: float = 0.0
    localizing_since: float | None = None
    localizing_at: float | None = None
    aborted_at: float | None = None


# ---- 양보, 물러나기, 우회 기록 ----
@dataclass
class Avoid:
    yield_until: float = 0.0
    yielded: tuple | None = None
    retreat_to: str = ""
    retreat_via: str = ""
    retreat_since: float | None = None
    retreat_behind: str = ""
    detour: tuple | None = None
    robot_yield_at: float | None = None
    behind_since: float | None = None
    exit_shut: tuple | None = None  # ((도크, 나가는 노드), 기한): 이 로봇에게만 닫은 계획기 출구 다리(dock_exit_replan)


# ---- 감시마다의 일화 기록 ----
@dataclass
class Watches:
    start: Episode = field(default_factory=Episode)
    silent: Episode = field(default_factory=Episode)
    idle: Episode = field(default_factory=Episode)
    stall: Episode = field(default_factory=Episode)
    outside: Episode = field(default_factory=Episode)
    wait: WaitEpisode = field(default_factory=WaitEpisode)
    local_episode: Episode = field(default_factory=Episode)
    redock: Episode = field(default_factory=Episode)
    blocked: BlockedEpisode = field(default_factory=BlockedEpisode)


# ---- 관제를 켠 뒤 첫 goal 전에 자세 보고가 이어지는지 보기(start_settle_s) ----
@dataclass
class StartWatch:
    since: float | None = None  # 첫 보고
    steady_from: float = 0.0  # 끊김 없이 이어진 처음
    waits: bool = False
    done: bool = False


# ---- 로봇 한 대의 관제 상태: 위치와 보고 ----
@dataclass
class Robot:
    name: str
    placed: bool = False
    x: float = 0.0
    y: float = 0.0
    yaw: float = 0.0
    report: Report = field(default_factory=Report)
    # ---- 단계, 고장, 통신 상태 ----
    phase: str = IDLE
    health: Health = field(default_factory=Health)
    # ---- route, goal, 재시도 기록 ----
    node: str = ""
    off_node: tuple | None = None
    dest: str | None = None
    route: object = None
    goal: Goal | None = None
    move_order: MoveOrder | None = None
    plan: MovePlan | None = None
    plan_dropped: set = field(default_factory=set)  # 버리고 이미 알린 경로의 (주문, 조각)
    stand: object = None  # 조각 중간에 선 시간(stand_wait.StandClock)
    along: tuple | None = None  # (주문, 길을 따라 지나온 거리 m). eta_query.py가 쓴다
    pace: tuple | None = None  # 보낸 속도 상한 (주문, m/s, 시각). merge_pace.py가 쓴다
    spot_wait: object = None  # 곧 비워질 대기 자리 기다림 기록(spot_wait.SpotWait)
    base_until: float = 0.0
    attempts: int = 0
    dock_tries: int = 0
    docking_to: str = ""  # 도크 앞 자리에서 Dock으로 들어갈 도크(지도 노드). 그동안 그 노드와 구역을 쥔다 (S7-2)
    front_misses: int = 0  # 도크 앞 자리에서 마커 쪽을 보지 못한 횟수(회전 '도착한 셈'에도 이어 센다)
    retry_at: float = 0.0
    settle_until: float = 0.0
    arrival_by: float | None = None
    result_lost_at: float | None = None  # goal 결과를 잃은 시각(IR-62 결과 모름). 정하면 None
    heard_since_success: bool = False
    not_sent_warned: bool = False
    dock_error_m: float = 0.0
    sent_priority: int = -1
    # ---- 호출, 배차 기록 ----
    called: bool = False
    dispatch: Dispatch | None = None
    hold: bool = False
    mode_blocked: bool = False  # 운영 모드가 달라 새 호출에서 뺌 (IR-73)
    mode_wait: bool = False  # 로봇 모드가 시스템 모드와 맞기 전: 새 goal과 새 호출을 보류 (RQ-F2)
    start: StartWatch = field(default_factory=StartWatch)
    estop_stopped: bool = False  # 비상정지로 goal만 거둔 이동 · 도킹 단계 Pode. 풂 뒤 남은 길을 이어 간다 (ES-09)
    manual_hold: bool = False  # 수동 출고 승인 대기: 새 goal·order 늘리기·새 호출을 보류, 하던 goal은 그대로 (C-05)
    basket_check: bool = False  # 재시작 뒤 바구니 확인 대기: 새 호출만 받지 않고 길 · 목표 · 점유는 그대로 (C-01 F-18)
    lock_released: bool = False  # 락이 풀려 새 호출에서 뺌 (W-34)
    asked_at: float | None = None
    asked_gap: float = 0.0
    # ---- 구역 놓기, 양보와 물러나기, 감시 기록 ----
    clear_n: dict = field(default_factory=dict)
    avoid: Avoid = field(default_factory=Avoid)
    watch: Watches = field(default_factory=Watches)

    # ---- 가용 여부와 표시 상태 속성 ----
    @property
    def live(self) -> bool:
        return self.placed and not self.health.fault

    @property
    def waits_start(self) -> bool:
        """새 goal을 아직 내지 않는가: 모드가 맞기 전이거나, 켠 뒤 자세가 한동안 이어지기 전."""
        return self.mode_wait or self.start.waits

    @property
    def available(self) -> bool:
        return self.live and not self.health.comm

    @property
    def state(self) -> str:
        return self.health.fault or self.health.comm or self.phase
