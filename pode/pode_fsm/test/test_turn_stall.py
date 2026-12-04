"""nav_goal 정체 감시와 제자리 회전(ROS 없음, 로봇단 교착 처리 켬).

한쪽으로 꾸준히 도는 회전(마지막 이동 뒤 순회전의 최대 크기가 늘어남)은 진행으로 친다. 좌우로 왔다 갔다만 하는 회전, 반 바퀴를 넘는 회전은 진행이 아니다. nav_turn_one_way=False면 예전 규칙이다.
근거: results/2026-11-26/keeper_blocked/report.md 사건 1(E-1, 156° 회전) · 사건 2(E-2, 경계에서 회전 방향이 바뀜) · 사건 3(경로 뒤집힘 1.3 s 멈춤)."""
import math

import pytest
from pode_fsm.core import BLOCKED, MOVING, RECOVERING, FsmParams, PodeFsm
from pode_fsm.nav_goal import MODE_NAV_GOAL

START = (0.35, 0.30, 0.0)
STILL = (0.0, 0.0)
OLD = {"nav_turn_one_way": False}


def no_obstacle(_points):
    return False


def ready(**params):
    fsm = PodeFsm(FsmParams(**params), robot_id="pode1")
    fsm.tick(0.0, START, STILL, no_obstacle)
    return fsm


def play(fsm, target, poses):
    """0 s에 nav_goal을 보내고 (t, pose) 차례로 tick한다. 시각별 상태를 돌려준다."""
    fsm.move("g1", 0.0, "E", target, [], START, mode=MODE_NAV_GOAL)
    states = {}
    for t, pose in poses:
        fsm.heartbeat(t)
        fsm.tick(t, pose, STILL, no_obstacle)
        states[round(t, 2)] = fsm.state()
    return states


def times(t0, t1, step=0.1):
    t = t0
    while t <= t1 + 1e-9:
        yield round(t, 6)
        t += step


def first(states, state):
    return next((t for t, s in sorted(states.items()) if s == state), None)


def near(t, want):
    # 0.1 s tick의 부동소수점 경계: 한 tick 차이까지 같다고 본다
    return t is not None and abs(t - want) <= 0.1 + 1e-9


def ramped_turn(t, rate=1.0, ramp_s=0.3):
    """정지에서 ramp_s 동안 rate까지 가속한 뒤 같은 각속도로 돈 각(t초 뒤)."""
    acc = rate / ramp_s
    if t <= ramp_s:
        return 0.5 * acc * t * t
    return 0.5 * acc * ramp_s * ramp_s + rate * (t - ramp_s)


# ---- 사건 1 꼴: 느리게 다가와 목표 0.049 m 앞에서 156° 제자리 회전 ----
E1_TARGET = (1.014, 0.30, math.radians(156))


def e1_poses():
    out = [(t, (START[0] + 0.07 * t, 0.30, 0.0)) for t in times(0.1, 7.5)]
    out.append((8.3, (0.920, 0.30, 0.0)))  # 마지막 5 cm 이동(기준점 8.3 s)
    out += [(t, (0.920 + 0.0075 * k, 0.30, 0.0)) for k, t in enumerate(times(8.4, 8.9), 1)]
    out.append((9.0, (0.965, 0.30, 0.0)))  # 0.75 s 동안 4.5 cm 더 와서 섬
    turn = math.radians(156)
    for t in times(9.1, 12.5):
        out.append((t, (0.965, 0.30, min(turn, ramped_turn(t - 9.05)))))
    return out


def test_e1_a_turn_that_starts_as_the_robot_stops_is_progress():
    states = play(ready(), E1_TARGET, e1_poses())
    assert set(states.values()) == {MOVING}, states


def test_e1_the_old_rule_waits_through_the_turn_and_reports_blocked():
    states = play(ready(**OLD), E1_TARGET, e1_poses())
    assert first(states, RECOVERING) == 9.3 and first(states, BLOCKED) == 11.3, states


# ---- 사건 2 꼴: 목표 앞에서 목표 쪽으로 돌다가 경로 쪽으로 되돌고 다시 목표 쪽 ----
E2_TARGET = (1.0, 0.30, math.pi / 2)


def e2_poses():
    out = [(t, (START[0] + 0.12 * t, 0.30, -0.35)) for t in times(0.1, 4.5)]
    here = (0.955, 0.30)
    out.append((5.1, (*here, -0.35)))  # 기준점 5.1 s
    yaw = -0.35
    plan = [(0.6, +1.0), (0.15, 0.0), (0.57, +1.0), (0.5, 0.0), (1.87, -1.0), (2.55, +1.0)]
    t = 5.1
    for dur, rate in plan:
        for _ in range(round(dur / 0.01)):
            t = round(t + 0.01, 6)
            yaw += rate * 0.01
            if abs(t * 10 - round(t * 10)) < 1e-6:
                out.append((t, (*here, yaw)))
    return out


def test_e2_turning_back_and_forth_at_the_goal_is_not_progress():
    """+ 회전은 6.42 s에 끝난다(마지막 진행 tick 6.4). 되도는 회전은 순회전 최대를 늘리지 않는다: 1 s 뒤 대기, 2 s 뒤 BLOCKED."""
    states = play(ready(), E2_TARGET, e2_poses())
    assert near(first(states, RECOVERING), 7.4) and near(first(states, BLOCKED), 9.4), states


def test_e2_is_caught_no_later_than_the_old_rule():
    old = play(ready(**OLD), E2_TARGET, e2_poses())
    new = play(ready(), E2_TARGET, e2_poses())
    assert first(new, RECOVERING) <= first(old, RECOVERING)


# ---- 진짜 막힘: 움직이지도 돌지도 않음 ----
def stand_poses(jitter=0.0):
    out = [(t, (START[0] + 0.12 * t, 0.30, 0.0)) for t in times(0.1, 5.0)]
    for k, t in enumerate(times(5.1, 9.0)):
        out.append((t, (0.95, 0.30, jitter if k % 2 else -jitter)))
    return out


def test_standing_still_is_caught_at_the_same_times_by_both_rules():
    target = (1.58, 0.30, 0.0)
    old = play(ready(**OLD), target, stand_poses())
    new = play(ready(), target, stand_poses())
    assert new == old
    assert near(first(new, RECOVERING), 6.0) and near(first(new, BLOCKED), 8.0), new


def test_small_heading_noise_while_standing_is_not_progress():
    target = (1.58, 0.30, 0.0)
    assert play(ready(), target, stand_poses(jitter=0.02)) == play(ready(), target, stand_poses())


# ---- 좌우로 흔들기만 함 ----
def shake_poses(amplitude):
    out = [(t, (START[0] + 0.12 * t, 0.30, 0.0)) for t in times(0.1, 5.0)]
    period = 4 * amplitude  # 1 rad/s
    for t in times(5.1, 10.0):
        phase = ((t - 5.0) % period) / period
        tri = 4 * phase if phase < 0.25 else 2 - 4 * phase if phase < 0.75 else 4 * phase - 4
        out.append((t, (0.95, 0.30, amplitude * tri)))
    return out


@pytest.mark.parametrize("amplitude", [0.15, 0.5])
def test_shaking_left_and_right_is_caught(amplitude):
    new = play(ready(), (1.58, 0.30, 0.0), shake_poses(amplitude))
    last_new_far = 5.0 + amplitude  # 첫 반 흔들기 끝
    assert first(new, RECOVERING) <= round(last_new_far + 1.1, 2), new
    assert first(new, BLOCKED) <= round(last_new_far + 3.1, 2), new


def test_the_old_rule_counted_shaking_as_progress():
    old = play(ready(**OLD), (1.58, 0.30, 0.0), shake_poses(0.15))
    assert old[7.0] == MOVING, old


# ---- 사건 3 꼴: 경로 뒤집힘으로 1.3 s 섰다가 다시 감 ----
def flip_poses():
    out = [(t, (START[0] + 0.12 * t, 0.30, 0.0)) for t in times(0.1, 3.0)]
    out += [(t, (0.71, 0.30, 0.0)) for t in times(3.1, 4.3)]
    out += [(t, (0.71 + 0.12 * (t - 4.3), 0.30, 0.0)) for t in times(4.4, 6.0)]
    return out


def test_a_short_stand_from_a_plan_flip_is_the_same_under_both_rules():
    target = (1.58, 0.30, 0.0)
    old = play(ready(**OLD), target, flip_poses())
    new = play(ready(), target, flip_poses())
    assert new == old
    assert RECOVERING in new.values() and BLOCKED not in new.values() and new[6.0] == MOVING


# ---- 반 바퀴를 넘는 회전, 대기 중 회전 ----
def test_spinning_past_half_a_turn_is_not_progress():
    poses = [(t, (*START[:2], t)) for t in times(0.1, 8.0)]
    states = play(ready(), (START[0] - 0.6, 0.30, math.pi), poses)
    assert near(first(states, RECOVERING), 4.2) and near(first(states, BLOCKED), 6.2), states


def test_a_one_way_turn_during_the_wait_ends_it():
    target = (1.58, 0.30, 0.0)
    poses = stand_poses()[:61]  # 6.1 s에 대기 시작
    poses += [(t, (0.95, 0.30, 0.1 * k)) for k, t in enumerate(times(6.2, 6.8), 1)]
    states = play(ready(), target, poses)
    assert states[6.1] == RECOVERING and states[6.8] == MOVING, states


def test_a_stop_after_a_turn_ended_the_wait_is_caught_like_a_new_stand():
    """회전으로 대기가 풀린 뒤 다시 서면, 그 회전 뒤 1 s에 다시 대기하고 2 s 뒤 BLOCKED다(양보 한 번을 회전이 쓰지 않음)."""
    target = (1.58, 0.30, 0.0)
    poses = stand_poses()[:61]  # 6.0 s에 대기 시작
    poses += [(t, (0.95, 0.30, 0.1 * k)) for k, t in enumerate(times(6.2, 6.4), 1)]
    poses += [(t, (0.95, 0.30, 0.3)) for t in times(6.5, 12.0)]
    states = play(ready(), target, poses)
    assert states[6.3] == MOVING, states
    again = first({t: s for t, s in states.items() if t > 6.3}, RECOVERING)
    blocked = first(states, BLOCKED)
    assert near(again, 7.4) and near(blocked, 9.4), states


def test_the_long_blocked_clock_ignores_turns_so_the_fleet_stall_watch_stays_later():
    """양보를 못 하는 자리(로봇단 교착 처리 끔)에서 3 s 섰다가 3 s 돌아도 BLOCKED는 마지막 이동 뒤 blocked_after_s다.
    관제 멈춤 감시(stall_s 12 s, blocked_after_s보다 2 s 길게)가 로봇 BLOCKED보다 먼저 goal을 취소하지 않게 한다."""
    target = (START[0] - 0.6, 0.30, math.pi)
    poses = [(t, (*START[:2], 0.0)) for t in times(0.1, 3.0)]
    poses += [(t, (*START[:2], t - 3.0)) for t in times(3.1, 6.0)]
    poses += [(t, (*START[:2], 3.0)) for t in times(6.1, 13.0)]
    new = play(ready(local_yield=False), target, poses)
    old = play(ready(local_yield=False, **OLD), target, poses)
    assert new == old and near(first(new, BLOCKED), 10.0), (old, new)


def test_the_first_wait_comes_within_six_seconds_of_the_last_move():
    """마지막 이동 뒤 0.8 s 섰다가 0.5 rad/s로 천천히 한쪽으로 돌아도, 첫 대기는 이동 뒤 약 6 s(tick 한 번 안팎) 안이다(첫 회전 1 s 안 + 창 4 s + 섬 1 s)."""
    target = (START[0] - 0.6, 0.30, math.pi)
    poses = [(t, (START[0] + 0.12 * t, 0.30, 0.0)) for t in times(0.1, 5.0)]
    here = (START[0] + 0.12 * 5.0 + 0.06, 0.30)
    poses += [(t, (*here, 0.0)) for t in times(5.1, 5.9)]  # 5.1 s에 마지막 이동
    poses += [(t, (*here, 0.5 * (t - 5.9))) for t in times(6.0, 14.0)]
    states = play(ready(), target, poses)
    waited = first(states, RECOVERING)
    assert waited is not None and waited - 5.1 <= 6.0 + 0.1 + 1e-9, states
    assert waited - 5.1 > 5.0, "창이 첫 회전부터라 예전 상한 5 s를 넘을 수 있다"


def growing_shake_poses():
    """5.1 s부터 1 rad/s로 +0.1 → −0.2 → +0.3 → … 처럼 흔들 때마다 진폭이 커진다."""
    out = [(t, (START[0] + 0.12 * t, 0.30, 0.0)) for t in times(0.1, 5.0)]
    here = (START[0] + 0.12 * 5.0 + 0.06, 0.30)
    yaw, t, k = 0.0, 5.1, 0
    out.append((t, (*here, yaw)))
    while t < 12.0:
        peak = (-1) ** k * 0.1 * (k + 1)
        step = 0.01 if peak > yaw else -0.01
        while abs(peak - yaw) > 1e-9 and t < 12.0:
            yaw, t = round(yaw + step, 6), round(t + 0.01, 6)
            if abs(t * 10 - round(t * 10)) < 1e-6:
                out.append((t, (*here, yaw)))
        k += 1
    return out


def test_a_shake_that_grows_each_swing_is_caught_within_the_window():
    """진폭이 커지는 흔들기는 흔들 때마다 순회전 최대를 늘려 진행으로 세인다(되돌림을 끝으로 보면 실물의 "돌고 조금 되돌고 다시 돌아 출발"을 막힘으로 잡는다).
    그래도 창(처음 센 tick 5.2 s부터 4 s) 뒤 1 s 안에 대기한다. 이 입력에서는 예전 규칙보다 늦지 않다."""
    new = play(ready(), (1.58, 0.30, 0.0), growing_shake_poses())
    old = play(ready(**OLD), (1.58, 0.30, 0.0), growing_shake_poses())
    # 세지 않으면 마지막 이동(5.1 s) 뒤 1 s에 대기다: 그보다 늦으면 흔들기를 진행으로 센 것이다
    assert first(new, RECOVERING) > 6.1 + 0.1 + 1e-9, new
    assert first(new, RECOVERING) <= 5.2 + 4.0 + 1.0 + 0.1 + 1e-9, new
    assert first(new, RECOVERING) <= first(old, RECOVERING), (old, new)
    assert BLOCKED in new.values(), new
