"""출고 팔 비상정지: 팀 개발 요청 RQ-S5와 6-1 · 6-2의 기대 결과(가짜 ssh · 가짜 로봇팔)."""
import fcntl
import os
import subprocess
import sys
import time

import pytest
from fleet_interfaces.msg import ArmState
from phony import arm_home
from phony_bench import HERE, Bench, setup_environment

ESTOP, IDLE, ERROR = ArmState.STATE_ESTOP, ArmState.STATE_IDLE, ArmState.STATE_ERROR
NOTHING = (False, False, False)


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def start(move_s=0.1, ready=True, **parameters):
        setup_environment(tmp_path, monkeypatch, move_s)
        bench = Bench(tmp_path, **parameters)
        made.append(bench)
        if ready:
            bench.estop(False)
            assert bench.mode() == (True, "")
        return bench

    yield start
    for bench in made:
        bench.close()


def outcome(goal):
    status, r = goal.result()
    return status, r.reason, (r.success, r.took_full, r.put_empty_done)


# ---- 6-1의 1 ~ 4줄: 팔이 움직이지 않는 확인
def test_row1_nothing_moves_before_the_first_value(make):
    bench = make(ready=False)
    assert bench.state().state == ESTOP
    assert outcome(bench.swap()) == ("ABORTED", "ESTOP", NOTHING), "before MODE_MISMATCH"
    assert bench.force() == (False, "ESTOP")
    assert bench.arm() == []
    bench.estop(False)
    assert bench.state().state == IDLE
    assert outcome(bench.swap())[1] == "MODE_MISMATCH"


def test_row2_a_stop_clears_forced_values(make):
    bench = make()
    assert bench.force() == (True, "")
    assert bench.state().forced == ["swap_fail"]
    bench.estop(True)
    state = bench.state()
    assert (state.state, list(state.forced)) == (ESTOP, [])
    bench.estop(False)
    assert list(bench.state().forced) == []


def test_row3_goals_and_forces_are_refused_during_a_stop(make):
    bench = make()
    bench.estop(True)
    assert outcome(bench.swap()) == ("ABORTED", "ESTOP", NOTHING)
    assert bench.force() == (False, "ESTOP")
    assert bench.force("CLEAR", "", "") == (False, "ESTOP")
    assert bench.arm() == []


def test_a_wrong_target_is_named_before_the_stop(make):
    """거절 순서(IR-72, contract 1.10 12-16 보탬): 대상 → ESTOP → 모드."""
    bench = make()
    bench.estop(True)
    ask = {"kind": "CLEAR", "key": "", "value": ""}
    assert bench.call("force", robot_id="arm_left", **ask) == (False, "UNKNOWN_TARGET")
    assert bench.call("force", robot_id="arm_ship", **ask) == (False, "ESTOP")


def test_row4_mode_and_lock_are_taken_without_leaving_the_stop(make):
    bench = make()
    bench.estop(True)
    assert bench.mode("NORMAL") == (True, "")
    assert bench.lock(False) == (True, "")
    state = bench.state()
    assert (state.state, state.lock, state.mode) == (ESTOP, False, "NORMAL")
    assert bench.lock(True) == (True, "")
    state = bench.state()
    assert (state.state, state.lock) == (ESTOP, True)
    for _ in range(2):                                  # 같은 해제 값을 한 번 더 보내도 같다
        bench.estop(False)
        state = bench.state()
        assert (state.state, state.detail) == (IDLE, "")


# ---- 교환 도중의 정지
def test_a_stop_during_a_swap_halts_the_arm_and_nothing_resumes(make):
    bench = make(move_s=2.0)
    goal = bench.swap()
    bench.wait_moves(1)
    pressed = time.monotonic()
    bench.estop(True)
    assert outcome(goal) == ("ABORTED", "ESTOP", NOTHING)
    rows = bench.arm()
    assert rows[-1]["cmd"] == "stop" and rows[-1]["t"] - pressed < 1.0
    assert bench.state().state == ESTOP
    bench.estop(False)
    state = bench.state()
    assert (state.state, state.detail, state.order_id) == (ERROR, "ARM_FAULT", "")
    time.sleep(1.0)
    assert bench.arm() == rows, "no command after the release"
    assert outcome(bench.swap())[1] == "NOT_READY"
    assert bench.lock(False)[0] and bench.lock(True)[0]        # 사람이 정리한 뒤의 복귀 절차
    assert bench.state().state == IDLE


def test_a_basket_stays_gripped_through_the_stop(make):
    bench = make(move_s=0.6)
    goal = bench.swap()
    bench.wait_moves(3)                                 # 바구니를 쥐고 들어 올리는 중
    bench.estop(True)
    assert outcome(goal) == ("ABORTED", "ESTOP", NOTHING)
    grips = [r["value"] for r in bench.arm("gripper")]
    assert grips == [0, 1], "the gripper must not open"
    state = bench.state()
    assert state.holding and state.gripper == ArmState.GRIPPER_CLOSED
    assert bench.lock(False) == (False, "HOLDING_ITEM")
    assert bench.lock(False, confirm_drop=True) == (True, "")
    assert bench.lock(True) == (True, "")
    assert bench.state().holding, "the record is not cleared during a stop"
    bench.estop(False)
    assert bench.state().state == ERROR


@pytest.mark.parametrize("deaf, warned", [(False, False), (True, True)])
def test_an_unconfirmed_stop_is_warned_about(make, monkeypatch, deaf, warned):
    """Ctrl-C가 Pi에 닿지 않으면 멈췄다고 하지 않고, 다가가지 말라고 알린다."""
    if deaf:
        monkeypatch.setenv("FAKE_SSH_DEAF", "1")
    bench = make(move_s=3.0)
    said = []
    bench.node.get_logger().warning = said.append
    goal = bench.swap()
    bench.wait_moves(1)
    bench.estop(True)
    assert outcome(goal)[1] == "ESTOP"
    assert any("다가가지 마세요" in x for x in said) is warned
    bench.estop(False)
    assert bench.state().state == ERROR


def test_finished_steps_are_reported(make):
    bench = make(move_s=0.3)
    goal = bench.swap()
    bench.wait_moves(6)                                 # 출고를 마치고 위로 빠지는 중
    bench.estop(True)
    assert outcome(goal) == ("ABORTED", "ESTOP", (False, True, False))
    assert len(bench.arm("connect")) == 1, "put_empty never started"


def test_a_quick_release_does_not_save_the_stopped_swap(make):
    """멈추는 사이에 해제가 먼저 와도 다음 동작 · 다음 단계를 시작하지 않는다."""
    bench = make(move_s=1.5)
    goal = bench.swap()
    bench.wait_moves(1)
    bench.estop(True)
    bench.estop(False)
    assert outcome(goal) == ("ABORTED", "ESTOP", NOTHING)
    assert [r["cmd"] for r in bench.arm("move", "stop")] == ["move", "stop"]
    assert bench.state().state == ERROR


def test_a_stop_while_looking_for_a_basket(make):
    bench = make()
    bench.node._camera.wait_s = 5.0
    goal = bench.swap(take_full=False)
    bench_started = time.monotonic()
    while bench.state().state != ArmState.STATE_PUTTING_EMPTY:
        assert time.monotonic() - bench_started < 5
    bench.estop(True)
    assert outcome(goal) == ("ABORTED", "ESTOP", NOTHING)
    assert bench.arm() == []


def test_a_goal_taken_before_the_stop_but_not_started_is_dropped(make):
    """받기만 하고 아직 시작하지 않은 목표는, 시작할 때 해제돼 있어도 버린다."""
    bench = make()
    node, take = bench.node, bench.node._job

    def late(handle):
        job = take(handle)
        bench.estop(True)
        bench.estop(False)
        return job

    node._job = late
    assert outcome(bench.swap()) == ("ABORTED", "ESTOP", NOTHING)
    assert bench.arm() == []
    assert bench.state().state == IDLE, "nothing was started, so nothing to clean up"


def test_a_repeated_stop_value_keeps_the_record(make):
    bench = make(move_s=1.0)
    goal = bench.swap()
    bench.wait_moves(1)
    bench.estop(True)
    goal.result()
    bench.estop(True)
    bench.estop(False)
    assert bench.state().state == ERROR


def test_an_error_before_the_stop_is_still_an_error_after(make):
    bench = make(move_s=0.5)
    goal = bench.swap()
    bench.wait_moves(3)
    goal.cancel()                                       # 쥔 채 취소 → ERROR
    goal.result()
    assert bench.state().state == ERROR
    bench.estop(True)
    assert bench.state().state == ESTOP
    bench.estop(False)
    assert bench.state().state == ERROR


def test_a_node_started_during_a_stop_waits_for_a_person(make):
    bench = make(ready=False)
    bench.estop(True)
    assert bench.state().state == ESTOP
    bench.estop(False)
    state = bench.state()
    assert (state.state, state.detail) == (ERROR, "ARM_FAULT")
    assert bench.arm() == []


def test_a_stop_wins_over_a_cancel(make):
    bench = make(move_s=1.0)
    goal = bench.swap()
    bench.wait_moves(1)
    bench.estop(True)
    goal.cancel()
    assert outcome(goal)[1] == "ESTOP"


def test_not_required_means_no_subscription(make):
    bench = make(ready=False, estop_required=False)
    assert bench.state().state == IDLE
    assert bench.user.count_subscribers("/safety/estop") == 0


# ---- 정지를 확인하지 못했을 때와 팔을 다른 프로그램이 쓸 때
def blocked_until_a_person_checks(bench):
    state = bench.state()
    assert (state.state, state.detail, state.holding) == (ERROR, "ARM_FAULT", False)
    sent = len(bench.arm("move"))
    assert outcome(bench.swap())[1] == "NOT_READY"
    assert len(bench.arm("move")) == sent
    assert bench.lock(False)[0] and bench.lock(True)[0]
    assert bench.state().state == IDLE


def test_an_unconfirmed_cancel_blocks_the_next_job(make, monkeypatch):
    """쥐기 전에 취소했고 Pi가 멈췄다고 답하지 않으면, 사람이 확인할 때까지 다음 교환을 받지 않는다."""
    monkeypatch.setenv("FAKE_SSH_DEAF", "1")
    bench = make(move_s=3.0)
    goal = bench.swap()
    bench.wait_moves(1)
    goal.cancel()
    assert outcome(goal) == ("CANCELED", "CANCELED", NOTHING)
    blocked_until_a_person_checks(bench)


@pytest.mark.parametrize("return_home, after", [(False, IDLE), (True, ERROR)])
def test_a_confirmed_cancel(make, return_home, after):
    """return_home(기본)이면 팔이 HOME 밖에 남으므로 사람이 확인할 때까지 ERROR로 막는다."""
    bench = make(move_s=1.0, return_home=return_home)
    goal = bench.swap()
    bench.wait_moves(1)
    goal.cancel()
    assert outcome(goal) == ("CANCELED", "CANCELED", NOTHING)
    assert bench.state().state == after


def test_losing_the_pi_while_moving_blocks_the_next_job(make):
    """아무도 멈추라고 하지 않았는데 움직이는 중에 ssh가 끊긴 경우."""
    bench = make(move_s=3.0)
    goal = bench.swap()
    bench.wait_moves(1)
    subprocess.run(["pkill", "-KILL", "-P", str(os.getpid()), "-f", "nobody@fake-pi"], check=True)
    assert outcome(goal) == ("ABORTED", "PICK_FAILED", NOTHING)
    blocked_until_a_person_checks(bench)


def test_a_pi_that_cannot_be_reached_can_be_tried_again(make, monkeypatch):
    bench = make()
    monkeypatch.setenv("FAKE_SSH_DOWN", "1")
    assert outcome(bench.swap()) == ("ABORTED", "PICK_FAILED", NOTHING)
    assert bench.state().state == IDLE
    monkeypatch.delenv("FAKE_SSH_DOWN")
    assert outcome(bench.swap())[0] == "SUCCEEDED"


def test_no_swap_while_another_program_has_the_arm(make, tmp_path):
    """상자 세우기용 중계를 켜 둔 채 교환을 요청한 경우. 중계의 watchdog이 교환을 끊기 전에 시작을 막는다."""
    bench = make()
    with open(tmp_path / "arm.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert outcome(bench.swap()) == ("ABORTED", "NOT_READY", NOTHING)
    hold = tmp_path / "arm.lock.hold"                  # 중계는 끝났지만 팔이 상자 옆에 남은 경우
    hold.touch()
    assert outcome(bench.swap()) == ("ABORTED", "NOT_READY", NOTHING)
    assert bench.arm() == []
    assert bench.state().state == IDLE
    hold.unlink()
    assert outcome(bench.swap())[0] == "SUCCEEDED"


# ---- 노드가 갑자기 죽었다 켜졌을 때
KILLED_IN_A_SWAP = """
import sys
from pathlib import Path
from phony_bench import Bench
bench = Bench(Path(sys.argv[1]))
bench.estop(False)
bench.mode()
bench.swap()
bench.wait_moves(1)
print("moving", flush=True)
bench.thread.join()
"""


def test_a_node_killed_during_a_swap_starts_again_in_error(make, tmp_path, monkeypatch):
    """SIGKILL로 죽으면 팔이 어디서 멈췄는지 모른다. 다시 켜면 사람이 확인할 때까지 새 교환을 받지 않는다."""
    setup_environment(tmp_path, monkeypatch, 1.0)
    killed = subprocess.Popen([sys.executable, "-c", KILLED_IN_A_SWAP, str(tmp_path)],
                              stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "PYTHONPATH": f"{HERE}:{os.environ['PYTHONPATH']}"})
    while "moving" not in (line := killed.stdout.readline()):
        assert line
    killed.kill()
    killed.wait()
    subprocess.run(["pkill", "-KILL", "-f", "nobody@fake-pi"], check=True)
    again = make(ready=False)
    assert again.state().state == ESTOP
    again.estop(False)
    assert again.mode() == (True, "")
    blocked_until_a_person_checks(again)
    assert outcome(again.swap())[1] == "NOT_READY", "the arm was left away from HOME"
    values = {"robot_port": str(tmp_path / "arm_port"), "robot_baud": 1000000, "put_empty_python": sys.executable,
              "arm_lock_file": str(tmp_path / "arm.lock"), "home_tolerance_deg": 5.0}
    assert arm_home.run(values, True, "nobody@fake-pi", 10, lambda: False).home
    assert outcome(again.swap())[0] == "SUCCEEDED"


def test_an_error_survives_a_restart_and_a_finished_job_leaves_nothing(make, tmp_path):
    first = make()
    assert outcome(first.swap())[0] == "SUCCEEDED"
    assert not (tmp_path / "unfinished").exists()
    (tmp_path / "unfinished").touch()
    for required in (False, True):
        bench = make(ready=required, estop_required=required)
        assert bench.state().state == ERROR
