"""Phony 노드와 세우기 노드를 함께 켠다: 같은 팔을 두고 서로 겹치지 않는지.

운영에서는 둘을 함께 켜지 않는다(설계 6판 4-3). 여기서는 그래도 겹치지 않게 하는 뒷받침(Pi 잠금 · .hold)을 본다.
세우기 노드는 Phony 상태를 보지 않고(1.11), /arm_ship/set_lock은 Phony가 받으므로 serve_set_lock=false로 켠다.
"""
import json
import sys
from importlib.util import find_spec

import pytest
from phony_bench import Bench as PhonyBench
from stand_bench import (
    StandBench,
    hold,
    no_relay_left,
    runs,
    set_mode,
    setup_environment,
    wait_until,
)

pytestmark = pytest.mark.skipif(find_spec("phony") is None, reason="the phony package is not here")

# 두 노드를 한 도메인에 둔다. phony 시험(96) · 세우기 노드 시험(95)과 동시에 돌아도 섞이지 않게 따로 둔다
WITH_PHONY_DOMAIN = 94


@pytest.fixture
def both(tmp_path, monkeypatch):
    setup_environment(tmp_path, monkeypatch, 1.0)
    phony = PhonyBench(tmp_path, domain=WITH_PHONY_DOMAIN)
    phony.estop(False)
    phony.mode()
    stand = StandBench(tmp_path, domain=WITH_PHONY_DOMAIN, serve_set_lock=False)
    yield phony, stand
    stand.close()
    phony.close()


@pytest.fixture
def both_home(tmp_path, monkeypatch):
    """두 노드 모두 return_home을 켠 경우."""
    setup_environment(tmp_path, monkeypatch, 0.1)
    phony = PhonyBench(tmp_path, domain=WITH_PHONY_DOMAIN, return_home=True)
    phony.estop(False)
    phony.mode()
    stand = StandBench(tmp_path, domain=WITH_PHONY_DOMAIN, serve_set_lock=False, return_home=True)
    yield phony, stand
    stand.close()
    phony.close()


def test_swap_and_stand_take_turns_without_a_person(both_home, tmp_path):
    phony, stand = both_home
    set_mode(tmp_path, '"home"')
    for _ in range(2):
        assert phony.swap().result()[0] == "SUCCEEDED"
        assert phony.state().state == "IDLE"
        assert stand.stand().answer() == ("SUCCEEDED", True, "")
        assert not hold(tmp_path).exists()


def test_a_failed_stand_blocks_both_until_a_person_checks_home(both_home, tmp_path):
    from phony import arm_home
    phony, stand = both_home
    goal = stand.standing()
    goal.cancel()
    assert goal.answer()[2] == "CANCELED"
    with open(tmp_path / "arm.jsonl", "a") as f:        # 시험의 팔을 HOME이 아닌 곳에 둔다
        f.write(json.dumps({"t": 0, "cmd": "stop", "value": [40, 0, 0, 0, 0, 0]}) + "\n")
    for _ in range(2):
        assert phony.swap().result()[1].reason == "NOT_READY"
        assert stand.stand().answer()[2] == "NOT_READY"
    values = {"robot_port": str(tmp_path / "arm_port"), "robot_baud": 1000000, "put_empty_python": sys.executable,
              "arm_lock_file": str(tmp_path / "arm.lock"), "home_tolerance_deg": 5.0}
    assert not arm_home.run(values, False, "nobody@fake-pi", 10, lambda: False).home
    assert arm_home.run(values, True, "nobody@fake-pi", 10, lambda: False).home
    set_mode(tmp_path, '"home"')
    assert stand.stand().answer()[0] == "SUCCEEDED"
    assert phony.swap().result()[0] == "SUCCEEDED"


def test_no_swap_while_standing_nor_until_a_person_clears_the_arm(both, tmp_path):
    phony, stand = both
    goal = stand.standing()
    assert phony.swap().result()[1].reason == "NOT_READY"
    goal.cancel()
    assert goal.answer()[2] == "CANCELED"
    no_relay_left(tmp_path)
    moves = len(phony.arm("move"))
    assert phony.swap().result()[1].reason == "NOT_READY", "the arm is still at the box"
    assert len(phony.arm("move")) == moves
    hold(tmp_path).unlink()                             # 사람이 팔을 홈으로 옮기고 지움
    assert phony.swap(put_empty=False).result()[0] == "SUCCEEDED"


def test_no_stand_while_swapping(both, tmp_path):
    phony, stand = both
    swap = phony.swap(put_empty=False)
    phony.wait_moves(1)
    assert stand.stand().answer() == ("ABORTED", False, "NOT_READY")
    assert runs(tmp_path) == 0
    assert swap.result()[0] == "SUCCEEDED" and phony.arm("stop") == []


def test_the_pi_lock_decides_when_the_state_is_late(both, tmp_path):
    """노드의 시작 검사를 건너뛰어도 Pi의 잠금이 둘째 프로그램을 막는다."""
    phony, stand = both
    stand.node.refusal = lambda kind: None
    swap = phony.swap(put_empty=False)
    phony.wait_moves(1)
    assert stand.stand().answer() == ("ABORTED", False, "NOT_READY")
    assert runs(tmp_path) == 0
    assert swap.result()[0] == "SUCCEEDED" and phony.arm("stop") == []


def test_a_stand_that_never_moved_leaves_the_swap_free(both, tmp_path):
    phony, stand = both
    set_mode(tmp_path, '{"success": false, "reason": "RECOGNITION_ERROR", "moved": false}')
    assert stand.stand().answer()[2] == "RECOGNITION_ERROR"
    assert phony.swap(put_empty=False).result()[0] == "SUCCEEDED"


def test_the_phony_state_is_not_read_by_this_node(both):
    """1.11: 세우기 노드는 Phony 상태를 보지 않는다. 락은 세우기 노드가 직접 받는 /arm_ship/set_lock을 따른다."""
    phony, stand = both
    goal = stand.standing()
    assert phony.lock(False) == (True, "")
    assert stand.arm("stop") == [], "the Phony lock does not stop a stand"
    goal.cancel()
    assert goal.answer()[2] == "CANCELED"


def test_the_emergency_stop_is_not_read_by_this_node(both):
    """2026-12-16 결정: 세우기 노드는 /safety/estop을 받지 않는다. 멈추는 것은 관제의 취소다."""
    phony, stand = both
    goal = stand.standing()
    phony.estop(True)
    wait_until(lambda: phony.state().state == "ESTOP", what="ESTOP seen")
    assert stand.arm("stop") == [], "a running stand goes on"
    assert stand.stand().answer()[2] == "NOT_READY", "busy"
    goal.cancel()
    assert goal.answer()[2] == "CANCELED"
