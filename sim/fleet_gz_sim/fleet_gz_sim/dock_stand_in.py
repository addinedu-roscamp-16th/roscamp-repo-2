"""시뮬 전용 도크 대역(sim_dock_stub)의 판정과 켜도 되는지 검사. ROS 없이 돈다.
스테이션 도크: 로봇은 움직이지 않고, 도크 지점에 놓인 실제 위치를 재서
APPROACH, ALIGN, DONE 피드백과 결과를 낸다.
주차 칸 마커 도킹(지도에 dock_markers가 있을 때): 앞 자리에서 실물 도킹 노드 순서대로
마커 쪽으로 다가가고, 제자리에서 돌고, 후진해 칸에 선다(park_plan, park_step).
Gazebo 시각(use_sim_time)과 isolation.py를 통과한 망에서만 켜진다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml
from fake_robots.dock_wait import dock_outcome, dock_phase  # noqa: F401 - stand_in_node가 쓴다
from fleet_core.fleet_map.fleet_map import BODY_RADIUS_M
from fleet_core.fleet_map.geometry import point_rect_distance, wall_gap

from fleet_gz_sim.isolation import problems as isolation_problems

PARK_MARKER = 2  # 주차 마커 ID(fleet_map markers.PARK)
PARK_SPEED_MPS = 0.05  # 주차 도킹 직진 상한
PARK_MIN_MPS = 0.01
PARK_TURN_RADPS = 0.6  # 주차 도킹 회전 상한
PARK_MIN_RADPS = 0.15
PARK_AT_M = 0.005  # 진행 방향 남은 거리가 이 안이면 그 단계 끝
PARK_YAW_RAD = math.radians(2.0)  # 제자리 회전 끝
PARK_LIMIT_S = 30.0  # Gazebo 시간으로 이만큼 안에 못 끝내면 멈추고 실패한다
_K_V, _K_YAW, _K_LAT, _K_TURN = 1.0, 2.0, 10.0, 1.5
_LAT_MAX_RAD = 0.35


@dataclass(frozen=True)
class ParkPlan:
    turn: tuple[float, float]  # 다가가기가 끝나는 자리(카메라~마커 park camera_m)
    end: tuple[float, float]   # 칸(P-n)
    face: float                # 앞 자리에서 마커를 보는 방향
    end_yaw: float             # 칸에서 보는 방향(마커 반대쪽)


def park_plan(site, dock_id: str) -> ParkPlan | None:
    """주차 칸 마커 도킹의 자리들. 주차 칸이 아니거나 지도에 마커 표가 없으면 None."""
    front = getattr(site, "fronts", {}).get(dock_id)
    if dock_id not in site.parking or front is None or front.marker != PARK_MARKER:
        return None
    reverse_m = float(yaml.safe_load(site.source_text)["dock_markers"]["park"]["reverse_m"])
    ex, ey = site.node_pose(dock_id)
    end_yaw = site.nodes[dock_id].yaw
    turn = (ex + reverse_m * math.cos(end_yaw), ey + reverse_m * math.sin(end_yaw))
    return ParkPlan(turn=turn, end=(ex, ey), face=front.yaw, end_yaw=end_yaw)


def _clamp(value: float, top: float) -> float:
    return max(-top, min(top, value))


def _track(pose, goal, heading: float, forward: bool) -> tuple[float, float, float]:
    """heading을 보고 goal까지 곧게(앞이나 뒤로) 간다. (v, w, 진행 방향 남은 거리 절댓값)"""
    move = heading if forward else heading + math.pi
    dx, dy = goal[0] - pose[0], goal[1] - pose[1]
    along = dx * math.cos(move) + dy * math.sin(move)
    if along < 0:  # goal을 지났다: 반대로 되돌아간다
        move, along, forward = move + math.pi, -along, not forward
    side = -dx * math.sin(move) + dy * math.cos(move)
    facing = pose[2] if forward else pose[2] + math.pi  # 뒤로 갈 때는 뒤를 앞으로 보고 계산한다
    want = move + _clamp(_K_LAT * side, _LAT_MAX_RAD)
    w = _clamp(_K_YAW * math.remainder(want - facing, math.tau), PARK_TURN_RADPS)
    speed = min(PARK_SPEED_MPS, max(PARK_MIN_MPS, _K_V * along))
    return (speed if forward else -speed), w, along


def park_step(plan: ParkPlan, phase: str, pose) -> tuple[str, float, float]:
    """한 주기 명령. phase: approach -> turn -> reverse -> done. (다음 phase, v m/s, w rad/s)"""
    if phase == "approach":
        v, w, left = _track(pose, plan.turn, plan.face, True)
        if left > PARK_AT_M:
            return phase, v, w
        phase = "turn"
    if phase == "turn":
        err = math.remainder(plan.end_yaw - pose[2], math.tau)
        if abs(err) > PARK_YAW_RAD:
            rate = min(PARK_TURN_RADPS, max(PARK_MIN_RADPS, _K_TURN * abs(err)))
            return phase, 0.0, math.copysign(rate, err)
        phase = "reverse"
    if phase == "reverse":
        v, w, left = _track(pose, plan.end, plan.end_yaw, False)
        if left > PARK_AT_M:
            return phase, v, w
    return "done", 0.0, 0.0


def body_gaps(site, xy) -> tuple[float, float]:
    """기록 전용: (진열대까지 틈, 벽까지 틈) m. 몸은 반지름 BODY_RADIUS_M 원, 겹치면 음수.

    진열대는 지도 shelves와 sim_shelves를 모두 본다(fleet_core coverage와 같다)."""
    shelves = dict.fromkeys(tuple(r) for r in (*site.shelves, *site.sim_shelves))
    shelf = min((point_rect_distance(r, *xy) for r in shelves), default=math.inf)
    return shelf - BODY_RADIUS_M, wall_gap(site.bounds(), *xy) - BODY_RADIUS_M


def park_feedback(phase: str) -> str:
    """주차 도킹 단계를 스테이션 도크와 같은 피드백 단계로."""
    return {"approach": "APPROACH", "done": "DONE"}.get(phase, "ALIGN")


class ClockWatch:
    """limit_s 실제 초 동안 Gazebo 시각이 멈췄는지 알려 준다."""

    def __init__(self, limit_s: float):
        self.limit_s = limit_s
        self._sim: float | None = None
        self._since = 0.0

    def stalled(self, sim_now: float, wall_now: float) -> bool:
        if self._sim is None or sim_now != self._sim:
            self._sim, self._since = sim_now, wall_now
            return False
        return wall_now - self._since > self.limit_s


def dock_done(elapsed: float, duration: float) -> bool:
    """도크 목표를 끝내도 되는지: duration_s가 지났고 목표 이후 Gazebo 시각이 움직였어야 한다."""
    return elapsed > 0.0 and elapsed >= duration


def stub_may_answer(ros_time_active: bool, now_s: float) -> bool:
    """Gazebo 시각이 흐르는 동안에만 도크 목표에 답한다."""
    return ros_time_active and now_s > 0.0


def dock_stub_problems(use_sim_time: bool, env: Mapping[str, str], *, rmw: str | None = None,
                       workdir: Path | None = None) -> list[str]:
    """도크 대역을 켜면 안 되는 이유 목록. 비면 켜도 된다."""
    found = [] if use_sim_time else ["use_sim_time is false: the dock stub runs only on "
                                     "Gazebo time"]
    return found + isolation_problems(env, rmw=rmw, workdir=workdir)


def require_dock_stub_allowed(use_sim_time: bool, env: Mapping[str, str], *,
                              rmw: str | None = None, workdir: Path | None = None) -> None:
    found = dock_stub_problems(use_sim_time, env, rmw=rmw, workdir=workdir)
    if found:
        raise RuntimeError("sim_dock_stub refused:\n  " + "\n  ".join(found))
