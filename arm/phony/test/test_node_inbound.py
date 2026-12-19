"""입고: 인식한 바구니 수로 단을 고르고, 안전위치를 거쳐 집고 놓는다(가짜 ssh · 가짜 로봇팔)."""
from types import SimpleNamespace

import pytest
from fleet_interfaces.msg import ArmState
from phony.inbound_poses import PINKY_ABOVE, PLACE, POSES
from phony.swap_node import pick_level_for
from phony_bench import Bench, setup_environment

IDLE = ArmState.STATE_IDLE
HOME = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def start(seen=("LEFT", 2, 0), **parameters):
        setup_environment(tmp_path, monkeypatch, 0.05)
        bench = Bench(tmp_path, **parameters)
        made.append(bench)
        side, left, right = seen
        bench.node._camera.detect = lambda *a, **k: SimpleNamespace(
            side=side, box=(0, 0, 10, 10), left_count=left, right_count=right, fallback_used=False)
        bench.estop(False)
        bench.mode()
        return bench

    yield start
    for bench in made:
        bench.close()


def outcome(goal):
    status, r = goal.result()
    return status, r.reason, (r.success, r.took_full, r.put_empty_done)


def moves(bench):
    return [r["value"] for r in bench.arm("move")]


FOUR = [("LEFT", 2, 0, 2), ("LEFT", 1, 2, 1), ("RIGHT", 0, 2, 2), ("RIGHT", 2, 1, 1)]


@pytest.mark.parametrize("side, left, right, level", FOUR)
def test_the_level_is_the_number_of_baskets_on_that_side(side, left, right, level):
    assert pick_level_for(side, left, right) == level


@pytest.mark.parametrize("side, left, right", [("RIGHT", 0, 3), ("LEFT", 3, 0), ("LEFT", 0, 0)])
def test_no_pose_for_that_level(side, left, right):
    assert pick_level_for(side, left, right) is None


def test_a_forced_level_wins():
    assert pick_level_for("LEFT", 2, 0, forced_level=1) == 1


def expected(side, level):
    p = POSES[(side, level)]
    before = [q for _, q in p.get("PRE", [])] + [p["ABOVE"], p["PICK"], p.get("LIFT", p["ABOVE"])]
    middle = [q for _, q in p["MID"]] if "MID" in p else [p["TRANSIT"]]
    return [*before, *middle, PINKY_ABOVE, PLACE, PINKY_ABOVE]


@pytest.mark.parametrize("side, left, right, level", FOUR)
def test_the_path_goes_through_every_safe_pose(make, side, left, right, level):
    bench = make(seen=(side, left, right))
    assert outcome(bench.swap(take_full=False)) == ("SUCCEEDED", "", (True, False, True))
    assert moves(bench) == expected(side, level)
    grip = [r["value"] for r in bench.arm("gripper")]
    assert grip == [0, 1, 0], "open, close on the basket, open on the Pode"
    assert bench.state().state == IDLE


def test_with_return_home_it_ends_at_home(make):
    bench = make(return_home=True)
    assert outcome(bench.swap(take_full=False)) == ("SUCCEEDED", "", (True, False, True))
    assert moves(bench) == [*expected("LEFT", 2), HOME], "retreat, then home"


@pytest.mark.parametrize("seen", [("RIGHT", 0, 3), ("LEFT", 3, 0)])
def test_an_unknown_level_does_not_move_the_arm(make, seen):
    bench = make(seen=seen)
    assert outcome(bench.swap(take_full=False)) == ("ABORTED", "RECOGNITION_ERROR", (False, False, False))
    assert bench.arm() == [], "nothing was sent to the arm"
    assert bench.state().state == IDLE
