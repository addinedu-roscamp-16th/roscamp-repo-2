"""세운 뒤 집기 · 운반 · 적재 · HOME(pick_load.py)을 가짜 팔 · 가짜 상자로(원본 box_lay5 SimWorld의 경우들)."""
import json
import threading
import time
from dataclasses import replace
from importlib.util import find_spec

import numpy as np
import pytest
from arm_stand_box.motion import pick_geom as pg
from arm_stand_box.settings import PickParams, load_pick_poses, load_profile, pick_not_ready
from arm_stand_box.vision.box_pose import BoxPose
from scipy.spatial.transform import Rotation

HAS_TORCH = find_spec("torch") is not None
pytestmark = pytest.mark.skipif(not HAS_TORCH, reason="torch is only in the stand_box venv")
if HAS_TORCH:
    from arm_stand_box import pick_load as pl
    from arm_stand_box.episode import Episode
    from arm_stand_box.motion.step_plan import StepParams

V3 = (-0.46, -4.86, 1.68, -0.06, 0.0, 0.0)
# 새 팔 세우기 성공 끝 자세(12-19 22:59, 노트북 각 → 서보 각 J6 + 39.19)와 그때 선 상자
STAND_END = np.array([-5.7, -29.5, -104.6, 74.3, 5.0, -139.5 + 39.19])
BOX_XY, BOX_Z = (315.3, -45.0), 45.0


def standing_quat(yaw_deg=0.0):
    """선 상자: 60 mm 축이 아래, 80 mm 축이 수평(measure_of가 phi 0 · face로 읽는 자세)."""
    c, s = np.cos(np.radians(yaw_deg)), np.sin(np.radians(yaw_deg))
    M = np.column_stack([[0, 0, -1.0], [-s, c, 0], [c, s, 0]])
    x, y, z, w = Rotation.from_matrix(M).as_quat()
    return np.array([w, x, y, z])


class World:
    """가짜 팔 + 가짜 상자 + 가짜 카메라. case로 원본 SimWorld의 경우를 고른다."""

    def __init__(self, frame, case="ok"):
        self.frame, self.case = frame, case
        self.q, self.grip, self.cmd_grip = STAND_END.copy(), 0.0, 0
        self.box = np.array([*BOX_XY, BOX_Z])
        self.held_at = None                    # 잡을 때 손끝 z(mm)
        self.place = "plate"                   # plate · hand · basket
        self.frames, self.calls, self.stops, self.moves = 0, [], 0, []
        self.stop_event = None

    # ---- 중계 명령 ----
    def call(self, command, **v):
        self.calls.append((command, v))
        if command == "get_angles":
            return {"angles": self.q.tolist()}
        if command == "is_moving":
            return {"moving": False}
        if command == "get_servo_temps":
            return {"temps": [30] * 6, "status": [0] * 6}
        if command == "move_to":
            self.q = np.array(v["angles"], float)
            self.moves.append(self.q.copy())
            if self.case == "cancel" and self.place == "hand" and self.q[0] > 50:
                self.stop_event.set()
            return {}
        if command == "gripper":
            self.cmd_grip = v["value"]
            self._gripper(v["value"])
            return {}
        if command == "get_gripper":
            if self.case == "slip" and self.place == "hand" and self.q[0] > 50:
                self.place, self.grip = "plate", 0.0          # 운반 중 떨어뜨림
            return {"value": self.grip, "moving": False}
        if command == "confirm_home":
            return {"home": self.case != "home_fail" and float(np.abs(self.q).max()) < 5}
        raise AssertionError(command)

    def stop(self):
        self.stops += 1
        return True

    def _tip_z(self):
        return float(self.frame.tcp(self.q)[2, 3] * 1000)

    def _gripper(self, value):
        if value >= 85:                                     # 열기
            if self.place == "hand":
                if self.case == "stuck_open":
                    self.grip = 46.0
                    return
                self.place = "plate" if self.case == "stays_on_plate" else "basket"
                self.held_at = None
            self.grip = 99.0
            return
        tip = self.frame.tcp(self.q)[:3, 3] * 1000          # 닫기: 손끝이 상자 높이 안 · 가로로 가까우면 쥔다
        near = np.hypot(*(tip[:2] - self.box[:2])) < 15 and tip[2] < 70
        if near and self.case != "miss":
            self.place, self.grip, self.held_at = "hand", 46.0, self._tip_z()
        else:
            self.grip = 0.0

    # ---- 카메라 ----
    def latest(self):
        if self.case == "no_frames" and self.place == "basket":
            return BoxPose(self.box / 1000, standing_quat(), received=0.0)    # 오래된 값만
        self.frames += 1
        if self.place == "basket":
            return BoxPose(self.box / 1000, standing_quat(), received=0.0)    # 작업판에 없음: 새 값 없음
        z = self.box[2]
        if self.place == "hand":
            if self.q[0] > 30:                              # Pode 쪽: 카메라 밖
                return BoxPose(self.box / 1000, standing_quat(), received=0.0)
            follow = 0.0 if self.case == "not_lifted" else 1.0
            z = self.box[2] + follow * (self._tip_z() - self.held_at)
        return BoxPose(np.array([*self.box[:2], z]) / 1000, standing_quat(), received=time.monotonic())

    def close(self):
        pass


def poses_for(frame, g):
    """시험용 녹화 자세(서보 각). 실물 값이 아니다."""
    plan = pg.plan_grasp(frame, *BOX_XY, 0.0, g)
    up = plan["lift"] + [0, 25, 0, -20, 0, 0]
    carry = [up, [60, *up[1:]], [95, *up[1:]]]
    place = np.array([95, *up[1:]]) + [0, -5, 0, 0, 0, 0]
    out = [place + [0, 10, 0, 0, 0, 0], place + [0, 20, 0, -10, 0, 0]]
    return {"carry": [list(map(float, q)) for q in carry], "place": list(map(float, place)),
            "exit": [list(map(float, q)) for q in out], "home_path": [[95.0, 0, 0, 0, 0, 0]]}


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(pl, "SETTLE_S", 0.0)


def make(tmp_path, case="ok", **pick):
    g = replace(PickParams(), zero_offset_deg=V3, measure_s=0.05, measure_min_frames=2, load_check_s=0.3,
                gripper_wait_s=0.05, **pick)
    frame = pg.Frame(V3)
    path = tmp_path / "poses.json"
    path.write_text(json.dumps(poses_for(frame, g)))
    g = replace(g, poses_file=str(path))
    world = World(frame, case)
    profile = load_profile("ep20s_b1")
    profile = replace(profile, run=replace(profile.run, move_min_wait_s=0.0))
    stop, rows, events = threading.Event(), [], []
    world.stop_event = stop
    episode = Episode(world, world, None, profile, StepParams(**profile.step), None, False, stop,
                      events.append, lambda kind, **v: rows.append((kind, v)))
    episode.moved, episode.steps_done = True, 20             # 세우기가 끝난 상태
    return pl.PickLoad(episode, g, load_pick_poses(g)), world, rows, events


def codes(rows, kind):
    return [v for k, v in rows if k == kind]


def test_a_stood_box_is_picked_loaded_and_the_arm_comes_home(tmp_path, fast):
    pick, world, rows, events = make(tmp_path)
    out = pick.run()
    assert out["success"] and out["box_at"] == pl.BASKET and out["home"], out
    assert [e["phase"] for e in events] == ["PICKING", "LOADING", "RETURNING"]
    assert world.place == "basket" and np.abs(world.q).max() < 1e-9
    assert world.stops == 0
    assert codes(rows, "load_check")[0]["result"] == pl.BASKET


def test_the_arm_goes_from_the_stand_end_to_the_box_without_home(tmp_path, fast):
    pick, world, rows, _ = make(tmp_path)
    pick.run()
    names = [v["name"] for v in codes(rows, "pick_move")]
    assert names[:4] == ["back_off", "upright", "j2_up", "above_box"]
    assert not any(np.abs(q).max() < 1e-9 for q in world.moves[:4])          # 처음 네 이동에 HOME 없음
    legs = codes(rows, "pick_plan")[0]["legs"]
    assert all(leg["ok"] for leg in legs) and legs[0]["leg"] == "back_off"


def test_the_gripper_opens_only_away_from_the_box_and_the_held_part_is_slow(tmp_path, fast):
    pick, world, rows, _ = make(tmp_path)
    pick.run()
    sent = [(c, v) for c, v in world.calls if c in ("move_to", "gripper")]
    first_open = next(i for i, (c, v) in enumerate(sent) if c == "gripper" and v["value"] >= 85)
    assert [c for c, _ in sent[:first_open]] == ["move_to", "move_to"]          # 뒤로 빼고 세운 뒤에야 연다
    closed = next(i for i, (c, v) in enumerate(sent) if c == "gripper" and v["value"] < 85)
    released = max(i for i, (c, v) in enumerate(sent) if c == "gripper" and v["value"] >= 85)
    held = [v["speed"] for c, v in sent[closed:released] if c == "move_to"]
    assert held and max(held) <= pick.g.carry_speed


def test_nothing_moves_when_the_plan_has_a_leg_into_the_plate(tmp_path, fast):
    pick, world, _, _ = make(tmp_path)
    pick.poses["carry"][1][1] = -100.0                       # 녹화 자세 하나가 바닥 쪽
    out = pick.run()
    assert out["reason"] == pl.PICK_FAILED and out["code"] == "path_not_clear"
    assert out["box_at"] == pl.PLATE and world.moves == [] and world.stops == 0


def test_a_box_out_of_reach_is_not_picked(tmp_path, fast):
    pick, world, _, _ = make(tmp_path)
    world.box[0] = 340.0
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "box_out_of_reach", pl.PLATE)
    assert world.moves == []


def test_an_empty_grip_leaves_the_box_on_the_plate(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "miss")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "grip_failed", pl.PLATE)
    assert world.stops == 1


def test_a_box_that_does_not_rise_is_held_in_place(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "not_lifted")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "not_lifted", pl.GRIPPER)
    assert world.cmd_grip < 85                                # 그리퍼를 열지 않는다


def test_a_box_dropped_in_carry_is_unknown(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "slip")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "dropped", pl.UNKNOWN)
    assert not out["home"]


def test_a_gripper_that_does_not_open_keeps_the_box(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "stuck_open")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "gripper_not_open", pl.GRIPPER)
    opens = [v for c, v in world.calls if c == "gripper" and v["value"] >= 85]
    assert len(opens) == 1 + pick.g.open_retries              # 집기 전 한 번 + 다시 보내기


def test_a_box_seen_on_the_plate_after_release_is_a_failure(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "stays_on_plate")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "box_on_plate", pl.PLATE)


def test_too_few_camera_frames_is_not_counted_as_loaded(tmp_path, fast):
    pick, world, rows, _ = make(tmp_path, "no_frames")
    out = pick.run()
    assert (out["reason"], out["code"], out["box_at"]) == (pl.PICK_FAILED, "load_not_confirmed", pl.UNKNOWN)
    assert codes(rows, "load_check")[0]["frames"] == 0


def test_a_cancel_while_holding_stops_in_place_without_opening(tmp_path, fast):
    pick, world, _, _ = make(tmp_path, "cancel")
    out = pick.run()
    assert out["reason"] == "STOPPED" and out["stopped"] and out["box_at"] == pl.GRIPPER
    assert world.stops == 1 and world.cmd_grip < 85


def test_a_failed_return_home_keeps_the_load_a_success(tmp_path, fast):
    pick, world, rows, _ = make(tmp_path, "home_fail")
    out = pick.run()
    assert out["success"] and out["box_at"] == pl.BASKET and not out["home"]


def test_pick_load_is_not_ready_without_zero_offset_or_poses(tmp_path):
    assert pick_not_ready(PickParams()) == "zero_offset_not_set"
    assert pick_not_ready(replace(PickParams(), zero_offset_deg=V3)).startswith("poses_not_ready")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"carry": [], "place": [0] * 6, "exit": [[0] * 6], "home_path": []}))
    assert "carry" in pick_not_ready(replace(PickParams(), zero_offset_deg=V3, poses_file=str(bad)))


def test_a_held_box_hanging_below_the_fingers_must_clear_the_plate(tmp_path, fast):
    """들기 → 운반 첫 자세에서 손끝은 바닥 여유가 있어도, 매달린 상자(60 − 잡은 깊이)가 작업판에 닿으면 움직이지 않는다."""
    pick, world, _, _ = make(tmp_path)
    plan = pg.plan_grasp(pick.frame, *BOX_XY, 0.0, pick.g)
    pick.poses["carry"][0] = list(map(float, plan["grasp"]))     # 상자를 쥔 채 다시 잡는 높이로 내려감
    out = pick.run()
    assert (out["code"], out["detail"]["leg"]) == ("path_not_clear", "carry_0")
    assert world.moves == []


def test_pick_only_from_home_loads_a_standing_box(tmp_path, fast):
    pick, world, _, events = make(tmp_path)
    world.q = np.zeros(6)
    pick.ep.moved, pick.ep.steps_done = False, 0
    out = pl.run_pick_only(pick.ep, pick.g, pick.poses)
    assert out["success"] and out["picked"] and out["moved"] and out["box_at"] == pl.BASKET and out["home"]


def test_pick_only_away_from_home_is_not_ready_unless_from_current(tmp_path, fast):
    pick, world, _, _ = make(tmp_path)                       # 팔은 세운 끝 자세
    pick.ep.moved, pick.ep.steps_done = False, 0
    out = pl.run_pick_only(pick.ep, pick.g, pick.poses)
    assert (out["reason"], out["code"], out["moved"]) == ("NOT_READY", "arm_not_home", False)
    assert world.moves == []
    out = pl.run_pick_only(pick.ep, pick.g, pick.poses, from_current=True)
    assert out["success"] and out["box_at"] == pl.BASKET


def test_a_pick_that_is_refused_before_moving_has_not_moved(tmp_path, fast):
    pick, world, _, _ = make(tmp_path)
    world.q = np.zeros(6)
    world.box[0] = 340.0
    pick.ep.moved, pick.ep.steps_done = False, 0
    out = pl.run_pick_only(pick.ep, pick.g, pick.poses)
    assert out["code"] == "box_out_of_reach" and not out["moved"] and world.moves == []
