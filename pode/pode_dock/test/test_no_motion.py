"""NO_MOTION 감시 시험 (처리기록 30 · 31절). ROS 없이 돈다.

움직이라는 명령(|v| >= min_linear 또는 |w| >= min_angular)이 no_motion_window_s(1.0 s) 동안
이어졌는데 odom 이동이 기대 이동량 x no_motion_ratio(0.3)보다 작으면 NO_MOTION으로 실패한다.
"""
import math

import pytest
from conftest import DT, Sim, facing_marker
from pode_dock import fsm as F
from pode_dock import geometry as g
from pode_dock.params import DockParams

P = DockParams()
WIN, RATIO = P.no_motion_window_s, P.no_motion_ratio


def test_defaults_are_the_decided_values():
    assert (WIN, RATIO) == (1.0, 0.3)


def guard_run(cmds, speed_scale=1.0, frozen_until=0.0, phase="APPROACH", seconds=5.0,
              stop_between=None):
    """감시만 따로 돌린다. cmds(t) → Command. 로봇은 명령의 speed_scale배로 움직인다.

    frozen_until까지는 안 움직이고, stop_between=(a, b) 동안도 안 움직인다.
    처음 False가 나온 시각(목표 시작 기준)을 돌려준다. 없으면 None.
    """
    fsm = F.DockFsm(P, "WORK", 0.0)
    fsm.phase = phase
    x = y = yaw = 0.0
    t = 0.0
    while t < seconds:
        cmd = cmds(t)
        ok = fsm._motion_guard(t, F.Odom(t, x, y, yaw, 0.0, 0.0), cmd)
        if not ok:
            return t
        moving = t >= frozen_until and not (stop_between and stop_between[0] <= t < stop_between[1])
        if moving:
            x += speed_scale * cmd.v * math.cos(yaw) * DT
            y += speed_scale * cmd.v * math.sin(yaw) * DT
            yaw = g.wrap(yaw + speed_scale * cmd.w * DT)
        t = round(t + DT, 9)
    return None


def const(v, w):
    return lambda t: F.Command(v, w)


# ---- 기대 이동량과 실제 odom 이동량 비교: 직진 ----
@pytest.mark.parametrize("v", [0.01, 0.02, 0.03, -0.03])
def test_straight_moving_never_fails(v):
    assert guard_run(const(v, 0.0)) is None


@pytest.mark.parametrize("v", [0.01, 0.03, -0.03])
def test_straight_stuck_fails_after_one_window(v):
    t = guard_run(const(v, 0.0), speed_scale=0.0)
    assert t is not None and WIN - 1e-9 <= t <= WIN + DT + 1e-9


@pytest.mark.parametrize("scale, fails", [(0.31, False), (0.29, True)])
def test_straight_ratio_boundary(scale, fails):
    assert (guard_run(const(0.02, 0.0), speed_scale=scale) is not None) == fails


# ---- 기대 이동량과 실제 odom 이동량 비교: 회전 ----
@pytest.mark.parametrize("w", [0.05, 0.15, 0.25, -0.05])
def test_rotation_moving_never_fails(w):
    assert guard_run(const(0.0, w), phase="ROTATE_90") is None


@pytest.mark.parametrize("w", [0.05, -0.25])
def test_rotation_stuck_fails_after_one_window(w):
    t = guard_run(const(0.0, w), speed_scale=0.0, phase="ROTATE_90")
    assert t is not None and WIN - 1e-9 <= t <= WIN + DT + 1e-9


@pytest.mark.parametrize("scale, fails", [(0.31, False), (0.29, True)])
def test_rotation_ratio_boundary(scale, fails):
    assert (guard_run(const(0.0, 0.1), speed_scale=scale, phase="ROTATE_90") is not None) == fails


def test_straight_and_turn_together_either_motion_counts():
    # 직진 + 회전을 함께 명령: 회전만 되고 직진이 안 되는 경우는 없지만(차동 구동),
    # 둘 중 하나가 기대의 0.3 이상이면 움직인 것으로 본다
    fsm = F.DockFsm(P, "WORK", 0.0)
    fsm.phase = "APPROACH"
    t, yaw = 0.0, 0.0
    while t < 3.0:
        assert fsm._motion_guard(t, F.Odom(t, 0.0, 0.0, yaw, 0.0, 0.0), F.Command(0.02, 0.1))
        yaw += 0.1 * DT          # 제자리에서 회전만 됨
        t = round(t + DT, 9)


# ---- 정상 동작에 영향 없음 ----
@pytest.mark.parametrize("v, w", [(0.005, 0.0), (0.009, 0.0), (0.0, 0.03), (0.0, 0.049),
                                  (0.008, 0.04)])
def test_small_commands_below_floor_are_ignored(v, w):
    # 영상 다가가기의 미세 명령 · 모터 분해능 근처: 안 움직여도 실패 아님
    assert guard_run(const(v, w), speed_scale=0.0) is None


def test_slow_motor_start_is_not_a_failure():
    # 출발이 0.3 s 늦음(측정 약 0.05 s의 6배)
    assert guard_run(const(0.01, 0.0), frozen_until=0.3) is None
    assert guard_run(const(0.0, 0.05), frozen_until=0.3, phase="ROTATE_90") is None


def test_short_pause_then_resume_is_not_a_failure():
    # 망이 짧게 끊겨 watchdog으로 0.6 s 섰다가 이어 감(처리기록 29 · 31절의 짧은 단절)
    assert guard_run(const(0.03, 0.0), stop_between=(1.2, 1.8)) is None


# 구간이 1 s씩 굴러가므로, 실제로 멈춘 뒤 감지까지는 (1 - ratio) ~ (2 - ratio) s = 0.7 ~ 1.7 s.
# 따라서 0.7 s 이하 멈춤은 어느 때 멈춰도 실패가 아니고, 1.7 s 넘게 멈추면 반드시 실패한다.
@pytest.mark.parametrize("stop_at", [1.0 + 0.05 * k for k in range(20)])
def test_pause_up_to_0_65s_never_fails(stop_at):
    assert guard_run(const(0.03, 0.0), stop_between=(stop_at, stop_at + 0.65)) is None


@pytest.mark.parametrize("stop_at", [1.0 + 0.05 * k for k in range(20)])
def test_long_pause_always_fails_within_0_7_to_1_7s(stop_at):
    t = guard_run(const(0.03, 0.0), stop_between=(stop_at, 9.0))
    assert t is not None
    assert (1.0 - RATIO) - DT - 1e-9 <= t - stop_at <= (2.0 - RATIO) + DT + 1e-9


def test_sign_change_restarts_window():
    # 0.9 s 앞으로, 0.9 s 뒤로 번갈아(둘 다 안 움직임): 구간이 매번 새로 열려 실패 아님
    assert guard_run(lambda t: F.Command(0.03 if int(t / 0.9) % 2 == 0 else -0.03, 0.0),
                     speed_scale=0.0) is None


def test_phase_change_restarts_window():
    fsm = F.DockFsm(P, "WORK", 0.0)
    t = 0.0
    for phase in ("ROTATE_90", "MOVE_LATERAL", "RETURN_ROTATE", "ADJUST_FORWARD"):
        fsm.phase = phase
        for _ in range(int(0.9 / DT)):
            assert fsm._motion_guard(t, F.Odom(t, 0.0, 0.0, 0.0, 0.0, 0.0), F.Command(0.03, 0.0))
            t = round(t + DT, 9)


def test_zero_or_no_odom_closes_window():
    fsm = F.DockFsm(P, "WORK", 0.0)
    fsm.phase = "APPROACH"
    t = 0.0
    for i in range(int(5.0 / DT)):
        cmd = F.ZERO if i % 15 == 14 else F.Command(0.03, 0.0)    # 0.7 s마다 0 한 번
        odom = None if i % 17 == 16 else F.Odom(t, 0.0, 0.0, 0.0, 0.0, 0.0)
        assert fsm._motion_guard(t, odom, cmd)
        t = round(t + DT, 9)


# ---- 상태 기계 전체 ----
class StuckSim(Sim):
    """stuck_after 뒤로는 명령을 받아도 안 움직인다(망 한쪽 단절 · 바퀴 막힘)."""

    def __init__(self, *a, stuck_after=None, **kw):
        super().__init__(*a, **kw)
        self.stuck_after = stuck_after

    def tick(self, cancel=False):
        x, y, yaw, t = self.x, self.y, self.yaw, self.t
        step = super().tick(cancel)
        if self.stuck_after is not None and t >= self.stuck_after:
            self.x, self.y, self.yaw = x, y, yaw
        return step


class LagSim(Sim):
    """모터가 명령을 시간 상수 tau로 따라감(1차 지연). 정상 응답 지연 흉내."""

    def __init__(self, *a, tau=0.15, **kw):
        super().__init__(*a, **kw)
        self.tau, self.cmd = tau, F.ZERO

    def tick(self, cancel=False):
        if self.odom_on:
            self._odom = F.Odom(self.t, self.x, self.y, self.yaw, self.v, self.w)
        if self.camera_on:
            self._frame = F.Frame(self.t, self.visible())
        step = self.fsm.step(self.t, self._odom, self._frame, cancel)
        self.log.append((self.t, step.phase, step.cmd))
        if step.cmd is not None:
            self.cmd = step.cmd
        a = DT / (self.tau + DT)
        self.v += a * (self.cmd.v - self.v)
        self.w += a * (self.cmd.w - self.w)
        self.x += self.v * math.cos(self.yaw) * DT
        self.y += self.v * math.sin(self.yaw) * DT
        self.yaw = g.wrap(self.yaw + self.w * DT)
        self.t += DT
        return step


def test_fsm_fails_no_motion_when_wheels_stop_during_approach():
    marker, x, y, yaw = facing_marker(2, 0.32, 3.0)
    sim = StuckSim([marker], x, y, yaw, stuck_after=101.0)    # 목표 1 s 뒤 바퀴가 멈춤
    result = sim.run(seconds=30.0)
    assert result is not None and not result.success
    assert result.reason == F.NO_MOTION
    # 끝날 때 0 3번, 그 뒤로 아무것도 안 냄(R9 · R11)
    cmds = [c for _, _, c in sim.log]
    assert cmds[-3:] == [F.ZERO, F.ZERO, F.ZERO]
    assert sim.fsm.step(sim.t, None, None).cmd is None
    # 멈춘 뒤 0.7 ~ 1.7 s에 감지, 0 3번까지 더해 끝남
    end_t = sim.log[-1][0]
    assert end_t - 101.0 <= (2.0 - RATIO) + 4 * DT


@pytest.mark.parametrize("marker_id", [1, 2, 3])
def test_fsm_full_docking_with_motor_lag_succeeds(marker_id):
    # 모터 1차 지연 0.15 s(측정한 정지 응답 0.13 ~ 0.28 s 수준)에서도 NO_MOTION 없이 끝남
    forward = {1: 0.25, 2: 0.32, 3: 0.30}[marker_id]
    marker, x, y, yaw = facing_marker(marker_id, forward, 4.0, 0.01)
    sim = LagSim([marker], x, y, yaw)
    result = sim.run()
    assert result is not None, sim.phases()
    assert result.reason != F.NO_MOTION, (result, sim.phases())
    assert result.success, (result, sim.phases())


def test_dry_run_never_opens_window():
    marker, x, y, yaw = facing_marker(2, 0.15)
    sim = Sim([marker], x, y, yaw, params=DockParams(dry_run=True))
    result = sim.run(seconds=5.0)
    assert result is not None and result.success
    assert sim.fsm._mg is None
