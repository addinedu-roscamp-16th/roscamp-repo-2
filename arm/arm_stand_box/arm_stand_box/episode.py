# ---- 세우기 한 회차: 시작 자세 → 정책 걸음 → 섰는지 확인 ----
# 원본: 실물 코드 hardcoding_init.py(시작 자세)와 rl_episode_comp.py(걸음 · 감시 · 정지 조건).
# 걸음 계산은 motion/step_plan.py가 하고, 여기서는 보내고 감시하고 멈춘다.
# 원본에 없던 것: 중단 요청(stop, threading.Event), 팔이 홈일 때만 시작, 마지막에 섰는지 확인.
# 끝난 뒤 팔은 마지막 자세 그대로 둔다. return_home이고 상자가 섰을 때만 HOME으로 돌아간다(길과 거리 검사는 motion/retreat.py).
import time

import numpy as np

from arm_stand_box.motion import retreat
from arm_stand_box.motion import step_plan as sp
from arm_stand_box.robot import RobotError
from arm_stand_box.vision.box_tracker import tilt_deg

# ---- 시작 자세: 실물 녹화 궤적의 index 0 · index 5 ----
INDEX0 = np.array([-25.842163644411638, -26.354247926502623, -123.19942479489313,
                   82.14389296003849, -2.620293265273576, -81.21486114955555])
INDEX5 = np.array([-12.843036362342684, -26.523045178193204, -123.2225502613978,
                   80.83630923753604, -6.930117471296017, -73.21593764386174])
BOX_START_M = np.array([0.2732, -0.05, 0.03])

# ---- 결과 사유(액션 result.reason에 넣을 이름, StandBox.action 1.11) ----
NOT_READY = "NOT_READY"
RECOGNITION_ERROR = "RECOGNITION_ERROR"
STAND_FAILED = "STAND_FAILED"
ARM_FAULT = "ARM_FAULT"
STOPPED = "STOPPED"           # 중단 요청을 받음. 취소인지 비상정지인지는 부른 쪽만 안다


class End(Exception):
    """회차를 끝냄. stop=True면 로봇에 정지 명령을 보낸다."""

    def __init__(self, reason, code, stop=True, **detail):
        super().__init__(code)
        self.reason, self.code, self.stop, self.detail = reason, code, stop, detail


def rotation_deg(qa, qb):
    return float(np.degrees(2 * np.arccos(min(1.0, abs(float(np.dot(qa, qb)))))))


def moved_mm(a, b):
    return float(np.linalg.norm(a.pos_m - b.pos_m) * 1000)


class Episode:
    def __init__(self, robot, box, actor, profile, params, compensate, two_stage, stop, emit, log,
                 return_home=False):
        self.robot, self.box, self.actor = robot, box, actor
        self.run_params, self.verify, self.steps = profile.run, profile.verify, profile.steps
        self.params, self.compensate, self.two_stage = params, compensate, two_stage
        self.stop = stop
        self.emit, self.log = emit, log
        self.return_home = return_home
        self.seq = 0
        self.steps_done = 0
        self.track_sag = 10.0
        self.box_start = None
        self.moved = False                # 이동 명령을 하나라도 보냈는가
        self.suspect = False              # 직전 걸음에서 접촉이 의심됨(재전송하지 않기에만 씀)

    # ---------------------------------------------------------------- 실행
    def run(self) -> dict:
        """어떤 경우에도 예외를 내지 않고 결과 하나를 돌려준다."""
        result = {"success": False, "reason": "", "code": "stood", "detail": {},
                  "stopped": False, "stop_sent": False, "stop_confirmed": None, "home": False}
        try:
            self.emit({"event": "phase", "phase": "DETECTING"})
            self._check_before_moving()
            self._go_to_start()
            self._preflight()
            self.emit({"event": "phase", "phase": "STANDING"})
            self._policy_steps()
            self.emit({"event": "phase", "phase": "VERIFYING"})
            self._verify()
            result["success"] = True
            if self.return_home:
                self.emit({"event": "phase", "phase": "RETURNING"})
                result["home"] = self._go_home()
        except Exception as exc:
            end = exc if isinstance(exc, End) else End(ARM_FAULT, "internal_error", error=repr(exc))
            result.update(success=False, reason=end.reason, code=end.code, detail=end.detail,
                          stopped=end.reason == STOPPED)
            if end.stop:
                result.update(stop_sent=True, stop_confirmed=self.robot.stop())
        result["steps"] = self.steps_done
        result["moved"] = self.moved
        try:
            box = self.box.latest()
            result["tilt_deg"] = None if box is None else round(tilt_deg(box.quat_wxyz), 1)
        except RuntimeError:
            result["tilt_deg"] = None
        self.log("result", **result)
        return result

    # ---------------------------------------------------------------- 기다리기와 읽기
    def _check_stop(self):
        if self.stop.is_set():
            raise End(STOPPED, "stop_requested")

    def _wait(self, seconds):
        if seconds > 0:
            self.stop.wait(seconds)
        self._check_stop()

    def _call(self, command, **values):
        try:
            return self.robot.call(command, **values)
        except RobotError as exc:
            raise End(ARM_FAULT, "robot_link", error=str(exc)) from exc

    def _joints(self):
        self._check_stop()
        t = time.monotonic()
        q = np.array(self._call("get_angles")["angles"])
        rtt = (time.monotonic() - t) * 1000
        if rtt > self.run_params.max_rtt_ms:
            raise End(ARM_FAULT, "slow_link", rtt_ms=round(rtt))
        limit = np.degrees(sp.kin.UPPER) + 0.5         # 한계는 ± 대칭
        if np.any(np.abs(q) > limit):
            raise End(ARM_FAULT, "joint_limit", q=q.tolist())
        return q

    def _latest_box(self):
        try:
            return self.box.latest()
        except RuntimeError as exc:
            raise End(RECOGNITION_ERROR, "camera_error", error=str(exc)) from exc

    def _fresh_box(self, timeout_s=2.0):
        deadline = time.monotonic() + timeout_s
        while True:
            box = self._latest_box()
            if box is not None:
                age_ms = (time.monotonic() - box.received) * 1000
                if age_ms <= self.run_params.max_box_age_ms:
                    return box
            if time.monotonic() > deadline:
                raise End(RECOGNITION_ERROR, "no_fresh_box_pose")
            self._wait(0.02)

    def _temps(self):
        """서보 온도와 상태. 조회값이 튀는 일이 있어 높으면 두 번 더 읽어 3번 중 2번 이상일 때만 멈춘다."""
        def hot(temps):
            return max(temps) >= self.run_params.temp_stop_c or temps[3] >= self.run_params.j4_stop_c

        answer = self._call("get_servo_temps")
        if any(answer["status"]):
            raise End(ARM_FAULT, "servo_status", status=answer["status"])
        reads = [answer["temps"]]
        if hot(reads[0]):
            for _ in range(2):
                self._wait(0.3)
                reads.append(self._call("get_servo_temps")["temps"])
            if sum(map(hot, reads)) >= 2:
                # NOT_READY는 "팔은 움직이지 않음"(StandBox.action)이라 이동 명령을 보내기 전에만 낸다.
                # 시작 자세로 옮긴 뒤(정책 걸음 전 포함)는 ARM_FAULT다. 멈춤 동작은 둘 다 같다
                raise End(ARM_FAULT if self.moved else NOT_READY, "servo_hot", temps=reads)
        return reads[-1]

    # ---------------------------------------------------------------- 시작 자세
    def _box_out_of_place(self, box):
        offset = float(np.linalg.norm(box.pos_m - BOX_START_M) * 1000)
        turn = rotation_deg(box.quat_wxyz, [1, 0, 0, 0])
        bad = offset > self.run_params.box_tol_mm or turn > self.run_params.box_tol_deg
        return bad, {"offset_mm": round(offset, 1), "turn_deg": round(turn, 1)}

    def _check_before_moving(self):
        """여기서 끝나면 팔은 한 번도 움직이지 않았다."""
        q = self._joints()
        if float(np.abs(q).max()) > self.run_params.home_tol_deg:
            raise End(NOT_READY, "arm_not_home", stop=False, q=q.tolist())
        self._temps()
        box = self._fresh_box(self.run_params.detect_timeout_s)
        bad, where = self._box_out_of_place(box)
        if bad:
            raise End(RECOGNITION_ERROR, "box_out_of_place", stop=False, **where)
        self.box_start = box

    def _move(self, name, target):
        """큰 이동 한 번. 명령이 씹혀 전혀 움직이지 않았으면 한 번만 다시 보낸다."""
        for _ in range(2):
            before = self._joints()
            started = time.monotonic()
            self.moved = True
            self._call("move_to", angles=target.tolist(), speed=self.run_params.speed)
            self._wait(self.run_params.move_min_wait_s)
            seen_moving = False
            while True:
                q, moving = self._joints(), self._call("is_moving")["moving"]
                seen_moving |= moving
                box = self._latest_box()
                if box and moved_mm(box, self.box_start) > self.run_params.start_box_move_mm:
                    raise End(ARM_FAULT, "box_moved_before_start", move=name)
                if not moving:
                    break
                if time.monotonic() - started > self.run_params.move_timeout_s:
                    raise End(ARM_FAULT, "move_timeout", move=name)
                self._wait(0.1)
            self.log("move", name=name, q_end=q)
            arrived = float(np.abs(q - target).max()) <= self.run_params.start_tol_deg
            if arrived or seen_moving or float(np.abs(q - before).max()) >= 0.2:
                return
        raise End(ARM_FAULT, "move_command_dropped", move=name)

    def _go_to_start(self):
        self._move("home", np.zeros(6))
        self._call("gripper", value=0, speed=self.run_params.speed)
        self._wait(self.run_params.move_min_wait_s)
        deadline = time.monotonic() + 8.0
        while self._call("get_gripper")["moving"]:
            if time.monotonic() > deadline:
                raise End(ARM_FAULT, "gripper_timeout")
            self._wait(0.1)
        self._move("index0", INDEX0)
        self._move("index5", INDEX5)

    def _preflight(self):
        q, box = self._joints(), self._fresh_box()
        gripper = self._call("get_gripper")["value"]
        temps = self._temps()
        error = float(np.abs(q - INDEX5).max())
        bad, where = self._box_out_of_place(box)
        self.log("preflight", joints=q, joint_error_deg=error, gripper=gripper, temps=temps, **where)
        if error > self.run_params.start_tol_deg:
            raise End(ARM_FAULT, "start_pose_error", error_deg=round(error, 2))
        if isinstance(gripper, bool) or not isinstance(gripper, int) \
                or not 0 <= gripper <= self.run_params.gripper_closed_max:
            raise End(ARM_FAULT, "gripper_not_closed", value=gripper)
        if bad:
            raise End(RECOGNITION_ERROR, "box_out_of_place", **where)
        self.box_start = box

    # ---------------------------------------------------------------- 정책 걸음
    def _in_contact(self, box):
        return moved_mm(box, self.box_start) > 2.0 \
            or rotation_deg(box.quat_wxyz, self.box_start.quat_wxyz) > 2.0

    def _send_and_wait(self, command, box):
        """명령 한 번 → 멈출 때까지 감시 → 안정. → (끝 관절각, 움직였는지, 보내기 전 관절각)."""
        before = self._joints()
        self.seq += 1
        self._check_stop()
        self._call("step", angles=command.tolist(), speed=self.run_params.speed, seq=self.seq)
        started = time.monotonic()
        previous, still, reads, seen_moving = None, 0, 0, False
        while True:
            q, moving = self._joints(), self._call("is_moving")["moving"]
            elapsed = time.monotonic() - started
            seen_moving |= moving
            reads += 1
            still = 0 if moving else still + 1
            height = sp.tcp_height_mm(q)
            if height - self.params.shape_offset_mm < self.params.floor_margin_mm:
                raise End(ARM_FAULT, "floor_risk_measured", height_mm=round(height, 1))
            now = self._latest_box()
            if now is not None and moved_mm(now, box) > self.run_params.box_move_mm:
                raise End(ARM_FAULT, "box_moved", mm=round(moved_mm(now, box)))
            change = 0.0 if previous is None else float(np.abs(q - previous).max())
            previous = q
            if elapsed > 0.5 and reads > 3 and still >= 3 and change <= 0.05:
                break
            if elapsed > self.run_params.step_timeout_s:
                raise End(ARM_FAULT, "step_timeout")
            self._wait(0.03)
        self._wait(self.run_params.settle_s)
        q = self._joints()
        return q, seen_moving or float(np.abs(q - before).max()) >= 0.2, before

    def _recover_dropped(self, command, box):
        """명령이 씹혔을 때. 접촉 중이면 그대로 두고 다음 걸음, 아니면 다시 검사하고 한 번만 재전송."""
        now, q = self._fresh_box(), self._joints()
        if self._in_contact(now) or self.suspect:
            return q, "skipped"
        if moved_mm(now, box) > self.run_params.box_move_mm:
            raise End(ARM_FAULT, "box_moved", mm=round(moved_mm(now, box)))
        lowest = sp.path_min_height_mm(q, command) - self.params.shape_offset_mm - self.track_sag
        if lowest < self.params.floor_margin_mm:
            raise End(ARM_FAULT, "floor_risk_before_resend")
        q, moved, _ = self._send_and_wait(command, box)
        if not moved:
            raise End(ARM_FAULT, "command_dropped_twice")
        return q, "resent"

    def _policy_steps(self):
        self._call("reset_seq")
        next_start = time.monotonic()
        for step in range(self.steps):
            self._wait(next_start - time.monotonic())
            next_start = time.monotonic() + self.run_params.period_s
            self._one_step(step)

    def _one_step(self, step):
        box, q = self._fresh_box(), self._joints()
        plan = sp.plan_step(self.actor, q, box.pos_m, box.quat_wxyz, self.params, self.track_sag,
                            self.compensate)
        row = dict(step=step, q=q, box_mm=box.pos_m * 1000, box_quat=box.quat_wxyz,
                   action=plan.action, tcp_target_mm=plan.tcp_target_mm,
                   height_clamped=bool(plan.height_clamped), track_sag_mm=self.track_sag,
                   q_target=plan.q_target, q_cmd=plan.q_command, status=plan.status)
        if plan.status not in (sp.OK, sp.IK_FAILED):
            self.log("step", **row)
            raise End(STAND_FAILED, plan.status, stop=False, step=step)
        handling = None
        if plan.status == sp.OK:
            command = plan.q_command
            stages = sp.two_stage_j2(q, plan, self.params) if self.two_stage else None
            if stages is not None:
                self._send_and_wait(stages[0], box)
                command = stages[1]
            q_end, moved, before = self._send_and_wait(command, box)
            if not moved and float(np.abs(command - before).max()) >= 0.5:
                q_end, handling = self._recover_dropped(command, box)
            error = float(np.abs(q_end - plan.q_target).max())
            if handling != "skipped" and error > self.run_params.max_track_err_deg:
                raise End(ARM_FAULT, "tracking_error", step=step, error_deg=round(error, 2))
            sag = sp.tcp_height_mm(plan.q_target) - sp.tcp_height_mm(q_end)
            self.track_sag = max(self.track_sag, sag)
            self.suspect = error > 1.5 or sag > 5.0
            row.update(q_end=q_end, temps=self._temps(), dropped=handling)
        self.steps_done = step + 1
        self.log("step", **row)
        self.emit({"event": "step", "step": step, "tilt_deg": round(tilt_deg(box.quat_wxyz), 1)})

    # ---------------------------------------------------------------- 확인
    def _verify(self):
        """팔을 움직이지 않고 hold_s 동안 기울기가 범위 안인지 본다."""
        deadline = time.monotonic() + self.verify.hold_s
        while True:
            tilt = tilt_deg(self._fresh_box().quat_wxyz)
            if not self.verify.min_tilt_deg <= tilt <= self.verify.max_tilt_deg:
                raise End(STAND_FAILED, "not_standing", stop=False, tilt_deg=round(tilt, 1))
            if time.monotonic() >= deadline:
                return
            self._wait(0.1)

    # ---------------------------------------------------------------- HOME 복귀 (return_home일 때, 상자가 섰을 때만)
    def _go_home(self) -> bool:
        """→ HOME에 멈춘 것을 확인했는가. 길이 좁거나 팔이 닿지 못하면 False: 세우기는 성공이고 팔은 그 자리에 남는다.

        중단 요청이거나 돌아가다 상자를 건드렸으면 성공이 아니므로 End를 낸다.
        """
        box, q = self._fresh_box(), self._joints()
        stops, box_mm, floor_mm = retreat.plan(q, box)
        clear = retreat.is_clear(box_mm, floor_mm)
        self.log("return_home", q=q, box_mm=round(box_mm, 1), floor_mm=round(floor_mm, 1), clear=clear)
        if not clear:
            return False
        try:
            for target in stops:
                self._retreat_to(target, box)
            home = self._call("confirm_home", tolerance_deg=self.run_params.home_tol_deg)["home"]
        except End as end:
            if end.reason != ARM_FAULT:
                raise
            stopped = self.robot.stop()
            self.log("return_home_failed", code=end.code, detail=end.detail, stop_confirmed=stopped)
            return False
        self._box_still_stands(box)
        return home

    def _retreat_to(self, target, box):
        self._check_stop()
        self._call("move_to", angles=target.tolist(), speed=self.run_params.home_speed)
        started, still = time.monotonic(), 0
        while still < 3:
            q, moving = self._joints(), self._call("is_moving")["moving"]
            self._box_still_stands(box)
            arrived = float(np.abs(q - target).max()) <= self.run_params.home_tol_deg
            still = still + 1 if arrived and not moving else 0
            if time.monotonic() - started > self.run_params.move_timeout_s:
                raise End(ARM_FAULT, "return_home_timeout", q=q.tolist())
            self._wait(0.1)

    def _box_still_stands(self, before):
        """새로 본 상자가 있으면 선 자리에서 움직이지 않았는지 본다. 팔에 가려 안 보이는 동안은 판단하지 않는다."""
        now = self._latest_box()
        if now is None or (time.monotonic() - now.received) * 1000 > self.run_params.max_box_age_ms:
            return
        if (moved_mm(now, before) > self.run_params.start_box_move_mm
                or rotation_deg(now.quat_wxyz, before.quat_wxyz) > 5.0):
            raise End(STAND_FAILED, "box_disturbed_on_return", mm=round(moved_mm(now, before), 1))
