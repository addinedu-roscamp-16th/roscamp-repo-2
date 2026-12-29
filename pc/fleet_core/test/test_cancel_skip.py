"""명령 유실(H1 · H2) 줄이기: 같은 tick에 새 이동이 바로 이어지면 그 앞 이동 취소를 빼고(skip_cancel_before_move),
로봇이 알린 유실은 사건으로만 남긴다(on_robot_note)."""
from dataclasses import replace

from fleet_core.common.cancel_skip import CancelSkip
from fleet_core.common.commands import (
    CancelCmd,
    DockCmd,
    EventOut,
    MoveCmd,
    MoveOrderCmd,
    RetreatCmd,
)
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.manager import FleetManager


def _move(robot, goal_id):
    return MoveCmd(robot, goal_id, "N1", 1.0, 1.0, 0.0)


def _order(robot, goal_id, update_id=0):
    return MoveOrderCmd(robot, goal_id, "O-1", update_id, "N1")


def _sent(skip, *cmds):
    return skip.apply(list(cmds), False)


def test_off_keeps_every_cancel():
    skip = CancelSkip()
    _sent(skip, _move("pode1", 1))
    out = [CancelCmd("pode1", 1), _move("pode1", 2)]
    assert skip.apply(list(out), False) == out


def test_on_drops_a_move_cancel_right_before_a_new_move():
    skip = CancelSkip()
    _sent(skip, _move("pode1", 1))
    # 뺀 취소 번호는 새 이동에 실어 보낸다: 새 goal이 못 가면 노드가 그때 취소한다
    assert skip.apply([CancelCmd("pode1", 1), _move("pode1", 2)], True) == [
        replace(_move("pode1", 2), replaces=(1,))]


def test_on_drops_both_order_cancels_before_a_new_order():
    """주문을 갈 때 앞 goal과 이어 붙이던 goal 취소 둘 다 뺀다."""
    skip = CancelSkip()
    _sent(skip, _order("pode2", 4), _order("pode2", 5, update_id=1))
    out = [CancelCmd("pode2", 5), CancelCmd("pode2", 4), _order("pode2", 6)]
    assert skip.apply(out, True) == [replace(_order("pode2", 6), replaces=(5, 4))]


def test_on_keeps_the_cancel_before_an_order_update():
    """update_id > 0은 이어 붙이기라 덮어쓰기가 아니다."""
    skip = CancelSkip()
    _sent(skip, _order("pode2", 4))
    out = [CancelCmd("pode2", 4), _order("pode2", 5, update_id=1)]
    assert skip.apply(list(out), True) == out


def test_on_keeps_cancels_of_dock_and_retreat_goals():
    skip = CancelSkip()
    _sent(skip, DockCmd("pode1", 1, "D1"), RetreatCmd("pode3", 2, 0.2, 0.1))
    out = [CancelCmd("pode1", 1), _move("pode1", 3), CancelCmd("pode3", 2), _move("pode3", 4)]
    assert skip.apply(list(out), True) == out


def test_on_keeps_a_cancel_followed_by_a_dock_or_retreat_or_nothing():
    skip = CancelSkip()
    _sent(skip, _move("pode1", 1), _move("pode2", 2), _move("pode3", 3))
    out = [CancelCmd("pode1", 1), DockCmd("pode1", 4, "D1"),
           CancelCmd("pode2", 2), RetreatCmd("pode2", 5, 0.2, 0.1),
           CancelCmd("pode3", 3)]
    assert skip.apply(list(out), True) == out


def test_on_looks_only_at_the_next_goal_command_of_the_same_robot():
    skip = CancelSkip()
    _sent(skip, _move("pode1", 1), _move("pode2", 2))
    # pode1 취소 뒤 pode2 이동은 pode1 덮어쓰기가 아니다. pode2 취소 뒤 도킹이 먼저 오면 남긴다
    out = [CancelCmd("pode1", 1), _move("pode2", 6),
           CancelCmd("pode2", 2), DockCmd("pode2", 7, "D1"), _move("pode2", 8)]
    assert skip.apply(list(out), True) == out


def test_on_keeps_a_cancel_of_a_goal_it_never_saw_sent():
    skip = CancelSkip()
    out = [CancelCmd("pode1", 9), _move("pode1", 10)]
    assert skip.apply(list(out), True) == out


# ---- FleetManager에 이어진 것: tick 출력 전체에 쓰고 기록에도 뺀 채 남는다 ----
SITE = load_fleet_map("d2")


def _core(on):
    now = [0.0]
    params = replace(load_params(), skip_cancel_before_move=on)
    lines = []
    core = FleetManager(SITE, params, ["pode1"], lambda: now[0])
    core.record_to(lines.append)
    return core, lines


def _tick_with(core, *cmds):
    core._out += list(cmds)
    return [c for c in core.tick() if isinstance(c, (MoveCmd, CancelCmd))]


def test_manager_tick_drops_the_cancel_only_when_on():
    for on, want in ((False, [CancelCmd("pode1", 1), _move("pode1", 2)]),
                     (True, [replace(_move("pode1", 2), replaces=(1,))])):
        core, lines = _core(on)
        assert _tick_with(core, _move("pode1", 1)) == [_move("pode1", 1)]
        assert _tick_with(core, CancelCmd("pode1", 1), _move("pode1", 2)) == want
        recorded = [line for line in lines if '"out": "CancelCmd"' in line]
        assert len(recorded) == (0 if on else 1)
        # 끄면 기록 줄에 replaces가 없다(옛 기록과 같다)
        assert any('"replaces"' in line for line in lines) == on


def test_default_params_keep_the_cancel():
    assert load_params().skip_cancel_before_move is False


def test_robot_note_leaves_a_warning_event_and_nothing_else():
    core, lines = _core(False)
    core.on_robot_note("pode1", "NAV_CMD_LOST H2 seq=7")
    core.on_robot_note("pode1", "SOMETHING_ELSE")
    out = core.tick()
    assert [o for o in out if isinstance(o, EventOut) and o.code == "NAV_CMD_LOST"] == [
        EventOut("WARN", "NAV_CMD_LOST", "NAV_CMD_LOST H2 seq=7", "pode1")]
    assert not [o for o in out if isinstance(o, (MoveCmd, CancelCmd))]
    assert any('"in": "on_robot_note"' in line for line in lines)


def test_robot_note_from_an_unknown_robot_is_refused():
    core, _ = _core(False)
    core.on_robot_note("pode9", "NAV_CMD_LOST H1 seq=3")
    out = core.tick()
    assert not [o for o in out if isinstance(o, EventOut) and o.code == "NAV_CMD_LOST"]
