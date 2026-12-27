# ---- 청소 로봇 실행부: 줄을 하나씩 보내고 점유와 바퀴를 맡는 믹스인 ----
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field, replace
from itertools import pairwise

from fleet_core import tuck
from fleet_core.common.commands import DockCmd, MoveCmd
from fleet_core.fleet_map import FOLLOW_PATH, NAV_GOAL, RETREAT, SHARED, Edge
from fleet_core.fleet_map.geometry import (
    point_rect_distance,
    point_segment_distance,
    sample,
    segment_rect_distance,
    segments_cross,
)
from fleet_core.fleet_map.keepout import keepout_rects
from fleet_core.traffic.mission import (
    BLOCKED,
    CLEAN,
    CLEANING,
    DOCK,
    HEARTBEAT_LOST,
    NOT_AT_TARGET,
    OUT_OF_SERVICE,
    PARKED,
)

from .clean_avoid import CleanAvoid
from .clean_hold import CleanHold
from .clean_prewait import CleanPrewait
from .clean_share import gap_to as share_gap
from .clean_share import reach as share_reach
from .clean_share import ways_gap as share_ways_gap
from .robots import ORDER, Goal
from .routes import Route, free_edge, heading, retreat_command

# 집 칸 마커 도킹이 이만큼 실패하면 그 바퀴는 후진 다리로 들어간다
HOME_DOCK_TRIES = 2
# 경로 다리로 온 청소 로봇이 집 칸 도킹 전에 입구에 바로 섰다고 보는 거리(가짜 Pode 앞 자리 규칙과 같다)
HOME_FRONT_M = 0.05
# 바로 서기 goal이 이만큼 성공하지 못하면 집 칸 도킹 실패로 센다(P-1 · P-2 · P-3 마커가 모두 ID 2라 틀어진 채 부르지 않는다)
HOME_TURN_TRIES = 2

# ---- 역할과 바퀴 단계 ----
CLEANER, TRANSPORT = "cleaner", "transport"
HOME, OUT, LINES, BACK, BAY_IN = "home", "out", "lines", "back", "bay_in"
LINE, DETOUR, BACK_NAV, YIELD = "line", "detour", "back_nav", "yield"
# clean_avoid_near_shelf: 지도에 있는 것을 라이다가 지도보다 이만큼(m)까지 밖에 찍는다. 실물 판 13개에서 쟀다
# (results/2026-12-17/clean_avoid_fix2/README.md). west는 진열대 서쪽, keepout은 라이다가 아니라 지도에서 오는 칸이다
SCAN_OFF = {"shelf": 0.04, "west": 0.05, "wall": 0.04, "keepout": 0.015}
EDGE, EDGE_BACK = "edge", "edge_back"  # 가장자리 한 바퀴 단계·다리, 가장자리에서 물러나는 후진
EDGE_OFF_M = 0.01  # 원 검사 거리보다 이만큼 넘게 벽에 붙어 있으면 가장자리 선 위로 본다
# 받은 가장자리 다리 선에서 이만큼 안에 있어야 그 다리 위로 본다(따라가기 오차 여유). 다리로 가는 길이나 앞 다리의 끝점처럼
# 벽 가까이지만 그 다리 선에서 먼 자리에서는 그 다리를 거꾸로 따라 후진하지 않는다(Codex 12-14)
EDGE_TRAIL_NEAR_M = 0.03
BACKUP = "clean_backup"  # 비키기 다리 가운데 후진으로 보내는 것의 목표 이름
TUCK = "clean_tuck"  # 비키기 다리 가운데 통로 한쪽 면으로 붙어 서는 것의 목표 이름
PROGRESS_M = 0.02  # BLOCKED 기다림 중 진행점이 이만큼 앞으로 가면 기다림을 끝낸다
YIELD_TRIES = 40  # 비킬 점 후보 가운데 A* 경로를 찾아 볼 개수(가까운 순)
# clean_yield_fast의 시간 상한을 재는 시계(벽시계). 시험은 이 이름을 바꿔 끼운다
work_clock = time.perf_counter
# ---- 겹침 검사 대상(clean_hold_check, clean_base_check): 전부, 가까운 앞쪽만, 끔 ----
ALL, AHEAD, OFF = "all", "ahead", "off"
# _clean_conflict가 내는 까닭 중 운반 로봇 이름이 든 두 꼴(줄 앞 기다림 스위치가 읽는다)
_HELD = re.compile(r"^(?P<node>\S+) is held by (?P<robot>\S+)$")
_NEAR = re.compile(r"^(?P<robot>\S+) stands near$")


# ---- 보낼 goal 하나: 나가기, 줄, 돌아오기, 집 자리 후진 ----
@dataclass(frozen=True)
class Leg:
    kind: str
    target: str
    points: tuple
    nodes: tuple
    end_yaw: float | None = None
    line: int = -1


# ---- 우회 하나: 진행점, 복귀점, 받은 위치 ----
@dataclass
class Detour:
    line: int
    start: tuple
    back: tuple
    s0: float
    s_back: float
    moves: int = 0
    trail: list = field(default_factory=list)
    avoid: bool = False  # clean_avoid가 비용 지도로 정한 복귀점
    hit: tuple | None = None  # 줄 시작까지 가는 길을 막은 치명 칸(clean_avoid_remember)


# ---- 청소 로봇 한 대의 바퀴 기록 ----
@dataclass
class CleanJob:
    home: str
    stage: str = HOME
    lap: int = 0
    lap_since: float = 0.0
    queue: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    deferrals: dict = field(default_factory=dict)
    done: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    retry_at: float = 0.0
    # 기다리는 다음 줄, 기다리기 시작한 시각, 다시 볼 시각
    wait_line: int | None = None
    wait_since: float | None = None
    wait_check_at: float = 0.0
    segs: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    leg: Leg | None = None
    goal_id: int | None = None
    entered: set = field(default_factory=set)
    blocked_since: float | None = None
    blocked_at: float | None = None
    arrival_by: float | None = None
    detour: Detour | None = None
    back_nav: bool = False
    not_home_warned: bool = False
    laps_end_noted: bool = False
    work_wait_noted: bool = False
    # 비키기(4-6): 비켜 준 운반 로봇, 처음 만난 시각, 집 자리 피난, 막힘 경고
    yield_for: str = ""
    escape_from: str = ""  # 비킬 곳이 없어 집으로 갈 때 피하는 운반 로봇
    yield_since: float | None = None
    # 지금 비키기 다리가 피하는 운반 로봇, 마지막으로 비키기를 정한 때의 (운반 로봇, 띠)
    away_from: str = ""
    yield_way: tuple | None = None
    homing: bool = False
    refuge: bool = False
    home_until: float = 0.0
    yield_try_at: float = 0.0
    held_try_at: float = 0.0  # 쥔 지점을 기다리는 경로 없는 로봇에게 비키기를 다시 볼 시각
    stuck_since: float | None = None
    stuck_noted: bool = False
    # 집 칸 마커 도킹: 이번 바퀴 실패 수, 보낸 BAY_IN이 도킹인지
    home_dock_fails: int = 0
    home_docking: bool = False
    home_turned: bool = False  # 이번 집 칸 도킹 전에 입구에 바로 서는 goal이 성공했다
    home_turn_goal: int | None = None  # 보낸 바로 서기 goal(결과를 기다림)
    home_turns: int = 0  # 이번 도킹 전에 보낸 바로 서기 goal 수
    stuck_count: int = 0
    yields: int = 0
    gaps_seen: dict = field(default_factory=dict)
    close_seen: dict = field(default_factory=dict)  # clean_close_on_pose: 로봇마다 (자세 시각, 자리, 본 때, 다가옴, 가장 가까운 거리)
    # clean_home_meet: 집으로 가다 만나서 선 상대와 선 때, 오래 기다려 이번 집 가기에서는 서지 않을 로봇
    home_met: str = ""
    home_met_since: float | None = None
    home_pass: set = field(default_factory=set)
    home_try: tuple | None = None  # home_pass 로봇 곁을 떠나는 집 가는 goal (goal id, 처음 본 때, 그때 자리)
    # 붙어 서기: 설 자리(tuck.Tuck), 붙기 전에 가던 줄, 붙어 준 운반 로봇, 닿으면 쓸 복귀 계획
    tuck: tuck.Tuck | None = None
    tuck_line: int = -1
    tuck_for: str = ""
    tuck_rejoin: tuple | None = None
    # 가장자리 한 바퀴: 남은 다리, 미룬 다리, 끝낸 다리, 포기한 다리, 끝낸 바퀴, 지금 다리 경로
    edge_queue: list = field(default_factory=list)
    edge_waiting: list = field(default_factory=list)
    edge_deferrals: dict = field(default_factory=dict)
    edge_done: list = field(default_factory=list)
    edge_skipped: list = field(default_factory=list)
    edge_lap: int = 0
    edge_trail: tuple | None = None
    # clean_avoid: 바퀴 끝에 다시 볼 건너뛴 구간 (원래 줄, 시작점, 끝점), 다시 봤는지,
    # 다시 시도 줄 번호 -> (원래 줄, 시작점, 끝점)
    avoid_gaps: list = field(default_factory=list)
    avoid_retried: bool = False
    avoid_retry: dict = field(default_factory=dict)
    avoid_rounds: dict = field(default_factory=dict)  # clean_nav2_avoid: 줄마다 끝낸 Nav2 goal 다리 수
    # clean_avoid_remember: 계획 줄 번호 -> 기억한 구간들(clean_remember.Kept, 바퀴가 바뀌어도 남는다), 자를 것이 생겼는지,
    # 이 바퀴에서 잘린 뒷부분 줄 번호 -> 원래 줄
    avoid_kept: dict = field(default_factory=dict)
    avoid_seen: dict = field(default_factory=dict)  # 계획 줄 번호 -> 그 줄 둘레에서 본 물체 칸 {(칸 중심, 칸 반)}, avoid_kept처럼 남는다
    avoid_cut_due: bool = False
    avoid_piece: dict = field(default_factory=dict)
    trimmed: set = field(default_factory=set)  # clean_trim_parked: 이 바퀴에서 주차 로봇에 걸리는 부분을 뺀 줄


# ---- 청소 경로 자료: 단계 1의 커버리지 계획과 집 자리 고정 경로 ----
class CleanPlan:
    def __init__(self, site, edge_corner_radius_m: float = 0.0, edge_gap_m: float = 0.0,
                 edge_end_in_m: float = 0.0):
        from fleet_core import coverage
        self.cov = coverage
        # edge_gap_m 0이면 coverage 기본 틈(EDGE_GAP_M)
        plan = coverage.make_plan(site, coverage.Params(
            edge_corner_radius_m=edge_corner_radius_m,
            edge_gap_m=edge_gap_m or coverage.EDGE_GAP_M,
            edge_end_in_m=edge_end_in_m))
        self.params = plan.params
        # on_edge의 바깥 벽 문턱: 틈을 넓히면 가장자리 선이 벽에서 그만큼 멀어지므로 같이 옮긴다(기본 틈이면 EDGE_OFF_M 그대로).
        # 진열대 둘레는 가장자리 선이 따라가지 않으므로(edge_shelves 끔) 지금 문턱 그대로 둔다
        self.edge_off = EDGE_OFF_M - (plan.params.edge_gap_m - coverage.EDGE_GAP_M)
        self.grid = plan.grid
        # 출발점에서 닿는 빈칸만 쓴다(진열대 모서리 옆에 홀로 남은 칸은 뺀다)
        self.free = coverage.reached(plan.grid.free, plan.grid.cell(plan.start))
        self.solids = tuple(dict.fromkeys(tuple(r) for r in (*site.shelves, *site.sim_shelves)))
        self.known = (*self.solids, *keepout_rects(site))  # 지도에 있는 것: 진열대 · 금지 구역
        self.lines = [(a, b) for a, b, _ in plan.lines]
        self.start = plan.start
        self.home = coverage.HOME
        self.floor = coverage.FLOOR_ZONE
        self.radius = plan.params.turn_radius_m
        edges = list(site.edges())
        self.out_edge = next((e for e in edges if e.a == self.home and e.mode == FOLLOW_PATH),
                             None)
        self.in_edge = next((e for e in edges if e.b == self.home and e.mode == RETREAT), None)
        self._pockets = {}
        self._kept_memo = ((), None)  # 바로 앞 way()의 (away, 그 away를 뺀 빈칸 마스크)
        # 가장자리 다리(재연결 점 → 벽 선 → 재연결 점)와 다각형으로 보는 진열대
        self.edges = [list(pts) for pts in plan.edges]
        self.followed = coverage.plan_followed(plan)

    def keep_lines_off(self, spots, gap: float) -> None:
        """clean_private_goal_m: 줄마다 지점들에서 gap 안에 드는 부분을 뺀다. 격자 한 칸도 안 남으면 그대로 둔다."""
        for k, (a, b) in enumerate(self.lines):
            span = math.dist(a, b)
            if span <= 1e-6:
                continue
            u = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
            lo, hi = _longest_clear(a, u, span, [(q, gap) for q in spots])
            if self.grid.res <= hi - lo < span:
                self.lines[k] = tuple((a[0] + u[0] * s, a[1] + u[1] * s) for s in (lo, hi))

    def known_gap(self, c) -> float:
        """점 c에서 지도에 있는 가장 가까운 것(진열대 · 금지 구역 · 바깥 벽)까지의 거리."""
        x0, y0, x1, y1 = self.grid.box
        return min(c[0] - x0, x1 - c[0], c[1] - y0, y1 - c[1],
                   *(point_rect_distance(r, *c) for r in self.known))

    def beyond_scan(self, c) -> bool:
        """점 c가 지도에 있는 것마다 라이다가 어긋나 찍는 크기(SCAN_OFF)보다 밖에 있는가."""
        x0, y0, x1, y1 = self.grid.box
        if min(c[0] - x0, x1 - c[0], c[1] - y0, y1 - c[1]) <= SCAN_OFF["wall"]:
            return False
        for r in self.known:
            off = SCAN_OFF["shelf" if r in self.solids else "keepout"]
            west = SCAN_OFF["west"] if r in self.solids else off
            if r[0] - west <= c[0] <= r[2] + off and r[1] - off <= c[1] <= r[3] + off:
                return False
        return True

    # ---- 지금 자리에서 점까지 청소 격자 위 꺾은선: (보낼 점들, 검사할 점들) ----
    # away: (점, 거리) 목록. 그 점들에서 그 거리 넘게 떨어진 길만 찾고, 없으면 ValueError
    # straighten=False: A* 칸 길 그대로(다듬지 않음). 고른 뒤 straighten()으로 다듬는다
    def way(self, here, to, away=(), straighten: bool = True) -> tuple[list, list]:
        # 빈칸 안이어도 멈춤 오차로 reach 안에 서면 가장 가까운 빈칸 중심부터 검사한다
        cell = self.grid.cell(here)
        inside = (cell is not None and self.free[cell[1], cell[0]]
                  and self.cov.path_clear(self.grid, [here]))
        first = here if inside else self.grid.centre(self.cov._nearest(self.grid, self.free, here))
        away = tuple(away)
        pts = self.cov.transit(self.grid, self.free, first, to, self.radius, away, straighten,
                               self._kept(away) if away else None)
        return ([] if inside else [here]) + pts, pts

    def _kept(self, away: tuple):
        """self.free에서 away를 뺀 마스크(읽기 전용). 비킬 자리를 찾을 때는 후보마다 같은 away로 길을 찾으므로
        바로 앞 away 하나만 기억해 두고 같으면 다시 셈하지 않는다."""
        if away != self._kept_memo[0]:
            mask = self.cov._keep_away(self.grid, self.free, away)
            mask.flags.writeable = False
            self._kept_memo = (away, mask)
        return self._kept_memo[1]

    def straighten(self, sent, checked, away=(), until: float = math.inf,
                   clock=time.perf_counter) -> tuple[list, list]:
        """way(..., straighten=False)의 (보낼 점들, 검사할 점들)을 way()처럼 곧게 다듬는다.
        못 다듬거나 clock()이 until을 넘기면 받은 그대로."""
        pts = self.cov._shorten(self.grid, list(checked), self.radius, away, until, clock)
        return list(sent[:len(sent) - len(checked)]) + pts, pts

    # ---- away: (점, 거리) 목록. 그 점들에서 그 거리 넘게 떨어진 빈칸만 지나는 길. 없으면 None. 보내지 않고 겹침 검사에만 쓴다 ----
    def around(self, here, to, away) -> list | None:
        away = list(away)
        free = self.cov._keep_away(self.grid, self.free, away) if away else self.free
        goal = self.grid.cell(to)
        if goal is None or not free[goal[1], goal[0]]:
            return None
        start = self.grid.cell(here)
        if start is None or not free[start[1], start[0]]:
            start = self.cov._nearest(self.grid, free, here)
        try:
            cells = self.cov.astar(free, start, goal, self.grid.wide)
        except ValueError:
            return None
        return self.cov._straight(self.cov._dedup([here, *map(self.grid.centre, cells), to]))

    def clear(self, pts) -> bool:
        return self.cov.path_clear(self.grid, self.cov.rounded(pts, self.radius))

    def edge_clear(self, pts) -> bool:
        return self.cov.edge_clear(self.grid, pts, self.params, self.followed)

    def on_edge(self, here) -> bool:
        """원 검사 거리보다 EDGE_OFF_M 넘게 벽 · 진열대 쪽에 있다: 그 자리에서 돌거나 다시 잇지 않는다.
        기본 틈 3 cm면 벽에서 0.103 m 미만(가장자리 선 0.086 + 0.017). 틈을 넓히면 바깥 벽 문턱만 선과 같이 멀어진다."""
        if self.cov.segment_slack(self.grid, here, here) < -EDGE_OFF_M:
            return True
        if self.params.edge_shelves:  # 진열대 둘레도 따라가는 계획이면 모든 문턱을 옮긴다(v7 기본은 끔)
            return self.cov.segment_slack(self.grid, here, here) < -self.edge_off
        return self.cov._wall(self.grid.box, here) - self.grid.solid_reach < -self.edge_off

    # ---- 지금 자리에서 빈칸마다 청소 격자 위로 가는 거리(칸 단위) ----
    def steps(self, here):
        cell = self.grid.cell(here)
        if cell is None or not self.free[cell[1], cell[0]]:
            cell = self.cov._nearest(self.grid, self.free, here)
        return self.cov.distances(self.free, cell)

    # ---- 막다른 자리: 그 점에서 reach 안을 지나야만 출발점으로 나갈 수 있는 자리인가 ----
    def shut_in(self, here, pose, reach: float) -> bool:
        key = (pose, reach)
        if key not in self._pockets:
            self._pockets[key] = self.cov.pocket(self.grid, self.free, self.start, pose, reach)
        return self.cov.in_pocket(self.grid, self.free, self._pockets[key], pose, reach, here)

    def covered(self, segs) -> float:
        hit = self.cov.covered_by(self.grid, self.params, [list(seg) for seg in segs])
        return float((hit & self.free).sum() / self.free.sum())


def clean_jobs(site, robots, cleaners, edge_corner_radius_m: float = 0.0,
               private_goal_m: float = 0.0, edge_gap_m: float = 0.0,
               edge_end_in_m: float = 0.0) -> tuple[dict, CleanPlan | None]:
    """역할 설정을 확인하고 청소 로봇마다 바퀴 기록을 만든다."""
    cleaners = list(dict.fromkeys(cleaners))
    unknown = [name for name in cleaners if name not in robots]
    if unknown:
        raise ValueError(f"cleaners {unknown} are not in robots {list(robots)}")
    if not cleaners:
        return {}, None
    if len(cleaners) > 1:
        raise ValueError(f"one cleaner only, got {cleaners}")
    plan = CleanPlan(site, edge_corner_radius_m, edge_gap_m, edge_end_in_m)
    if plan.home not in site.parking:
        raise ValueError(f"the cleaner home {plan.home} is not a parking spot")
    if private_goal_m:
        plan.keep_lines_off([site.node_pose(n) for n in private_nodes(site)], private_goal_m)
    return {name: CleanJob(plan.home) for name in cleaners}, plan


# ---- 공유 구역이 아닌 지점: 청소 로봇이 쥘 수 없다. 만든 도크 앞 자리는 뺀다(_leg와 같음) ----
def private_nodes(site) -> tuple:
    made = getattr(site, "front_only", frozenset())
    return tuple(n for n, node in site.nodes.items() if n not in made
                 and (node.zone is None or site.zones[node.zone].kind != SHARED))


# ---- 선분과 선분 사이 거리 ----
def _segments_gap(a, b, c, d) -> float:
    if segments_cross(a, b, c, d):
        return 0.0
    return min(point_segment_distance(a, c, d), point_segment_distance(b, c, d),
               point_segment_distance(c, a, b), point_segment_distance(d, a, b))


def _path_gap(point, pts) -> float:
    if len(pts) == 1:
        return math.dist(point, pts[0])
    return min(point_segment_distance(point, a, b) for a, b in pairwise(pts))


# ---- 줄(a에서 u 쪽으로 span) 가운데 away의 (점, 거리) 밖에 있는 가장 긴 구간 [시작, 끝]. 없으면 (0, 0) ----
def _longest_clear(a, u, span: float, away) -> tuple:
    shut = []
    for q, gap in away:
        s = (q[0] - a[0]) * u[0] + (q[1] - a[1]) * u[1]
        side = abs((q[0] - a[0]) * u[1] - (q[1] - a[1]) * u[0])
        if side < gap:
            half = math.sqrt(gap * gap - side * side)
            shut.append((s - half, s + half))
    best, at = (0.0, 0.0), 0.0
    for lo, hi in [*sorted(shut), (span, span)]:
        lo = min(lo, span)
        if lo - at > best[1] - best[0]:
            best = (at, lo)
        at = max(at, hi)
    return best


# ---- 점을 선분에 내린 자리 ----
def _foot(q, a, b) -> tuple:
    dx, dy = b[0] - a[0], b[1] - a[1]
    span2 = dx * dx + dy * dy
    t = 0.0 if span2 <= 1e-12 else ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / span2
    t = min(max(t, 0.0), 1.0)
    return (a[0] + t * dx, a[1] + t * dy)


# ---- 쥔 base에서 지금 위치에 가장 가까운 첫 구간 위 점부터 limit만큼만 자른 꺾은선 ----
@dataclass(frozen=True)
class _Way:
    """보고받은 실제 경로를 edge 자리에 놓을 때 쓴다(점만 있다)."""
    points: tuple


def _ahead(here, edges, limit: float) -> list:
    if not edges:
        return []
    pts = []
    for edge in edges:
        for p in edge.points:
            if not pts or math.dist(pts[-1], p) > 1e-9:
                pts.append(tuple(p))
    if len(pts) < 2:
        return []
    # 가까운 점은 첫 구간 안에서만 찾는다(되돌아오는 길로 건너뛰지 않게)
    first = max(1, len(edges[0].points) - 1)
    i = min(range(min(first, len(pts) - 1)),
            key=lambda j: point_segment_distance(here, pts[j], pts[j + 1]))
    out, left = [_foot(here, pts[i], pts[i + 1])], limit
    for p in pts[i + 1:]:
        d = math.dist(out[-1], p)
        if d >= left:
            if d > 1e-9:
                t = left / d
                out.append((out[-1][0] + t * (p[0] - out[-1][0]),
                            out[-1][1] + t * (p[1] - out[-1][1])))
            break
        out.append(p)
        left -= d
    return out


class Cleaning(CleanAvoid, CleanHold, CleanPrewait):
    # ---- 역할 조회와 운반 로봇에 닫힌 집 자리 ----
    def role(self, robot) -> str:
        return CLEANER if robot in self._cleaners else TRANSPORT

    def _reserved(self, m) -> frozenset:
        return frozenset() if m.name in self._cleaners else self._homes

    def _join_role(self, m) -> None:
        if not self._cleaners:
            return
        m.sent_priority = self._priority(m)
        if m.name in self._cleaners:
            self._cleaners[m.name] = CleanJob(self._clean_plan.home)

    # ---- 한 걸음: 이어지는 goal을 보거나 다음 goal을 보낸다 ----
    def _clean_step(self, m) -> None:
        job, now = self._cleaners[m.name], self._clock()
        self._clean_reap(m, job)
        if job.stage != BACK:
            self._clean_home_meet_reset(job)
        if job.goal_id is not None:
            if job.arrival_by is not None:
                self._clean_arrival(m, job, now)
            else:
                self._clean_watch_meeting(m, job, now)
            return
        if self._clean_routed(m.name):
            # clean_home_meet: 집으로 가는 경로 다리도 만남 검사를 한다(지금은 여기서 돌아가 검사가 돌지 않는다)
            if self._home_meets(job) and self._clean_home_meet(m, job):
                return
            # 경로 다리(clean_route_legs): 운반 로봇처럼 order를 늘린다. 결과는 운반 쪽이 받는다
            if m.result_lost_at is None and m.goal.mode == ORDER:
                self._extend_order(m)
            return
        if m.goal is not None or now < m.retry_at:
            return
        if self.params.clean_route_legs and now < m.avoid.yield_until:
            return  # 경로 다리를 거두고 비켜 선 동안은 다시 보내지 않는다
        if self._clean_edge_off(m, job, now):
            return
        if self._clean_watch_meeting(m, job, now):
            return
        if job.stage == HOME:
            if job.refuge:
                # 피난 뒤: 잠시 쉬고 바퀴를 새로 시작하지 않고 남은 줄로 나간다
                if now < job.home_until:
                    return
                job.refuge = False
                job.stage = OUT if self._clean_plan.out_edge is not None else LINES
                m.phase = CLEANING
            elif not self._clean_start_lap(m, job, now):
                return
        leg = self._clean_next(m, job, now)
        if leg is not None:
            job.stuck_since, job.stuck_noted = None, False
            if not self._avoid_before_line(m, job, leg):
                self._clean_send(m, job, leg)
        elif self._clean_routed(m.name):
            job.stuck_since, job.stuck_noted = None, False
        else:
            # 집으로 가는 다리가 계속 안 나가면 피난(homing)이 아니어도 알린다
            if job.homing or job.stage in (BACK, BAY_IN):
                self._clean_note_stuck(m, job, now)
            self._clean_idle_meeting(m, job)

    # ---- 결과 없이 거둔 goal(멈춤, STOP, 통신 복구) 정리: 도착 대기도 함께 끝낸다 ----
    def _clean_reap(self, m, job) -> None:
        if job.goal_id is None or (m.goal is not None and m.goal.id == job.goal_id):
            return
        if job.leg is not None and job.leg.target == TUCK:
            self._tuck_drop(job)
        job.goal_id, job.arrival_by = None, None
        job.blocked_since = job.blocked_at = None
        self._clean_release(m, job, ended=True)

    def _clean_on_stop(self) -> None:
        for name, job in self._cleaners.items():
            self._clean_reap(self._robots[name], job)

    def _clean_waits_arrival(self, m) -> bool:
        job = self._cleaners.get(m.name)
        return job is not None and job.arrival_by is not None

    # ---- 바퀴 시작: 집 자리에서 나가거나 격자 위에서 바로 줄로 ----
    def _clean_laps_done(self, job) -> bool:
        """clean_max_laps 바퀴를 마쳤다(0이면 끝없음)."""
        limit = self.params.clean_max_laps
        return limit > 0 and job.lap >= limit

    def _clean_placed(self, m, job) -> bool:
        """집 자리나 청소 격자 위에 있다. 아니면 CLEAN_NOT_HOME을 한 번 알리고 False."""
        plan = self._clean_plan
        at_home = self._gap(m, job.home) <= self.params.arrival_tolerance_m
        cell = plan.grid.cell((m.x, m.y))
        on_grid = cell is not None and plan.free[cell[1], cell[0]]
        if not (at_home or on_grid):
            if not job.not_home_warned:
                job.not_home_warned = True
                self._event("WARN", "CLEAN_NOT_HOME", f"at ({m.x:.2f}, {m.y:.2f}), neither at "
                            f"{job.home} nor on the clean grid, waits", m.name)
            return False
        return True

    def _clean_start_lap(self, m, job, now: float) -> bool:
        plan = self._clean_plan
        if self.params.clean_wait_run_mode and not self._run_mode_seen:
            return False
        if self.params.clean_wait_first_order and not self._work_seen:
            if not self._clean_placed(m, job):
                return False
            if not job.work_wait_noted:
                job.work_wait_noted = True
                self._event("INFO", "CLEAN_WAIT_ORDER", f"waits at {job.home} for the first order",
                            m.name)
            return False
        if (self.params.clean_wait_first_order
                and 0.0 <= now - self._work_seen_at < self.params.clean_order_delay_s):
            return False
        if self._clean_laps_done(job):
            if not job.laps_end_noted:
                job.laps_end_noted = True
                self._event("INFO", "CLEAN_LAPS_END", f"{job.lap} laps done, stays at {job.home}", m.name)
            return False
        if not self._clean_placed(m, job):
            return False
        at_home = self._gap(m, job.home) <= self.params.arrival_tolerance_m
        job.lap += 1
        job.lap_since = now
        # 지난 바퀴에 우회로 못 쓴 구간은 짧은 줄로 뒤에 붙인다
        job.segs, job.gaps = [*plan.lines, *job.gaps], []
        job.queue = list(range(len(job.segs)))
        job.waiting, job.deferrals, job.done, job.skipped = [], {}, [], []
        job.detour = None
        job.retry_at = 0.0
        job.wait_line = job.wait_since = None
        self._edge_reset(job)
        self._avoid_reset(job)
        job.trimmed = set()
        job.stage = OUT if at_home and plan.out_edge is not None else LINES
        m.phase = CLEANING
        self._event("INFO", "CLEAN_LAP_START", f"lap {job.lap}, {len(job.segs)} lines "
                    f"({len(job.segs) - len(plan.lines)} gaps)", m.name)
        return True

    # ---- 단계별 다음 goal ----
    def _clean_next(self, m, job, now: float):
        if job.stage == OUT:
            return self._clean_ready(m, self._out_leg(m))
        if job.stage == LINES:
            # 결과 없이 끝난 줄·우회(유실, 못 보냄, 거절, heartbeat 끊김, STOP)는 진행점부터 맨 앞에 다시 둔다
            self._clean_requeue(m, job)
            leg = self._clean_line(m, job, now)
            if leg is not None or job.stage not in (BACK, EDGE):
                return leg
        if job.stage == EDGE:
            self._clean_requeue(m, job)
            leg = self._clean_edge(m, job, now)
            if leg is not None or job.stage == EDGE:
                return leg
            # 가장자리를 끝내면 포기한 줄로 다음 바퀴를 잇거나 집으로
            leg = self._clean_line(m, job, now)
            if leg is not None or job.stage != BACK:
                return leg
        if job.stage == BACK and self.params.clean_route_legs:
            self._clean_route(m, job)
            if job.stage == BACK:
                return None
        elif job.stage == BACK:
            leaving = job.escape_from if job.homing else ""
            return self._clean_ready(m, self._back_leg(m, job, leaving), leaving)
        if job.stage == BAY_IN:
            return self._clean_ready(m, self._bay_leg(m))
        return None

    def _clean_line(self, m, job, now: float):
        while True:
            self._avoid_cut(m, job)
            if not job.queue:
                if not job.waiting:
                    if self._edge_due(job):
                        job.stage = EDGE
                        return None
                    # clean_avoid: 건너뛴 구간을 바퀴 끝에 한 번 다시 보낸다
                    if self._avoid_retry_start(m, job):
                        continue
                    # 못 한 줄이나 빈틈이 남았으면 집에 가지 않고 그것부터 다음 바퀴를 돈다.
                    # 한 tick에 한 번만 넘긴다(모든 줄이 바로 포기되면 집으로). 바퀴 수를 마쳤으면 집으로
                    if ((job.skipped or job.gaps) and not job.homing and job.lap_since < now
                            and not self._clean_laps_done(job)):
                        self._clean_carry_lap(m, job, now)
                        continue
                    job.stage = BACK
                    return None
                if now < job.retry_at:
                    return None
                job.queue, job.waiting = sorted(job.waiting), []
            k = job.queue[0]
            if job.wait_line == k and now < job.wait_check_at:
                return None
            if self._rejoin_retry(m, job, k):
                continue
            leg = self._line_leg(m, job, k)
            transit = self._avoid_transit(m, job, k, leg)
            if transit is not None:
                if self._avoid_transit_refused(m, job, transit[1]):
                    continue
                leg = transit[0]
            if leg is None:
                why = "the joined path is not clear after rounding"
            elif self._clean_off_floor(leg):
                why = self._clean_conflict(m, leg)
            else:
                # 이동만 Nav2 goal로 보내도 이어서 닦을 줄의 겹침을 함께 본다
                why = self._clean_conflict(m, transit[2]) if transit is not None else ""
                if not why:
                    leg, why = self._clean_admit(m, leg)
                parked = self._parked_blocker(why) if why else ""
                if parked and self._clean_trim(m, job, k, parked):
                    continue
                if parked:
                    # 주차한 운반 로봇은 다음 주문 전에는 비키지 않는다: 이 바퀴에서 바로 넘긴다
                    job.queue.pop(0)
                    job.wait_line = job.wait_since = None
                    self._clean_skip(m, job, k, f"{why} ({parked} is parked)")
                    continue
                if why and self._clean_hold_long(m, leg, why, now):
                    if self._clean_hold_trim(m, job, k, why):
                        continue
                    ahead = self._clean_free_line(m, job, k, why)
                    if ahead is not None:
                        return ahead
                if why:
                    ahead = self._clean_ahead(m, job, k, why)
                    if ahead is not None:
                        return ahead
                # 운반 로봇과 겹치면 다른 줄로 건너뛰지 않고 이 줄 앞에서 기다린다
                if why and self._clean_wait(m, job, k, why, now):
                    return None
            job.queue.pop(0)
            job.wait_line = job.wait_since = None
            if not why:
                if transit is not None:
                    self._avoid_transit_go(m, job, transit[1])
                return leg
            self._clean_defer(m, job, k, why)

    # ---- 줄 앞 기다림의 두 스위치(12-14): 멀리 있는 주인, 주차한 운반 로봇 ----
    def _clean_ahead(self, m, job, k: int, why: str):
        """clean_wait_near_m: 줄 k를 막은 지점의 주인이 그 지점에서 멀면 뒤의 빈 줄 하나를 먼저 보낸다.
        k는 맨 앞에 그대로 둔다. 보낼 줄이 없으면 None(전처럼 k 앞에서 기다린다). 가장자리 다리는 보지 않는다."""
        near = self.params.clean_wait_near_m
        hit = _HELD.match(why)
        if near <= 0 or hit is None:
            return None
        node, holder = hit.group("node"), hit.group("robot")
        other = self._robots.get(holder)
        if other is None or holder in self._cleaners or node not in self.site.nodes:
            return None
        gap = math.dist((other.x, other.y), self.site.node_pose(node))
        if gap <= near:
            return None
        return self._clean_free_line(m, job, k, f"{why}, {holder} {gap:.2f} m from {node}")

    def _clean_free_line(self, m, job, k: int, note: str):
        """줄 k 뒤의 빈 줄 하나를 먼저 보낼 다리. 없으면 None."""
        if self.params.clean_rejoin_check and job.avoid_cut_due:
            return None  # 새로 기억한 구간은 다음 차례에 _avoid_cut이 큐에 반영한 뒤 고른다
        for j in job.queue[1:]:
            if self._rejoin_retry(m, job, j):
                return None  # 새로 기억한 구간은 다음 차례에 _avoid_cut이 큐에 반영한 뒤 고른다
            leg = self._line_leg(m, job, j)
            if leg is None or self._clean_off_floor(leg):
                continue
            if self._kept_hits(job, job.segs[j]) and self._avoid_transit(m, job, j, leg) is not None:
                continue  # 기억한 물체를 돌아가야 하는 줄은 여기서 보내지 않는다
            leg, bad = self._clean_admit(m, leg)
            if bad:
                continue
            job.queue.remove(j)
            job.wait_line = job.wait_since = None
            self._event("INFO", "CLEAN_LINE_AHEAD", f"line {j} before line {k}: {note}", m.name)
            return leg
        return None

    def _parked_blocker(self, why: str) -> str:
        """clean_skip_parked: 줄을 막은 운반 로봇이 주문 없이 주차해 있으면 그 이름, 아니면 ""."""
        if not self.params.clean_skip_parked:
            return ""
        hit = _HELD.match(why) or _NEAR.match(why)
        name = hit.group("robot") if hit else ""
        other = self._robots.get(name)
        return name if other is not None and self._idle_parked(other) else ""

    def _idle_parked(self, other) -> bool:
        """주차해 서 있는 운반 로봇: PARKED 단계, 주차 칸 위(arrival_tolerance_m 안), 경로 · goal · 배차 · 호출 없음.
        고장 중인 로봇은 복구로 움직일 수 있어 주차로 보지 않는다."""
        if other.name in self._cleaners or not other.live:
            return False
        if (other.phase != PARKED or other.route is not None or other.goal is not None
                or other.dispatch is not None or other.called or other.node not in self.site.parking):
            return False
        gap = math.dist((other.x, other.y), self.site.node_pose(other.node))
        return gap <= self.params.arrival_tolerance_m

    def _clean_trim(self, m, job, k: int, name: str) -> bool:
        """clean_trim_parked: 줄 k에서 주차한 운반 로봇에 걸리는 부분만 빈틈으로 남기고 나머지를 줄로 삼는다.
        한 바퀴에 줄마다 한 번. 남는 부분이 청소 폭보다 짧거나 그래도 주차 로봇에 걸리면 그대로 두고 False."""
        if not self.params.clean_trim_parked or k in job.trimmed:
            return False
        return self._trim_line(m, job, k, self._parked_away(), f"{name} is parked",
                               lambda leg: bool(self._parked_blocker(self._clean_conflict(m, leg))))

    def _trim_line(self, m, job, k: int, away: list, why: str, bad) -> bool:
        """away의 점들에서 떨어진 가장 긴 부분만 줄로 남긴다. 너무 짧거나 남은 줄의 다리가 bad면 그대로 두고 False."""
        seg = job.segs[k]
        a, u, span = self._axis(seg)
        lo, hi = _longest_clear(a, u, span, away)
        if hi - lo < self._clean_plan.params.clean_width_m:
            return False
        job.segs[k] = (self._avoid_point(seg, lo), self._avoid_point(seg, hi))
        job.trimmed.add(k)
        leg = self._line_leg(m, job, k)
        transit = self._avoid_transit(m, job, k, leg)
        tries = [leg] if transit is None else [transit[0], transit[2]]
        if leg is None or any(bad(x) for x in tries):
            job.segs[k] = seg
            job.trimmed.discard(k)
            return False
        for s0, s1 in ((0.0, lo), (hi, span)):
            if s1 - s0 >= self._clean_plan.grid.res:
                self._trim_note(m, job, k, self._avoid_point(seg, s0), self._avoid_point(seg, s1), why)
        return True

    def _trim_note(self, m, job, k: int, p0, p1, why: str) -> None:
        """뺀 부분을 다음 바퀴의 빈틈으로 남긴다. 지난 바퀴에서 넘어온 빈틈 줄이 이미 덮는 부분이면 또 남기지 않는다."""
        if k in job.avoid_retry:
            self._avoid_note(m, job, k, p0, p1, why)
            return
        kept = [job.segs[i] for i in range(len(self._clean_plan.lines), len(job.segs)) if i != k]
        if not any(max(point_segment_distance(p, *g) for p in (p0, p1)) <= 1e-3
                   for g in [*kept, *job.gaps]):
            job.gaps.append((p0, p1))
        self._event("INFO", "CLEAN_GAP", f"line {k} ({p0[0]:.3f}, {p0[1]:.3f})-({p1[0]:.3f}, "
                    f"{p1[1]:.3f}), {math.dist(p0, p1):.2f} m left for the next lap: {why}",
                    m.name)

    def _parked_away(self) -> list:
        """주차해 서 있는 운반 로봇들에서 띄울 (점, 거리)."""
        return [q for o in self._robots.values() if o.placed and self._idle_parked(o)
                for q in self._avoid_parked(o)]

    def _clean_skip(self, m, job, k: int, why: str) -> None:
        """줄 k를 미루지 않고 이 바퀴에서 바로 넘긴다. 못 한 줄은 미루기 상한을 넘긴 줄과 같이 다룬다."""
        job.skipped.append(k)
        self._event("WARN", "CLEAN_LINE_SKIPPED", f"line {k} gives up this lap at once: {why}", m.name)
        self._avoid_retry_refused(m, job, k, why)

    def _clean_off_floor(self, leg) -> bool:
        """다리가 공유 구역이 아닌 지점을 지난다(R1): 기다려도 풀리지 않는다."""
        site = self.site
        return any(site.nodes[n].zone is None or site.zones[site.nodes[n].zone].kind != SHARED
                   for n in leg.nodes)

    def _clean_wait(self, m, job, k, why: str, now: float, what: str = "") -> bool:
        """다음 줄 k를 clean_wait_max_s까지 기다린다. 기다리면 True, 다 기다렸으면 False."""
        if job.wait_line != k or job.wait_since is None:
            job.wait_line, job.wait_since = k, now
            self._event("INFO", "CLEAN_LINE_WAIT", f"{what or f'line {k}'}: {why}", m.name)
        if now - job.wait_since >= self.params.clean_wait_max_s:
            return False
        job.wait_check_at = now + self.params.clean_wait_check_s
        return True

    def _clean_carry_lap(self, m, job, now: float) -> None:
        """포기한 줄이 남은 바퀴를 끝내고, 집에 가지 않고 그 줄을 맨 앞에 둔 다음 바퀴를 시작한다."""
        plan = self._clean_plan
        self._clean_lap_report(m, job, "continues from the skipped lines without going home")
        count = len(plan.lines)
        # 기억한 구간에서 잘린 뒷부분은 원래 계획 줄로 본다. 빈틈 줄의 뒷부분은 그 부분만 넘긴다
        origin = {k: job.avoid_piece.get(k, k) for k in job.skipped}
        left = sorted({k for k in origin.values() if k < count})
        # 포기한 빈틈 줄은 다음 바퀴의 빈틈으로 넘긴다
        gaps = [job.segs[k] for k in sorted(origin) if origin[k] >= count] + job.gaps
        job.lap += 1
        job.lap_since = now
        job.segs, job.gaps = [*plan.lines, *gaps], []
        first = left + list(range(count, len(job.segs)))
        job.queue = first + [k for k in range(len(job.segs)) if k not in first]
        job.waiting, job.deferrals, job.done, job.skipped = [], {}, [], []
        job.detour = None
        job.retry_at = 0.0
        job.wait_line = job.wait_since = None
        self._edge_reset(job)
        self._avoid_reset(job)
        job.trimmed = set()
        self._event("INFO", "CLEAN_LAP_START", f"lap {job.lap}, {len(job.segs)} lines "
                    f"({len(job.segs) - count} gaps), first {first}", m.name)

    # ---- 가장자리 한 바퀴(계획 6-1): 줄을 다 쓴 뒤 벽을 따라가는 다리. 줄과 같은 겹침·기다림·미루기 ----
    def _edge_reset(self, job) -> None:
        job.edge_queue = list(range(len(self._clean_plan.edges)))
        job.edge_waiting, job.edge_deferrals, job.edge_done, job.edge_skipped = [], {}, [], []

    def _edge_due(self, job) -> bool:
        every = self.params.clean_edge_every
        return (every > 0 and bool(self._clean_plan.edges) and job.edge_lap != job.lap
                and job.lap % every == 0)

    def _clean_edge(self, m, job, now: float):
        while True:
            if not job.edge_queue:
                if not job.edge_waiting:
                    job.edge_lap, job.stage = job.lap, LINES
                    self._event("INFO", "CLEAN_EDGE_DONE", f"lap {job.lap}: {len(job.edge_done)}/"
                                f"{len(self._clean_plan.edges)} edge legs, skipped "
                                f"{sorted(job.edge_skipped)}", m.name)
                    return None
                if now < job.retry_at:
                    return None
                job.edge_queue, job.edge_waiting = sorted(job.edge_waiting), []
            k = job.edge_queue[0]
            key = (EDGE, k)
            if job.wait_line == key and now < job.wait_check_at:
                return None
            leg = self._edge_leg(m, k)
            if leg is None:
                why = "the joined edge path does not pass the sweep"
            elif self._clean_off_floor(leg):
                why = self._clean_conflict(m, leg)
            else:
                leg, why = self._clean_admit(m, leg)
                if why and self._clean_wait(m, job, key, why, now, f"edge {k}"):
                    return None
            job.edge_queue.pop(0)
            job.wait_line = job.wait_since = None
            if not why:
                return leg
            self._edge_defer(m, job, k, why)

    def _edge_leg(self, m, k: int):
        """지금 자리에서 다리 k의 재연결 점까지 청소 격자 위로, 이어서 가장자리 다리."""
        plan = self._clean_plan
        pts = plan.edges[k]
        try:
            sent, checked = plan.way((m.x, m.y), pts[0])
        except ValueError:
            return None
        if not plan.clear(checked) or not plan.edge_clear([*checked, *pts[1:]]):
            return None
        return self._leg(EDGE, f"clean_edge_{k}", [*sent, *pts[1:]], None, k)

    def _edge_defer(self, m, job, k: int, why: str, limit: int | None = None) -> None:
        """limit: 이 바퀴에서 미룰 수(None이면 clean_defer_limit)."""
        limit = self.params.clean_defer_limit if limit is None else limit
        count = job.edge_deferrals.get(k, 0) + 1
        job.edge_deferrals[k] = count
        job.retry_at = self._clock() + self.params.clean_retry_s
        if count > limit:
            job.edge_skipped.append(k)
            self._event("WARN", "CLEAN_LINE_SKIPPED", f"edge {k} gives up this lap after "
                        f"{count - 1} deferrals: {why}", m.name)
            return
        job.edge_waiting.append(k)
        self._event("INFO", "CLEAN_LINE_DEFERRED", f"edge {k} ({count}): {why}", m.name)

    def _clean_edge_off(self, m, job, now: float, why: str = "") -> bool:
        """받은 가장자리 다리 선 위(EDGE_TRAIL_NEAR_M 안, 벽 문턱 안)에 서 있으면 지나온 선을 따라 다리 시작(재연결 점)까지
        후진을 보낸다(계획 6-1). 보냈거나 보내지 못해 서 있으면 True. 그 다리 위가 아니면 False."""
        trail = job.edge_trail
        here = (m.x, m.y)
        if trail is None:
            return False
        if not self._clean_plan.on_edge(here) or _path_gap(here, trail) > EDGE_TRAIL_NEAR_M:
            job.edge_trail = None
            return False
        if job.goal_id is not None:
            self._clean_cancel(m, job)
        self._clean_requeue(m, job)
        i = min(range(len(trail) - 1), key=lambda j: point_segment_distance(here, trail[j],
                                                                            trail[j + 1]))
        leg = self._leg(EDGE_BACK, "clean_edge_back", [here, *trail[i::-1]], None)
        refusal = (None if self._clean_plan.edge_clear(leg.points)
                   else "the way back does not pass the sweep") or self._clean_take(m, leg)
        if refusal:
            m.retry_at = now + self.params.clean_retry_s
            job.stuck_count += 1
            self._event("WARN", "CLEAN_STUCK", f"cannot back off the edge: {refusal}, stands "
                        f"still ({job.stuck_count} times)", m.name)
            return True
        self._event("INFO", "CLEAN_YIELD" if why else "CLEAN_EDGE_BACK",
                    f"backs off the edge to ({trail[0][0]:.3f}, {trail[0][1]:.3f}){why}", m.name)
        self._clean_send(m, job, leg)
        return True

    def _edge_note(self, job) -> str:
        if not self._clean_plan.edges or job.edge_lap != job.lap:
            return ""
        return f", edge {len(job.edge_done)}/{len(self._clean_plan.edges)}"

    def _clean_ready(self, m, leg, leaving: str = ""):
        leg, why = self._clean_admit(m, leg, leaving)
        return None if why else leg

    # ---- 다리 만들기 ----
    def _line_leg(self, m, job, k: int):
        plan = self._clean_plan
        a, b = job.segs[k]
        if job.tuck_line == k and self._tucked(m, job):
            # 붙어 선 자리에서는 줄 앞쪽 복귀점으로 비스듬히 돌아간다
            here = (m.x, m.y)
            if (tuck.clear(plan.solids, plan.grid.box, [here, a], plan.params.robot_radius_m)
                    and (math.dist(a, b) <= 1e-6 or plan.clear([a, b]))):
                return self._leg(LINE, f"clean_line_{k}", [here, a, b], None, k)
        ways = [()]
        if k in job.trimmed:
            # 끝을 뺀 줄은 가는 길도 그 로봇을 피해 본다. 그런 길이 없으면 전처럼 간다
            ways.insert(0, self._parked_away() + self._hold_away())
        for away in ways:
            try:
                sent, checked = plan.way((m.x, m.y), a, away)
            except ValueError:
                if not away:
                    raise
                continue
            if plan.clear([*checked, b]):
                return self._leg(LINE, f"clean_line_{k}", [*sent, b], None, k)
        return None

    def _out_leg(self, m):
        plan = self._clean_plan
        pts = [(m.x, m.y), *plan.out_edge.points[1:], plan.start]
        return self._leg(OUT, "clean_start", pts, None)

    def _back_leg(self, m, job, leaving: str = ""):
        plan, site = self._clean_plan, self.site
        # 돌아오는 길이 막혔으면 출발점까지 Nav2 goal로 돌아간다
        if job.back_nav and math.dist((m.x, m.y), plan.start) > self.params.arrival_tolerance_m:
            end = site.node_pose(plan.in_edge.a) if plan.in_edge else site.node_pose(plan.home)
            return self._leg(BACK_NAV, "clean_start", [(m.x, m.y), plan.start],
                             heading(plan.start, end) if plan.start != end else 0.0)
        if plan.in_edge is None:
            return self._home_leg(m, site.node_pose(plan.home), [], plan.home, leaving)
        entry = plan.in_edge.a
        return self._home_leg(m, plan.start, [site.node_pose(entry)], entry, leaving)

    # ---- 집으로 가는 다리: 남이 쥔 지점이 길을 막으면 그런 지점들을 돌아가는 길로 바꾼다 ----
    def _home_leg(self, m, to, tail, target, leaving: str):
        plan, here, yaw = self._clean_plan, (m.x, m.y), self.site.nodes[target].yaw
        if self._docks_home(self._cleaners[m.name]) and target == plan.in_edge.a:
            yaw = self.site.fronts[plan.home].yaw  # 집 앞 자리에서 마커를 보고 선다
        leg = self._leg(BACK, target, [*plan.way(here, to)[0], *tail], yaw)
        if not any(self._held_against(m, node, leg.points, leaving) for node in leg.nodes):
            return leg
        gap = self.params.clean_reach_m + self.params.clean_yield_margin_m
        away = []
        for node in self.site.nodes:
            pose = self.site.node_pose(node)
            # 서 있는 자리나 끝 구간 옆 지점은 돌아갈 수 없다
            if (self._held_against(m, node, leg.points, "") and math.dist(pose, here) > gap
                    and _path_gap(pose, [to, *tail]) > gap):
                away.append((pose, gap))
        try:
            sent, _ = plan.way(here, to, away)
        except ValueError:
            return leg
        return self._leg(BACK, target, [*sent, *tail], yaw)

    def _docks_home(self, job) -> bool:
        """집 칸에 마커 도킹으로 들어가나: 스위치 · dock_front가 켜졌고 집 앞 자리가 후진 다리 시작점이며,
        이번 바퀴에 도킹이 HOME_DOCK_TRIES번 실패하지 않았을 때."""
        plan = self._clean_plan
        if not (self.params.clean_home_dock and self.params.dock_front) or plan.in_edge is None:
            return False
        front = self.site.fronts.get(plan.home)
        return (front is not None and front.node == plan.in_edge.a
                and job.home_dock_fails < HOME_DOCK_TRIES)

    def _home_turn(self, m, job) -> bool:
        """경로 다리 집 칸 도킹 전: 입구에서 HOME_FRONT_M 넘게 떨어졌거나 마커 쪽과 FRONT_FACING_RAD 넘게
        틀어졌으면 True. 바로 서기 goal이 성공하면 그 도킹에는 다시 보내지 않는다(성공한 뒤에도 틀어지면 그대로 Dock)."""
        from .goals import FRONT_FACING_RAD  # goals가 base를 거쳐 이 모듈을 가져오므로 여기서

        if not self._docks_home(job) or job.home_turned:
            return False
        front = self.site.fronts[self._clean_plan.home]
        off = abs(math.remainder(m.yaw - front.yaw, math.tau)) > FRONT_FACING_RAD
        return off or self._gap(m, front.node) > HOME_FRONT_M

    def _bay_leg(self, m):
        edge = self._clean_plan.in_edge
        return self._leg(BAY_IN, edge.b, [(m.x, m.y), *edge.points[1:]], None)

    # ---- 경로 다리(clean_route_legs): 집 칸 입구까지 운반 로봇처럼 노드 길을 쥐고 Nav2 goal로 ----
    def _clean_routed(self, robot) -> bool:
        """청소 로봇이 경로 다리 goal(운반 로봇과 같은 MOVE · RETREAT)을 달린다."""
        m = self._robots.get(robot)
        return (self.params.clean_route_legs and robot in self._cleaners and m is not None
                and m.goal is not None and m.goal.kind != CLEAN)

    def _clean_route(self, m, job) -> bool:
        """서 있는 청소 로봇: 입구에 닿았으면 집 칸 들어가기로 넘기고, 아니면 길을 새로 짜서
        다음 구간을 쥐고 보낸다. 남이 쥐어 못 쥐면 기다린다(ZONE_WAIT). 보냈으면 True."""
        plan = self._clean_plan
        entry = plan.in_edge.a if plan.in_edge is not None else plan.home
        self._drop_route(m)
        # 지난 길에서 쥔 노드와 구역은 놓는다(몸이 둘레에 든 것, 막다른 자리, 바닥 구역은 남는다)
        self._clean_release(m, job, ended=True)
        at_entry = self._gap(m, entry) <= self.params.arrival_tolerance_m
        turning = at_entry and self._home_turn(m, job)
        if turning and job.home_turns >= HOME_TURN_TRIES:
            # 바로 서기가 성공하지 못했다: 틀어진 채 Dock을 부르지 않고 집 칸 도킹 실패로 센다
            self._home_dock_failed(m, job, f"did not face the home marker after {job.home_turns} tries")
            return False
        if turning:
            # 입구 둘레에 섰지만 바로 서지 않았거나 마커 쪽을 보지 않는다: 한 번 입구에 바로 서게 보낸다
            edges = [free_edge(self.site, m.x, m.y, entry)]
        elif at_entry:
            self._stop_wanting(m)
            job.back_nav = False
            self._clean_leg_done(m, job, Leg(BACK, entry, ((m.x, m.y),), ()))
            return False
        else:
            edges = self._way(m, entry)
            if not edges:
                return False
        # 집 칸 마커 도킹이면 입구(앞 자리)에서 마커 쪽을 보고 선다(운반 로봇 주차와 같다)
        route = Route(entry, edges, face=plan.home if self._docks_home(job) else "")
        want = self._take(m, route)
        if want is not None:
            self._wants[m.name] = want
            self._note_wait(m, want)
            return False
        m.route = route
        self._send(m)
        if turning and m.goal is not None:
            # 보냈을 때만 센다(쥐지 못해 기다리면 다음 단계에서 다시 시도). 바로 섰는지는 결과가 정한다
            job.home_turn_goal, job.home_turns = m.goal.id, job.home_turns + 1
        return m.goal is not None

    def _clean_turn_result(self, robot, goal_id, success) -> None:
        """경로 다리 바로 서기 goal의 결과: 성공했을 때만 바로 섰다고 본다. 실패하면 다음 단계에서 다시 바로 선다."""
        job, m = self._cleaners.get(robot), self._robots.get(robot)
        if job is None or job.home_turn_goal is None or job.home_turn_goal != goal_id:
            return
        # 지금 달리는 goal의 결과만 믿는다(비키기 등으로 거둔 goal의 늦은 결과는 버린다)
        live = m is not None and m.goal is not None and m.goal.id == goal_id
        job.home_turn_goal, job.home_turned = None, bool(success) and live

    def _clean_zones_left(self, m) -> None:
        """경로 다리가 쥔 구역을 운반 로봇과 같은 기준으로 놓는다. 바닥 구역은 남긴다."""
        if m.result_lost_at is None and self._may_release(m):
            self._release_zones(m, {self._clean_plan.floor})

    def _leg(self, kind, target, pts, end_yaw, line=-1) -> Leg:
        out = [tuple(pts[0])]
        for p in pts[1:]:
            if math.dist(out[-1], p) > 1e-6:
                out.append(tuple(p))
        reach = self.params.clean_reach_m
        # 만든 도크 앞 자리(W_F 등)는 뺀다: 공유 지점(Q1 등)으로만 들어가고, 거기 선 로봇은 옆 로봇 검사가 본다 (S7-2)
        made = getattr(self.site, "front_only", frozenset())
        nodes = tuple(name for name in self.site.nodes if name not in made
                      and _path_gap(self.site.node_pose(name), out) <= reach)
        if self.params.clean_private_leave:
            # 쥘 수 없는 지점에서 멀어지는 다리는 그 지점 때문에 거절하지 않는다
            private = private_nodes(self.site)
            nodes = tuple(n for n in nodes if n not in private or self._nears(n, out))
        return Leg(kind, target, tuple(out), nodes, end_yaw, line)

    # ---- 겹침 검사와 쥐기: 볼 대상이 아닌 남의 지점은 다리에서 빼고 쥐지 않는다 ----
    def _clean_admit(self, m, leg, leaving: str = "") -> tuple:
        # 넓은 곳 줄(clean_share): 쥐는 지점은 앞 띠 둘레만. 다리 전체의 구역 종류는 _clean_off_floor가 먼저 본다
        ahead = None if leaving else self._share_ahead(leg)
        if ahead is not None:
            leg = replace(leg, nodes=self._share_nodes(ahead, leg))
        why = self._clean_conflict(m, leg, leaving, ahead)
        if why:
            return leg, why
        if self._no_prewait(leg):
            leg = replace(leg, nodes=self._prewait_nodes(m, leg))
        elif self.params.clean_hold_check != ALL or leaving:
            held = self.grants.node_holder
            leg = replace(leg, nodes=tuple(n for n in leg.nodes if held(n) in ("", m.name)))
        elif self.params.clean_no_prewait:
            leg = replace(leg, nodes=tuple(n for n in leg.nodes if not self._left_behind(n)))
        return leg, self._clean_take(m, leg)

    # ---- 겹침 검사: 막힌 구역, 남이 쥔 지점, 남의 자리와 base ----
    def _clean_conflict(self, m, leg, leaving: str = "", ahead=None) -> str:
        """leaving: 집으로 피하는 다리가 비켜 주는 운반 로봇. 그 로봇이 청소 로봇이 쥔 지점을
        기다리는 것은 막지 않는다(떠나면 놓는다). 띠와 그 로봇의 base는 다리가 가로지르거나 곧
        벗어나지 않거나 벗어난 뒤 다시 닿으면 막는다. 남이 쥔 지점은 다리가 다가갈 때만 막는다.
        ahead: 넓은 곳 줄(clean_share)의 앞 띠. 가는 곳이 있는 로봇의 자리 · base · 띠는 앞 띠에서만 본다.
        선 로봇은 다리 전체에서 본다(고정 다리는 충돌 검사가 꺼져 있다)."""
        site, grants, reach = self.site, self.grants, self.params.clean_conflict_reach_m
        near = share_reach(self.params) if ahead is not None else reach
        free = self._no_prewait(leg)  # 홀에서는 미리 서지 않는다: 운반 로봇이 설 자리만 비워 둔다
        for node in leg.nodes:
            zone = site.nodes[node].zone
            if zone is None or site.zones[zone].kind != SHARED:
                return f"{node} is in {zone}, not a shared zone"
            if (self._held_against(m, node, leg.points, leaving)
                    and not (free and not self._will_stand(node, grants.node_holder(node)))):
                return f"{node} is held by {grants.node_holder(node)}"
        front = self._front_held(m, leg) if free else ""
        if front:
            return front
        for other in self._robots.values():
            if other is m or not other.placed or other.health.fault == OUT_OF_SERVICE:
                continue
            if ahead is not None and other.goal is not None:
                if share_gap((other.x, other.y), ahead) <= near:
                    return f"{other.name} is in its band ahead"
            elif self._stands_near(other, leg.points, reach):
                return f"{other.name} stands near"
            way = self._dock_way(other) if self.params.clean_close_skip_dock else None
            if way is not None and len(way) > 1 and (
                    share_ways_gap(way, ahead) <= near if ahead is not None else
                    self._stands_near_dock(way, leg.points, reach)):
                return f"{other.name} docks near"
            escape = other.name == leaving
            if escape:
                base = self._base_line(other)
                if len(base) >= 2 and not self._leaves_band(leg.points, base):
                    return f"does not leave {other.name}'s base"
            elif not free and self._base_near(other, leg.points if ahead is None else ahead,
                                              reach if ahead is None else near):
                return f"{other.name}'s base passes near"
            # 운반 로봇의 만남 띠(4-6)에 닿거나 그 로봇이 기다리는 지점을 지나는 다리는 보내지 않는다
            wanted = [n for n in self._wanted(other) if n in leg.nodes
                      and not (escape and grants.node_holder(n) == m.name)
                      and not (free and not self._will_stand(n, other.name))]
            if wanted:
                return f"{other.name} waits for {wanted}"
            if escape:
                band = self._clean_band(other)
                if band is not None and not self._leaves_band(leg.points, band):
                    return f"does not leave {other.name}'s way"
                continue
            if free:
                continue
            if ahead is not None:
                band = self._clean_band(other)
                if ((band is not None and share_ways_gap(ahead, band) <= near)
                        or self._share_route_meets(other, ahead)):
                    return f"its band ahead meets {other.name}'s way"
                continue
            band = self._clean_band(other) if self._band_on_legs() else None
            if band is not None and self._ways_meet(leg.points, band):
                return f"meets {other.name}'s way"
        return ""

    def _stands_near(self, other, pts, reach: float) -> bool:
        """다리가 other의 지금 자리에서 reach 안을 지난다. clean_conflict_skip_start: 다리 첫 점(청소 로봇
        자기 자리)이 이미 reach 안이면 첫 점으로는 막지 않고, 멀어지는 다리인지로 본다. 다리 어디서도 처음
        거리보다 1 mm 넘게 다가가지 않고, clean_yield_band_m 안에 reach 밖으로 나가며, 나간 뒤로는 다시
        닿지 않아야 한다(_leaves_band와 같은 꼴)."""
        pos = (other.x, other.y)
        if _path_gap(pos, pts) > reach:
            return False
        start = math.dist(pos, pts[0])
        if not self.params.clean_conflict_skip_start or start > reach or len(pts) < 2:
            return True
        if _path_gap(pos, pts) < start - 1e-3:
            return True
        step, walked = self._clean_plan.grid.res, 0.0
        for i, (a, b) in enumerate(pairwise(pts)):
            span = math.dist(a, b)
            for n in range(math.ceil(span / step) + 1):
                s = min(n * step, span)
                q = (a[0] + (b[0] - a[0]) * s / span, a[1] + (b[1] - a[1]) * s / span) if span else a
                if walked + s > self.params.clean_yield_band_m + 1e-9:
                    return True
                if math.dist(q, pos) > reach:
                    return _path_gap(pos, [q, *pts[i + 1:]]) <= reach
            walked += span
        return True

    def _stands_near_dock(self, way, pts, reach: float) -> bool:
        """다리가 도킹하러 들어가는 길(way) 곁을 지나는가. 첫 점이 이미 곁이면 더 다가가는 다리만 막는다."""
        start = _path_gap(pts[0], way)
        limit = min(reach, start - 1e-3) if start <= reach else reach
        return any(_segments_gap(a, b, *way) <= limit for a, b in pairwise(pts))

    def _band_ahead(self, band, first: int = 1):
        """운반 로봇이 곧 지날 띠: 첫 구간(band[:first + 1]) 전체와, 그 뒤는 로봇에서 clean_conflict_ahead_m 안."""
        if len(band) < 2:
            return list(band)
        out = list(band[:first + 1])
        left = self.params.clean_conflict_ahead_m - sum(math.dist(a, b) for a, b in pairwise(out))
        for a, b in pairwise(band[first:]):
            if left <= 1e-9:
                break
            span = math.dist(a, b)
            if span > left:
                out.append((a[0] + (b[0] - a[0]) * left / span, a[1] + (b[1] - a[1]) * left / span))
                break
            out.append(b)
            left -= span
        return out

    def _leaves_band(self, pts, band) -> bool:
        """띠 안에서 떠나는 다리: 띠를 가로지르지 않고, clean_yield_band_m 안에 띠에서
        clean_conflict_reach_m 밖으로 나가며, 나간 뒤로는 다시 닿지 않는다."""
        reach, step = self.params.clean_conflict_reach_m, self._clean_plan.grid.res
        if len(band) >= 2 and any(segments_cross(a, b, c, d) for a, b in pairwise(pts)
                                  for c, d in pairwise(band)):
            return False
        if len(pts) < 2:
            return _path_gap(pts[0], band) > reach
        walked = 0.0
        for i, (a, b) in enumerate(pairwise(pts)):
            span = math.dist(a, b)
            for n in range(math.ceil(span / step) + 1):
                s = min(n * step, span)
                q = (a[0] + (b[0] - a[0]) * s / span, a[1] + (b[1] - a[1]) * s / span) if span else a
                if walked + s > self.params.clean_yield_band_m + 1e-9:
                    return False
                if _path_gap(q, band) > reach:
                    return not self._ways_meet([q, *pts[i + 1:]], band)
            walked += span
        return False

    def _band_on_legs(self) -> bool:
        """다리와 띠의 만남은 base를 모두 볼 때(clean_base_check all)만 본다. 보내기와 비키기가 같은 기준이다."""
        return self.params.clean_base_check == ALL

    # ---- 만남 판단(4-6): 운반 로봇의 지금 위치 → 목표 노드 → base 노드 → 기다리는 노드를 이은 띠 ----
    def _wanted(self, other) -> list:
        return [n for n in self.grants.waiting().get(other.name, ()) if n in self.site.nodes]

    def _clean_band(self, other, full: bool = False):
        """띠의 중심선 점들. full이면 base 대신 남은 route 전체. 가는 곳이 없는 로봇은 None."""
        way = self._clean_way(other, full)
        return None if way is None else way[0]

    def _clean_way(self, other, full: bool = False):
        """(띠의 중심선 점들, 첫 구간이 끝나는 점의 번호). 가는 곳이 없는 로봇은 None.

        첫 구간은 지금 자리에서 지금 다리 끝까지다. 로봇이 보고한 실제 경로를 쓸 수 있으면 그 경로를 따라가고,
        없으면 곧은 선이다. 그 뒤 다리는 끝점끼리 잇는다.
        """
        site, route, goal = self.site, other.route, other.goal
        wanted = self._wanted(other)
        ends, seen, real = [], set(), []
        if route is not None:
            stop = len(route.edges) if full else route.granted
            edges = list(route.edges[route.done:stop])
            for edge in route.edges[stop:]:
                if getattr(edge, "b", None) not in wanted:
                    break
                edges.append(edge)
            nav = self._nav_way(other)
            if nav is not None and nav[0] - route.done <= len(edges):
                # 지금 nav_goal 조각의 edge들은 실제 경로로 바꾼다
                real = nav[1][1:]
                seen.update(getattr(edge, "b", None) for edge in edges[:nav[0] - route.done])
                edges = edges[nav[0] - route.done:]
            for edge in edges:
                ends.append(tuple(edge.points[-1]))
                seen.add(getattr(edge, "b", None))
        if not ends and goal is not None and goal.end in site.nodes:
            ends.append(site.node_pose(goal.end))
            seen.add(goal.end)
        ends += [site.node_pose(n) for n in wanted if n not in seen]
        if not ends and not real and goal is None:
            return None
        pts, first = [(other.x, other.y)], 1
        for k, p in enumerate([*real, *ends]):
            if math.dist(pts[-1], p) > 1e-9:
                pts.append(p)
            if k == len(real) - 1:
                first = max(1, len(pts) - 1)
        return pts, first

    def _band_reach(self) -> float:
        return self.params.clean_yield_band_m / 2 + self.params.footprint_radius_m

    def _ways_meet(self, pts, band) -> bool:
        """다리와 띠의 만남. 보내기 검사와 같은 거리(clean_conflict_reach_m)로 봐서 보낸 다리가 곧바로 만나지 않는다."""
        reach = self.params.clean_conflict_reach_m
        if len(pts) < 2 or len(band) < 2:
            one, other = (pts, band) if len(pts) == 1 else (band, pts)
            return _path_gap(one[0], other) <= reach
        return any(_segments_gap(a, b, c, d) <= reach
                   for a, b in pairwise(pts) for c, d in pairwise(band))

    def _comes_late(self, other, pts, band) -> bool:
        """clean_yield_eta_s: 운반 로봇이 pts(청소 로봇의 자리나 남은 다리)의 만날 자리 어디에도 그 시간 안에
        오지 않으면 True. 끄거나, 만날 자리 하나라도 ETA를 모르면 False(전처럼 비킨다)."""
        limit = self.params.clean_yield_eta_s
        if limit <= 0.0:
            return False
        reach = max(self._band_reach(), self.params.clean_conflict_reach_m)
        spots = [p for a, b in pairwise(pts) for p in sample(a, b, 0.05)] if len(pts) > 1 else pts
        etas = [self.eta_to_point(other.name, *p, reach) for p in spots
                if _path_gap(p, band) <= reach]
        return bool(etas) and all(eta is not None and eta > limit for eta in etas)

    def _clean_meeting(self, m, job, skip=(), held_wait: bool = True):
        """만난 운반 로봇과 까닭. 기다리는 지점을 쥠, 서 있으면 띠 안의 자리, 달리면 남은 다리, 다가오는 운반 로봇.
        skip의 로봇은 만난 것으로 치지 않는다(지난 자리 기록은 그대로 갱신한다). held_wait가 False면 쥔 지점을
        기다리는 것은 만남으로 보지 않고 다른 까닭만 본다."""
        here, p = (m.x, m.y), self.params
        moving = job.goal_id is not None
        # 넓은 곳 줄(clean_share): 앞 띠만 보고, 앞 띠가 새로 닿은 빈 지점은 쥔다. 남이 쥔 지점 앞에서는 선다
        ahead = self._share_band(m, job) if moving else None
        held_by = self._share_extend(m, job, ahead) if ahead is not None else {}
        held = set(self.grants.nodes_of(m.name))
        rest = (self._clean_rest(m, job) if moving and ahead is None and self._band_on_legs()
                else [])
        # 홀에서는 미리 서지 않는다: 줄을 닦는 중에는 다가옴만 보고, 선 채로는 줄 앞에서 기다릴 때만 앞길을 본다
        free = self._no_prewait(job.leg) if moving else self._no_prewait_here(m, job)
        met, why = None, ""
        for other in self._robots.values():
            if (other is m or other.name in self._cleaners or not other.placed
                    or other.health.fault == OUT_OF_SERVICE):
                continue
            # 다가옴은 운반 로봇이 움직인 것만 본다: 지난 자리와 지금 자리를 청소 로봇의 지금 자리에서 잰다
            spot, now = (other.x, other.y), self._clock()
            gap = math.dist(here, spot)
            seen_at, before = job.gaps_seen.get(other.name, (None, None))
            job.gaps_seen[other.name] = (now, spot)
            last = None
            if seen_at is not None and now - seen_at <= 2 * p.move_retry_wait_s:
                last = math.dist(here, before)  # 오래된 자리는 쓰지 않는다
            closing = self._closes_in(m, job, other, gap, last, now)
            if met is not None or other.name in skip:
                continue
            wanted = [n for n in self._wanted(other) if n in held] if held_wait else []
            band = self._clean_band(other)
            if wanted:
                met, why = other, f"{other.name} waits for {wanted} it holds"
            elif (other.name in held_by
                  and not (free and not self._will_stand(held_by[other.name], other.name))):
                met, why = other, f"its band ahead reaches {held_by[other.name]} held by {other.name}"
            elif self._meets_docking(m, job, other, gap, ahead):
                met, why = other, f"its way meets {other.name} docking ({gap:.2f} m)"
            elif ahead is not None:
                dt = now - seen_at if seen_at is not None else None
                # 앞보기는 goal이 있는 로봇만: 선 로봇의 위치 흔들림은 다가옴이 아니다
                going = last is not None and other.goal is not None
                if self._share_in_band(spot, before if going else None, dt, ahead):
                    met, why = other, f"{other.name} is in its band ahead"
                elif not free and (
                        (band is not None and share_ways_gap(band, ahead) <= share_reach(p))
                        or self._share_route_meets(other, ahead)):
                    met, why = other, f"its band ahead meets {other.name}'s way"
            elif (not moving and not free and band is not None
                  and _path_gap(here, band) <= self._band_reach()
                  and not self._comes_late(other, [here], band)):
                met, why = other, f"stands in {other.name}'s way"
            elif (band is not None and not free and len(rest) >= 2
                  and self._ways_meet(rest, band)
                  and not self._comes_late(other, rest, band)):
                met, why = other, f"its way meets {other.name}'s way"
            elif closing:
                # 서 있을 때도 본다: 다가오는 동안 새 다리를 보내지 않고 기다린다
                met, why = other, f"{other.name} closes in ({gap:.2f} m)"
        return met, why

    def _dock_way(self, other):
        """도킹 중인 로봇의 지금 자리에서 도크까지. 도킹 중이 아니면 None."""
        if other.goal is None or other.goal.kind != DOCK:
            return None
        station = self.site.stations.get(other.dest)
        dock = other.docking_to or (station.dock if station is not None else "")
        way = [(other.x, other.y)]
        if dock in self.site.nodes and math.dist(way[0], self.site.node_pose(dock)) > 1e-6:
            way.append(self.site.node_pose(dock))
        return way

    def _meets_docking(self, m, job, other, gap: float, ahead) -> bool:
        """clean_close_skip_dock: 도킹 중인 로봇은 다가옴 대신, clean_yield_near_m 안에서 청소 로봇의 남은 길이
        그 로봇 자리나 도크로 들어가는 길에 닿는지로 본다. 홀에서 미리 서지 않는 줄(clean_no_prewait)에서도 본다."""
        p = self.params
        way = self._dock_way(other) if p.clean_close_skip_dock and gap <= p.clean_yield_near_m else None
        if way is None:
            return False
        if ahead is not None:
            return share_ways_gap(way, ahead) <= share_reach(p)
        if self._clean_routed(m.name):
            mine = self._clean_band(m) or [(m.x, m.y)]
        else:
            mine = self._clean_rest(m, job) if job.goal_id is not None else [(m.x, m.y)]
        return self._ways_meet(mine, way)

    def _closes_in(self, m, job, other, gap: float, last, now: float) -> bool:
        """운반 로봇이 clean_yield_near_m 안에서 지난 자리보다 다가왔는가(last: 지난 자리까지 거리, 없으면 None).
        clean_close_on_pose: 그 로봇의 새 자세가 들어온 차례에만 다시 판단하고(지난 자리는 앞 새 자세의 자리),
        새 자세가 없는 차례에는 앞 판단을 그대로 쓴다. 관제는 0.1 s마다, 자세는 약 0.2 s마다 와서
        새 자세가 없는 차례를 '다가오지 않음'으로 보면 세웠다 보냈다를 되풀이한다."""
        p = self.params
        # 도킹 중인 로봇은 도크 앞에서 자세만 조금씩 바뀐다. 다가옴으로 보면 도킹이 끝날 때까지 풀리지 않는다
        moving = other.goal is not None and not (p.clean_close_skip_dock and other.goal.kind == DOCK)
        if not p.clean_close_on_pose:
            return (moving and last is not None
                    and gap <= p.clean_yield_near_m and gap < last - 1e-3)
        stamp, spot = other.health.pose_at, (other.x, other.y)
        seen = job.close_seen.get(other.name)
        if seen is not None and now - seen[2] > 2 * p.move_retry_wait_s:
            seen = None  # 오래 보지 않았으면 지난 자리도 판단도 쓰지 않는다
        if seen is not None and (stamp is None or stamp == seen[0]):
            # 앞 판단은 그 자세가 오래되지 않았고 상대 goal이 있을 때만 쓴다. 자세가 끊기면 끔처럼 '다가오지 않음'.
            # goal이 없어지면 판단을 놓아 둔다: 새 자세 없이 새 goal이 생겨도 되살리지 않는다(다음 새 자세로 다시 본다)
            kept = seen[3] and moving
            job.close_seen[other.name] = (*seen[:2], now, kept, seen[4])
            return kept and stamp is not None and now - stamp <= 2 * p.move_retry_wait_s
        # 앞 자세가 너무 오래전이면 앞 판단 · 가장 가까운 거리는 쓰지 않는다. 견줄 앞 자리는 쓴다(끔과 같이 첫 자세에서 다가옴을 본다)
        fresh = seen is not None and seen[0] is not None and stamp - seen[0] <= 2 * p.move_retry_wait_s
        closing = (moving and seen is not None and gap <= p.clean_yield_near_m
                   and gap < math.dist((m.x, m.y), seen[1]) - 1e-3)
        closest = gap
        margin = p.clean_close_margin_m
        if margin > 0 and fresh and seen[3]:
            # 문턱 여유: 세운 뒤에는 문턱 + 여유 밖이거나, 가장 가까웠던 때보다 여유만큼 멀어지거나, goal이 없어야 놓는다
            closest = min(seen[4], gap)
            closing = (moving and gap <= p.clean_yield_near_m + margin
                       and gap < closest + margin)
        job.close_seen[other.name] = (stamp, spot, now, closing, closest)
        return closing

    def _clean_rest(self, m, job) -> list:
        """지금 다리에서 아직 가지 않은 꺾은선(지금 위치부터)."""
        here = (m.x, m.y)
        pts = job.leg.points if job.leg is not None else ()
        if len(pts) < 2:
            return [here]
        i = min(range(len(pts) - 1), key=lambda j: point_segment_distance(here, pts[j], pts[j + 1]))
        return [here, *pts[i + 1:]]

    # ---- 비키기(4-6): 만나면 줄을 거두고 진행점을 남긴 뒤 띠 밖으로 비킨다 ----
    def _clean_watch_meeting(self, m, job, now: float) -> bool:
        """만나서 비키기를 했거나 비키는 중이면 True."""
        if job.stage not in (LINES, BACK, EDGE):
            return False
        going_out = (job.leg is not None and job.leg.kind in (YIELD, EDGE_BACK)
                     and job.goal_id is not None)
        changed = self._yield_end_in_the_way(job) if going_out else None
        if changed is not None:
            # 집으로 가는 중에 보낸 비키기 다리도 거둔다. 그 뒤는 집으로 가기 쪽이 다시 정한다
            end = job.leg.points[-1]
            self._clean_cancel(m, job)
            self._event("INFO", "CLEAN_YIELD", f"gives up the way to ({end[0]:.3f}, {end[1]:.3f}) "
                        f"for {changed.name}: its way changed, that point is in it", m.name)
        if job.homing and not self._home_meets(job):
            return False
        if going_out and changed is None:
            return True
        if self._home_meets(job):
            return self._clean_home_meet(m, job)
        other, why = self._clean_meeting(m, job)
        if other is None:
            # 비켜 준 로봇의 남은 길에서 벗어났을 때만 만남 시계를 지운다(선 채 만남과 같은 기준)
            last = self._robots.get(job.yield_for)
            if last is None or self._clear_of(m, last):
                job.yield_for, job.yield_since, job.tuck_for = "", None, ""
                job.yield_way = None
            return False
        self._clean_make_way(m, other, why)
        return True

    def _clean_make_way(self, m, other, why: str) -> bool:
        """청소 로봇 m을 운반 로봇 other의 길에서 비키게 한다. 비켰거나 비키러 가면 True."""
        job, now, p = self._cleaners[m.name], self._clock(), self.params
        if not self.running or not m.available or self._held(m) or self._localizing(m):
            return False  # 모드가 맞기 전(비상정지 막음도) 청소 로봇에는 비킬 goal도 내지 않는다 (RQ-F2, ES-09)
        if job.stage not in (LINES, BACK, EDGE):
            return False
        if job.leg is not None and job.leg.kind in (YIELD, EDGE_BACK) and job.goal_id is not None:
            return True
        if self._clean_routed(m.name):
            if self._going_home_past(m, job, other, now):
                return True  # 이미 그 로봇 곁을 떠나 집으로 가는 중이다
            # 경로 다리를 거두고 비킨다. 집으로 가기는 다음 차례에 길을 다시 짠다
            self._cancel_goal(m)
            self._drop_route(m)
            self._clean_release(m, job, ended=True)
            m.avoid.yield_until = now + p.near_stuck_s
        if job.homing:
            return job.goal_id is not None or self._clean_yield_on_the_way_home(m, job, other, why)
        # 붙어 서서 기다리는 것은 옆으로 지나갈 로봇에게만이다. 쥔 지점을 기다리는 로봇에게는 비킨다
        at_spot = self._tucked(m, job)
        tucked = at_spot and not set(self._wanted(other)) & set(self.grants.nodes_of(m.name))
        if job.yield_since is None or (job.yield_for != other.name and not tucked):
            # 붙어 선 동안에는 만나는 로봇이 바뀌어도 시계를 잇는다
            job.yield_for, job.yield_since = other.name, now
        elif now - job.yield_since >= (p.clean_tuck_wait_s if tucked else p.clean_yield_wait_s):
            if not self._met_on_a_changed_way(m, job, other):
                return self._clean_go_home(m, job, f"{other.name} still meets it "
                                           f"{now - job.yield_since:.0f} s after yielding ({why})",
                                           other.name)
            # 비킨 길에서는 벗어났고 바뀐 길에서 다시 만났다: 집으로 가지 않고 시계를 새로 잰다
            job.yield_since, why = now, f"{why}, its way changed"
            job.yield_way = (other.name, tuple(self._clean_band(other, full=True) or ()))
        if tucked:
            return True
        clear = self._clear_of(m, other)
        if job.goal_id is None and clear:
            return True
        if clear and self._leave_reserved(m, job, other, why):
            return True
        line = job.leg.line if job.leg is not None and job.leg.kind == LINE else -1
        if job.goal_id is not None:
            self._clean_cancel(m, job)
        self._clean_requeue(m, job)
        job.yields += 1
        job.yield_way = (other.name, tuple(self._clean_band(other, full=True) or ()))
        if clear:
            self._event("INFO", "CLEAN_YIELD", f"stops for {other.name}: {why}", m.name)
            return True
        # 가장자리 선 위면 지나온 선을 따라 재연결 점까지 먼저 후진한다
        if self._clean_edge_off(m, job, now, f" for {other.name}: {why}"):
            return True
        # 좁은 통로에서는 한쪽 면으로 붙어 서서 옆으로 지나가게 한다. 붙어 선 자리를 내줄 때는 다시 붙지 않는다
        if not at_spot and self._clean_tuck(m, job, other, why, line):
            return True
        # 먼저 몸 방향 그대로 후진해 빠지고, 안 되면 비킬 점으로 간다
        leg = self._clean_backup_leg(m, other)
        if leg is not None and self._clean_take(m, leg):
            leg = None
        how = "backs up" if leg is not None else "goes"
        if leg is None:
            leg = self._clean_yield_leg(m, other)
        refusal = "no place out of its way" if leg is None else self._clean_take(m, leg)
        if refusal:
            return self._clean_go_home(m, job, f"cannot yield to {other.name}: {refusal}",
                                       other.name)
        end = leg.points[-1]
        self._event("INFO", "CLEAN_YIELD", f"{how} for {other.name} to ({end[0]:.3f}, "
                    f"{end[1]:.3f}): {why}", m.name)
        self._clean_send(m, job, leg)
        job.away_from = other.name
        return True

    # ---- 경로가 바뀐 만남: 보고받은 경로로 띠를 그릴 때만 본다 ----
    def _yield_end_in_the_way(self, job):
        """비키러 가는 끝 자리가 그 운반 로봇의 지금 띠 안이면 그 로봇. 아니면 None(붙어 서기 · 후진 다리는 보지 않는다)."""
        leg = job.leg
        if (not self.params.clean_band_from_plan or leg.kind != YIELD
                or leg.target in (TUCK, BACKUP)):
            return None
        other = self._robots.get(job.away_from)
        band = self._clean_band(other, full=True) if other is not None else None
        if band is None or _path_gap(leg.points[-1], band) > self._band_reach():
            return None
        return other

    def _met_on_a_changed_way(self, m, job, other) -> bool:
        """마지막으로 비키기를 정한 때의 띠에서는 벗어났는데 지금 띠 안에 서 있는가."""
        if not self.params.clean_band_from_plan or job.yield_way is None:
            return False
        name, old = job.yield_way
        band = self._clean_band(other, full=True)
        if name != other.name or not old or band is None:
            return False
        here, reach = (m.x, m.y), self._band_reach()
        return _path_gap(here, old) > reach and _path_gap(here, band) <= reach

    # ---- 붙어 서기: 좁은 통로에서 한쪽 면으로 붙어 운반 로봇의 Nav2가 옆으로 지나가게 한다 ----
    def _tucked(self, m, job) -> bool:
        """붙어 설 자리 둘레에 서 있는가(다리가 끝났다)."""
        return (job.tuck is not None and job.goal_id is None
                and math.dist((m.x, m.y), job.tuck.spot) <= self.params.arrival_tolerance_m)

    def _clean_tuck(self, m, job, other, why: str, line: int) -> bool:
        """붙어 서러 가면 True. 같은 운반 로봇에게는 한 번만 붙는다(못 가면 원래 비키기로)."""
        found = None if job.tuck_for == other.name else self._clean_tuck_leg(m, other)
        if found is None or self._clean_take(m, found[0]):
            return False
        leg, spot = found
        rejoin = self._tuck_rejoin(m, job, spot, line)
        self._clean_send(m, job, leg)
        job.tuck, job.tuck_rejoin, job.tuck_for = spot, rejoin, other.name
        self._event("INFO", "CLEAN_YIELD", f"tucks in for {other.name} at ({spot.spot[0]:.3f}, "
                    f"{spot.spot[1]:.3f}), {spot.rows} rows left beside: {why}", m.name)
        return True

    def _clean_tuck_leg(self, m, other):
        """통로의 좌표가 큰 쪽 면에 붙어 통로와 나란히 서는 다리와 설 자리. 없으면 None."""
        plan, p, site = self._clean_plan, self.params, self.site
        if p.clean_tuck_rows <= 0:
            return None
        here, pos = (m.x, m.y), (other.x, other.y)
        mine = set(self.grants.nodes_of(m.name))
        rest = [o for o in self._robots.values() if o is not m and o is not other and o.placed]
        # 운반 로봇이 기다리거나 앞으로 지날 지점
        route = other.route
        coming = set(self._wanted(other)) | {
            getattr(edge, "b", None) for edge in (route.edges[route.done:] if route else ())}
        along_x = abs(math.cos(m.yaw)) >= abs(math.sin(m.yaw))
        for axis in ((0, 1) if along_x else (1, 0)):
            spot = tuck.plan(plan.solids, plan.grid.box, here, m.yaw, axis,
                             clear=p.clean_tuck_clear_m, radius=plan.params.robot_radius_m,
                             rows=p.clean_tuck_rows)
            if spot is None or self._beside_private(spot.spot):
                continue
            pts = list(spot.path)
            # 가는 길이 운반 로봇이나 다른 로봇에 가까우면 쓰지 않는다
            if (_path_gap(pos, pts) <= p.clean_yield_near_m
                    or any(_path_gap((o.x, o.y), pts) <= p.clean_conflict_reach_m for o in rest)):
                continue
            lmap = self._avoid_map(m)
            if lmap is not None and self._avoid_ahead(m, lmap, pts, closer=True):
                continue
            leg = self._leg(YIELD, TUCK, pts, spot.yaw)
            # 운반 로봇이 지날 지점 둘레에 서면 그 지점을 쥔 채 길을 막는다
            if self._clean_off_floor(leg) or coming & set(leg.nodes):
                continue
            # 막다른 자리의 입구처럼 붙어 선 뒤에도 놓지 못할 지점을 기다리면 붙어도 길이 열리지 않는다
            if any(plan.shut_in(spot.spot, site.node_pose(n), p.clean_reach_m)
                   for n in coming & mine):
                continue
            # 선 몸에서 운반 로봇 쪽으로 찍히는 띠가 그 로봇이 갈 지점을 덮으면 계획이 닿지 못한다
            if any(tuck.lane_shuts(spot.spot, spot.yaw, pos, p.clean_tuck_lane_m, site.node_pose(n))
                   for n in coming if n):
                continue
            held = [(n, self.grants.node_holder(n)) for n in leg.nodes]
            if any(h not in ("", m.name) and not self._left_behind(n)
                   and _path_gap(site.node_pose(n), pts) < math.dist(site.node_pose(n), here) - 1e-6
                   for n, h in held):
                continue
            return replace(leg, nodes=tuple(n for n, h in held if h in ("", m.name))), spot
        return None

    def _tuck_rejoin(self, m, job, spot, k: int):
        """붙기 전에 가던 줄 k로 돌아갈 계획 (k, 진행점, 복귀점, 복귀점까지 거리, 지나갈 길).
        줄 위에서 줄 방향으로 붙는 것이 아니면 None(줄은 진행점부터 그대로 다시 간다)."""
        if k < 0 or not job.queue or job.queue[0] != k:
            return None
        seg = job.segs[k]
        a, u, span = self._axis(seg)
        along = u[0] * math.cos(spot.yaw) + u[1] * math.sin(spot.yaw)
        if math.dist((m.x, m.y), a) > self.params.arrival_tolerance_m / 2 or along < 0.99:
            return None
        s_back = min(max(self._along(a, u, spot.back), 0.0), span)
        back = (a[0] + u[0] * s_back, a[1] + u[1] * s_back)
        return k, seg, back, s_back, [*spot.path, back]

    def _tuck_arrived(self, m, job) -> None:
        """붙어 설 자리에 닿았다: 가던 줄을 복귀점부터로 줄이고, 건너뛰는 구간에서 덜 닦인 곳을 빈틈으로 남긴다."""
        rejoin, job.tuck_rejoin = job.tuck_rejoin, None
        if rejoin is None or job.tuck is None:
            return
        k, seg, back, s_back, trail = rejoin
        # 가는 동안 그 줄이 바뀌었으면 그대로 둔다
        if not job.queue or job.queue[0] != k or k >= len(job.segs) or job.segs[k] != seg:
            return
        self._clean_note_gaps(m, job, k, Detour(k, seg[0], back, 0.0, s_back, trail=trail))
        job.segs[k] = (back, seg[1])
        job.tuck_line = k

    @staticmethod
    def _tuck_drop(job) -> None:
        """가다 만 붙기는 붙어 선 것이 아니다."""
        job.tuck, job.tuck_line, job.tuck_rejoin = None, -1, None

    # ---- 집 가기 만남(clean_home_meet): 집으로 가는 다리에서도 만나면 선다 ----
    def _home_meets(self, job) -> bool:
        """이 집 가기 다리에 만남 검사를 하는가: 피난(homing)이거나 경로 다리로 집에 가는 중(clean_home_meet)."""
        p = self.params
        return p.clean_home_meet and job.stage == BACK and (job.homing or p.clean_route_legs)

    def _on_reserved(self, m) -> bool:
        """청소 로봇이 지금 서면 남이 예약한 지점 둘레(release_margin_m + 멈추라고 한 뒤 더 가는 거리)에 서는가."""
        reach = self.params.release_margin_m + self._slip()
        return any(self.grants.node_holder(n) not in ("", m.name)
                   and math.dist((m.x, m.y), self.site.node_pose(n)[:2]) <= reach for n in self.site.nodes)

    @staticmethod
    def _clean_home_meet_reset(job) -> None:
        job.home_try = None
        job.home_met, job.home_met_since = "", None
        job.home_pass = set()

    def _clean_home_meet(self, m, job) -> bool:
        """집으로 가는 청소 로봇의 만남: 만나면 다리를 거두고 서서 기다린다(늘 청소 로봇이 양보). 선 채
        그 로봇 길 위면 비킬 자리를 clean_retry_s마다 찾는다. 만남이 clean_yield_wait_s 넘게 이어지면(만난 로봇이
        바뀌어도, 비켜 간 시간도 센다) 끔처럼 다시 집으로 가고, 이번 집 가기에서는 그때 만난 로봇 때문에 다시
        서지 않는다(서로 기다림 방지). 경로 다리(clean_route_legs)를 달리는 동안은 _clean_meeting이 청소 로봇을
        선 것으로 보고 만남을 본다(남은 길과 상대 길의 교차는 보지 않는다).
        섰거나 서 있으면 True(이번 차례에 집 다리를 보내지 않는다)."""
        # 쥔 지점을 기다리는 로봇 때문에는 서지 않는다: 서면 그 지점을 더 오래 쥔다. 집으로 가며 놓는다
        other, why = self._clean_meeting(m, job, skip=job.home_pass, held_wait=False)
        if other is None or self._on_reserved(m):
            # 남이 예약한 지점 둘레에서는 서지 않는다(서면 그 로봇이 그 지점에 못 온다). 끔처럼 집으로 간다
            job.home_met, job.home_met_since = "", None
            return False
        now, p = self._clock(), self.params
        # 시계는 만남이 이어진 시간이다(만난 로봇이 바뀌어도, 비켜 간 시간도 센다). 끊기면 다시 센다
        if job.home_met_since is None:
            job.home_met_since = now
        job.home_met = other.name
        waited = now - job.home_met_since
        if waited >= p.clean_yield_wait_s:
            # 이번 집 가기에서는 이 로봇에 다시 서지 않는다. 만남이 이어지는 동안 다른 로봇도 곧바로 넘긴다
            job.home_pass.add(other.name)
            job.home_met = ""
            self._event("INFO", "CLEAN_YIELD", f"goes on home: {other.name} still meets it {waited:.0f} s "
                        f"after stopping on the way home ({why})", m.name)
            return False
        moving = job.goal_id is not None or self._clean_routed(m.name)
        if job.goal_id is not None:
            self._clean_cancel(m, job)
        if self._clean_routed(m.name):
            self._cancel_goal(m)
            self._drop_route(m)
            self._clean_release(m, job, ended=True)
        if moving:
            self._event("INFO", "CLEAN_YIELD", f"stops for {other.name} on the way home: {why}", m.name)
        else:
            self._clean_yield_on_the_way_home(m, job, other, why)
        return True

    def _going_home_past(self, m, job, other, now: float) -> bool:
        """더 서지 않기로 한 로봇(home_pass) 곁에서 집 가는 경로를 받아 떠나는 중인가. 그 goal로 clean_yield_wait_s가
        지나도록 stall_move_m을 못 움직이면 False(전처럼 거두고 비킬 자리를 찾는다)."""
        if not job.homing or other.name not in job.home_pass:
            return False
        p, here = self.params, (m.x, m.y)
        if (job.home_try is None or job.home_try[0] != m.goal.id
                or math.dist(here, job.home_try[2]) >= p.stall_move_m):
            job.home_try = (m.goal.id, now, here)
        return now - job.home_try[1] < p.clean_yield_wait_s

    def _clean_yield_on_the_way_home(self, m, job, other, why: str) -> bool:
        """집으로 가는 길이 막혀 선 동안에도 그 운반 로봇의 길 위면 비킬 점을 clean_retry_s마다 다시 찾는다."""
        now = self._clock()
        if now < job.yield_try_at or self._clear_of(m, other):
            return False
        job.yield_try_at = now + self.params.clean_retry_s
        return self._clean_yield_home_now(m, job, other, why)

    def _clean_yield_home_now(self, m, job, other, why: str) -> bool:
        """집으로 가다 선 자리에서 그 운반 로봇에게 비킬 다리를 찾아 보낸다. 보냈으면 True."""
        if self._clear_of(m, other):
            return False
        leg = self._clean_yield_leg(m, other)
        if leg is None or self._clean_take(m, leg):
            return False
        job.yields += 1
        end = leg.points[-1]
        self._event("INFO", "CLEAN_YIELD", f"for {other.name} to ({end[0]:.3f}, {end[1]:.3f}) "
                    f"on the way home: {why}", m.name)
        self._clean_send(m, job, leg)
        job.away_from = other.name
        return True

    def _clear_of(self, m, other) -> bool:
        """지금 자리가 그 로봇의 띠 밖이고 그 로봇이 기다리는 지점을 쥐지 않았는가."""
        here = (m.x, m.y)
        band = self._clean_band(other, full=True) or [(other.x, other.y)]
        if _path_gap(here, band) <= self._band_reach():
            return False
        return not set(self._wanted(other)) & set(self.grants.nodes_of(m.name))

    def _clean_idle_meeting(self, m, job) -> None:
        """보낼 다리가 없어 선 청소 로봇이 운반 로봇의 남은 길 위에 있으면 미리 비킨다."""
        if job.stage not in (LINES, BACK, EDGE):
            return
        here, reach = (m.x, m.y), self._band_reach()
        others = [o for o in self._robots.values()
                  if o is not m and o.name not in self._cleaners and o.placed
                  and o.health.fault != OUT_OF_SERVICE]
        # 집으로 가다 선 채 쥔 지점을, 경로를 아직 못 받은 로봇이 기다리면 그 로봇에게 비킨다(서로 기다림 방지).
        # 시도 간격은 따로 세고(아래 띠로 보는 시도를 미루지 않는다), 한 번에 기다리는 로봇을 모두 본다
        now = self._clock()
        if (job.homing and now >= job.held_try_at and self.running and m.available
                and not self._localizing(m)):
            held = set(self.grants.nodes_of(m.name))
            waiting = [(o, [n for n in self._wanted(o) if n in held]) for o in others
                       if o.route is None]
            waiting = [(o, wanted) for o, wanted in waiting if wanted]
            if waiting:
                job.held_try_at = now + self.params.clean_retry_s
            for other, wanted in waiting:
                if self._clean_yield_home_now(m, job, other,
                                              f"{other.name} waits for {wanted} it holds"):
                    return
        for other in others:
            if other.route is None:
                continue
            band = self._clean_band(other, full=True)
            if (band is not None and _path_gap(here, band) <= reach
                    and not self._comes_late(other, [here], band)):
                self._clean_make_way(m, other, f"waits on {other.name}'s way to "
                                     f"{other.route.goal}")
                return

    def _clean_yield_leg(self, m, other):
        """청소 격자에서 띠와 떨어진, 가는 길이 가장 짧은 점까지 A* 다리. 운반 로봇 앞을 가로지르면 쓰지 않는다.
        clean_yield_fast: 후보는 다듬지 않은 칸 길로 검사하고, 고른 하나만 다듬어 같은 검사를 다시 한다
        (못 넘기면 다듬지 않은 길). 한 번 찾는 데 clean_yield_budget_s를 넘기면 그만 찾는다(None)."""
        plan, p = self._clean_plan, self.params
        here, pos = (m.x, m.y), (other.x, other.y)
        fast = p.clean_yield_fast
        until = work_clock() + p.clean_yield_budget_s if fast else math.inf
        band = self._clean_band(other, full=True) or [pos]
        way = self._clean_way(other, full=True)
        # 실제 경로로 그린 띠는 첫 구간이 여러 점이다
        first = way[1] if way is not None and way[0] == band else 1
        reach = self._band_reach()
        ahead = self._band_ahead(band) if first == 1 else self._band_ahead(band, first)
        # clean_yield_band_ahead: 후보는 곧 지날 앞 띠로만 거른다. clean_yield_margin_zero: 거를 때 여유 0
        sieve = ahead if p.clean_yield_band_ahead else band
        keep = reach + (0.0 if p.clean_yield_margin_zero else p.clean_yield_margin_m)
        # 가까운 순서는 곧은 거리가 아니라 청소 격자 위로 가는 거리다(진열대 건너편은 멀다)
        steps = plan.steps(here)
        js, iz = plan.free.nonzero()
        ranked = sorted((float(steps[j, i]), math.dist(here, q), q) for j, i in zip(js, iz)
                        if math.isfinite(steps[j, i])
                        for q in [(float(plan.grid.xs[i]), float(plan.grid.ys[j]))])
        spots = [q for _, _, q in ranked]
        rest = [o for o in self._robots.values() if o is not m and o is not other and o.placed]
        # clean_avoid: 비용 지도의 새 물체를 지나는 길은 그 물체를 피해 다시 짠다
        lmap, away = self._avoid_map(m), None
        tries = 0
        for spot in spots:
            if _path_gap(spot, sieve) <= keep or any(
                    math.dist(spot, (o.x, o.y)) <= p.clean_conflict_reach_m for o in rest):
                continue
            # 지점을 못 쥐는 거리에서 그 지점의 띠 안에 서면, 그 지점을 쥐고 오는 로봇에게 길이 막힌다
            if self._beside_unheld_node(spot, reach) or self._beside_private(spot):
                continue
            if lmap is not None and self._avoid_lethal(m, lmap, spot, p.footprint_radius_m):
                continue
            tries += 1
            if tries > YIELD_TRIES:
                return None
            if work_clock() > until:
                self._event("INFO", "CLEAN_YIELD", f"stops looking for a place out of {other.name}'s "
                            f"way after {p.clean_yield_budget_s:.2f} s ({tries - 1} spots tried)",
                            m.name)
                return None
            used = ()
            try:
                sent, checked = plan.way(here, spot, straighten=not fast)
                if lmap is not None and self._avoid_ahead(m, lmap, sent, closer=True):
                    away = self._avoid_away(m, lmap) if away is None else away
                    used = away
                    sent, checked = plan.way(here, spot, away, straighten=not fast)
                    if self._avoid_ahead(m, lmap, sent, closer=True):
                        continue
            except ValueError:
                continue
            leg = self._yield_way_leg(m, other, sent, checked, ahead, rest)
            if leg is None or not fast:
                if leg is not None:
                    return leg
                continue
            # 고른 하나만 다듬는다. 다듬은 길도 물체 · 같은 검사를 넘어야 보낸다
            short, short_checked = plan.straighten(sent, checked, used, until, work_clock)
            if short_checked == checked:
                return leg
            if lmap is not None and self._avoid_ahead(m, lmap, short, closer=True):
                return leg
            return self._yield_way_leg(m, other, short, short_checked, ahead, rest) or leg
        return None

    def _yield_way_leg(self, m, other, sent, checked, ahead, rest):
        """비킬 다리로 쓸 수 있으면 남이 쥔 지점을 뺀 다리, 아니면 None(_clean_yield_leg의 길 검사)."""
        plan, p, site = self._clean_plan, self.params, self.site
        here, pos = (m.x, m.y), (other.x, other.y)
        body, start_gap = 2 * p.footprint_radius_m, math.dist(here, pos)
        if len(sent) < 2 or not plan.clear(checked):
            return None
        # 꺾인 운반 로봇 길은 첫 구간 뒤도 곧 지난다
        if len(ahead) >= 2 and any(segments_cross(a, b, c, d) for a, b in pairwise(sent)
                                   for c, d in pairwise(ahead)):
            return None
        if min(point_segment_distance(pos, a, b)
               for a, b in pairwise(sent)) < min(body, start_gap) - 1e-6:
            return None
        if any(_path_gap((o.x, o.y), sent) <= p.clean_conflict_reach_m for o in rest):
            return None
        leg = self._leg(YIELD, "clean_yield", sent, None)
        if any(site.nodes[n].zone is None or site.zones[site.nodes[n].zone].kind != SHARED
               for n in leg.nodes):
            return None
        # 남이 쥔 지점은 경로가 지금 자리보다 그 지점에 다가가면 막는다. 다만 비켜 주는
        # 그 로봇이 쥔 지점은 그 로봇이 지점에서 clean_conflict_ahead_m 밖이면 쥐지 않고 지난다
        held = [(n, self.grants.node_holder(n)) for n in leg.nodes]
        if any(h not in ("", m.name) and not self._left_behind(n)
               and (h != other.name or self._near_its_node(h, n))
               and _path_gap(site.node_pose(n), sent) < math.dist(site.node_pose(n), here) - 1e-6
               for n, h in held):
            return None
        return replace(leg, nodes=tuple(n for n, h in held if h in ("", m.name)))

    def _beside_unheld_node(self, spot, reach: float) -> bool:
        """자리가 공유 구역 지점에서 clean_reach_m 밖(쥐지 못함)이면서 띠 반폭 reach 안인가."""
        site, hold = self.site, self.params.clean_reach_m
        return any(node.zone is not None and site.zones[node.zone].kind == SHARED
                   and hold < math.dist(site.node_pose(name), spot) <= reach
                   for name, node in site.nodes.items())

    def _beside_private(self, spot) -> bool:
        """clean_private_goal_m: 설 자리가 공유 구역이 아닌 지점에서 그 거리 안인가."""
        gap = self.params.clean_private_goal_m
        return gap > 0 and any(math.dist(self.site.node_pose(n), spot) <= gap
                               for n in private_nodes(self.site))

    def _clean_backup_leg(self, m, other):
        """몸 방향 그대로 clean_backup_max_m 안에서 띠 밖(여유 포함)까지 후진하는 다리. 못 하면 None."""
        plan, p, site = self._clean_plan, self.params, self.site
        here, pos = (m.x, m.y), (other.x, other.y)
        band = self._clean_band(other, full=True) or [pos]
        need = self._band_reach() + p.clean_yield_margin_m
        back = (-math.cos(m.yaw), -math.sin(m.yaw))
        rest = [o for o in self._robots.values() if o is not m and o is not other and o.placed]
        step, lmap = plan.grid.res, self._avoid_map(m)
        for n in range(1, math.floor(p.clean_backup_max_m / step + 1e-9) + 1):
            end = (here[0] + back[0] * n * step, here[1] + back[1] * n * step)
            if _path_gap(end, band) <= need or self._beside_private(end):
                continue
            if lmap is not None and self._avoid_ahead(m, lmap, [here, end], closer=True):
                return None
            # 뒤가 막혔거나, 운반 로봇에 지금보다 다가가거나, 띠를 가로지르면 더 가도 같다
            if (not plan.clear([here, end])
                    or point_segment_distance(pos, here, end) < math.dist(here, pos) - 1e-6
                    or any(segments_cross(here, end, a, b) for a, b in pairwise(band))
                    or any(_path_gap((o.x, o.y), [here, end]) <= p.clean_conflict_reach_m
                           for o in rest)):
                return None
            leg = self._leg(YIELD, BACKUP, [here, end], None)
            if self._clean_off_floor(leg):
                return None
            held = [(n, self.grants.node_holder(n)) for n in leg.nodes]
            if any(h not in ("", m.name) and not self._left_behind(n)
                   and _path_gap(site.node_pose(n), [here, end])
                   < math.dist(site.node_pose(n), here) - 1e-6 for n, h in held):
                return None
            return replace(leg, nodes=tuple(n for n, h in held if h in ("", m.name)))
        return None

    def _near_its_node(self, holder: str, node: str) -> bool:
        other = self._robots.get(holder)
        return other is None or (math.dist((other.x, other.y), self.site.node_pose(node))
                                 <= self.params.clean_conflict_ahead_m)

    # ---- 집 자리 피난(3-6): 돌아오기 다리로 입구까지 간 뒤 후진. 그 길도 막히면 세우고 경고 ----
    def _clean_go_home(self, m, job, why: str, leaving: str = "") -> bool:
        if job.goal_id is not None:
            self._clean_cancel(m, job)
        self._clean_requeue(m, job)
        job.homing, job.stage, job.back_nav = True, BACK, False
        self._clean_home_meet_reset(job)
        job.yield_for, job.yield_since, job.tuck_for = "", None, ""
        job.yield_way = None
        job.escape_from = leaving
        self._event("WARN", "CLEAN_HOME", f"goes home to {job.home}: {why}", m.name)
        if self._clean_edge_off(m, job, self._clock(), " on the way home"):
            return True
        if self.params.clean_route_legs:
            if self._clock() < m.avoid.yield_until:
                return True  # 비켜 선 동안은 기다렸다가 _clean_step이 길을 짠다
            if not self._clean_route(m, job) and job.stage == BACK:
                self._clean_note_stuck(m, job, self._clock())
                return False
            job.stuck_since, job.stuck_noted = None, False
            return True
        leg = self._clean_ready(m, self._back_leg(m, job, leaving), leaving)
        if leg is None:
            self._clean_note_stuck(m, job, self._clock())
            return False
        job.stuck_since, job.stuck_noted = None, False
        self._clean_send(m, job, leg)
        return True

    def _clean_note_stuck(self, m, job, now: float) -> None:
        if job.stuck_since is None:
            job.stuck_since = now
        if job.stuck_noted or now - job.stuck_since < self.params.clean_stuck_s:
            return
        job.stuck_noted = True
        job.stuck_count += 1
        self._event("WARN", "CLEAN_STUCK", f"cannot go home to {job.home} for "
                    f"{now - job.stuck_since:.0f} s, stands still ({job.stuck_count} times)",
                    m.name)

    # ---- 거둔 줄·우회를 진행점부터 바퀴 목록 맨 앞에 다시 둔다 ----
    def _clean_requeue(self, m, job) -> None:
        leg, d = job.leg, job.detour
        if leg is not None and leg.kind in (EDGE, EDGE_BACK):
            # 가장자리 다리는 처음(재연결 점)부터 다시 간다
            job.leg = None
            k = leg.line
            if leg.kind == EDGE and k not in job.edge_done and k not in job.edge_queue:
                if k in job.edge_waiting:
                    job.edge_waiting.remove(k)
                job.edge_queue.insert(0, k)
            return
        if leg is None or leg.kind not in (LINE, DETOUR):
            return
        job.leg, job.detour = None, None
        k, p = leg.line, self.params
        a, u, span = self._axis(job.segs[k])
        if leg.kind == DETOUR and d is not None:
            s = d.s0
        else:
            here = self._along(a, u, (m.x, m.y))
            off = abs((m.x - a[0]) * u[1] - (m.y - a[1]) * u[0])
            on_line = off <= p.arrival_tolerance_m / 2 and here >= -p.arrival_tolerance_m / 2
            s = min(max(here, 0.0), span) if on_line else 0.0
        if k in job.waiting:
            job.waiting.remove(k)
        if k in job.queue:
            job.queue.remove(k)
        if span - s < self._clean_plan.grid.res:
            job.done.append(k)
            self._event("INFO", "CLEAN_LINE_DONE", f"line {k} ({len(job.done)}/"
                        f"{len(job.segs)})", m.name)
            return
        if s > 1e-6:
            job.segs[k] = ((a[0] + u[0] * s, a[1] + u[1] * s), job.segs[k][1])
        job.queue.insert(0, k)

    def _held_against(self, m, node: str, pts, leaving: str) -> bool:
        """남이 쥔 지점이 다리를 막는가. 집으로 피하는 다리는 그 지점에 다가갈 때만 막힌다."""
        holder = self.grants.node_holder(node)
        if holder in ("", m.name) or not self._hold_counts(holder, node) or self._left_behind(node):
            return False
        return not leaving or self._nears(node, pts)

    def _hold_counts(self, holder: str, node: str) -> bool:
        """남이 쥔 지점을 볼 대상인가. ahead면 그 로봇 지금 위치에서 직선 clean_conflict_ahead_m 안만."""
        mode, other = self.params.clean_hold_check, self._robots.get(holder)
        if mode == OFF:
            return False
        if mode == ALL or other is None:
            return True
        gap = math.dist((other.x, other.y), self.site.node_pose(node))
        return gap <= self.params.clean_conflict_ahead_m

    def _base_near(self, other, pts, reach: float) -> bool:
        route, mode = other.route, self.params.clean_base_check
        if route is None or len(pts) < 2 or mode == OFF:
            return False
        edges = route.edges[route.done:route.granted]
        nav = self._nav_plan(other)
        if mode == AHEAD:
            # 지금 위치에서 base를 따라 clean_conflict_ahead_m까지만 본다
            if nav is not None and nav[0] <= route.granted:
                edges = [_Way(nav[2]), *edges[nav[0] - route.done:]]
            near = _ahead((other.x, other.y), edges, self.params.clean_conflict_ahead_m)
            return any(_segments_gap(a, b, c, d) <= reach
                       for c, d in pairwise(near) for a, b in pairwise(pts))
        if nav is not None and nav[0] <= route.granted:
            if any(_segments_gap(a, b, c, d) <= reach
                   for c, d in pairwise(nav[2]) for a, b in pairwise(pts)):
                return True
            edges = edges[nav[0] - route.done:]
        for edge in edges:
            for c, d in pairwise(edge.points):
                if any(_segments_gap(a, b, c, d) <= reach for a, b in pairwise(pts)):
                    return True
        return False

    def _base_line(self, other) -> list:
        """받은 구간(base)을 이은 꺾은선. clean_base_check가 off거나 경로가 없으면 빈 목록."""
        route = other.route
        if route is None or self.params.clean_base_check == OFF:
            return []
        pts = []
        for q in self._base_points(other):
            if not pts or math.dist(pts[-1], q) > 1e-9:
                pts.append(tuple(q))
        return pts

    def _base_points(self, other) -> list:
        """base의 점들. 지금 nav_goal 조각은 로봇이 보고한 실제 경로로 바꾼다."""
        route = other.route
        edges = route.edges[route.done:route.granted]
        nav = self._nav_plan(other)
        if nav is None or nav[0] > route.granted:
            return [q for edge in edges for q in edge.points]
        return [*nav[2], *(q for edge in edges[nav[0] - route.done:] for q in edge.points)]

    def _nears(self, node: str, pts) -> bool:
        """다리가 출발 자리보다 그 지점에 다가가는가."""
        pose = self.site.node_pose(node)
        return _path_gap(pose, pts) < math.dist(pose, pts[0]) - 1e-6

    def _clean_take(self, m, leg) -> str:
        floor = self._clean_plan.floor
        if self.grants.take(m.name, [floor], list(leg.nodes)):
            return ""
        self.grants.stop_waiting(m.name)
        return f"cannot take {floor} or {list(leg.nodes)}"

    # ---- 미루기와 포기 ----
    def _clean_defer(self, m, job, k: int, why: str) -> None:
        count = job.deferrals.get(k, 0) + 1
        job.deferrals[k] = count
        job.retry_at = self._clock() + self.params.clean_retry_s
        if count > self.params.clean_defer_limit:
            job.skipped.append(k)
            self._event("WARN", "CLEAN_LINE_SKIPPED", f"line {k} gives up this lap after "
                        f"{count - 1} deferrals: {why}", m.name)
            self._avoid_retry_refused(m, job, k, why)
            return
        job.waiting.append(k)
        self._event("INFO", "CLEAN_LINE_DEFERRED", f"line {k} ({count}): {why}", m.name)

    # ---- 보내기 ----
    def _clean_send(self, m, job, leg) -> None:
        if self._held(m):
            return  # 모드가 맞기 전(비상정지 막음도)에는 청소 goal을 내지 않는다. 맞은 뒤 다음 차례에 다시 고른다 (RQ-F2)
        goal_id = self._next_goal_id()
        self._tuck_drop(job)
        job.home_docking = False
        if leg.kind == BAY_IN and self._docks_home(job):
            # 집 칸 마커 도킹: 앞 자리에서 마커를 보고 선 채 Dock을 부른다(운반 로봇 주차와 같다)
            self._out.append(DockCmd(m.name, goal_id, self.site.dock_ids[self._clean_plan.home]))
            job.home_docking = True
            mode = DOCK
        elif leg.kind in (BAY_IN, EDGE_BACK) or leg.target == BACKUP:
            if leg.kind == BAY_IN:
                edge = self._clean_plan.in_edge
            else:
                pts = tuple(leg.points)
                edge = Edge("", leg.target, RETREAT, "", pts, (self._clean_plan.floor,),
                            sum(math.dist(a, b) for a, b in pairwise(pts)))
            self._out.append(retreat_command(self.params, m.name, goal_id, [edge], m.x, m.y))
            mode = RETREAT
        elif leg.kind in (DETOUR, BACK_NAV):
            (x, y), yaw = leg.points[-1], leg.end_yaw
            # controller는 goal마다 고르지 않는다(청소 로봇 Nav2 설정이 정한다)
            self._out.append(MoveCmd(m.name, goal_id, leg.target, x, y, yaw, (), True, NAV_GOAL,
                                     self._goal_priority(m)))
            mode = NAV_GOAL
        else:
            pts = leg.points
            yaws = [heading(a, b) for a, b in pairwise(pts)]
            end_yaw = leg.end_yaw if leg.end_yaw is not None else (yaws[-1] if yaws else m.yaw)
            path = tuple((x, y, yaw) for (x, y), yaw in zip(pts, [*yaws, end_yaw], strict=True))
            self._out.append(MoveCmd(m.name, goal_id, leg.target, pts[-1][0], pts[-1][1],
                                     end_yaw, path, True, FOLLOW_PATH, self._goal_priority(m)))
            mode = FOLLOW_PATH
        self._set_goal(m, Goal(CLEAN, goal_id, 0, leg.target, mode))
        job.goal_id, job.leg, job.blocked_since, job.arrival_by = goal_id, leg, None, None
        if leg.kind == EDGE:
            job.edge_trail = tuple(self._clean_plan.edges[leg.line])
        m.phase = CLEANING
        what = f"{leg.kind} {leg.line}" if leg.kind in (LINE, DETOUR, EDGE) else leg.kind
        self._event("INFO", "CLEAN_SENT", f"{what} to {leg.target}, holds {list(leg.nodes)}",
                    m.name)

    # ---- 결과 ----
    def _clean_result(self, m, goal_id, success: bool, reason: str) -> None:
        job = self._cleaners[m.name]
        if not self._live(m, job, goal_id) or job.arrival_by is not None:
            return
        far = math.dist((m.x, m.y), job.leg.points[-1]) > self._arrive_tol(job)
        # 집 칸 도킹 결과는 앞 자리 보고 뒤에 올 수 있다: 새 보고로 칸 안에 섰는지 본다
        if success and (far or job.home_docking):
            # 운반 로봇과 같다: 끝에서 먼 성공은 도착 보고를 arrival_settle_s 기다린다
            job.arrival_by = self._clock() + self.params.arrival_settle_s
            m.heard_since_success = False
            return
        self._clean_end(m, job, success, reason)

    def _arrive_tol(self, job) -> float:
        """도착 허용 거리. 집 칸 도킹은 앞 자리보다 칸에 가까워야 한다(앞 자리 ~ 칸 거리의 절반)."""
        if job.home_docking:
            plan = self._clean_plan
            return math.dist(self.site.node_pose(plan.in_edge.a), self.site.node_pose(plan.home)) / 2
        return self.params.arrival_tolerance_m

    def _clean_arrival(self, m, job, now: float) -> None:
        """성공 뒤 도착 기다림: 끝 둘레에서 새 보고가 오면 끝내고, 시간이 지나면 실패로 본다."""
        if (m.heard_since_success
                and math.dist((m.x, m.y), job.leg.points[-1]) <= self._arrive_tol(job)):
            self._clean_end(m, job, True, "")
        elif now >= job.arrival_by:
            self._clean_end(m, job, False, NOT_AT_TARGET)

    def _clean_end(self, m, job, success: bool, reason: str) -> None:
        leg = job.leg
        if not success and leg is not None and leg.target == TUCK:
            self._tuck_drop(job)
        self._clear_goal(m)
        job.goal_id, job.arrival_by = None, None
        self._clean_release(m, job, ended=True)
        if success:
            job.leg = None
            m.attempts = 0
            m.not_sent_warned = False
            if leg.kind == BAY_IN:
                job.home_dock_fails, job.home_docking, job.home_turned = 0, False, False
                job.home_turn_goal, job.home_turns = None, 0
            self._clean_leg_done(m, job, leg)
        elif leg.kind == BAY_IN and job.home_docking and reason != HEARTBEAT_LOST:
            self._home_dock_failed(m, job, reason)
        elif reason == HEARTBEAT_LOST:
            m.retry_at = self._clock() + self.params.move_retry_wait_s
        elif leg.kind == EDGE:
            job.leg = None
            self._edge_defer(m, job, leg.line, reason or "failed")
        elif leg.kind == EDGE_BACK:
            job.leg = None
            job.stuck_count += 1
            m.retry_at = self._clock() + self.params.clean_retry_s
            self._event("WARN", "CLEAN_STUCK", f"cannot back off the edge ({reason or 'failed'}), "
                        f"stands still and tries again in {self.params.clean_retry_s:.0f} s "
                        f"({job.stuck_count} times)", m.name)
        elif leg.kind in (LINE, DETOUR):
            job.leg = None
            if self._avoid_failed(m, job, leg, reason or "failed"):
                return
            if leg.kind == DETOUR:
                job.detour = None
                self._event("WARN", "CLEAN_DETOUR_FAILED", f"line {leg.line}: {reason}", m.name)
            self._clean_defer(m, job, leg.line, reason or "failed")
        else:
            self._goal_failed(m, reason or "failed")

    def _home_dock_failed(self, m, job, reason: str) -> None:
        """집 칸 도킹 실패(다른 칸에 들어간 것 포함): 앞 자리로 돌아가 마커를 보고 다시 부른다.
        HOME_DOCK_TRIES번 실패하면 그 바퀴는 후진 다리로 들어간다."""
        job.leg, job.home_docking, job.home_turned = None, False, False
        job.home_turn_goal, job.home_turns = None, 0
        job.home_dock_fails += 1
        job.stage = BACK
        m.retry_at = self._clock() + self.params.clean_retry_s
        self._event("WARN", "CLEAN_HOME_DOCK_FAILED", f"{reason or 'failed'} "
                    f"({job.home_dock_fails}/{HOME_DOCK_TRIES}), goes back to "
                    f"{self._clean_plan.in_edge.a}", m.name)
        if job.home_dock_fails >= HOME_DOCK_TRIES:
            self._event("WARN", "CLEAN_HOME_DOCK_FALLBACK", f"backs into "
                        f"{self._clean_plan.home} this lap", m.name)

    def _clean_leg_done(self, m, job, leg) -> None:
        if leg.kind == OUT:
            job.stage = LINES
        elif leg.kind == LINE:
            job.done.append(leg.line)
            self._event("INFO", "CLEAN_LINE_DONE", f"line {leg.line} ({len(job.done)}/"
                        f"{len(job.segs)})", m.name)
        elif leg.kind == DETOUR:
            self._clean_rejoin(m, job, leg)
        elif leg.kind == EDGE:
            job.edge_done.append(leg.line)
            job.edge_trail = None
            self._event("INFO", "CLEAN_EDGE_LEG_DONE", f"edge {leg.line} ({len(job.edge_done)}/"
                        f"{len(self._clean_plan.edges)})", m.name)
        elif leg.kind == EDGE_BACK:
            job.edge_trail = None
        elif leg.kind == BACK_NAV:
            job.back_nav = False
        elif leg.kind == YIELD:
            if leg.target == TUCK:
                self._tuck_arrived(m, job)
            return
        elif leg.kind == BACK and self._clean_plan.in_edge is not None:
            job.stage = BAY_IN
        elif job.homing and (job.queue or job.waiting or job.skipped or job.gaps
                             or (self._edge_due(job) and (job.edge_queue or job.edge_waiting))):
            self._clean_refuge(m, job)
        else:
            job.homing = False
            self._clean_lap_done(m, job)

    def _clean_refuge(self, m, job) -> None:
        """피난으로 집 자리에 닿음: 바퀴는 끝내지 않고 남은 줄을 쥔 채 잠시 쉰다."""
        job.homing, job.refuge = False, True
        job.stage = HOME
        job.home_until = self._clock() + self.params.clean_yield_wait_s
        m.node, m.off_node = job.home, None
        m.phase = PARKED
        self._event("INFO", "CLEAN_AT_HOME", f"waits at {job.home}, "
                    f"{len(job.queue) + len(job.waiting)} lines left in lap {job.lap}", m.name)

    def _clean_lap_done(self, m, job) -> None:
        job.stage = HOME
        m.node, m.off_node = job.home, None
        m.phase = PARKED
        self._clean_lap_report(m, job, f"at {job.home}")

    def _clean_lap_report(self, m, job, where: str) -> None:
        plan = self._clean_plan
        deferred = sum(job.deferrals.values())
        self._event("INFO", "CLEAN_LAP_DONE",
                    f"lap {job.lap} in {self._clock() - job.lap_since:.1f} s: "
                    f"{len(job.done)}/{len(job.segs)} lines, {deferred} deferrals, "
                    f"skipped {sorted(job.skipped)}, {len(job.gaps)} gaps, covered "
                    f"{plan.covered([job.segs[k] for k in job.done]):.3f} of the clean grid, "
                    f"{where}{self._edge_note(job)}", m.name)

    def _live(self, m, job, goal_id) -> bool:
        """지금 달리는 그 goal의 소식인가. 거둔 goal의 늦은 소식은 버린다."""
        return job.goal_id == goal_id and m.goal is not None and m.goal.id == goal_id

    def _clean_rejected(self, m, goal_id, reason: str) -> None:
        job = self._cleaners[m.name]
        if not self._live(m, job, goal_id):
            return
        self._clear_goal(m)
        job.goal_id = None
        self._clean_release(m, job, ended=True)
        if job.home_docking:
            self._home_dock_failed(m, job, reason)
            return
        self._goal_failed(m, reason)

    def _clean_not_sent(self, m, goal_id) -> None:
        job = self._cleaners[m.name]
        if not self._live(m, job, goal_id):
            return
        self._clear_goal(m)
        job.goal_id = None
        self._clean_release(m, job, ended=True)
        m.retry_at = self._clock() + self.params.move_retry_wait_s
        if not m.not_sent_warned:
            m.not_sent_warned = True
            self._event("WARN", "GOAL_NOT_SENT", "the action server is not ready, sends it again",
                        m.name)

    def _clean_lost(self, m, goal_id) -> None:
        job = self._cleaners[m.name]
        if self._live(m, job, goal_id) and job.home_docking:
            # 도킹 노드에서 아직 돌 수 있다: 거두고 나서 앞 자리로 돌아간다
            self._clean_cancel(m, job)
            self._home_dock_failed(m, job, "DOCK_LOST")
            return
        if self._live(m, job, goal_id):
            self._clear_goal(m)
            job.goal_id = None
            self._clean_release(m, job, ended=True)

    # ---- 상태 보고: 지나간 지점 놓기, 우회 위치 기록, BLOCKED 기다림 ----
    def _clean_report(self, m, now: float) -> None:
        job = self._cleaners[m.name]
        # 바깥에서 거둔 goal(STOP, 멈춤 감시)은 도착 판정과 막힘 처리에 쓰지 않는다
        self._clean_reap(m, job)
        if self._clean_routed(m.name):
            # 경로 다리: 운반 로봇처럼 진행 · 지나온 구역과 노드 놓기 · 막힘을 본다
            self._track(m)
            if m.result_lost_at is None:
                self._release_behind(m)
            self._watch_outside(m)
            if m.result_lost_at is None:
                self._watch_blocked(m, now)
            return
        if self.params.clean_route_legs:
            self._clean_zones_left(m)  # 끝나거나 거둔 경로 다리가 쥔 구역을 선 자리에서 놓는다
        self._clean_release(m, job, ended=False)
        self._watch_outside(m)
        leg = job.leg
        if (job.detour is not None and leg is not None and leg.kind == DETOUR
                and job.detour.trail[-1] != (m.x, m.y)):
            job.detour.trail.append((m.x, m.y))
        if job.arrival_by is not None:
            self._clean_arrival(m, job, now)
            return
        # clean_avoid: 앞 몸 자리에 지도에 없는 치명 칸이 보이면 BLOCKED를 기다리지 않고 멈춘다
        if self._avoid_watch(m, job, now):
            return
        # BLOCKED 보고 때부터 센다. 스스로 비키는 중(RECOVERING)이면 세지 않는다
        if m.report.robot_state != BLOCKED or job.goal_id is None or not self.running:
            job.blocked_since = job.blocked_at = None
            return
        s = self._clean_progress(m, job)
        if job.blocked_since is None:
            job.blocked_since, job.blocked_at = now, s
            self._event("INFO", "BLOCKED_WAIT", f"stands before something on the way to "
                        f"{leg.target}", m.name)
        elif s is not None and job.blocked_at is not None and s - job.blocked_at > PROGRESS_M:
            # 보고만 잠시 남은 것(hold): 진행점이 나아갔으니 기다림을 끝낸다
            job.blocked_since, job.blocked_at = now, s
            return
        if now - job.blocked_since < self.params.clean_blocked_s or self._held(m):
            return  # 모드가 맞기 전(비상정지 막음도)에는 우회 goal을 내지 않고 그대로 기다린다 (RQ-F2, ES-09)
        self._clean_cancel(m, job)
        why = f"blocked for {self.params.clean_blocked_s:.0f} s"
        if leg.kind == LINE:
            job.leg = None
            if not self._avoid_blocked(m, job, leg.line, why):
                self._clean_detour(m, job, leg.line, why)
        elif leg.kind == DETOUR:
            job.leg = None
            if not self._avoid_failed(m, job, leg, why):
                self._clean_detour_again(m, job, why)
        elif leg.kind == EDGE:
            # 가장자리에서는 우회하지 않는다: 미루고 지나온 선을 따라 물러난다
            job.leg = None
            self._edge_defer(m, job, leg.line, why)
        elif leg.kind == EDGE_BACK:
            job.leg = None
            job.stuck_count += 1
            m.retry_at = now + self.params.clean_retry_s
            self._event("WARN", "CLEAN_STUCK", f"cannot back off the edge ({why}), stands still "
                        f"and tries again in {self.params.clean_retry_s:.0f} s "
                        f"({job.stuck_count} times)", m.name)
        else:
            job.back_nav = leg.kind in (BACK, BACK_NAV)
            m.retry_at = now + self.params.move_retry_wait_s

    def _clean_cancel(self, m, job) -> None:
        """지금 goal(줄이든 우회든)을 거둔다. 늦게 온 결과는 goal 번호로 버려진다."""
        if job.goal_id is not None and job.leg is not None and job.leg.target == TUCK:
            self._tuck_drop(job)
        self._cancel_goal(m)
        job.goal_id, job.arrival_by = None, None
        job.blocked_since, job.blocked_at = None, None
        self._clean_release(m, job, ended=True)

    # ---- 줄 위 진행점: 줄 축에 내린 거리 ----
    @staticmethod
    def _axis(seg):
        a, b = seg
        span = math.dist(a, b)
        u = ((b[0] - a[0]) / span, (b[1] - a[1]) / span) if span > 1e-6 else (1.0, 0.0)
        return a, u, span

    @staticmethod
    def _along(a, u, q) -> float:
        return (q[0] - a[0]) * u[0] + (q[1] - a[1]) * u[1]

    def _clean_progress(self, m, job):
        leg = job.leg
        if leg is None or leg.kind not in (LINE, DETOUR):
            return None
        a, u, span = self._axis(job.segs[leg.line])
        return min(max(self._along(a, u, (m.x, m.y)), 0.0), span)

    # ---- 우회: 사람·물건이면 줄 앞쪽 복귀점까지 Nav2 goal, 운반 로봇이면 미룬다 ----
    def _clean_detour(self, m, job, k: int, why: str) -> None:
        p = self.params
        a, u, span = self._axis(job.segs[k])
        if span <= 1e-6:
            self._clean_defer(m, job, k, why)
            return
        here = self._along(a, u, (m.x, m.y))
        off = abs((m.x - a[0]) * u[1] - (m.y - a[1]) * u[0])
        s = min(max(here, 0.0), span)
        seen = m.report.obstacle
        if seen:
            point = tuple(seen[:2])
            s_obs = max(self._along(a, u, point), s)
        else:
            s_obs = s + p.clean_block_look_m
            point = (a[0] + u[0] * s_obs, a[1] + u[1] * s_obs)
        for other in self._robots.values():
            if (other is not m and other.name not in self._cleaners and other.placed
                    and math.dist(point, (other.x, other.y)) <= p.near_m):
                self._clean_defer(m, job, k, f"{why} by {other.name}")
                return
        # 줄에 닿기 전에 막히면 줄 시작점까지 돌아간다(못 쓴 칸 없음)
        if off > p.arrival_tolerance_m / 2 or here < -p.arrival_tolerance_m / 2:
            self._clean_go_around(m, job, k, None, 0.0, point, why)
            return
        self._clean_go_around(m, job, k, s, s_obs + p.footprint_radius_m
                              + p.clean_detour_margin_m, point, why)

    def _clean_detour_again(self, m, job, why: str) -> None:
        """복귀점 전에 다시 막히면 복귀점을 한 번 더 앞으로 옮기고, 그래도 막히면 미룬다."""
        d, p = job.detour, self.params
        if d is None or d.moves >= 1 or d.s_back <= d.s0:
            k = d.line if d is not None else job.leg.line
            job.detour = None
            self._event("WARN", "CLEAN_DETOUR_FAILED", f"line {k}: {why} again", m.name)
            self._clean_defer(m, job, k, why)
            return
        self._clean_go_around(m, job, d.line, d.s0, d.s_back + p.footprint_radius_m
                              + p.clean_detour_margin_m, None, why, d)

    def _clean_go_around(self, m, job, k, s0, s_from, point, why, last=None) -> None:
        p = self.params
        a, u, span = self._axis(job.segs[k])
        s_back = self._return_s(a, u, span, s_from)
        if s_back is None:
            job.detour = None
            self._event("WARN", "CLEAN_DETOUR_FAILED", f"line {k}: no free return point", m.name)
            self._clean_defer(m, job, k, why)
            return
        back = (a[0] + u[0] * s_back, a[1] + u[1] * s_back)
        if s0 is None:
            s0 = s_back
        start = (a[0] + u[0] * s0, a[1] + u[1] * s0)
        leg = self._leg(DETOUR, f"clean_detour_{k}", [(m.x, m.y), back], math.atan2(u[1], u[0]),
                        k)
        half = p.footprint_radius_m + p.clean_detour_margin_m / 2
        strip = [(m.x, m.y), start, back]
        leg = replace(leg, nodes=tuple(dict.fromkeys(
            (*leg.nodes, *(name for name in self.site.nodes
                           if _path_gap(self.site.node_pose(name), strip) <= half)))))
        refusal = self._strip_refusal(strip, half)
        if not refusal:
            leg, refusal = self._clean_admit(m, leg)
        if refusal:
            job.detour = None
            self._event("WARN", "CLEAN_DETOUR_FAILED", f"line {k}: {refusal}", m.name)
            self._clean_defer(m, job, k, why)
            return
        trail = last.trail if last is not None else [(m.x, m.y)]
        job.detour = Detour(k, start, back, s0, s_back, last.moves + 1 if last else 0, trail)
        around = f"around ({point[0]:.2f}, {point[1]:.2f})" if point else "further"
        self._event("INFO", "CLEAN_DETOUR", f"line {k} {why}: {around} to ({back[0]:.3f}, "
                    f"{back[1]:.3f})", m.name)
        self._clean_send(m, job, leg)

    def _strip_refusal(self, strip, half: float) -> str:
        """우회 띠가 dock·lane 구역이나 금지 구역에 닿으면 그 까닭."""
        for rect in keepout_rects(self.site, 0.0):
            for c, d in pairwise(strip):
                if segment_rect_distance(c, d, rect) <= half:
                    return f"the detour strip touches the keepout {rect}"
        return ""

    def _return_s(self, a, u, span: float, s: float):
        """줄 위 s부터 끝까지 격자 칸 간격으로 걸으며 처음 만나는 청소 격자 빈칸까지 거리."""
        plan = self._clean_plan
        while s <= span + 1e-9:
            cell = plan.grid.cell((a[0] + u[0] * s, a[1] + u[1] * s))
            if cell is not None and plan.free[cell[1], cell[0]]:
                return s
            s += plan.grid.res
        return None

    # ---- 우회가 끝나면 덮이지 않은 줄 칸만 빈틈으로 적고 복귀점부터 남은 줄을 잇는다 ----
    def _clean_rejoin(self, m, job, leg) -> None:
        d, job.detour = job.detour, None
        k = leg.line
        if d is not None and d.avoid:
            self._avoid_note_gaps(m, job, k, d)
            job.avoid_rounds[k] = job.avoid_rounds.get(k, 0) + 1
        elif d is not None:
            self._clean_note_gaps(m, job, k, d)
        a, b = job.segs[k]
        here = d.back if d is not None else a
        if math.dist(here, b) <= 1e-3:
            job.done.append(k)
            self._event("INFO", "CLEAN_LINE_DONE", f"line {k} ({len(job.done)}/"
                        f"{len(job.segs)})", m.name)
            return
        job.segs[k] = (here, b)
        job.queue.insert(0, k)

    def _clean_note_gaps(self, m, job, k: int, d) -> None:
        """줄 k에서 건너뛴 구간(d.s0~d.s_back) 가운데 덜 닦인 곳을 다음 바퀴의 빈틈으로 남긴다."""
        if d.s_back <= d.s0:
            return
        for gap in self._uncovered(job.segs[k], d):
            job.gaps.append(gap)
            (x0, y0), (x1, y1) = gap
            self._event("INFO", "CLEAN_GAP", f"line {k} ({x0:.3f}, {y0:.3f})-({x1:.3f}, "
                        f"{y1:.3f}), {math.dist(*gap):.2f} m left for the next lap", m.name)

    def _uncovered(self, seg, d) -> list:
        """진행점~복귀점 줄 칸 가운데 받은 위치의 청소 폭에 안 든 칸을 이은 구간들."""
        plan = self._clean_plan
        a, u, _ = self._axis(seg)
        half, step = plan.params.clean_width_m / 2, plan.grid.res
        n = max(1, math.ceil((d.s_back - d.s0) / step - 1e-9))
        runs, lo = [], None
        for i in range(n + 1):
            s = min(d.s0 + i * step, d.s_back)
            q = (a[0] + u[0] * s, a[1] + u[1] * s)
            if not d.trail or _path_gap(q, d.trail) > half:
                lo = s if lo is None else lo
                hi = s
            elif lo is not None:
                runs.append((lo, hi))
                lo = None
        if lo is not None:
            runs.append((lo, hi))
        out = []
        for lo, hi in runs:
            lo, hi = max(lo - step / 2, d.s0), min(hi + step / 2, d.s_back)
            out.append(((a[0] + u[0] * lo, a[1] + u[1] * lo), (a[0] + u[0] * hi, a[1] + u[1] * hi)))
        return out

    def _clean_release(self, m, job, ended: bool) -> None:
        """몸이 둘레에 든 지점은 기록하고, 들었다 나온 지점은 놓는다. goal이 끝나면 둘레 밖은 모두 놓는다.
        그 지점 둘레를 지나야만 나갈 수 있는 막다른 자리에서는 놓지 않는다(놓으면 남이 입구에 선다)."""
        reach, here, plan = self.params.clean_reach_m, (m.x, m.y), self._clean_plan
        for node in self.grants.nodes_of(m.name):
            if self._gap(m, node) <= reach:
                job.entered.add(node)
            elif node in job.entered or ended:
                if plan is not None and plan.shut_in(here, self.site.node_pose(node), reach):
                    # 막다른 자리를 벗어난 첫 보고에서 놓는다
                    job.entered.add(node)
                    continue
                self.grants.release_node(m.name, node)
                job.entered.discard(node)

    # ---- 조회 ----
    def clean_view(self, robot) -> dict:
        job = self._cleaners.get(robot)
        if job is None:
            return {}
        view = {"lap": job.lap, "stage": job.stage, "line": job.leg.line if job.leg else -1,
                "done": list(job.done), "deferred": sorted(job.waiting),
                "skipped": sorted(job.skipped), "lines": len(job.segs), "gaps": len(job.gaps),
                "yields": job.yields, "stuck": job.stuck_count,
                "edges": len(self._clean_plan.edges), "edges_done": list(job.edge_done)}
        if self.params.clean_avoid:  # 끄면 조회 결과도 release와 같다
            view["avoid_gaps"] = len(job.avoid_gaps)
        return view
