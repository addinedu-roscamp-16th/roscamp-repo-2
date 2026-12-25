"""녹화 도구(record_poses): 읽기만 하고, 녹화한 자세를 집기 실행과 같은 검사로 본다."""
import json
from dataclasses import replace

import numpy as np
import pytest
from arm_stand_box import record_poses as rp
from arm_stand_box.motion import pick_geom as pg
from arm_stand_box.settings import PickParams
from fake_relay import FakeRelay

V3 = (-0.46, -4.86, 1.68, -0.06, 0.0, 0.0)
BOX = (315.3, -45.0, 0.0)


@pytest.fixture
def relay():
    r = FakeRelay("--max-step-deg", "30")
    yield r
    r.close()


def script(*lines):
    it = iter(lines)
    return lambda _prompt: next(it)


def test_capture_reads_poses_into_slots_without_moving_the_arm(relay, tmp_path):
    out = tmp_path / "poses.json"
    link = rp.ReadOnlyLink("127.0.0.1", relay.port)
    said = []
    data = rp.capture(link, out, ask=script("", "", "place", "", "exit", "", "home_path", "quit"), say=said.append)
    link.close()
    assert len(data["carry"]) == 2 and data["place"] == [0.0] * 6 and len(data["exit"]) == 1
    assert data["home_path"] == [] and json.loads(out.read_text()) == data
    assert relay.state()["log"] == []                     # 가짜 로봇에 움직임 · 그리퍼 명령이 하나도 없음


def test_the_link_refuses_any_command_that_moves(relay):
    link = rp.ReadOnlyLink("127.0.0.1", relay.port)
    for command in ("move_to", "step", "gripper", "stop", "release_all_servos", "confirm_home"):
        with pytest.raises(RuntimeError):
            link.call(command, angles=[0] * 6)
    link.close()
    assert relay.state()["log"] == []


def _good_poses(g):
    frame = pg.Frame(V3)
    plan = pg.plan_grasp(frame, *BOX, g)
    up = plan["lift"] + [0, 25, 0, -20, 0, 0]
    place = np.array([95, *up[1:]]) + [0, -5, 0, 0, 0, 0]
    return {"carry": [up.tolist(), [95, *up[1:]]], "place": place.tolist(),
            "exit": [(place + [0, 10, 0, 0, 0, 0]).tolist()], "home_path": [[95.0, 0, 0, 0, 0, 0]]}


def test_check_passes_clear_poses_and_fails_one_into_the_plate(tmp_path):
    g = replace(PickParams(), zero_offset_deg=V3)
    path = tmp_path / "poses.json"
    poses = _good_poses(g)
    path.write_text(json.dumps(poses))
    assert rp.check(path, g, BOX, say=lambda _: None)
    poses["carry"][0][1] = -100.0
    path.write_text(json.dumps(poses))
    lines = []
    assert not rp.check(path, g, BOX, say=lines.append)
    assert any(line.startswith("걸림 carry_0") for line in lines)


def test_check_needs_the_zero_offset_and_every_slot(tmp_path):
    path = tmp_path / "poses.json"
    path.write_text(json.dumps(rp.empty()))
    assert not rp.check(path, replace(PickParams(), zero_offset_deg=V3), BOX, say=lambda _: None)
    path.write_text(json.dumps(_good_poses(replace(PickParams(), zero_offset_deg=V3))))
    assert not rp.check(path, PickParams(), BOX, say=lambda _: None)
