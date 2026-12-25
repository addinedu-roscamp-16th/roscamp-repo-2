"""회차 실행: 명령 누락, 온도, 접촉, 상자를 놓침 등 정지 조건(프로세스 · 중계 없이 대역 로봇으로)."""
import threading
import time
from dataclasses import replace
from importlib.util import find_spec

import numpy as np
import pytest
from arm_stand_box.settings import load_profile
from arm_stand_box.vision.box_pose import BoxPose

HAS_TORCH = find_spec("torch") is not None
pytestmark = pytest.mark.skipif(not HAS_TORCH, reason="torch is only in the stand_box venv")
if HAS_TORCH:
    from arm_stand_box import episode as ep
    from arm_stand_box.motion.compensation import make_compensation
    from arm_stand_box.motion.step_plan import StepParams
    from arm_stand_box.policy.actor import load_actor
    from arm_stand_box.robot import RobotError

LYING, STANDING = [1.0, 0, 0, 0], [np.sqrt(0.5), 0, np.sqrt(0.5), 0]


class ArmStandIn:
    """명령하면 바로 도착한다. drop에 든 번째 걸음 명령은 무시한다."""

    def __init__(self, drop=()):
        self.q, self.gripper, self.drop = [0.0] * 6, 100, set(drop)
        self.sent, self.stops, self.broken = 0, 0, False
        self.temps = lambda: [30] * 6
        self.on_move = lambda: None

    def call(self, command, **values):
        if self.broken:
            raise RobotError(f"{command}: no reply")
        if command == "step":
            self.sent += 1
            if self.sent not in self.drop:
                self.q = values["angles"]
        elif command == "move_to":
            self.q = values["angles"]
            self.on_move()
        elif command == "gripper":
            self.gripper = values["value"]
        return {"angles": self.q, "moving": False, "value": self.gripper,
                "temps": self.temps(), "status": [0] * 6, "home": max(map(abs, self.q)) < 5}

    def stop(self):
        self.stops += 1
        return not self.broken


class BoxStandIn:
    """걸음 수에 따라 자세를 정한다: stand_at 걸음부터 선다."""

    def __init__(self, stand_at=2, offset_mm=0.0):
        self.stand_at, self.offset_mm = stand_at, offset_mm
        self.steps, self.lost, self.push_mm = 0, False, 0.0

    def latest(self):
        quat = STANDING if self.steps >= self.stand_at else LYING
        pos = ep.BOX_START_M + np.array([(self.offset_mm + self.push_mm) / 1000, 0, 0])
        received = time.monotonic() - (10.0 if self.lost else 0.0)
        return BoxPose(pos, np.array(quat), received)


def run(robot=None, box=None, steps=3, on_step=None, mode="b1", return_home=False, **run_values):
    robot, box = robot or ArmStandIn(), box or BoxStandIn()
    profile = load_profile("ep20s_b1")
    fast = replace(profile.run, **{"period_s": 0.01, "settle_s": 0.01, "move_min_wait_s": 0.01,
                                   "detect_timeout_s": 0.2, **run_values})
    profile = replace(profile, steps=steps, run=fast, verify=replace(profile.verify, hold_s=0.2),
                      compensation=replace(profile.compensation, mode=mode))
    stop, events, rows = threading.Event(), [], []

    def emit(event):
        events.append(event)
        if event["event"] == "step":
            box.steps += 1
            if on_step:
                on_step(event["step"], robot, box, stop)

    compensate, two_stage = make_compensation(profile.compensation)
    result = ep.Episode(robot, box, load_actor("ep20s"), profile, StepParams(**profile.step),
                        compensate, two_stage, stop, emit,
                        lambda kind, **v: rows.append({"kind": kind, **v}), return_home).run()
    return result, robot, events, rows


def test_a_standing_box_is_a_success():
    result, robot, events, _ = run()
    assert result["success"] and result["reason"] == "" and result["steps"] == 3
    assert [e["phase"] for e in events if e["event"] == "phase"] == \
        ["DETECTING", "STANDING", "VERIFYING"]
    assert robot.stops == 0


def test_a_lying_box_is_stand_failed():
    result, *_ = run(box=BoxStandIn(stand_at=99))
    assert (result["reason"], result["code"]) == ("STAND_FAILED", "not_standing")


def test_an_arm_away_from_home_never_moves():
    robot = ArmStandIn()
    robot.q = [30.0, 0, 0, 0, 0, 0]
    result, *_ = run(robot)
    assert (result["reason"], result["code"]) == ("NOT_READY", "arm_not_home")
    assert robot.q[0] == 30.0 and robot.gripper == 100


def test_a_box_out_of_place_never_moves_the_arm():
    robot = ArmStandIn()
    result, *_ = run(robot, BoxStandIn(offset_mm=8.0))
    assert (result["reason"], result["code"]) == ("RECOGNITION_ERROR", "box_out_of_place")
    assert robot.q == [0.0] * 6


def test_a_dropped_command_is_resent_once():
    result, robot, _, rows = run(ArmStandIn(drop=[2]))
    assert result["success"] and robot.sent == 4
    assert [r.get("dropped") for r in rows if r["kind"] == "step"] == [None, "resent", None]


def test_a_command_dropped_twice_stops():
    result, robot, *_ = run(ArmStandIn(drop=[2, 3]))
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "command_dropped_twice")
    assert robot.stops == 1


def test_a_command_dropped_in_contact_is_not_resent():
    def touch(step, robot, box, stop):
        box.push_mm = 3.0                      # 2 mm 넘게 밀림 = 접촉
    result, robot, _, rows = run(ArmStandIn(drop=[2]), on_step=touch)
    assert robot.sent == 3 and result["success"]
    assert [r.get("dropped") for r in rows if r["kind"] == "step"][1] == "skipped"


def test_one_odd_temperature_reading_is_ignored_but_a_hot_servo_stops():
    robot, reads = ArmStandIn(), iter([30, 30, 99] + [30] * 99)
    robot.temps = lambda: [30, 30, next(reads, 30), 30, 30, 30]
    assert run(robot)[0]["success"]

    def heat(step, robot, box, stop):
        robot.temps = lambda: [30, 30, 30, 61, 30, 30]
    result, robot, *_ = run(on_step=heat)
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "servo_hot") and robot.stops == 1


def test_a_hot_servo_before_the_start_is_not_ready():
    robot = ArmStandIn()
    robot.temps = lambda: [30, 30, 30, 61, 30, 30]
    result, *_ = run(robot)
    assert (result["reason"], result["code"]) == ("NOT_READY", "servo_hot")
    assert not result["moved"] and robot.q == [0.0] * 6


HOT, COOL = [30, 30, 30, 61, 30, 30], [30] * 6


def test_a_hot_servo_after_moving_to_the_start_is_arm_fault():
    """NOT_READY는 팔이 움직이지 않았다는 뜻이다(StandBox.action). 시작 자세로 옮긴 뒤 온도에 걸리면
    정책 걸음 전(steps 0)이어도 ARM_FAULT로 끝나고, 멈춤은 그대로 보낸다."""
    robot = ArmStandIn()
    robot.temps = lambda: COOL
    robot.on_move = lambda: setattr(robot, "temps", lambda: HOT)
    result, robot, *_ = run(robot)
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "servo_hot")
    assert result["moved"] and result["steps"] == 0 and robot.stops == 1


def test_a_hot_servo_on_the_first_policy_step_is_arm_fault():
    """첫 걸음의 온도 검사는 steps_done을 올리기 전이라, 옛 판은 여기서도 NOT_READY를 냈다."""
    robot = ArmStandIn()
    robot.temps = lambda: HOT if robot.sent >= 1 else COOL
    result, robot, *_ = run(robot)
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "servo_hot")
    assert result["moved"] and result["steps"] == 0 and robot.stops == 1


def test_losing_the_box_or_the_robot_stops():
    result, robot, *_ = run(on_step=lambda step, robot, box, stop: setattr(box, "lost", True))
    assert (result["reason"], result["code"]) == ("RECOGNITION_ERROR", "no_fresh_box_pose")
    assert result["stop_confirmed"] is True
    result, *_ = run(on_step=lambda step, robot, box, stop: setattr(robot, "broken", True))
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "robot_link")
    assert result["stop_sent"] is True and result["stop_confirmed"] is False


def test_a_stop_request_sends_no_more_steps():
    result, robot, *_ = run(on_step=lambda step, robot, box, stop: stop.set())
    assert (result["reason"], result["stopped"]) == ("STOPPED", True)
    assert (robot.sent, robot.stops) == (1, 1)


def test_the_compensation_mode_changes_what_is_sent():
    plain = run(mode="none", steps=1)[3]
    b1 = run(mode="b1", steps=1)[3]
    b2 = run(mode="b2", steps=3)[1]
    step = next(r for r in plain if r["kind"] == "step")
    assert np.array_equal(step["q_cmd"], step["q_target"])
    step = next(r for r in b1 if r["kind"] == "step")
    assert np.abs(step["q_cmd"] - step["q_target"]).max() > 0.1
    assert b2.sent >= 3


# ---- HOME 복귀
@pytest.fixture
def way_back(monkeypatch):
    """길과 거리 검사는 test_retreat.py가 본다. 여기서는 (길, 넉넉함)을 정해 준다."""
    from arm_stand_box.motion import retreat
    answer = {"clear": True}
    monkeypatch.setattr(retreat, "plan", lambda q, box: ([q + 10, np.zeros(6)], 30.0, 30.0))
    monkeypatch.setattr(retreat, "is_clear", lambda *_: answer["clear"])
    return answer


def during_return(act):
    """시작 자세로 갈 때의 이동 세 번 뒤, 돌아가는 첫 이동에서 act(로봇)를 부르는 로봇."""
    robot, moves = ArmStandIn(), []

    def on_move():
        moves.append(1)
        if len(moves) == 4:
            act(robot)
    robot.on_move = on_move
    return robot


def test_it_goes_home_only_after_the_box_stands(way_back):
    result, robot, *_ = run(return_home=True)
    assert result["success"] and result["home"] and list(robot.q) == [0.0] * 6
    result, robot, *_ = run(box=BoxStandIn(stand_at=99), return_home=True)
    assert result["reason"] == "STAND_FAILED" and not result["home"] and max(map(abs, robot.q)) > 5
    result, robot, *_ = run()
    assert result["success"] and not result["home"] and max(map(abs, robot.q)) > 5, "off by default"


def test_a_narrow_way_is_not_taken(way_back):
    way_back["clear"] = False
    result, robot, *_ = run(return_home=True)
    assert result["success"] and not result["home"] and max(map(abs, robot.q)) > 5


def test_a_stop_on_the_way_home(way_back):
    stop = []
    robot = during_return(lambda robot: stop[0].set())
    result, *_ = run(robot, return_home=True,
                     on_step=lambda step, robot, box, event: stop.append(event))
    assert (result["success"], result["reason"], result["stopped"], result["home"]) == \
        (False, "STOPPED", True, False)
    assert robot.stops == 1 and max(map(abs, robot.q)) > 5


def test_knocking_the_box_on_the_way_home_is_a_failure(way_back):
    box = BoxStandIn()
    robot = during_return(lambda robot: setattr(box, "push_mm", 12.0))
    result, *_ = run(robot, box, return_home=True)
    assert (result["success"], result["code"]) == (False, "box_disturbed_on_return")
    assert robot.stops == 1 and not result["home"]


def test_losing_the_arm_on_the_way_home_keeps_the_success(way_back):
    robot = during_return(lambda robot: setattr(robot, "broken", True))
    result, *_ = run(robot, return_home=True)
    assert result["success"] and not result["home"]
