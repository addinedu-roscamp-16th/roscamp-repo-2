"""return_home: HOME에서 시작하고, 정상으로 끝났을 때만 HOME으로 돌아온다(가짜 ssh · 가짜 로봇팔)."""
import json
import os
import subprocess
import sys
import time

import pytest
from fleet_interfaces.msg import ArmState
from phony import arm_home
from phony_bench import Bench, setup_environment

IDLE, ERROR, ESTOP = ArmState.STATE_IDLE, ArmState.STATE_ERROR, ArmState.STATE_ESTOP
HOME = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
AWAY = [50.0, 0, 0, 0, 0, 0]


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def start(move_s=0.05, pose=None, **parameters):
        setup_environment(tmp_path, monkeypatch, move_s)
        if pose:
            put_arm(tmp_path, pose)
        bench = Bench(tmp_path, **{"return_home": True, **parameters})
        made.append(bench)
        bench.estop(False)
        bench.mode()
        return bench

    yield start
    for bench in made:
        bench.close()


def put_arm(folder, pose):
    with open(folder / "arm.jsonl", "a") as f:
        f.write(json.dumps({"t": 0, "cmd": "move", "value": pose}) + "\n")


def hold(folder):
    return folder / "arm.lock.hold"


def outcome(goal):
    status, r = goal.result()
    return status, r.reason, (r.success, r.took_full, r.put_empty_done)


def moves(bench):
    return [r["value"] for r in bench.arm("move")]


def tool(folder, move=False):
    values = {"robot_port": str(folder / "arm_port"), "robot_baud": 1000000, "put_empty_python": sys.executable,
              "arm_lock_file": str(folder / "arm.lock"), "home_tolerance_deg": 5.0}
    return arm_home.run(values, move, "nobody@fake-pi", 10, lambda: False)


def needs_a_person(bench, folder):
    """막혀 있고, 락만 풀어서는 안 되며, HOME을 확인하고 풀면 다시 된다."""
    assert bench.state().state == ERROR and hold(folder).exists()
    sent = len(moves(bench))
    assert outcome(bench.swap())[1] == "NOT_READY"
    assert bench.lock(False, confirm_drop=True)[0] and bench.lock(True)[0]
    assert outcome(bench.swap())[1] == "NOT_READY", "the mark on the Pi still blocks it"
    assert not tool(folder).home and hold(folder).exists(), "checking does not move the arm"
    assert len(moves(bench)) == sent
    assert tool(folder, move=True).home and not hold(folder).exists()
    assert moves(bench)[-1] == HOME
    assert outcome(bench.swap())[0] == "SUCCEEDED"


def test_both_steps_start_and_end_at_home(make, tmp_path):
    bench = make()
    for _ in range(2):                                   # 이어서 해도 된다
        assert outcome(bench.swap()) == ("SUCCEEDED", "", (True, True, True))
        assert bench.state().state == IDLE and not hold(tmp_path).exists()
    assert moves(bench).count(HOME) == 4, "once after each step"
    assert moves(bench)[-1] == HOME


def test_away_from_home_it_does_not_start(make, tmp_path):
    bench = make(pose=AWAY)
    assert outcome(bench.swap()) == ("ABORTED", "NOT_READY", (False, False, False))
    assert bench.arm("stop", "gripper") == [] and moves(bench) == [AWAY], "nothing was sent"
    assert bench.state().state == IDLE and not hold(tmp_path).exists()


def test_a_small_joint_error_is_still_home(make):
    bench = make(pose=[1.4, -0.9, 0.9, -1.3, 0.5, -0.6])     # 실물에서 HOME에 갔을 때 남는 정도
    assert outcome(bench.swap(put_empty=False))[0] == "SUCCEEDED"


def test_a_basket_not_found_after_shipping_can_be_tried_again(make, tmp_path):
    """출고 뒤 HOME에 왔으므로, 빈 바구니를 못 찾아도 관제가 입고만 다시 시킬 수 있다."""
    bench = make()
    find = bench.node._camera.detect
    bench.node._camera.detect = lambda *a, **k: None
    assert outcome(bench.swap()) == ("ABORTED", "RECOGNITION_ERROR", (False, True, False))
    assert bench.state().state == IDLE and moves(bench)[-1] == HOME
    bench.node._camera.detect = find
    assert outcome(bench.swap(take_full=False)) == ("SUCCEEDED", "", (True, False, True))


@pytest.mark.parametrize("how", ["cancel", "estop"])
def test_a_stopped_job_stays_where_it_is(make, tmp_path, how):
    bench = make(move_s=0.6)
    goal = bench.swap()
    bench.wait_moves(2)
    goal.cancel() if how == "cancel" else bench.estop(True)
    assert outcome(goal)[1] == ("CANCELED" if how == "cancel" else "ESTOP")
    assert HOME not in moves(bench) and bench.arm()[-1]["cmd"] == "stop"
    if how == "estop":
        assert bench.state().state == ESTOP
        bench.estop(False)
        assert HOME not in moves(bench)
    bench_fast(bench)
    needs_a_person(bench, tmp_path)


def bench_fast(bench):
    os.environ["FAKE_ARM_MOVE_S"] = "0.05"


def test_a_stop_on_the_way_home(make, tmp_path):
    """Pode 위에서 물러나는 중에 멈추면 놓은 것은 맞아도 입고 완료로 알리지 않는다(Pode가 팔 밑에서 출발하지 않게)."""
    bench = make(move_s=0.6)
    goal = bench.swap(take_full=False)
    bench.wait_moves(5)                                  # 집기 4번 뒤 위로 빠지는 첫 이동
    bench.estop(True)
    assert outcome(goal) == ("ABORTED", "ESTOP", (False, False, False))
    bench.estop(False)
    bench_fast(bench)
    needs_a_person(bench, tmp_path)


def test_home_is_not_reached(make, tmp_path, monkeypatch):
    """출고는 끝났다고 알리되 팔은 막는다."""
    monkeypatch.setenv("FAKE_ARM_STUCK_AT_HOME_MOVE", "1")
    bench = make()
    goal = bench.swap(put_empty=False)
    assert outcome(goal) == ("ABORTED", "PICK_FAILED", (False, True, False))
    monkeypatch.delenv("FAKE_ARM_STUCK_AT_HOME_MOVE")
    needs_a_person(bench, tmp_path)


def test_a_lost_pi_stays_blocked(make, tmp_path):
    bench = make(move_s=2.0)
    goal = bench.swap()
    bench.wait_moves(1)
    time.sleep(0.5)                                      # HOME에서 충분히 떨어진 뒤
    subprocess.run(["pkill", "-KILL", "-P", str(os.getpid()), "-f", "nobody@fake-pi"], check=True)
    assert outcome(goal)[1] == "PICK_FAILED"
    bench_fast(bench)
    needs_a_person(bench, tmp_path)


def test_the_tool_only_checks_unless_told_to_move(make, tmp_path):
    bench = make()
    hold(tmp_path).touch()
    assert tool(tmp_path).home and not hold(tmp_path).exists(), "already at home: only clears the mark"
    put_arm(tmp_path, AWAY)
    hold(tmp_path).touch()
    assert tool(tmp_path).not_home and hold(tmp_path).exists()
    assert moves(bench) == [AWAY]


def test_off_by_default(make, tmp_path):
    bench = make(pose=AWAY, return_home=False)
    assert outcome(bench.swap())[0] == "SUCCEEDED"
    assert HOME not in moves(bench) and not hold(tmp_path).exists()
