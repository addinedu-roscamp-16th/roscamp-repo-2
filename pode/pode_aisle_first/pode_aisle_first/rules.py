"""통로 먼저: 전역 costmap의 장애물 층을 끈 채 통로 안에서 지나가 보고, 못 지나가면 켠다.
ROS 없이 규칙만. 시각은 밖에서 넣는다(노드 시계라 sim time을 따른다).
  AISLE: 장애물 층 끔(시작). 주행 중에 stall_s 동안 progress_m 넘게 못 움직이면 DETOUR.
         사람을 기다리는 동안(waiting)은 그 시간을 멈춤으로 세지 않는다.
  DETOUR: 장애물 층 켬. 멈춘 곳에서 resume_m 넘게 벗어나거나 주행이 끝나거나 새 goal이 오면 AISLE.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

AISLE = "aisle"
DETOUR = "detour"
NONE = "none"
OBSTACLES_ON = "obstacles_on"
OBSTACLES_OFF = "obstacles_off"
# action_msgs/GoalStatus에서 끝나지 않은 상태: ACCEPTED, EXECUTING, CANCELING
ACTIVE_STATUS = (1, 2, 3)


@dataclass(frozen=True)
class Rules:
    plan_timeout_s: float = 2.5
    progress_m: float = 0.05
    stall_s: float = 5.0
    resume_m: float = 0.40
    goal_change_m: float = 0.20


@dataclass(frozen=True)
class State:
    """ref, ref_t: 진척을 재는 기준 위치와 그때 시각. stall_xy: 멈춘 곳(DETOUR에서만). reason: 마지막 모드 변경의 까닭.
    wait_t: 사람을 기다리기 시작한 시각(AISLE에서 기다리는 동안만). 기다림이 끝나면 그만큼 ref_t를 미룬다."""
    mode: str = AISLE
    ref: tuple[float, float] | None = None
    ref_t: float = 0.0
    stall_xy: tuple[float, float] | None = None
    reason: str = ""
    wait_t: float | None = None


def active_goal(entries):
    """(상태, goal id, 받아들인 시각) 목록에서 아직 끝나지 않은 goal 가운데 가장 나중에 받아들인 것의 id.
    시각이 같으면 목록에서 뒤에 있는 쪽이다. 없으면 None."""
    live = [(e[2], i, e[1]) for i, e in enumerate(entries) if e[0] in ACTIVE_STATUS]
    return max(live)[2] if live else None


def navigating(last_plan_t: float | None, now: float, rules: Rules = Rules(),
               active: bool | None = None) -> bool:
    """주행 중인지. 주행 action의 goal 상태를 받았으면 그것을 따른다(행동 트리가 복구 동작을 하는 동안에는
    경로가 오지 않아도 주행 중이다). 받은 적이 없으면 plan_timeout_s 안에 전역 경로(plan)를 받았는지로 본다."""
    if active is not None:
        return active
    return last_plan_t is not None and 0.0 <= now - last_plan_t <= rules.plan_timeout_s


def goal_changed(prev: tuple[float, float] | None, goal: tuple[float, float] | None,
                 rules: Rules = Rules()) -> bool:
    """전역 경로의 끝점이 goal_change_m 넘게 옮겨졌으면 새 goal이다. 처음 받은 경로와 빈 경로는 아니다."""
    return prev is not None and goal is not None and math.dist(prev, goal) > rules.goal_change_m


def step(state: State, now: float, xy: tuple[float, float] | None, moving: bool,
         rules: Rules = Rules(), new_goal: bool = False,
         waiting: bool = False) -> tuple[State, str]:
    """(새 상태, 할 일) 할 일은 NONE, OBSTACLES_ON, OBSTACLES_OFF.
    waiting: 로봇이 사람 앞에서 서서 기다리는 중. AISLE에서는 그동안 진척 시간을 멈추고(DETOUR로 가지 않는다),
    끝나면 기다린 만큼 기준 시각을 미뤄 기다리기 전까지 센 시간부터 다시 센다. DETOUR에는 영향이 없다."""
    # ---- 새 goal: 통로 모드에서 다시 시작한다 (앞 goal의 우회가 다음 goal로 넘어가지 않게) ----
    if new_goal:
        # 주행 중이 아닐 때 온 새 goal은 기준을 잡지 않는다 (서 있던 시간을 멈춤으로 세지 않게)
        fresh = State(ref=xy if moving else None, ref_t=now, reason="new goal")
        return fresh, (OBSTACLES_OFF if state.mode == DETOUR else NONE)
    # ---- DETOUR: 벗어났거나 주행이 끝났으면 통로 모드로 ----
    if state.mode == DETOUR:
        if not moving:
            return State(reason="navigation ended"), OBSTACLES_OFF
        if xy is not None and state.stall_xy is not None:
            away = math.dist(xy, state.stall_xy)
            if away > rules.resume_m:
                return State(ref=xy, ref_t=now, reason=f"moved {away:.2f} m"), OBSTACLES_OFF
        return state, NONE
    # ---- AISLE: 주행 중이 아니면 기준을 버리고, 위치를 모르면 판단을 미룬다 ----
    if not moving:
        return replace(state, ref=None, wait_t=None), NONE
    if waiting:
        return (state if state.wait_t is not None else replace(state, wait_t=now)), NONE
    if state.wait_t is not None:
        # 기다리기 전까지 센 시간을 지금에서 뺀다(기다리는 동안 시계가 뒤로 가도 그 시간을 잃지 않는다)
        counted = max(0.0, state.wait_t - state.ref_t)
        state = replace(state, ref_t=now - counted, wait_t=None)
    if xy is None:
        return state, NONE
    if state.ref is None or now < state.ref_t or math.dist(xy, state.ref) > rules.progress_m:
        return replace(state, ref=xy, ref_t=now), NONE
    stalled = now - state.ref_t
    if stalled >= rules.stall_s:
        return (State(mode=DETOUR, stall_xy=xy,
                      reason=f"after {stalled:.1f} s without progress"), OBSTACLES_ON)
    return state, NONE


def log_line(state: State, xy: tuple[float, float] | None) -> str:
    """모드가 바뀐 뒤 남기는 INFO 한 줄(벤치마크가 이 문구를 찾는다)."""
    if state.mode == DETOUR:
        x, y = state.stall_xy
        return f"aisle_first: detour on at ({x:.2f}, {y:.2f}) {state.reason}"
    where = "" if xy is None else f" at ({xy[0]:.2f}, {xy[1]:.2f})"
    return f"aisle_first: back to aisle mode ({state.reason}){where}"
