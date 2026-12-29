"""비상정지 판단(ROS 없음)."""
from phony.estop import RELEASED, STOPPED, EstopGate


def test_unknown_is_a_stop_until_the_first_release():
    gate = EstopGate(required=True)
    assert gate.engaged and gate.blocks(0)
    assert gate.receive(False, unfinished=False) == RELEASED
    assert not gate.engaged and not gate.blocks(0) and not gate.needs_cleanup


def test_not_required_starts_released():
    assert not EstopGate(required=False).engaged


def test_the_same_value_changes_nothing():
    gate = EstopGate(required=False)
    assert gate.receive(False, unfinished=True) is None
    assert gate.receive(True, unfinished=True) == STOPPED
    assert gate.receive(True, unfinished=False) is None, "the record of the stop must stay"
    assert gate.count == 1
    gate.receive(False, unfinished=False)
    assert gate.needs_cleanup


def test_work_taken_before_a_stop_stays_blocked_after_the_release():
    gate = EstopGate(required=False)
    before = gate.count
    gate.receive(True, unfinished=False)
    gate.receive(False, unfinished=False)
    assert gate.blocks(before) and not gate.blocks(gate.count)
    assert not gate.needs_cleanup


def test_a_restart_during_a_stop_needs_a_person():
    gate = EstopGate(required=True)
    gate.receive(True, unfinished=False)
    gate.receive(False, unfinished=False)
    assert gate.needs_cleanup
    gate.cleaned()
    gate.receive(True, unfinished=False)
    gate.receive(False, unfinished=False)
    assert not gate.needs_cleanup


def test_a_basket_still_held_at_the_release_needs_a_person():
    gate = EstopGate(required=False)
    gate.receive(True, unfinished=False)
    gate.receive(False, unfinished=True)
    assert gate.needs_cleanup
