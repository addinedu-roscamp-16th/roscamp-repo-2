"""(나) 로봇 쪽 확인: FollowPath가 도는 중에 새 이동 명령이 오면 CancelNav 없이 새 SendPath로 덮어쓰는지 본다."""
from pode_fsm.core import CancelNav, Finish, SendPath
from test_order import HERE, S1, S2, kinds, line, order, ready


def _move(fsm, gid, t, target, path):
    return fsm.move(gid, t, gid, target, path, HERE)


def test_a_new_move_to_replaces_a_running_follow_path_without_a_cancel():
    """(a) 청소 로봇식 MoveTo(주문 없음)가 FollowPath Move를 대신한다."""
    fsm = ready()
    first = _move(fsm, "m1", 0.0, (1.0, 0.3, 0.0), [(0.3, 0.3), (1.0, 0.3)])
    assert kinds(first) == ["SendPath"]
    cmds = _move(fsm, "m2", 0.1, (0.3, 1.0, 1.57), [(0.3, 0.3), (0.3, 1.0)])
    assert kinds(cmds) == ["Finish", "SendPath"]
    assert not [c for c in cmds if isinstance(c, CancelNav)]
    assert [c.goal_id for c in cmds if isinstance(c, Finish)] == ["m1"]
    assert [c.seq for c in cmds if isinstance(c, SendPath)] == [first[0].seq + 1]


def test_a_new_order_replaces_a_running_follow_path_order_without_a_cancel():
    """(b) 새 주문(update_id 0)이 FollowPath 구간을 달리는 주문을 대신한다."""
    fsm = ready()
    first = order(fsm, "o1", 0.0, [S1, S2])
    assert kinds(first) == ["SendPath"]
    cmds = order(fsm, "o2", 0.1, [line(1, 0.3, 0.9, y=0.3)], oid="o2")
    assert "CancelNav" not in kinds(cmds)
    assert kinds(cmds) == ["Finish", "SendPath"]
    assert [c.goal_id for c in cmds if isinstance(c, Finish)] == ["o1"]


# ---- 관제가 청소 로봇에 이동 취소 뒤 경로 물러나기를 보낼 때(기준 6판에서 4번) ----
BACK_PATH = [(0.3, 0.3), (0.0, 0.3)]
STILL = (0.0, 0.0)


def _clear(_points):
    return False


def _names(cmds):
    out = []
    for c in cmds:
        if isinstance(c, Finish):
            out.append(f"Finish({c.goal_id},{c.reason})")
        elif isinstance(c, SendPath):
            out.append(f"SendPath({c.seq},reverse={c.reverse})")
        elif type(c).__name__ != "LimitSpeed":
            out.append(type(c).__name__)
    return out


def _start_move(fsm):
    cmds = _move(fsm, "m1", 0.0, (1.0, 0.3, 0.0), [(0.3, 0.3), (1.0, 0.3)])
    return [c for c in cmds if isinstance(c, SendPath)][0]


def _until_retreat_path(fsm, seq, t):
    # 앞 FollowPath 결과가 오고 바퀴가 선 뒤에 물러나기 경로가 나간다
    fsm.nav_result(seq, "canceled", t, HERE, _clear)
    fsm.heartbeat(t)
    return _names(fsm.tick(t, HERE, STILL, _clear))


def test_a_retreat_path_after_a_move_cancel_waits_for_the_old_follow_path():
    """(a) 오늘 관제 순서: MoveTo 취소 뒤 같은 tick에 경로 물러나기."""
    fsm = ready()
    send = _start_move(fsm)
    assert _names(fsm.cancel("m1", 0.1)) == ["Finish(m1,CANCELED)", "CancelNav"]
    assert _names(fsm.retreat("r1", 0.1, 0.3, 0.05, BACK_PATH, HERE)) == []
    fsm.heartbeat(0.2)
    assert _names(fsm.tick(0.2, HERE, STILL, _clear)) == [], "old goal still busy"
    assert _until_retreat_path(fsm, send.seq, 0.3) == [f"SendPath({send.seq + 1},reverse=True)"]


def test_a_retreat_path_preempting_a_move_cancels_and_finishes_it_first():
    """(b) 취소 없이 물러나기가 바로 이동을 대신한다."""
    fsm = ready()
    send = _start_move(fsm)
    assert _names(fsm.retreat("r1", 0.1, 0.3, 0.05, BACK_PATH, HERE)) == [
        "Finish(m1,CANCELED)", "CancelNav"]
    fsm.heartbeat(0.2)
    assert _names(fsm.tick(0.2, HERE, STILL, _clear)) == [], "old goal still busy"
    assert _until_retreat_path(fsm, send.seq, 0.3) == [f"SendPath({send.seq + 1},reverse=True)"]
