# ---- 도킹 상태 기계 (ROS 없음) ----
# 입력: 지금 시각, 최신 odom, 최신 영상 결과, 취소 여부. 출력: 속도 명령, 단계 이름, 끝났으면 결과.
# 동작은 지금 도킹 코드(podeamr/aruco_parking_integrated.py, dev 55862ea)를
# 단계 · 값 · 부호 그대로 옮겼다.
# 줄 번호는 그 파일 기준이다. 액션으로 바꾸며 달라진 점은 "달라짐:" 주석에 적었다.
from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import NamedTuple

from pode_dock import geometry as g
from pode_dock.params import DockParams, parse_dock_markers

# ---- 실패 사유 (R9) ----
MARKER_NOT_FOUND = "MARKER_NOT_FOUND"
NOT_CONVERGED = "NOT_CONVERGED"
TIMEOUT = "TIMEOUT"
CAMERA_LOST = "CAMERA_LOST"
ODOM_LOST = "ODOM_LOST"
TOO_CLOSE = "TOO_CLOSE"
HEADING_ERROR = "HEADING_ERROR"
NOT_STOPPED = "NOT_STOPPED"
CANCELED = "CANCELED"
# R9 표에 없는 내부 로그 사유. Dock 액션 결과는 success=false만이고 인터페이스는 안 바꾼다
# (사용자 결정 2026-12-13)
NO_MOTION = "NO_MOTION"   # 움직이라는 명령이 이어지는데 odom이 안 움직임(망 한쪽 단절 · 바퀴 막힘)

# ---- 단계 이름 (R12) ----
SEARCH = "SEARCH"
APPROACH = "APPROACH"
ALIGN_WALL, MOVE_WALL, TURN_SIDE, MOVE_SIDE = "ALIGN_WALL", "MOVE_WALL", "TURN_SIDE", "MOVE_SIDE"
WAIT_MARKER = "WAIT_MARKER"
ROTATE_90, MOVE_LATERAL, RETURN_ROTATE = "ROTATE_90", "MOVE_LATERAL", "RETURN_ROTATE"
FINAL_HEADING_ALIGN, ADJUST_FORWARD = "FINAL_HEADING_ALIGN", "ADJUST_FORWARD"
ROTATE_180, REVERSE_PARKING = "ROTATE_180", "REVERSE_PARKING"
SETTLE = "SETTLE"
MEASURE = "MEASURE"         # dry_run(S4): 움직이지 않고 재기만

# ---- 고정 값 ----
START_TIMEOUT_S = 1.0     # R2
STOP_REPEATS = 3          # R7 · R9 · R10: 0 속도 3번
SETTLE_V = 0.005          # R7
SETTLE_W = 0.02
SETTLE_HOLD_S = 0.3
SETTLE_TIMEOUT_S = 2.0
# ID1Controller.side_control · control의 식 안 숫자(지금 코드 그대로)
ID1_ROTATE_GAIN, ID1_ROTATE_MIN = 0.8, 0.04
ID1_MOVE_GAIN, ID1_MOVE_MIN, ID1_MOVE_TURN_LIMIT = 0.7, 0.008, 0.10
ID1_SIDE_EXTRA_M = 0.03
ID1_APPROACH_GAIN = 0.7
APPROACH_TURN_GAIN, APPROACH_TURN_LIMIT, APPROACH_MIN_LINEAR = 1.5, 0.15, 0.005  # 921 ~ 924행
MOVE_TURN_LIMIT = 0.15                          # 1265 · 1777행
ID2_SIDE_EXTRA_M = 0.01                         # 904행
BEARING_DRIVE_LIMIT = math.radians(12)
MOVE_HEADING_LIMIT = math.radians(10)


class Odom(NamedTuple):
    stamp: float   # 받은 시각(노드 시계, s)
    x: float
    y: float
    yaw: float
    v: float
    w: float


class Frame(NamedTuple):
    stamp: float                 # 영상 header.stamp(PC가 받은 시각, s)
    markers: tuple               # MarkerPose들. 마커가 없으면 빈 튜플


class Command(NamedTuple):
    v: float
    w: float


ZERO = Command(0.0, 0.0)


class Result(NamedTuple):
    success: bool
    error_x_cm: float
    error_y_cm: float
    error_yaw_deg: float
    reason: str        # 성공이면 ""
    phase: str         # 끝난 단계


class Step(NamedTuple):
    cmd: Command | None          # None이면 아무것도 내지 않는다(R11)
    phase: str
    result: Result | None        # 끝나는 주기에만 있음


# ---- R1: 목표 하나만 ----
class GoalLock:
    def __init__(self):
        self._lock = threading.Lock()
        self._busy = False

    def try_acquire(self) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            return True

    def release(self) -> None:
        with self._lock:
            self._busy = False

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy


@dataclass
class _MotionWindow:
    """NO_MOTION 감시 구간: 같은 단계 · 같은 부호의 움직이라는 명령이 이어지는 동안."""
    key: tuple          # (단계, v 부호 또는 0, w 부호 또는 0)
    start: float        # 시작 시각
    x0: float           # 시작 odom 자세
    y0: float
    yaw0: float
    last: float         # 마지막으로 더한 시각
    exp_d: float = 0.0  # 기대 직진 거리 Σ|v|dt (|v| >= min_linear일 때만)
    exp_th: float = 0.0  # 기대 회전 각 Σ|w|dt (|w| >= min_angular일 때만)


@dataclass
class _Plan:
    """R8: 마지막 측정으로 정한 이상적 끝 자세(odom 좌표).

    문서 R8의 (가) 계획 끝 자세와의 차이 + (나) 마지막 측정의 마커 오차를 한 번에 낸다:
    잰 순간 odom 자세에 마커 오차를 바로잡아 "마커 기준 이상적 자세"를 구하고,
    그 뒤 단계의 목표를 이어 붙인다. 끝난 뒤 odom 자세와 이 자세의 차이가 결과 오차다.
    로봇이 비스듬할 때 두 오차를 따로 더하면 생기는 근사가 없다.
    """
    end: g.Pose2


class DockFsm:
    def __init__(self, params: DockParams, dock_id: str, start: float):
        self.p = params
        self.dock_id = dock_id
        self.start = start
        self.allowed = g.allowed_marker_ids(dock_id, parse_dock_markers(params.dock_markers))
        self.phase = SEARCH
        self.marker_id: int | None = None
        self.result: Result | None = None
        self._stop_left = 0
        self._pending: Result | None = None
        self._plan: _Plan | None = None
        self._last_values: g.MarkerValues | None = None  # 실패 때 오차 칸(R9)
        self._last_target = 0.0
        # 영상
        self._frame_stamp: float | None = None
        self._seen_stamp: float | None = None
        # 처음 찾기(R4)
        self._search_start: float | None = None
        self._had_odom = False
        self._had_frame = False
        # SETTLE(R7)
        self._settle_start = 0.0
        self._settle_zeros = 0
        self._still_since: float | None = None
        self._init_id1()
        self._init_park()
        # dry_run MEASURE(S4)
        self._measured: list[g.MarkerValues] = []
        # 마지막으로 센 영상 시각(같은 영상을 두 번 세지 않음)
        self._measured_stamp: float | None = None
        if params.dry_run:
            self.phase = MEASURE
        # NO_MOTION 감시 구간(_motion_guard)
        self._mg: _MotionWindow | None = None

    # ================= 바깥에서 부르는 것 =================
    def step(self, now: float, odom: Odom | None, frame: Frame | None,
             cancel: bool = False) -> Step:
        if self.result is not None:            # R11: 끝난 뒤에는 아무것도 내지 않음
            return Step(None, self.phase, None)
        if self._stop_left > 0:                # 끝내기 전 0 속도 3번
            return self._stopping()
        if cancel:                             # R10
            self._fail(CANCELED)
            return self._stopping()
        if now - self.start > self.p.goal_timeout_s:   # R14
            self._fail(TIMEOUT)
            return self._stopping()
        if self.p.dry_run:
            cmd = self._measure(now, odom, frame)
            if cmd is not None and cmd != ZERO:
                # dry_run은 0 속도만 낸다(D2). 이 줄에 오면 코드 잘못이므로 노드가 멈추고 끝낸다
                raise RuntimeError(f"dry_run produced a non-zero command {cmd}")
        else:
            if self.marker_id is not None:
                self._ingest(now, odom, frame)
            cmd = self._dispatch(now, odom, frame)
        if self._stop_left > 0:                # 이번 주기에 끝남(실패, 또는 dry_run 측정 끝)
            return self._stopping()
        if self._pending is not None:          # 이번 주기에 성공함(SETTLE이 이미 0을 냄)
            self.result, self._pending = self._pending, None
            return Step(None, self.phase, self.result)
        cmd = self._limit(cmd)
        if not self._motion_guard(now, odom, cmd):
            self._fail(NO_MOTION)
            return self._stopping()
        return Step(cmd, self.phase, None)

    # ================= NO_MOTION 감시 (처리기록 30 · 31절) =================
    def _motion_guard(self, now: float, odom: Odom | None, cmd: Command | None) -> bool:
        """움직이라는 명령이 window 동안 이어졌는데 odom 이동이 기대의 ratio 미만이면 False.

        움직이라는 명령: |v| >= min_linear 또는 |w| >= min_angular(지금 코드의 속도 하한).
        이보다 작은 명령(영상 다가가기의 미세 보정, 모터 분해능 근처)은 세지 않고 구간을 닫는다.
        직진은 odom 이동 거리 hypot(dx, dy), 회전은 |wrap(dyaw)|로 본다. 둘 중 하나라도 기대의
        ratio 이상이면 움직인 것으로 보고 구간을 지금 시각에서 다시 연다(window씩 굴러감).
        """
        p = self.p
        eps = 1e-9
        drive_v = cmd is not None and abs(cmd.v) >= p.min_linear - eps
        drive_w = cmd is not None and abs(cmd.w) >= p.min_angular - eps
        if odom is None or not (drive_v or drive_w):
            self._mg = None
            return True
        key = (self.phase,
               math.copysign(1.0, cmd.v) if drive_v else 0.0,
               math.copysign(1.0, cmd.w) if drive_w else 0.0)
        w = self._mg
        if w is None or w.key != key:
            self._mg = _MotionWindow(key, now, odom.x, odom.y, odom.yaw, now)
            return True
        dt = now - w.last
        w.last = now
        if drive_v:
            w.exp_d += abs(cmd.v) * dt
        if drive_w:
            w.exp_th += abs(cmd.w) * dt
        if now - w.start < p.no_motion_window_s - eps:
            return True
        moved_d = math.hypot(odom.x - w.x0, odom.y - w.y0)
        moved_th = abs(g.wrap(odom.yaw - w.yaw0))
        moved = ((w.exp_d > 0.0 and moved_d >= p.no_motion_ratio * w.exp_d)
                 or (w.exp_th > 0.0 and moved_th >= p.no_motion_ratio * w.exp_th))
        if not moved:
            return False
        self._mg = _MotionWindow(key, now, odom.x, odom.y, odom.yaw, now)
        return True

    # ================= 끝내기 =================
    def _fail(self, reason: str) -> None:
        if self._pending is not None or self._stop_left > 0:
            return
        values = self._last_values
        if values is None:
            ex = ey = eyaw = 0.0
        else:
            # R9: 오차 칸은 마지막 측정값. 마커 기준 이상적 자세에서 잰 순간 자세가 벗어난 양
            origin = g.Pose2(0.0, 0.0, 0.0)
            ideal = g.ideal_wall_pose(origin, values.forward, values.lateral, values.heading,
                                      self._last_target)
            ex, ey, eyaw = g.end_pose_error(origin, ideal)
        self._pending = Result(False, ex * 100.0, ey * 100.0, math.degrees(eyaw), reason,
                               self.phase)
        self._stop_left = STOP_REPEATS

    def _stopping(self) -> Step:
        self._stop_left -= 1
        if self._stop_left > 0:
            return Step(ZERO, self.phase, None)
        self.result, self._pending = self._pending, None
        return Step(ZERO, self.phase, self.result)

    def _succeed(self, odom: Odom) -> None:
        if self._plan is None:
            ex = ey = eyaw = 0.0
        else:
            ex, ey, eyaw = g.end_pose_error(g.Pose2(odom.x, odom.y, odom.yaw), self._plan.end)
        self._pending = Result(True, ex * 100.0, ey * 100.0, math.degrees(eyaw), "", self.phase)

    def _limit(self, cmd: Command | None) -> Command | None:
        """R13: 마지막 속도 상한."""
        if cmd is None:
            return None
        w_max = self.p.max_angular_side if self.marker_id == 1 else self.p.max_angular_park
        return Command(g.clamp(cmd.v, self.p.max_linear), g.clamp(cmd.w, w_max))

    # ================= 입력 =================
    def _odom_fresh(self, now, odom) -> bool:
        return odom is not None and now - odom.stamp <= self.p.odom_timeout_s

    def _frame_fresh(self, now) -> bool:
        return self._frame_stamp is not None and now - self._frame_stamp <= self.p.image_timeout_s

    def _note_frame(self, frame: Frame | None) -> None:
        if frame is not None and (self._frame_stamp is None or frame.stamp > self._frame_stamp):
            self._frame_stamp = frame.stamp

    def _ingest(self, now, odom, frame) -> None:
        """새 영상이면 고른 마커의 값을 넣는다(process_camera_result 491 ~ 523행, pose_callback)."""
        self._note_frame(frame)
        if frame is None or frame.stamp == self._seen_stamp:
            return
        self._seen_stamp = frame.stamp
        pose = g.pose_of(frame.markers, self.marker_id)
        values = g.marker_values(pose) if pose is not None else None
        if self.marker_id == 1:
            # ID 1은 가장 최근 영상의 값만 본다(504행). 영상에 없으면 None
            self.id1_values = values
            self.id1_stamp = frame.stamp
            if values is not None:
                self._last_values, self._last_target = values, self.p.target_forward_side_m
            return
        if pose is None or now - frame.stamp > self.p.image_timeout_s:   # 505행
            return
        if values is None:                                              # 573 ~ 603행
            self.last_marker_time = None
            return
        self._park_filter(now, values, frame.stamp)

    # ================= 단계 나누기 =================
    def _dispatch(self, now, odom, frame) -> Command | None:
        if self.marker_id is None:
            return self._search(now, odom, frame)
        if self.phase == SETTLE:
            return self._settle(now, odom)
        if not self._odom_fresh(now, odom):
            # 달라짐: 지금 코드는 일부 단계에서 멈춰 기다림. 액션은 결과를 돌려줘야 하므로 실패(R13)
            self._fail(ODOM_LOST)
            return ZERO
        if self.marker_id == 1:
            return self._id1(now, odom)
        return self._park(now, odom)

    # ================= R4 처음 찾기 (control_loop 817 ~ 835행) =================
    def _search(self, now, odom, frame) -> Command:
        self._note_frame(frame)
        started = self._search_start is not None
        late = now - self.start > START_TIMEOUT_S
        if not self._odom_fresh(now, odom):
            # R2: 처음 1 s 안에 odom이 와야 한다. 한 번 왔다가 끊기면 바로 실패
            if started or self._had_odom or late:
                self._fail(ODOM_LOST)
            return ZERO
        self._had_odom = True
        if not self._frame_fresh(now):
            if started or self._had_frame or late:
                self._fail(CAMERA_LOST)
            return ZERO
        self._had_frame = True
        pose = g.select_marker(frame.markers, self.allowed) if frame is not None else None
        if pose is not None and now - frame.stamp <= self.p.image_timeout_s:
            self.marker_id = pose.marker_id
            self.phase = APPROACH if self.marker_id == 1 else WAIT_MARKER
            self._ingest(now, odom, frame)
            return ZERO  # INITIAL SEARCH COMPLETE: 한 주기 0 (769 ~ 773행)
        if self._search_start is None:
            self._search_start = now
        elapsed = now - self._search_start
        if elapsed >= self.p.initial_search_total_time_s:
            self._fail(MARKER_NOT_FOUND)
            return ZERO
        sign = -1.0 if elapsed < self.p.initial_search_first_time_s else 1.0
        return Command(0.0, self.p.initial_search_speed * sign)

    # ================= dry_run MEASURE (S4, 도킹 문서 4.3 dry_run · R5b-1의 재기) =================
    # 움직이지 않는다: 매 주기 0 속도, 끝날 때 0 속도 3번, 그 뒤로는 내지 않는다(D2 · R11).
    # 찾기 회전(R4)을 하지 않는다. 목표를 받은 시각을 멈춘 시각으로 본다.
    # 성공(success=true)은 "측정에 성공함"이다. 오차는 R8의 (나)만이고 목표 거리는 마커 ID별 값(D1).
    def _measure_target(self) -> float:
        p = self.p
        if self.marker_id == 1:
            return p.target_forward_side_m
        if self.marker_id == 3:
            return p.target_forward_front_m
        return p.target_forward_park_m

    def _measure(self, now, odom, frame) -> Command:
        p = self.p
        self._note_frame(frame)
        late = now - self.start > START_TIMEOUT_S
        # R2: 처음 1 s 안에 odom과 영상이 와야 한다. 한 번 왔다가 끊기면 바로 실패(R13)
        if not self._odom_fresh(now, odom):
            if self._had_odom or late:
                self._fail(ODOM_LOST)
            return ZERO
        self._had_odom = True
        if not self._frame_fresh(now):
            if self._had_frame or late:
                self._fail(CAMERA_LOST)
            return ZERO
        self._had_frame = True
        if (frame is not None
                and g.in_measure_window(frame.stamp, self.start, p.settle_s)   # 멈춘 뒤 settle_s
                and (self._measured_stamp is None or frame.stamp > self._measured_stamp)
                and now - frame.stamp <= p.image_timeout_s):                   # 오래된 영상 안 씀
            self._measured_stamp = frame.stamp
            if self.marker_id is None:                       # R3: 처음 본 마커로 고정
                pose = g.select_marker(frame.markers, self.allowed)
                if pose is not None:
                    self.marker_id = pose.marker_id
            else:
                pose = g.pose_of(frame.markers, self.marker_id)
            values = g.marker_values(pose) if pose is not None else None
            if values is not None:
                self._measured.append(values)
                self._last_values, self._last_target = values, self._measure_target()
        if len(self._measured) >= p.measure_frames:
            self._measure_done()
            return ZERO
        if now >= self.start + p.settle_s + p.measure_timeout_s:
            if len(self._measured) >= p.measure_min_frames:
                self._measure_done()
            else:
                self._fail(MARKER_NOT_FOUND)
            return ZERO
        return ZERO

    def _measure_done(self) -> None:
        """모은 값의 성분별 중앙값으로 결과. 0 속도 3번 뒤에 돌려준다."""
        values = g.median_values(self._measured)
        origin = g.Pose2(0.0, 0.0, 0.0)
        ideal = g.ideal_wall_pose(origin, values.forward, values.lateral, values.heading,
                                  self._measure_target())
        ex, ey, eyaw = g.end_pose_error(origin, ideal)
        self._pending = Result(True, ex * 100.0, ey * 100.0, math.degrees(eyaw), "", self.phase)
        self._stop_left = STOP_REPEATS

    @property
    def measured_count(self) -> int:
        return len(self._measured)

    # ================= R7 SETTLE =================
    def _enter_settle(self, now) -> None:
        self.phase = SETTLE
        self._settle_start = now
        self._settle_zeros = STOP_REPEATS - 1   # 들어가는 주기의 0이 첫 번째
        self._still_since = None

    def _settle(self, now, odom) -> Command | None:
        cmd = None
        if self._settle_zeros > 0:
            self._settle_zeros -= 1
            cmd = ZERO
        if not self._odom_fresh(now, odom):
            self._fail(ODOM_LOST)
            return ZERO
        if abs(odom.v) < SETTLE_V and abs(odom.w) < SETTLE_W:
            if self._still_since is None:
                self._still_since = now
            if now - self._still_since >= SETTLE_HOLD_S and self._settle_zeros == 0:
                self._succeed(odom)
                return cmd
        else:
            self._still_since = None
        if now - self._settle_start > SETTLE_TIMEOUT_S:
            self._fail(NOT_STOPPED)
            return ZERO
        return cmd

    # ================= R5 ID 1 측면 도킹 (ID1Controller, 126 ~ 317행) =================
    def _init_id1(self) -> None:
        self.id1_values: g.MarkerValues | None = None
        self.id1_stamp = -math.inf
        self.id1_last_direction = 1.0
        self.id1_seen = False
        self.id1_last_forward: float | None = None
        self.id1_search_start: float | None = None
        self.id1_stable_since: float | None = None
        self.id1_phase_start = 0.0
        self.id1_settle: float | None = None
        self.id1_move_start = (0.0, 0.0)

    def _id1_enter(self, phase, now) -> Command:
        self.phase = phase
        self.id1_phase_start = now
        self.id1_settle = None
        return ZERO

    def _id1(self, now, odom) -> Command:
        if self.phase != APPROACH:
            return self._id1_side(now, odom)
        p = self.p
        if now - self.id1_stamp > p.image_timeout_s:
            # 255 ~ 261행. 달라짐: 지금 코드는 멈춰 기다림. 액션은 실패(4.3 image_timeout_s)
            self._fail(CAMERA_LOST)
            return ZERO
        values = self.id1_values
        if values is None:
            self.id1_stable_since = None
            # 264행: 다시 찾지 않는 경우.
            # 달라짐: 지금 코드는 멈춰 기다림. 액션은 실패(test_search_guard)
            if (not self.id1_seen or self.id1_last_forward is None
                    or self.id1_last_forward <= p.target_forward_side_m + p.forward_tol_m):
                self._fail(MARKER_NOT_FOUND)
                return ZERO
            if self.id1_search_start is None:
                self.id1_search_start = now
                return ZERO
            elapsed = now - self.id1_search_start
            if elapsed < p.id1_search_first_time_s:
                return Command(0.0, self.id1_last_direction * p.search_speed)
            if elapsed < p.id1_search_first_time_s + p.id1_search_reverse_time_s:
                return Command(0.0, -self.id1_last_direction * p.search_speed)
            self._fail(MARKER_NOT_FOUND)   # SEARCH TIMEOUT
            return ZERO
        self.id1_search_start = None
        self.id1_seen = True
        z, lateral = values.forward, values.lateral
        self.id1_last_forward = z
        error = z - p.target_forward_side_m
        bearing = math.atan2(lateral, z)
        if abs(bearing) > math.radians(1):
            self.id1_last_direction = -1.0 if bearing > 0 else 1.0
        if g.within(error, p.forward_tol_m) and g.within(lateral, p.lateral_tol_m):
            if self.id1_stable_since is None:
                self.id1_stable_since = now
            if now - self.id1_stable_since >= p.id1_stable_time_s:
                return self._id1_begin_side(now, odom, values)
            return ZERO
        self.id1_stable_since = None
        v = w = 0.0
        if not g.within(lateral, p.lateral_tol_m):
            w = g.clamp(-1.0 * bearing, p.max_angular_side)
        if abs(bearing) < BEARING_DRIVE_LIMIT and error > p.forward_tol_m + g.EPS:
            v = min(p.max_linear, ID1_APPROACH_GAIN * error)
        elif error < -(p.forward_tol_m + g.EPS):
            # 313 ~ 315행. 달라짐: 지금 코드는 사람이 옮겨 주길 기다림. 액션은 실패(R5)
            self._fail(TOO_CLOSE)
            return ZERO
        return Command(v, w)

    def _id1_begin_side(self, now, odom, values) -> Command:
        """begin_side 183 ~ 201행."""
        p = self.p
        f, h = values.forward, values.heading
        self.id1_wall_move = f * math.cos(h) - p.id1_wall_gap_m
        self.id1_side_move = abs(f * math.sin(h)) + ID1_SIDE_EXTRA_M
        if self.id1_wall_move < 0:
            self._fail(TOO_CLOSE)   # WALL DISTANCE TOO SMALL | NO REVERSE
            return ZERO
        side_sign = 1.0 if h >= 0 else -1.0
        self.id1_wall_yaw = g.wrap(odom.yaw - h)
        self.id1_side_yaw = g.wrap(self.id1_wall_yaw + side_sign * math.pi / 2)
        # R8: 벽 쪽으로 wall_move, 옆으로 side_move 간 자세.
        # 이 계획은 앞 거리 · 방향은 쓰지만 마커가 가운데라고 보므로,
        # 남은 옆 오차(lateral)만큼 옮긴 자세가 이상적 끝 자세다
        here = g.Pose2(odom.x, odom.y, odom.yaw)
        end = g.advance(g.advance(here, self.id1_wall_move, self.id1_wall_yaw),
                        self.id1_side_move, self.id1_side_yaw)
        sx, sy = g.marker_shift(here, values.lateral)
        self._plan = _Plan(g.Pose2(end.x + sx, end.y + sy, end.yaw))
        return self._id1_enter(ALIGN_WALL, now)

    def _id1_side(self, now, odom) -> Command:
        """side_control 203 ~ 245행."""
        p = self.p
        if now - self.id1_phase_start > p.id1_phase_timeout_s:
            self._fail(TIMEOUT)   # SIDE PARKING TIMEOUT
            return ZERO
        x, y, yaw = odom.x, odom.y, odom.yaw
        if self.phase in (ALIGN_WALL, TURN_SIDE):
            target = self.id1_wall_yaw if self.phase == ALIGN_WALL else self.id1_side_yaw
            error = g.wrap(target - yaw)
            if g.within(error, math.radians(p.odom_rotate_tol_deg)):
                if self.id1_settle is None:
                    self.id1_settle = now
                if now - self.id1_settle >= p.rotate_settle_time_s:
                    self.id1_move_start = (x, y)
                    nxt = MOVE_WALL if self.phase == ALIGN_WALL else MOVE_SIDE
                    return self._id1_enter(nxt, now)
                return ZERO
            self.id1_settle = None
            return Command(0.0, math.copysign(
                min(p.max_angular_side, max(ID1_ROTATE_MIN, abs(error) * ID1_ROTATE_GAIN)), error))
        wall = self.phase == MOVE_WALL
        target = self.id1_wall_yaw if wall else self.id1_side_yaw
        distance = self.id1_wall_move if wall else self.id1_side_move
        dx, dy = x - self.id1_move_start[0], y - self.id1_move_start[1]
        remaining = distance - dx * math.cos(target) - dy * math.sin(target)
        error = g.wrap(target - yaw)
        if abs(error) > MOVE_HEADING_LIMIT:
            self._fail(HEADING_ERROR)
            return ZERO
        if remaining <= p.odom_move_tol_m:
            if wall:
                return self._id1_enter(TURN_SIDE, now)
            self._enter_settle(now)   # SIDE PARKING COMPLETE
            return ZERO
        return Command(min(p.max_linear, max(ID1_MOVE_MIN, remaining * ID1_MOVE_GAIN)),
                       g.clamp(error, ID1_MOVE_TURN_LIMIT))

    # ======== R6 · R6a ID 2 주차 · ID 3 전면 주차 (ArucoParking.control_loop) ========
    def _init_park(self) -> None:
        self.filtered_heading: float | None = None   # deg
        self.filtered_lateral: float | None = None
        self.filtered_forward: float | None = None
        self.heading: float | None = None             # deg, 가장 최근 값
        self.lateral: float | None = None
        self.forward: float | None = None
        self.last_marker_time: float | None = None
        self.seen_marker = False
        self.park_search_start: float | None = None
        self.search_sign = 1.0
        self.approach_start: float | None = None
        self.align_start: float | None = None
        self.final_align_start = 0.0
        self.forward_start = 0.0
        self.wall_yaw = 0.0
        self.side_distance = 0.0
        self.target_yaw = 0.0
        self.rotate_start_time = 0.0
        self.rotate_settle_start: float | None = None
        self.move_start = (0.0, 0.0)
        self.move_start_yaw = 0.0
        self.move_target = 0.0
        self.move_start_time = 0.0
        self.reverse_start = (0.0, 0.0)
        self.reverse_start_yaw = 0.0
        self.reverse_start_time = 0.0

    def _park_filter(self, now, values: g.MarkerValues, stamp: float) -> None:
        """pose_callback 561 ~ 649행과 520 ~ 521행(마지막 시각은 영상 시각)."""
        p = self.p
        self.heading = math.degrees(values.heading)
        self.lateral = values.lateral
        self.forward = values.forward
        if self.last_marker_time is None or now - self.last_marker_time > p.image_timeout_s:
            self.filtered_heading = self.filtered_lateral = self.filtered_forward = None
        self.filtered_heading = g.ema(self.filtered_heading, self.heading, p.ema_alpha)
        self.filtered_lateral = g.ema(self.filtered_lateral, self.lateral, p.ema_alpha)
        self.filtered_forward = g.ema(self.filtered_forward, self.forward, p.ema_alpha)
        self.last_marker_time = stamp
        target = self._park_target()
        self._last_values, self._last_target = values, target

    def _park_target(self) -> float:
        if self.marker_id == 3:
            if self.phase in (WAIT_MARKER, APPROACH):
                return self.p.approach_forward_front_m
            return self.p.target_forward_front_m
        return self.p.target_forward_park_m

    def _marker_fresh(self, now) -> bool:
        return (self.last_marker_time is not None
                and now - self.last_marker_time <= self.p.image_timeout_s)

    def _park(self, now, odom) -> Command | None:
        vision = self.phase in (WAIT_MARKER, APPROACH, FINAL_HEADING_ALIGN, ADJUST_FORWARD)
        if vision and not self._frame_fresh(now):
            # 달라짐: 지금 코드는 멈춰 기다림.
            # 액션은 실패(4.3 image_timeout_s: 영상으로 판단하는 단계)
            self._fail(CAMERA_LOST)
            return ZERO
        if self.phase in (WAIT_MARKER, APPROACH):
            return self._park_approach(now, odom)
        if self.phase == ROTATE_90:
            return self._park_rotate(now, odom, self._after_rotate_90)
        if self.phase == MOVE_LATERAL:
            return self._park_move_lateral(now, odom)
        if self.phase == RETURN_ROTATE:
            return self._park_rotate(now, odom, self._after_return_rotate)
        if self.phase == FINAL_HEADING_ALIGN:
            return self._park_final_align(now)
        if self.phase == ADJUST_FORWARD:
            return self._park_adjust_forward(now, odom)
        if self.phase == ROTATE_180:
            return self._park_rotate_180(now, odom)
        if self.phase == REVERSE_PARKING:
            return self._park_reverse(now, odom)
        raise RuntimeError(f"unknown phase {self.phase}")

    def _park_approach(self, now, odom) -> Command:
        """다가가기와 다시 찾기 838 ~ 926행. ID 2와 ID 3이 같이 쓴다(목표 거리만 다름)."""
        p = self.p
        approach_forward = (p.approach_forward_front_m if self.marker_id == 3
                            else p.target_forward_park_m)
        tol = p.forward_tol_m
        if self.approach_start is not None and now - self.approach_start > p.approach_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        if not self._marker_fresh(now):
            self.align_start = None
            if self.seen_marker:
                if self.park_search_start is None:
                    self.park_search_start = now
                elapsed = now - self.park_search_start
                if elapsed >= p.search_total_time_s:
                    self._fail(MARKER_NOT_FOUND)
                    return ZERO
                if self.forward > approach_forward + tol:
                    sign = 1 if elapsed < p.search_first_time_s else -1
                    return Command(0.0, p.search_speed * self.search_sign * sign)
            return ZERO
        self.seen_marker = True
        self.park_search_start = None
        if self.approach_start is None:
            self.approach_start = now
        self.phase = APPROACH
        f, lat = self.filtered_forward, self.filtered_lateral
        bearing = math.atan2(lat, f)
        if abs(lat) > 0.001:
            self.search_sign = -math.copysign(1.0, lat)
        if f < approach_forward - tol - g.EPS or self.forward < approach_forward - tol - g.EPS:
            self._fail(TOO_CLOSE)
            return ZERO
        if (g.within(f - approach_forward, tol) and g.within(lat, p.lateral_tol_m)
                and g.within(self.forward - approach_forward, tol)
                and g.within(self.lateral, p.lateral_tol_m)):
            if self.align_start is None:
                self.align_start = now
            elif now - self.align_start >= p.align_time_s:
                return self._park_approach_done(now, odom, f, lat)
            return ZERO
        self.align_start = None
        v = w = 0.0
        if not g.within(lat, p.lateral_tol_m) or not g.within(self.lateral, p.lateral_tol_m):
            w = g.clamp(-APPROACH_TURN_GAIN * bearing, APPROACH_TURN_LIMIT)
        if (abs(bearing) < BEARING_DRIVE_LIMIT and f > approach_forward + tol + g.EPS
                and self.forward > approach_forward + tol + g.EPS):
            v = min(p.max_linear, max(APPROACH_MIN_LINEAR, f - approach_forward))
        return Command(v, w)

    def _park_approach_done(self, now, odom, f, lat) -> Command:
        """APPROACH COMPLETE 892 ~ 918행."""
        p = self.p
        h = math.radians(self.filtered_heading)
        self.wall_yaw = g.wrap(odom.yaw - h)   # 오른쪽 + 카메라 좌표, ROS yaw는 왼쪽 +
        if self.marker_id == 3:
            side = lat * math.cos(h) - f * math.sin(h)
            self.side_distance = abs(side)
            skip_tol = p.front_side_skip_tol_m
        else:
            side = -f * math.sin(h)
            self.side_distance = abs(side) + ID2_SIDE_EXTRA_M
            skip_tol = p.move_tolerance_m
        turn_sign = side if abs(side) > 1e-6 else 1.0
        self.target_yaw = g.wrap(self.wall_yaw - math.copysign(math.pi / 2, turn_sign))
        self.rotate_start_time = now
        self.rotate_settle_start = None
        if g.within(self.side_distance, skip_tol):
            self.final_align_start = now   # ID 3 | SIDE MOVE SKIPPED
            self.align_start = None
            self.phase = FINAL_HEADING_ALIGN
        else:
            self.phase = ROTATE_90
        return ZERO

    def _park_rotate(self, now, odom, done) -> Command:
        """ROTATE_90 1093 ~ 1173행, RETURN_ROTATE 1290 ~ 1367행."""
        p = self.p
        if now - self.rotate_start_time > p.rotate_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        yaw_error = g.wrap(self.target_yaw - odom.yaw)
        if g.within(math.degrees(yaw_error), p.odom_rotate_tol_deg):
            if self.rotate_settle_start is None:
                self.rotate_settle_start = now
            elif now - self.rotate_settle_start >= p.rotate_settle_time_s:
                done(now, odom)
            return ZERO
        self.rotate_settle_start = None
        return Command(0.0, g.calc_angular(yaw_error, p.kp_rotate,
                                           p.max_angular_park, p.min_angular))

    def _after_rotate_90(self, now, odom) -> None:
        self.move_start = (odom.x, odom.y)
        self.move_start_yaw = self.target_yaw
        self.move_target = abs(self.side_distance)
        self.move_start_time = now
        self.phase = MOVE_LATERAL

    def _after_return_rotate(self, now, odom) -> None:
        self.filtered_heading = self.filtered_lateral = None
        self.last_marker_time = None
        self.align_start = None
        self.final_align_start = now
        self.phase = FINAL_HEADING_ALIGN

    def _park_move_lateral(self, now, odom) -> Command:
        """MOVE_LATERAL 1180 ~ 1284행."""
        p = self.p
        if now - self.move_start_time > p.move_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        dx, dy = odom.x - self.move_start[0], odom.y - self.move_start[1]
        moved = math.cos(self.move_start_yaw) * dx + math.sin(self.move_start_yaw) * dy
        remaining = self.move_target - moved
        yaw_error = g.wrap(self.move_start_yaw - odom.yaw)
        if abs(yaw_error) > MOVE_HEADING_LIMIT:
            self._fail(HEADING_ERROR)
            return ZERO
        if remaining <= p.move_tolerance_m:
            self.target_yaw = self.wall_yaw
            self.rotate_start_time = now
            self.rotate_settle_start = None
            self.phase = RETURN_ROTATE
            return ZERO
        return Command(min(p.max_linear, max(p.min_linear, p.kp_linear * remaining)),
                       g.clamp(p.kp_move_heading * yaw_error, MOVE_TURN_LIMIT))

    def _park_final_align(self, now) -> Command:
        """FINAL_HEADING_ALIGN 1374 ~ 1472행."""
        p = self.p
        if now - self.final_align_start > p.final_align_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        if not self._marker_fresh(now) or self.filtered_heading is None:
            self.align_start = None
            self.filtered_heading = None
            return ZERO   # WAITING FOR MARKER REACQUISITION
        tol = p.final_heading_tolerance_deg
        error = self.filtered_heading
        if g.within(error, tol):
            if g.within(self.heading, tol):
                if self.align_start is None:
                    self.align_start = now
                elif now - self.align_start >= p.final_align_time_s:
                    self.forward_start = now
                    self.align_start = None
                    self.phase = ADJUST_FORWARD
            else:
                self.align_start = None
            return ZERO
        self.align_start = None
        return Command(0.0, g.calc_angular(-math.radians(error), p.kp_heading,
                                           p.max_angular_park, p.min_angular))

    def _park_adjust_forward(self, now, odom) -> Command:
        """ADJUST_FORWARD 1479 ~ 1617행."""
        p = self.p
        if now - self.forward_start > p.forward_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        if (not self._marker_fresh(now) or self.filtered_forward is None
                or self.filtered_heading is None):
            self.align_start = None
            return ZERO
        target = p.target_forward_front_m if self.marker_id == 3 else p.target_forward_park_m
        tol = p.final_heading_tolerance_deg
        distance_error = self.filtered_forward - target
        heading_error = self.filtered_heading
        if not g.within(heading_error, tol):
            self.align_start = None
            return Command(0.0, g.calc_angular(-math.radians(heading_error), p.kp_heading,
                                               p.max_angular_park, p.min_angular))
        if g.within(distance_error, p.forward_tol_m):
            raw_error = self.forward - target
            if not g.within(raw_error, p.forward_tol_m) or not g.within(self.heading, tol):
                self.align_start = None
            elif self.align_start is None:
                self.align_start = now
            elif now - self.align_start >= p.forward_align_time_s:
                return self._park_forward_done(now, odom, target)
            return ZERO
        self.align_start = None
        speed = min(p.max_linear, max(p.min_linear, abs(distance_error) * p.kp_linear))
        return Command(math.copysign(speed, distance_error), 0.0)

    def _park_forward_done(self, now, odom, target) -> Command:
        p = self.p
        here = g.Pose2(odom.x, odom.y, odom.yaw)
        ideal = g.ideal_wall_pose(here, self.filtered_forward, self.filtered_lateral,
                                  math.radians(self.filtered_heading), target)
        if self.marker_id == 3:
            # ID 3 | FRONT PARKING COMPLETE: 마지막 측정이 끝 자세 → (가) = 0, (나)만
            self._plan = _Plan(ideal)
            self._enter_settle(now)
            return ZERO
        # ID 2: 180° 돌고 후진. 이상적 자세에서 같은 동작을 이어 붙인 것이 이상적 끝 자세(R8)
        self.target_yaw = g.wrap(odom.yaw + math.radians(180.0 + p.final_rotate_offset_deg))
        turn = math.radians(180.0 + p.final_rotate_offset_deg)
        end = g.Pose2(ideal.x, ideal.y, g.wrap(ideal.yaw + turn))
        if p.reverse_enabled:
            end = g.advance(end, -p.reverse_distance_m)
        self._plan = _Plan(end)
        self.rotate_start_time = now
        self.rotate_settle_start = None
        self.phase = ROTATE_180
        return ZERO

    def _park_rotate_180(self, now, odom) -> Command:
        """ROTATE_180 1623 ~ 1698행."""
        p = self.p
        if now - self.rotate_start_time > p.rotate_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        yaw_error = g.wrap(self.target_yaw - odom.yaw)
        if g.within(math.degrees(yaw_error), p.odom_rotate_tol_deg):
            if self.rotate_settle_start is None:
                self.rotate_settle_start = now
            elif now - self.rotate_settle_start >= p.rotate_settle_time_s:
                self.reverse_start = (odom.x, odom.y)
                self.reverse_start_yaw = self.target_yaw
                self.reverse_start_time = now
                if p.reverse_enabled:
                    self.phase = REVERSE_PARKING
                else:
                    self._enter_settle(now)   # REVERSE DISABLED
            return ZERO
        self.rotate_settle_start = None
        if yaw_error < -math.pi / 2:   # 180° 근처에서 회전 방향이 뒤집히지 않게
            yaw_error += 2.0 * math.pi
        return Command(0.0, g.calc_angular(yaw_error, p.kp_rotate,
                                           p.max_angular_park, p.min_angular))

    def _park_reverse(self, now, odom) -> Command:
        """REVERSE_PARKING 1704 ~ 1793행."""
        p = self.p
        if now - self.reverse_start_time > p.reverse_timeout_s:
            self._fail(TIMEOUT)
            return ZERO
        dx, dy = odom.x - self.reverse_start[0], odom.y - self.reverse_start[1]
        moved = -(math.cos(self.reverse_start_yaw) * dx + math.sin(self.reverse_start_yaw) * dy)
        remaining = p.reverse_distance_m - moved
        yaw_error = g.wrap(self.reverse_start_yaw - odom.yaw)
        if abs(yaw_error) > MOVE_HEADING_LIMIT:
            self._fail(HEADING_ERROR)
            return ZERO
        if remaining <= p.move_tolerance_m:
            self._enter_settle(now)   # PARKING COMPLETE
            return ZERO
        return Command(-min(p.reverse_speed, max(p.min_linear, p.kp_linear * remaining)),
                       g.clamp(p.kp_move_heading * yaw_error, MOVE_TURN_LIMIT))
