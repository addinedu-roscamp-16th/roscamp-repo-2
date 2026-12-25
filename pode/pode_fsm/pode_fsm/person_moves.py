# ---- 길 위 사람 앞에서 서서 기다리는 믹스인(vision_link) ----
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pode_fsm.commands import CancelNav
from pode_fsm.geometry import Point, Polyline
from pode_fsm.nav_goal import NavGoal
from pode_fsm.person_watch import UNKNOWN, WAITS_FOR, PersonParams, Seen, along_on
from pode_fsm.plan_report import reduce_path
from pode_fsm.records import Move
from pode_fsm.recovery import Obstacle

# 거리를 잴 길은 관제에 알리는 길(2 cm)보다 덜 줄인다: 모서리가 깎이면 5 cm까지 일찍 선다
NAV_TOL_M, NAV_POINTS = 0.005, 200
KEEP_M = 0.10  # 서 있는 동안은 이만큼 더 멀리까지 길 위로 본다(경계에서 섰다 갔다 하지 않게)


# ---- 앞에서 기다린 상대: 움직이면 따라가며 기다린 시간을 더한다 ----
@dataclass
class Met:
    x: float
    y: float
    at: float
    used: float = 0.0


# ---- 서서 기다리는 중 ----
@dataclass
class Hold:
    kind: str
    point: Point
    met: Met
    since: float
    used: float  # 이 상대 앞에서 전에 기다린 시간
    line: Polyline  # 선 때 달리던 길. 다시 가도 되는지도 같은 길 · 같은 폭으로 본다
    line_s: float  # 그 길에서 선 자리
    corridor: float
    seen_at: float
    still: bool = False  # 멈춘 Nav2 동작이 끝나고 로봇이 섰다


class PersonMoves:
    def _person_init(self, params: PersonParams | None) -> None:
        self.pp = params or PersonParams()
        self._hold: Hold | None = None
        self._met: list[Met] = []
        self._vision: tuple[float, tuple[Seen, ...]] | None = None
        self._nav_path: Polyline | None = None
        self._person_logs: list[str] = []

    # ---- 노드가 넣는 입력: 검출(map 틀), Nav2 목표 구간에서 따라가는 길 ----
    def see(self, now: float, items: Sequence[Seen]) -> None:
        self._vision = (now, tuple(items))
        for m in self._met:
            d = self._nearest((m.x, m.y), WAITS_FOR, self.pp.near_m)
            if d is not None:
                m.x, m.y, m.at = d.x, d.y, now
        self._met = [m for m in self._met if now - m.at <= self.pp.forget_s]

    def nav_path(self, points: Sequence[Point]) -> None:
        self._nav_path = (Polyline(reduce_path(points, NAV_TOL_M, NAV_POINTS))
                          if len(points) >= 2 else None)

    # ---- 보고: 기다리는 상대의 자리와 종류, 막은 자리의 종류 ----
    def person_obstacle(self) -> tuple[float, float, str] | None:
        h = self._hold
        return (*h.point, h.kind) if h is not None else None

    def seen_kind(self, now: float, point: Point) -> str:
        if not self._vision_fresh(now):
            return UNKNOWN
        d = self._nearest(point, None, self.pp.match_m)
        return d.kind if d is not None else UNKNOWN

    def take_person_logs(self) -> list[str]:
        out, self._person_logs = self._person_logs, []
        return out

    # ---- 검출 찾기 ----
    def _vision_fresh(self, now: float) -> bool:
        return (self.pp.enabled and self._vision is not None
                and now - self._vision[0] <= self.pp.stale_s)

    def _nearest(self, point: Point, kinds, within_m: float) -> Seen | None:
        """point에서 within_m 안의 가장 가까운 검출. kinds가 None이면 종류를 아는 것 모두."""
        found = [d for d in self._vision[1]
                 if (d.kind != UNKNOWN if kinds is None else d.kind in kinds)
                 and math.dist((d.x, d.y), point) <= within_m]
        return min(found, key=lambda d: math.dist((d.x, d.y), point), default=None)

    def _in_way(self, line: Polyline, here_s: float, corridor: float,
                more_m: float = 0.0) -> list[Seen]:
        found = []
        for d in self._vision[1]:
            along = along_on(line, here_s, (d.x, d.y), corridor, self.pp.stop_m + more_m)
            if along is not None:
                found.append((along, d))
        return [d for _, d in sorted(found, key=lambda t: t[0])]

    # ---- 지금 달리는 길: 고정 경로는 그 경로, Nav2 목표는 Nav2 길. 길을 모르면 판단하지 않는다 ----
    def _live_line(self, g, pose) -> tuple[Polyline, float, float] | None:
        if isinstance(g, Move):
            return g.route, g.s, self.pp.corridor_m
        line = self._nav_path
        if line is None or math.dist(line.points[-1], g.target[:2]) > self.p.arrival_tolerance_m:
            return None
        s, off = line.project(pose[:2])
        if off > self.p.connect_tolerance_m:
            return None
        return line, s, self.pp.corridor_m + self.pp.plan_bend_m

    def _person_can_start(self, g) -> bool:
        if (self._recovery is not None or self._blocked or self._handing_over(g)
                or getattr(self, "_peer_hold", None) is not None):
            return False  # 이미 지금 흐름이 막힘을 풀거나 다가오는 로봇 앞에 서 있다
        if isinstance(g, Move):
            return g.nav_running and g.waiting_since is None
        return isinstance(g, NavGoal) and not g.blocked

    # ---- tick: 서기, 기다리기, 이어 가기 ----
    def _watch_person(self, now: float, g, pose, speed, obstacle: Obstacle) -> list:
        if not self.pp.enabled or pose is None:
            return []
        if self._hold is not None:
            return self._person_wait(self._hold, now, g, pose, speed, obstacle)
        if not self._person_can_start(g):
            return []
        seen = self._person_ahead(now, g, pose)
        if seen is None:
            return []
        return self._person_stop(now, g, *seen)

    def _person_ahead(self, now: float, g, pose) -> tuple[tuple, Seen] | None:
        """길 위에 기다릴 사람이 있으면 (앞길, 검출). 다른 대기를 풀고 다시 가기 직전에도 본다."""
        if not self.pp.enabled or not self._vision_fresh(now):
            return None
        live = self._live_line(g, pose)
        if live is None:
            return None
        for d in self._in_way(*live):
            if d.kind in WAITS_FOR and self._met_of(d).used < self.pp.wait_s:
                return live, d
        return None

    def _met_of(self, d: Seen) -> Met:
        near = [m for m in self._met if math.dist((m.x, m.y), (d.x, d.y)) <= self.pp.near_m]
        return min(near, key=lambda m: math.dist((m.x, m.y), (d.x, d.y)),
                   default=Met(d.x, d.y, self._vision[0]))

    def _person_stop(self, now: float, g, live, d: Seen) -> list:
        line, here_s, corridor = live
        met = self._met_of(d)
        if met not in self._met:
            self._met.append(met)
        self._hold = Hold(d.kind, (d.x, d.y), met, now, met.used, line, here_s,
                          corridor, now)
        self._person_logs.append(f"VISION_STOP kind={d.kind} at=({d.x:.2f},{d.y:.2f})")
        if isinstance(g, NavGoal):
            return self._goals.pause(g)
        # 주행만 멈춘다: 늦게 오는 취소 결과는 seq가 달라 흘려보낸다
        self._nav_running = g.nav_running = False
        self._seq += 1
        g.seq = self._seq
        return [CancelNav()]

    def _person_wait(self, h: Hold, now: float, g, pose, speed, obstacle: Obstacle) -> list:
        h.met.used = h.used + now - h.since
        h.still = (h.still or self._motion_ended(now, speed)
                   or now - h.since >= self.p.retreat_stop_wait_s)
        why = self._person_over(h, now, g, pose, obstacle)
        if not why or not h.still:
            return []
        self._hold, self._stopped_since = None, None
        self._person_logs.append(
            f"VISION_GO why={why} kind={h.kind} after={now - h.since:.1f}s")
        if isinstance(g, NavGoal):
            return self._goals.send(g, now, pose)
        if obstacle(self._ahead(g, pose)):
            g.waiting_since = now  # 라이다에는 아직 있다: 지금 흐름이 기다리고 비킨다
            return []
        return self._send_rest(g, now, pose)

    # ---- 그만 기다릴 까닭: 끊김, 한도, 비킴. 없으면 빈 글 ----
    def _person_over(self, h: Hold, now: float, g, pose, obstacle: Obstacle) -> str:
        if not self._vision_fresh(now):
            return "lost"
        here_s, _ = h.line.project(pose[:2], s_min=h.line_s - self.p.track_back_m,
                                   s_max=h.line_s + self.pp.stop_m)
        found = self._in_way(h.line, here_s, h.corridor, KEEP_M)
        if isinstance(g, NavGoal) and math.dist(pose[:2], g.target[:2]) > 1e-3:
            # Nav2 길은 상대를 비켜 휘어 있다: 목표까지 곧은 줄에서도 비켜야 다시 짠 길이 빈다
            found += self._in_way(Polyline([pose[:2], g.target[:2]]), 0.0, h.corridor, KEEP_M)
        # 기다리던 자리의 검출은 잠깐 종류를 놓쳐도 그대로 있는 것으로 본다
        ways = [d for d in found if d.kind in WAITS_FOR
                or math.dist((d.x, d.y), h.point) <= self.pp.near_m]
        # 카메라는 앞 62°만 본다: 안 보여도 그 자리에 라이다가 무언가 보면 비킨 것이 아니다
        if not ways and not obstacle([h.point]):
            return "clear" if now - h.seen_at >= self.pp.clear_s else ""
        h.seen_at = now
        first = next((d for d in ways if d.kind in WAITS_FOR), None)
        if first is not None:
            h.kind, h.point = first.kind, (first.x, first.y)
        if h.met.used < self.pp.wait_s:
            return ""
        # 길 위에 함께 있던 상대 모두 기다린 것으로 친다
        for d in ways:
            met = self._met_of(d)
            met.used = max(met.used, self.pp.wait_s)
            if met not in self._met:
                self._met.append(met)
        return "limit"
