# ---- 세운 뒤 이어서: 집기(PICKING) → 운반 · 놓기(LOADING) → HOME 복귀(RETURNING). 설계 6판 N-3 ~ N-5 ----
# 세우기 회차(episode.py)가 성공한 뒤 같은 중계 연결 · 같은 중단 신호 · 같은 기록으로 돈다. episode.py는 고치지 않고
# Episode의 _call · _joints · _wait · _temps · _latest_box(지연 · 관절 한계 · 온도 · 중단 검사)를 그대로 쓴다.
# 재사용(분석: /home/ane/work/분석_기존집기적재코드_2026-12-24.md)
#   - 집기 계산: ~/jetcobot_rl_real/box_lay5.py · box_lay2_plan.py(12-20 새 팔에서 집어 든 계산) → motion/pick_geom.py
#   - 상자 측정 · 자리 범위 · 내려가며 상자 확인 · 잡은 값 · 들림 · 들고 있는 값: box_lay5.py(measure, :276-341)
#   - 열림 확인(다시 보내기) · 운반 중 쥔 값 확인 · 수직 이탈 뒤 HOME: ~/stand_box_real/step.py · carry_place.json 구조
#   - 운반 · 놓기 · 이탈 · HOME 길은 새 팔에서 녹화한 서보 각(PickParams.poses_file). 옛 팔 관절각은 쓰지 않는다
# 지키는 것
#   - 모든 구간을 움직이기 전에 바닥 · 관절 한계 · 상자 간격으로 검사한다. 하나라도 걸리면 팔을 움직이지 않는다.
#   - 멈출 때 그리퍼는 열지 않는다(쥔 상자를 떨어뜨리지 않음). 중단 · 고장이면 그 자리에서 stop.
#   - 상자를 든 구간은 저속(carry_speed). HOME 복귀가 실패해도 적재 성공은 바뀌지 않는다(home_pending만).
#   - 적재 판정(X-4): 열림 + 팔이 빠진 뒤 작업판 위 상자가 사라짐. 카메라 오류 · 장면 부족이면 사라짐으로 보지 않는다(UNKNOWN).
import time

import numpy as np
from scipy.spatial.transform import Rotation

from arm_stand_box.episode import ARM_FAULT, NOT_READY, RECOGNITION_ERROR, STOPPED, End
from arm_stand_box.motion import pick_geom as pg
from arm_stand_box.motion.retreat import BACK_OFF_DEG

PICK_FAILED = "PICK_FAILED"
PLATE, GRIPPER, BASKET, UNKNOWN = "PLATE", "GRIPPER", "BASKET", "UNKNOWN"
MOVE_TIMEOUT_S = 30.0          # 원본 go()와 같음. 저속 운반이라 세우기의 10 s보다 길다
MAX_FIX = 4                    # 상자 위 · 내려가기 · 잡기에서 도착 오차를 고쳐 다시 보내는 횟수(원본 fine)
SETTLE_S = 0.3                 # 멈춘 뒤 · 그리퍼 명령 뒤 기다림(원본 go · grip)


def measure_of(poses):
    """같은 상자의 여러 장면 → dict(x, y, z mm, phi 서 있는 축 기울임°, yaw 회전°, face, n). 원본 RealWorld.measure."""
    p = np.median([b.pos_m * 1000 for b in poses], 0)
    M = Rotation.from_quat([[b.quat_wxyz[1], b.quat_wxyz[2], b.quat_wxyz[3], b.quat_wxyz[0]]
                            for b in poses]).mean().as_matrix()
    u = -M[:, 0]                                  # 선 상자의 위 방향 = −(60 mm 축)
    return dict(x=float(p[0]), y=float(p[1]), z=float(p[2]),
                phi=float(np.degrees(np.arctan2(u[0], u[2]))),
                yaw=float(np.degrees(np.arctan2(-M[0, 1], M[1, 1]))),
                face=bool(abs(M[2, 1]) < .3), n=len(poses))


class PickLoad:
    def __init__(self, episode, pick, poses):
        self.ep, self.g, self.poses = episode, pick, poses
        self.frame = pg.Frame(pick.zero_offset_deg)
        self.box_at = PLATE
        self.bias = np.zeros(6)
        self.plan = None

    # ---------------------------------------------------------------- 실행
    def run(self) -> dict:
        """세우기 성공 뒤 부른다. → 세우기 결과에 덮어쓸 칸. 예외를 내지 않는다."""
        out = {"success": False, "reason": "", "code": "loaded", "detail": {}, "home": False,
               "stopped": False, "stop_sent": False, "stop_confirmed": None}
        try:
            self.ep.emit({"event": "phase", "phase": "PICKING"})
            legs = self._prepare()
            self._pick(legs)
            self.ep.emit({"event": "phase", "phase": "LOADING"})
            self._load()
            out["success"] = True
        except Exception as exc:
            end = exc if isinstance(exc, End) else End(ARM_FAULT, "internal_error", error=repr(exc))
            out.update(reason=end.reason, code=end.code, detail=end.detail, stopped=end.reason == STOPPED)
            if end.stop:
                out.update(stop_sent=True, stop_confirmed=self.ep.robot.stop())
        if out["success"]:
            self.ep.emit({"event": "phase", "phase": "RETURNING"})
            out["home"] = self._go_home()
        out["box_at"] = self.box_at
        self.ep.log("pick_result", **out)
        return out

    # ---------------------------------------------------------------- 읽기
    def _gripper(self):
        value = self.ep._call("get_gripper")["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            raise End(ARM_FAULT, "gripper_read", value=value)
        return float(value)

    def _measure(self, need=True):
        """measure_s 동안 새로 받은 상자 자세로 잰다. 장면이 모자라면 None(need면 RECOGNITION_ERROR)."""
        start, seen = time.monotonic(), {}
        while time.monotonic() - start < self.g.measure_s:
            box = self.ep._latest_box()
            if box is not None and box.received >= start:
                seen[box.received] = box
            self.ep._wait(0.02)
        if len(seen) < self.g.measure_min_frames:
            if need:
                raise End(RECOGNITION_ERROR, "pick_box_not_seen", frames=len(seen))
            return None
        b = measure_of(list(seen.values()))
        self.ep.log("pick_box", **b)
        return b

    # ---------------------------------------------------------------- 움직이기 전: 상자 · 계획 · 모든 구간 검사
    def _prepare(self):
        q0 = self.ep._joints()
        self.ep._temps()
        b = self._measure()
        g = self.g
        where = {k: round(b[k], 1) for k in ("x", "y", "phi", "yaw")}
        if abs(b["phi"]) > g.box_max_tilt_deg or not b["face"]:
            raise End(PICK_FAILED, "box_not_standing", stop=False, **where)
        if not (g.box_x_mm[0] <= b["x"] <= g.box_x_mm[1] and g.box_y_mm[0] <= b["y"] <= g.box_y_mm[1]
                and abs(b["yaw"]) <= g.box_max_yaw_deg):
            raise End(PICK_FAILED, "box_out_of_reach", stop=False, **where)
        try:
            P = pg.plan_grasp(self.frame, b["x"], b["y"], b["yaw"], g)
        except pg.PlanError as exc:
            raise End(PICK_FAILED, "no_grasp_plan", stop=False, why=str(exc), **where) from exc
        self.plan, self.b0 = P, b
        box = pg.box_of(b["x"], b["y"], b["yaw"])
        back = q0 + BACK_OFF_DEG
        up = pg.upright(P["pre"])
        # 세운 끝 → 상자 위(HOME 없이, N-5). 첫 구간은 세운 손이 상자 바로 옆이라 "간격이 처음보다 줄지 않음"으로 본다
        start_gap = pg.box_gap(np.vstack(pg.hand_pts(self.frame.tcp(q0), 0)), *box)
        legs = [("back_off", q0, back, 0, min(g.leg_box_gap_mm, start_gap - 1.0)),
                ("upright", back, up, 0, g.leg_box_gap_mm),
                ("j2_up", up, pg.j2_up(P["pre"]), g.open_value, g.leg_box_gap_mm),
                ("above_box", pg.j2_up(P["pre"]), P["pre"], g.open_value, g.leg_box_gap_mm)]
        legs = [(name, a, b_, v, box, min_box, 0.0) for name, a, b_, v, min_box in legs]
        legs += pg.recorded_legs(self.frame, P, self.poses, g)      # 든 뒤: 녹화 자세(녹화 검사 도구와 같은 함수)
        report = pg.check_legs(self.frame, legs, g)
        bad = next((row for row in report if not row["ok"]), None)
        if bad is not None:
            self.ep.log("pick_plan", legs=report)
            raise End(PICK_FAILED, "path_not_clear", stop=False, **{k: v for k, v in bad.items() if k != "ok"})
        self.ep.log("pick_plan", box=b, p0=P["p0"], depth=P["depth"], pre=P["pre"], grasp=P["grasp"],
                    lift=P["lift"], gap_finger=P["gap_finger"], gap_body=P["gap_body"],
                    legs=report)
        return dict(back=back, up=up)

    # ---------------------------------------------------------------- 이동
    def _go(self, name, target, speed, v, fine=False, tol=None):
        """큰 이동 한 번. fine이면 도착 오차를 고쳐 다시 보낸다(원본 go). 도는 동안 바닥 · 중단 · 지연을 본다."""
        target = np.asarray(target, float)
        tol = tol if tol is not None else (self.g.fine_tol_deg if fine else self.g.arrive_tol_deg)
        for _ in range(MAX_FIX if fine else 1):
            command = np.clip(target + self.bias, pg.LO + .5, pg.HI - .5)
            self.ep._check_stop()
            # 움직인 뒤의 온도 정지는 ARM_FAULT(episode._temps는 steps_done으로 가름). 세운 뒤면 이미 그렇다
            self.ep.moved, self.ep.steps_done = True, max(self.ep.steps_done, 1)
            self.ep._call("move_to", angles=command.tolist(), speed=int(speed))
            self.ep._wait(self.ep.run_params.move_min_wait_s)
            started = time.monotonic()
            while True:
                q, moving = self.ep._joints(), self.ep._call("is_moving")["moving"]
                f, b = self.frame.floor_min(q, v)
                if f < self.g.min_finger_floor_mm - 2 or b < self.g.min_body_floor_mm - 4:
                    raise End(ARM_FAULT, "floor_risk_measured", move=name, finger=round(f, 1), body=round(b, 1))
                if not moving:
                    break
                if time.monotonic() - started > MOVE_TIMEOUT_S:
                    raise End(ARM_FAULT, "move_timeout", move=name)
                self.ep._wait(0.05)
            self.ep._wait(SETTLE_S)
            q = self.ep._joints()
            error = target - q
            if not fine or float(np.abs(error).max()) <= 0.5:
                break
            self.bias = np.clip(self.bias + .8 * error, -3.5, 3.5)
        self.ep.log("pick_move", name=name, target=target, command=command, q=q, error=error, bias=self.bias)
        if float(np.abs(error).max()) > tol:
            raise End(ARM_FAULT, "arrive_error", move=name, error_deg=round(float(np.abs(error).max()), 2))
        self.ep._temps()
        return q

    def _grip(self, value, low, high, name):
        """그리퍼 명령 → 멈출 때까지(gripper_wait_s) → 값. 범위 밖이면 None."""
        self.ep._call("gripper", value=int(value), speed=20)
        deadline = time.monotonic() + self.g.gripper_wait_s
        self.ep._wait(SETTLE_S)
        while self.ep._call("get_gripper")["moving"] and time.monotonic() < deadline:
            self.ep._wait(0.1)
        got = self._gripper()
        self.ep.log("pick_grip", name=name, command=value, value=got)
        return got if low <= got <= high else None

    def _held(self, name):
        got = self._gripper()
        if not self.g.held_min <= got <= self.g.held_max:
            self.box_at = UNKNOWN
            raise End(PICK_FAILED, "dropped", at=name, value=got)

    def _box_moved(self, b, b0, mm, deg):
        return np.hypot(b["x"] - b0["x"], b["y"] - b0["y"]) > mm or abs(b["phi"] - b0["phi"]) > deg

    # ---------------------------------------------------------------- PICKING
    def _pick(self, legs):
        g, P, b0 = self.g, self.plan, self.b0
        self._go("back_off", legs["back"], g.transit_speed, 0)
        self._go("upright", legs["up"], g.transit_speed, 0)
        if self._grip(g.open_value, g.open_min, 100, "open") is None:
            raise End(ARM_FAULT, "gripper_not_open_before_pick")
        self._go("j2_up", pg.j2_up(P["pre"]), g.transit_speed, g.open_value)
        self._go("above_box", P["pre"], g.approach_speed, g.open_value, fine=True)
        b = self._measure(need=False)
        if b is not None and self._box_moved(b, b0, 3.0, 4.0):
            raise End(PICK_FAILED, "box_moved_before_grasp", dx=round(b["x"] - b0["x"], 1))
        for k, q in enumerate(P["approach"]):            # 원본: 천천히, 걸음마다 상자를 봄
            self._go(f"descend_{k + 1}", q, g.descend_speed, g.open_value, fine=True)
            b = self._measure(need=False)
            if b is not None and self._box_moved(b, b0, g.descend_box_mm, g.descend_box_deg):
                raise End(PICK_FAILED, "box_touched_on_descend", step=k + 1, dx=round(b["x"] - b0["x"], 1))
        z_ref = b["z"] if b is not None else None
        got = self._grip(g.close_value, g.grip_min, g.grip_max, "close")
        if got is None:
            raise End(PICK_FAILED, "grip_failed", value=self._gripper())
        self.box_at = GRIPPER                            # 이제부터 멈추면 쥔 채로 멈춘다
        self._go("lift", P["lift"], g.lift_speed, g.held_value, fine=True)
        self._held("lift")
        if z_ref is None:
            raise End(PICK_FAILED, "no_box_height_before_lift")
        b = self._measure()
        if b["z"] - z_ref < g.lift_check_mm:
            raise End(PICK_FAILED, "not_lifted", rise_mm=round(b["z"] - z_ref, 1))
        self.z_ref = z_ref

    # ---------------------------------------------------------------- LOADING
    def _load(self):
        g = self.g
        for k, q in enumerate(self.poses["carry"]):
            self._go(f"carry_{k}", q, g.carry_speed, g.held_value)
            self._held(f"carry_{k}")
            if k == 0:                                   # 첫 자세가 들어 올린다. 손에 가려 안 보이면 쥔 값만 믿는다
                b = self._measure(need=False)
                if b is not None and b["z"] - self.z_ref < g.carry_rise_mm:
                    raise End(PICK_FAILED, "not_lifted_high", rise_mm=round(b["z"] - self.z_ref, 1))
        self._go("place", self.poses["place"], g.carry_speed, g.held_value)
        self._held("place")
        for attempt in range(g.open_retries):             # ~/stand_box_real/step.py: 다시 보내고 그래도 안 되면 실패
            if self._grip(g.open_value, g.open_min, 100, f"release_{attempt + 1}") is not None:
                break
        else:
            raise End(PICK_FAILED, "gripper_not_open", value=self._gripper())   # 아직 쥔 채(GRIPPER)
        self.box_at = UNKNOWN                            # 놓았지만 판정 전
        for k, q in enumerate(self.poses["exit"]):        # 녹화한 수직 이탈
            self._go(f"exit_{k}", q, g.carry_speed, g.open_value)
        where = self._load_check()
        self.box_at = where
        if where == PLATE:
            raise End(PICK_FAILED, "box_on_plate")
        if where != BASKET:
            raise End(PICK_FAILED, "load_not_confirmed")

    def _load_check(self) -> str:
        """팔이 빠진 뒤 load_check_s 동안 본다. 카메라 오류 · 장면 부족 → UNKNOWN, 작업판 높이에 상자 → PLATE, 아니면 BASKET."""
        box = self.ep.box
        frames = getattr(box, "frames", None)
        if frames is None:
            self.ep.log("load_check", result=UNKNOWN, why="no_frame_count")
            return UNKNOWN
        start, seen = time.monotonic(), []
        try:
            while time.monotonic() - start < self.g.load_check_s:
                b = box.latest()
                if b is not None and b.received >= start:
                    seen.append(float(b.pos_m[2] * 1000))
                self.ep._wait(0.05)
            counted = box.frames - frames
        except RuntimeError as exc:                         # 카메라 오류는 판정하지 않는다
            self.ep.log("load_check", result=UNKNOWN, why=str(exc))
            return UNKNOWN
        on_plate = [z for z in seen if z < self.g.plate_max_z_mm]
        result = (UNKNOWN if counted < self.g.load_min_frames
                  else PLATE if len(on_plate) >= 1 else BASKET)
        self.ep.log("load_check", result=result, frames=counted, seen=len(seen), on_plate=len(on_plate))
        return result

    # ---------------------------------------------------------------- RETURNING
    def _go_home(self) -> bool:
        """이탈 끝 → 녹화한 HOME 길 → 서보 0 → confirm_home. 실패해도 적재 성공은 그대로(home_pending)."""
        try:
            for k, q in enumerate(self.poses["home_path"]):
                self._go(f"home_{k}", q, self.g.home_speed, self.g.open_value)
            self._go("home", np.zeros(6), self.g.home_speed, self.g.open_value)
            return bool(self.ep._call("confirm_home", tolerance_deg=self.ep.run_params.home_tol_deg)["home"])
        except End as end:
            stopped = self.ep.robot.stop()
            self.ep.log("pick_return_failed", reason=end.reason, code=end.code, detail=end.detail,
                        stop_confirmed=stopped)
            return False


def run_pick_only(episode, pick, poses, from_current=False) -> dict:
    """현장 시험용(F-3 · F-5 · F-7): 세우기 없이, 이미 선 상자를 집는다. 노드 · 관제는 이 길을 쓰지 않는다.

    from_current=False면 팔이 HOME(서보 0)에 있어야 한다. True면 지금 자세(예: 노트북 K2F가 세우고 끝난 자세)에서
    HOME 없이 시작한다(N-5 확인). 어느 쪽이든 모든 구간은 움직이기 전에 검사한다.
    """
    result = {"success": False, "reason": "", "code": "", "detail": {}, "stopped": False, "stop_sent": False,
              "stop_confirmed": None, "home": False, "steps": 0, "moved": False, "picked": False,
              "box_at": PLATE}
    try:
        q = episode._joints()
        episode._temps()
        if not from_current and float(np.abs(q).max()) > episode.run_params.home_tol_deg:
            raise End(NOT_READY, "arm_not_home", stop=False, q=q.tolist())
    except End as end:
        result.update(reason=end.reason, code=end.code, detail=end.detail)
        return result
    result.update(PickLoad(episode, pick, poses).run(), picked=True, moved=episode.moved)
    return result
