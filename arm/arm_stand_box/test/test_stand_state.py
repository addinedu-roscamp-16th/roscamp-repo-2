"""세우기 노드의 준비 상태 /arm_ship/stand_state(설계 6판 5-4, contract 1.11).

노드가 Phony 상태 없이 실제 팔(가짜 ssh · 가짜 로봇팔)을 직접 점검해 낸다. 점검은 팔을 움직이지 않는다.
"""
import json
import subprocess
import sys
import time

import pytest
from stand_bench import StandBench, hold, processes, set_mode, setup_environment, wait_until

PROBE = {"probe_period_s": 0.3}


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def start(move_s=0.1, **parameters):
        setup_environment(tmp_path, monkeypatch, move_s)
        made.append(StandBench(tmp_path, **parameters))
        return made[-1]

    yield start
    for bench in made:
        bench.close()


def test_a_ready_arm_is_idle_and_the_check_does_not_move_it(make, tmp_path):
    bench = make(**PROBE)
    state = bench.state_becomes("IDLE")
    assert (state.arm_id, state.mode, state.lock, state.holding, state.placed_total) == (
        "arm_ship", "TEST", True, False, 0)
    assert state.boot_id and bench.state().boot_id == state.boot_id
    assert bench.arm("move", "stop") == [], "the check never moves the arm"
    assert not hold(tmp_path).exists()


def test_the_state_comes_about_five_times_a_second(make):
    bench = make()
    bench.state()
    seen = len(bench.states)
    time.sleep(2.0)
    assert 6 <= len(bench.states) - seen <= 14            # IR-34: 0.2 s마다(best_effort라 조금 빠질 수 있음)


def test_without_a_check_it_is_not_ready(make):
    bench = make()                                        # 시험대 기본값: 점검 꺼짐
    assert bench.state_becomes("ERROR", "NOT_CHECKED")


def test_pick_and_load_missing_keeps_it_from_idle(make):
    bench = make(stand_only=False, **PROBE)
    bench.state_becomes("ERROR", "PICK_LOAD_NOT_IMPLEMENTED")


def test_mode_and_lock_are_part_of_ready(make):
    bench = make(mode=None, **PROBE)
    bench.state_becomes("ERROR", "MODE_UNKNOWN")
    bench.system_mode("NORMAL")
    bench.state_becomes("IDLE")
    assert bench.lock(False).accepted
    assert not bench.state_becomes("ERROR", "LOCK_RELEASED").lock
    assert bench.lock(True).accepted
    bench.state_becomes("IDLE")


def test_a_hold_mark_on_the_pi(make, tmp_path):
    hold(tmp_path).touch()
    bench = make(**PROBE)
    bench.state_becomes("ERROR", "HOLD_FILE")
    hold(tmp_path).unlink()                               # 사람이 팔을 홈으로 옮기고 지움
    bench.state_becomes("IDLE")


def test_an_arm_away_from_home(make, tmp_path):
    with open(tmp_path / "arm.jsonl", "a") as f:          # 앞 작업이 팔을 HOME이 아닌 곳에 두고 끝남
        f.write(json.dumps({"t": 0, "cmd": "stop", "value": [40, 0, 0, 0, 0, 0]}) + "\n")
    bench = make(**PROBE)
    bench.state_becomes("ERROR", "HOME_PENDING")
    assert bench.arm("move") == []


def test_another_program_holds_the_pi_lock(make, tmp_path):
    other = subprocess.Popen([sys.executable, "-u", "-c",
                              "import fcntl, sys, time; a = open(sys.argv[1], 'a'); "
                              "fcntl.flock(a, fcntl.LOCK_EX); print('held'); time.sleep(60)",
                              str(tmp_path / "arm.lock")], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline() == "held\n"
        bench = make(**PROBE)
        bench.state_becomes("ERROR", "ARM_IN_USE")
    finally:
        other.kill()
        other.wait()
    bench.state_becomes("IDLE")


def test_a_pi_that_cannot_be_reached(make, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_DOWN", "1")
    bench = make(**PROBE)
    bench.state_becomes("ERROR", "RELAY_DOWN")


def test_no_camera(make, tmp_path):
    bench = make(**PROBE)
    bench.state_becomes("IDLE")
    (tmp_path / "box.json").unlink()                      # 시험대는 카메라 대신 저장한 상자 자세를 씀
    bench.state_becomes("ERROR", "CAMERA_DOWN")


def test_the_real_arm_not_allowed(make, tmp_path):
    setting = tmp_path / "safe.toml"
    setting.write_text(f'profile = "ep20s_b1"\nlog_dir = "{tmp_path}/log"\n')
    bench = make(config_file=str(setting), **PROBE)
    bench.state_becomes("ERROR", "REAL_NOT_ALLOWED")
    assert processes(tmp_path, "ssh") == []


def test_picking_while_standing_then_home_pending(make, tmp_path):
    bench = make(move_s=5.0, **PROBE)
    bench.state_becomes("IDLE")
    goal = bench.standing()
    state = bench.state_becomes("PICKING")
    assert state.order_id == "T1"
    goal.cancel()
    assert goal.answer()[2] == "CANCELED" and goal.result.home_pending
    state = bench.state_becomes("ERROR", "HOLD_FILE")     # 점검이 Pi의 .hold를 봄
    assert state.order_id == ""
    hold(tmp_path).unlink()
    with open(tmp_path / "arm.jsonl", "a") as f:          # 사람이 팔을 HOME으로 옮김
        f.write(json.dumps({"t": 0, "cmd": "stop", "value": [0] * 6}) + "\n")
    bench.state_becomes("IDLE")


def test_a_goal_waits_for_a_running_check(make, tmp_path, monkeypatch):
    """점검이 중계를 쥐고 있을 때 온 목표는 점검이 끝난 뒤 시작한다(Pi 잠금에 걸려 NOT_READY가 되지 않음)."""
    monkeypatch.setenv("FAKE_ARM_CONNECT_S", "1.5")       # 점검 한 번이 1.5 s 넘게 걸림
    bench = make(**PROBE)
    wait_until(lambda: bench.node.probing, 10, "a check running")
    set_mode(tmp_path, '{"success": true, "reason": "", "moved": false}')
    assert bench.stand().answer()[0] == "SUCCEEDED"
