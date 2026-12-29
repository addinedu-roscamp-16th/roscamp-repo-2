"""fsm.py 시험 (도킹 문서 4.7). 가짜 시계와 Sim으로 상태 기계를 돌린다."""
import dataclasses
import math
import threading

import pytest
from conftest import DT, Marker, Sim, facing_marker, make_pose
from pode_dock import fsm as F
from pode_dock.params import DockParams

ZERO = F.ZERO


def sim_facing(marker_id, forward, heading_deg=0.0, left_offset=0.0, **kw):
    marker, x, y, yaw = facing_marker(marker_id, forward, heading_deg, left_offset)
    return Sim([marker], x, y, yaw, **kw)


def assert_limits(sim):
    p = sim.p
    for _, _, cmd in sim.log:
        if cmd is None:
            continue
        w_max = p.max_angular_side if sim.fsm.marker_id == 1 else p.max_angular_park
        assert abs(cmd.v) <= p.max_linear + 1e-12
        assert abs(cmd.w) <= w_max + 1e-12


# ---- R3 ----
def test_select_marker_in_fsm_uses_dock_markers():
    p = DockParams(dock_markers=["WORK:3"])
    markers = [Marker(2, 0.30, 0.0, math.pi), Marker(3, 0.30, 0.05, math.pi)]
    sim = Sim(markers, params=p)
    sim.tick()
    assert sim.fsm.marker_id == 3
    sim2 = Sim(markers)   # 지정 없음 → 가장 정면인 ID 2
    sim2.tick()
    assert sim2.fsm.marker_id == 2


# ---- R6a ID 3 ----
def test_id3_front_finish():
    sim = sim_facing(3, 0.30)
    result = sim.run()
    assert result is not None and result.success, result
    phases = sim.phases()
    assert "APPROACH" in phases and "ADJUST_FORWARD" in phases and phases[-1] == "SETTLE"
    assert "ROTATE_180" not in phases and "REVERSE_PARKING" not in phases
    assert "ROTATE_90" not in phases   # 옆 오차 0 → 옆 이동 건너뜀
    assert math.isclose(sim.min_forward, 0.10, abs_tol=0.0051)    # 0.10에서 옆 위치를 잼
    assert math.isclose(sim.forward_to(3), 0.18, abs_tol=0.0051)  # 0.18에서 끝남
    assert_limits(sim)


@pytest.mark.parametrize("heading_deg, left_offset", [(0.0, 0.0), (4.0, 0.0), (-3.0, 0.01)])
def test_id3_error_matches_truth(heading_deg, left_offset):
    sim = sim_facing(3, 0.30, heading_deg, left_offset)
    result = sim.run()
    assert result.success, result
    # 이상적 끝 자세: 마커(원점, 면은 −x) 앞 0.18 m, 마커를 봄(yaw 0)
    true_x, true_y = sim.x - (-0.18), sim.y
    true_yaw = math.degrees(sim.yaw)
    assert math.isclose(result.error_x_cm, true_x * 100, abs_tol=0.2)
    assert math.isclose(result.error_y_cm, true_y * 100, abs_tol=0.2)
    assert math.isclose(result.error_yaw_deg, true_yaw, abs_tol=0.3)


def _phase_after_approach(heading_deg):
    sim = sim_facing(3, 0.10, heading_deg)
    while sim.fsm.phase in ("SEARCH", "WAIT_MARKER", "APPROACH") and sim.t < 110:
        sim.tick()
    return sim.fsm.phase


def test_id3_side_skip():
    # 옆 위치 side = l·cos h − f·sin h. f = 0.10, l = 0이면 side = −0.10·sin h
    skip_h = -math.degrees(math.asin(0.005 / 0.10))    # side = 5.0 mm
    move_h = -math.degrees(math.asin(0.0051 / 0.10))   # side = 5.1 mm
    assert _phase_after_approach(skip_h) == "FINAL_HEADING_ALIGN"
    assert _phase_after_approach(move_h) == "ROTATE_90"


# ---- R6 ID 2 ----
def test_id2_parking_full_sequence():
    sim = sim_facing(2, 0.32, heading_deg=6.0)
    result = sim.run()
    assert result is not None and result.success, result
    phases = sim.phases()
    order = ["APPROACH", "ROTATE_90", "MOVE_LATERAL", "RETURN_ROTATE", "FINAL_HEADING_ALIGN",
             "ADJUST_FORWARD", "ROTATE_180", "REVERSE_PARKING", "SETTLE"]
    assert [ph for ph in phases if ph in order] == order
    # 마커를 등지고 섬: 로봇 방향이 마커 면 방향(π)과 같다
    assert abs(math.degrees(math.remainder(sim.yaw - math.pi, math.tau))) < 4.0
    assert_limits(sim)
    # 결과 오차(R8 추정)가 시뮬의 실제 오차와 맞는다.
    # 이상적 끝 자세: 마커 앞 0.15 − 후진 0.08, 마커를 등짐
    ideal_x, ideal_yaw = -(0.15 - 0.08), math.pi
    dx, dy = sim.x - ideal_x, sim.y
    c, s = math.cos(ideal_yaw), math.sin(ideal_yaw)
    true_x, true_y = dx * c + dy * s, -dx * s + dy * c
    true_yaw = math.degrees(math.remainder(sim.yaw - ideal_yaw, math.tau))
    assert math.isclose(result.error_x_cm, true_x * 100, abs_tol=0.3)
    assert math.isclose(result.error_y_cm, true_y * 100, abs_tol=0.3)
    assert math.isclose(result.error_yaw_deg, true_yaw, abs_tol=0.5)


# ---- R5 ID 1 ----
def test_id1_visual_approach():
    sim = sim_facing(1, 0.20, left_offset=-0.02)   # 마커가 로봇 기준 왼쪽 → 지금 코드 lateral −
    sim.tick()                                       # 고르기(0 한 번)
    assert sim.fsm.marker_id == 1
    sim.tick()
    t, phase, cmd = sim.log[-1]
    values = sim.fsm.id1_values
    bearing = math.atan2(values.lateral, values.forward)
    assert phase == "APPROACH"
    assert math.copysign(1, cmd.w) == math.copysign(1, -bearing)
    assert abs(cmd.w) <= 0.15
    # 옆 +0.02 m(마커가 오른쪽에 보임)이면 시계 방향(음수) 회전, 0.15 rad/s 이하
    right = sim_facing(1, 0.20, left_offset=0.02)
    right.tick()
    right.tick()
    assert math.isclose(right.fsm.id1_values.lateral, 0.02)
    assert -0.15 <= right.log[-1][2].w < 0
    # 허용 범위에 0.5 s 머물면 ALIGN_WALL
    near = sim_facing(1, 0.10, heading_deg=10.0)
    while near.fsm.phase in ("SEARCH", "APPROACH") and near.t < 102:
        near.tick()
    assert near.fsm.phase == "ALIGN_WALL"
    assert 0.5 <= near.t - 100.0 <= 0.5 + 4 * DT


def test_id1_side_docking_full_sequence():
    sim = sim_facing(1, 0.25, heading_deg=15.0)
    result = sim.run()
    assert result is not None and result.success, result
    order = ["APPROACH", "ALIGN_WALL", "MOVE_WALL", "TURN_SIDE", "MOVE_SIDE", "SETTLE"]
    assert [ph for ph in sim.phases() if ph in order] == order
    assert_limits(sim)
    # 이상적 끝 자세: begin_side의 식을 마커 기준 참값(벽까지 앞 거리 · 방향)으로 계산한 자세
    f_true, h = 0.10, math.radians(15.0)
    wall_x = -0.06                                       # 마커 면(x = 0)에서 WALL_GAP 앞
    side = abs(f_true * math.sin(h)) + 0.03              # 지금 코드의 side_move 식
    ideal_y = -f_true * math.sin(h) + side               # h > 0 → 왼쪽(반시계 90°)으로 감
    true_x, true_y = sim.x - wall_x, sim.y - ideal_y     # 끝 방향 = +90°
    ex_true, ey_true = true_y, -true_x
    assert math.isclose(result.error_x_cm, ex_true * 100, abs_tol=0.3)
    assert math.isclose(result.error_y_cm, ey_true * 100, abs_tol=0.3)


def test_search_guard():
    # 영상이 끊김 → 돌지 않고 CAMERA_LOST
    sim = sim_facing(1, 0.20)
    for _ in range(5):
        sim.tick()
    sim.camera_on = False
    result = sim.run(seconds=5)
    assert result.reason == "CAMERA_LOST" and not result.success
    assert all(c is None or c.w == 0.0 for _, ph, c in sim.log[5:])
    # 마지막 앞 거리가 목표 + 허용 오차 이하에서 마커를 놓침 → 돌지 않고 MARKER_NOT_FOUND
    near = sim_facing(1, 0.104)
    for _ in range(3):
        near.tick()
    n = len(near.log)
    near.markers.clear()
    result = near.run(seconds=5)
    assert result.reason == "MARKER_NOT_FOUND"
    assert all(c is None or c.w == 0.0 for _, _, c in near.log[n:])
    # 멀리서 놓치면 지금 코드처럼 돌며 다시 찾는다(마지막 방향 쪽 먼저)
    far = sim_facing(1, 0.30, left_offset=0.03)
    for _ in range(3):
        far.tick()
    n = len(far.log)
    far.markers.clear()
    for _ in range(10):
        far.tick()
    turns = [c.w for _, _, c in far.log[n:] if c is not None and c.w != 0.0]
    assert turns and all(math.isclose(abs(w), 0.10) for w in turns)


def test_id1_too_close_fails_without_reverse():
    sim = sim_facing(1, 0.08)
    result = sim.run(seconds=5)
    assert result.reason == "TOO_CLOSE"
    assert all(c is None or c.v >= 0.0 for _, _, c in sim.log)


# ---- R1 ----
def test_single_goal_lock():
    lock = F.GoalLock()
    assert lock.try_acquire()
    assert not lock.try_acquire()
    lock.release()
    assert lock.try_acquire()
    lock.release()
    # 거의 동시에 둘: 하나만 받는다
    wins = []
    barrier = threading.Barrier(8)

    def grab():
        barrier.wait()
        wins.append(lock.try_acquire())

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert wins.count(True) == 1


# ---- R7 · R9 · R11 ----
def test_fsm_quiet_after_result():
    sim = sim_facing(3, 0.25)
    result = sim.run()
    assert result.success
    n = len(sim.log)
    for _ in range(40):
        step = sim.tick()
        assert step.cmd is None and step.result is None
    assert len(sim.log) == n + 40
    # 끝나기 직전: 0 속도 3번 뒤 결과
    settle = [c for _, ph, c in sim.log[:n] if ph == "SETTLE"]
    assert settle[:3] == [ZERO, ZERO, ZERO] and all(c is None for c in settle[3:])


def test_fsm_quiet_after_failure():
    sim = sim_facing(2, 0.30)
    for _ in range(10):
        sim.tick()
    sim.odom_on = False
    result = sim.run(seconds=3)
    assert result.reason == "ODOM_LOST"
    cmds = [c for _, _, c in sim.log]
    last = max(i for i, c in enumerate(cmds) if c is not None)
    assert cmds[last - 2:last + 1] == [ZERO, ZERO, ZERO]
    for _ in range(20):
        assert sim.tick().cmd is None


# ---- R10 ----
def test_fsm_cancel():
    sim = sim_facing(2, 0.30)
    for _ in range(20):
        sim.tick()
    assert sim.fsm.phase == "APPROACH" and sim.log[-1][2].v > 0
    step = sim.tick(cancel=True)
    assert step.cmd == ZERO and step.result is None
    s2, s3 = sim.tick(), sim.tick()
    assert s2.cmd == ZERO and s3.cmd == ZERO
    assert s3.result is not None and not s3.result.success and s3.result.reason == "CANCELED"
    assert sim.tick().cmd is None


# ---- R2 · R13 · R14 ----
def test_fsm_odom_lost():
    sim = sim_facing(2, 0.30)
    for _ in range(20):
        sim.tick()
    sim.odom_on = False
    lost_at = sim.t
    result = None
    while result is None:
        step = sim.tick()
        result = step.result
        if sim.t - lost_at <= 0.5 - DT:
            assert step.result is None
    assert result.reason == "ODOM_LOST" and not result.success
    assert sim.t - lost_at <= 0.5 + 4 * DT


@pytest.mark.parametrize("missing, reason", [("odom", "ODOM_LOST"), ("camera", "CAMERA_LOST")])
def test_start_needs_odom_and_camera(missing, reason):
    sim = sim_facing(2, 0.30)
    if missing == "odom":
        sim.odom_on = False
    else:
        sim.camera_on = False
    result = sim.run(seconds=3)
    assert result.reason == reason
    assert 1.0 <= sim.t - 100.0 <= 1.0 + 5 * DT
    assert all(c is None or c == ZERO for _, _, c in sim.log)


def test_initial_search_times_out_without_marker():
    sim = Sim([Marker(2, -1.0, 0.0, 0.0)])   # 뒤에 있어 보이지 않음
    result = sim.run(seconds=40)
    assert result.reason == "MARKER_NOT_FOUND"
    assert 29.0 <= sim.t - 100.0 <= 31.0
    turns = [c.w for _, ph, c in sim.log if ph == "SEARCH" and c is not None and c.w != 0.0]
    assert turns[0] < 0 and turns[-1] > 0   # 처음 10 s는 시계 방향, 그 뒤 반대


def test_goal_timeout():
    p = dataclasses.replace(DockParams(), goal_timeout_s=2.0)
    sim = Sim([Marker(2, -1.0, 0.0, 0.0)], params=p)
    result = sim.run(seconds=5)
    assert result.reason == "TIMEOUT"


def test_failure_reports_last_measurement():
    sim = sim_facing(2, 0.30, left_offset=0.0)
    for _ in range(10):
        sim.tick()
    sim.odom_on = False
    result = sim.run(seconds=3)
    # 0.30 m에서 목표 0.15 m: 0.15 m 덜 감 → 로봇 기준 앞 오차 약 −15 cm
    assert result.error_x_cm < -10.0


def test_frame_from_marker_values_is_consistent():
    # make_pose → marker_values 왕복(시험 도우미 확인)
    from pode_dock import geometry as g
    v = g.marker_values(make_pose(1, 0.123, -0.004, math.radians(-7.0)))
    assert math.isclose(v.forward, 0.123) and math.isclose(v.lateral, -0.004)
    assert math.isclose(math.degrees(v.heading), -7.0, abs_tol=1e-9)


# ================= dry_run MEASURE (S4) =================
DRY = dataclasses.replace(DockParams(), dry_run=True)
T0 = 100.0


def dry_sim(marker_id=2, forward=0.15, heading_deg=0.0, left_offset=0.0, **changes):
    p = dataclasses.replace(DRY, **changes)
    return sim_facing(marker_id, forward, heading_deg, left_offset, params=p)


def assert_dry_commands(sim):
    """dry_run: 낸 명령은 모두 0이고, 끝날 때 0이 3번, 그 뒤로는 내지 않는다."""
    cmds = [c for _, _, c in sim.log]
    assert all(c is None or c == ZERO for c in cmds)
    last = max(i for i, c in enumerate(cmds) if c is not None)
    assert cmds[last - 2:last + 1] == [ZERO, ZERO, ZERO]
    for _ in range(20):
        assert sim.tick().cmd is None


@pytest.mark.parametrize("marker_id, target", [(1, 0.10), (2, 0.15), (3, 0.18)])
def test_dry_run_measure_success(marker_id, target):
    # 0.20 m 앞, 왼쪽 1 cm, 반시계 4°: 마커 ID별 목표 거리로 오차(R8 (나))를 낸다(D1)
    sim = dry_sim(marker_id, 0.20, heading_deg=4.0, left_offset=0.01)
    result = sim.run(seconds=5)
    assert result.success and result.reason == "" and result.phase == "MEASURE"
    assert sim.phases() == ["MEASURE"]
    assert sim.fsm.marker_id == marker_id and sim.fsm.measured_count == 8
    # 기대값: 이상적 자세(마커 면에 수직, target 거리)에서 로봇이 벗어난 양
    h = math.radians(4.0)
    rx, ry = -0.20 * math.cos(h), -0.20 * math.sin(h) + 0.01   # 로봇 위치(마커가 원점)
    dx, dy = rx - (-target), ry
    assert result.error_x_cm == pytest.approx(dx * 100, abs=1e-6)
    assert result.error_y_cm == pytest.approx(dy * 100, abs=1e-6)
    assert result.error_yaw_deg == pytest.approx(4.0, abs=1e-6)
    # 멈춘 뒤 0.4 s부터 20 Hz로 8장 → 약 0.75 s에 측정 끝, 0 속도 3번 뒤 결과
    assert 0.75 <= sim.t - T0 <= 0.95
    assert_dry_commands(sim)


def frame_at(stamp, forward, marker_id=2):
    return F.Frame(stamp, (make_pose(marker_id, forward, 0.0, 0.0),))


def odom_at(stamp):
    return F.Odom(stamp, 0.0, 0.0, 0.0, 0.0, 0.0)


def drive(fsm, frames, until, latency=0.0, cancel_at=None):
    """20 Hz 제어 주기. frames: 시각 → Frame 함수(None이면 영상 없음). 결과와 명령 목록."""
    cmds = []
    t = T0
    frame = None
    while t <= until:
        new = frames(t - latency)
        if new is not None:
            frame = new
        step = fsm.step(t, odom_at(t), frame, cancel_at is not None and t >= cancel_at)
        cmds.append(step.cmd)
        if step.result is not None:
            return step.result, t, cmds
        t = round(t + DT, 6)
    return None, t, cmds


def test_dry_run_window_drops_frames_before_settle():
    # 멈춘 뒤 0.4 s 안의 영상(0.30 m)은 버리고, 그 뒤 영상(0.15 m)만 센다
    fsm = F.DockFsm(DRY, "WORK", T0)
    result, _, _ = drive(fsm, lambda t: frame_at(t, 0.30 if t < T0 + 0.4 - 1e-9 else 0.15),
                         until=T0 + 5)
    assert result.success and result.error_x_cm == pytest.approx(0.0, abs=1e-6)


def test_dry_run_frame_from_before_goal_is_not_counted():
    # 목표 전에 받은 영상 하나가 계속 최신으로 남아 있으면: 세지 않고, 0.3 s 뒤 CAMERA_LOST
    fsm = F.DockFsm(DRY, "WORK", T0)
    old = frame_at(T0 - 0.1, 0.15)
    result, t, cmds = drive(fsm, lambda t: old, until=T0 + 5)
    assert result.reason == "CAMERA_LOST" and fsm.measured_count == 0
    assert t - T0 <= 0.25 + 3 * DT
    assert all(c is None or c == ZERO for c in cmds)


def test_dry_run_counts_each_frame_once():
    # 영상은 10 Hz, 제어는 20 Hz: 같은 영상을 두 주기 보지만 한 번만 센다.
    # 두 번 셌다면 4장째(0.7 s)에 끝났을 것이다
    fsm = F.DockFsm(DRY, "WORK", T0)

    def frames(t):
        k = round((t - T0) / 0.1, 6)
        return frame_at(t, 0.15) if k == int(k) else None

    result, t, _ = drive(fsm, frames, until=T0 + 5)
    assert result.success and fsm.measured_count == 8
    assert t - T0 >= 0.4 + 0.7   # 8번째 영상은 1.1 s, 그 뒤 0 속도 3번


def test_dry_run_stale_frame_is_not_used():
    # 받은 지 0.35 s 지난 영상(image_timeout_s 0.3 s 초과)만 오면 세지 않고 CAMERA_LOST
    fsm = F.DockFsm(DRY, "WORK", T0)
    result, _, _ = drive(fsm, lambda t: frame_at(t, 0.15), until=T0 + 5, latency=0.35)
    assert result.reason == "CAMERA_LOST" and fsm.measured_count == 0


@pytest.mark.parametrize("seen, ok", [(4, False), (5, True), (7, True)])
def test_dry_run_min_frames(seen, ok):
    # 2 s 안에 마커가 보인 영상이 seen장뿐(나머지 영상에는 마커 없음)
    fsm = F.DockFsm(DRY, "WORK", T0)
    shown = {round(T0 + 0.5 + 0.2 * i, 6) for i in range(seen)}

    def frames(t):
        t = round(t, 6)
        return frame_at(t, 0.15) if t in shown else F.Frame(t, ())

    result, t, cmds = drive(fsm, frames, until=T0 + 5)
    assert fsm.measured_count == seen
    if ok:
        assert result.success
    else:
        assert not result.success and result.reason == "MARKER_NOT_FOUND"
    # 측정 시간(0.4 s + 2.0 s)이 끝날 때 판정
    assert 2.4 <= t - T0 <= 2.4 + 3 * DT
    assert all(c is None or c == ZERO for c in cmds)


def test_dry_run_no_rotation_without_marker():
    # 마커가 보이지 않아도 찾기 회전(R4)을 하지 않는다
    p = dataclasses.replace(DRY)
    sim = Sim([Marker(2, -1.0, 0.0, 0.0)], params=p)   # 뒤에 있어 보이지 않음
    result = sim.run(seconds=5)
    assert result.reason == "MARKER_NOT_FOUND" and result.phase == "MEASURE"
    assert (result.error_x_cm, result.error_y_cm, result.error_yaw_deg) == (0.0, 0.0, 0.0)
    assert_dry_commands(sim)


@pytest.mark.parametrize("sensor, reason, limit", [("camera", "CAMERA_LOST", 0.3),
                                                   ("odom", "ODOM_LOST", 0.5)])
def test_dry_run_sensor_lost_while_measuring(sensor, reason, limit):
    sim = dry_sim(2, 0.15, measure_frames=100)   # 다 모으기 전에 끊는다
    for _ in range(12):                            # 0.6 s: 측정 중
        sim.tick()
    assert sim.fsm.measured_count > 0
    setattr(sim, f"{sensor}_on", False)
    lost_at = sim.t
    result = sim.run(seconds=3)
    assert result.reason == reason and not result.success
    assert sim.t - lost_at <= limit + 4 * DT
    # 오차 칸은 마지막 측정값(R9): 0.15 m에서 목표 0.15 m → 0
    assert result.error_x_cm == pytest.approx(0.0, abs=1e-6)
    assert_dry_commands(sim)


@pytest.mark.parametrize("missing, reason", [("odom", "ODOM_LOST"), ("camera", "CAMERA_LOST")])
def test_dry_run_start_needs_odom_and_camera(missing, reason):
    sim = dry_sim(2, 0.15)
    setattr(sim, f"{missing}_on", False)
    result = sim.run(seconds=3)
    assert result.reason == reason
    assert 1.0 <= sim.t - T0 <= 1.0 + 5 * DT
    assert_dry_commands(sim)


def test_dry_run_cancel():
    sim = dry_sim(2, 0.15)
    result = sim.run(seconds=3, cancel_at=T0 + 0.2)
    assert result.reason == "CANCELED" and not result.success
    assert_dry_commands(sim)


def test_dry_run_goal_timeout():
    sim = dry_sim(2, 0.15, goal_timeout_s=0.3)
    result = sim.run(seconds=3)
    assert result.reason == "TIMEOUT"
    assert_dry_commands(sim)


def test_dry_run_never_sends_motion(monkeypatch):
    # 코드가 잘못되어 0이 아닌 명령이 나오면 내보내지 않고 예외로 멈춘다(노드가 0 속도 3번 후 끝냄)
    fsm = F.DockFsm(DRY, "WORK", T0)
    monkeypatch.setattr(fsm, "_measure", lambda *a: F.Command(0.01, 0.0))
    with pytest.raises(RuntimeError, match="non-zero"):
        fsm.step(T0, odom_at(T0), frame_at(T0, 0.15))
