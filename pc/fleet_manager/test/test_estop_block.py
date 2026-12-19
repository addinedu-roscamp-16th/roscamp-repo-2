"""비상정지 막음 · 풂 판단(EStopBlock) 시험. ROS 없이 돈다."""
from types import SimpleNamespace

from fleet_manager.estop_block import EStopBlock, release_checks


def _released() -> EStopBlock:
    b = EStopBlock()
    assert b.on_value(True) == "STOP"
    assert b.on_value(False) == "RELEASE"
    return b


def _after_first_board() -> EStopBlock:
    b = _released()
    assert b.on_board("RUN") is False   # 첫 판은 세지 않음
    return b


def test_never_stopped_never_blocks():
    b = EStopBlock()
    assert b.on_value(False) == "CLEAR"
    assert b.blocked is False
    assert b.on_value(False) == ""


def test_unknown_says_stop():
    b = EStopBlock()
    assert b.says_stop is True
    assert b.blocks_goals is True
    assert b.blocked is False


def test_known_clear_does_not_say_stop():
    b = EStopBlock()
    b.on_value(False)
    assert b.says_stop is False
    assert b.blocks_goals is False


def test_release_then_pause_then_run():
    b = _released()
    assert b.on_board("PAUSE") is False   # 첫 판, 버림
    assert b.on_board("PAUSE") is False
    assert b.on_board("RUN") is True
    assert b.blocked is False
    assert b.blocks_goals is False


def test_run_right_after_first_board_does_not_release():
    b = _released()
    assert b.on_board("PAUSE") is False
    assert b.on_board("RUN") is False
    assert b.blocked is True


def test_first_board_after_release_not_counted():
    b = _released()
    assert b.on_board("PAUSE") is False   # 첫 판
    assert b.on_board("RUN") is False
    assert b.blocked is True


def test_board_before_release_not_counted():
    b = EStopBlock()
    b.on_value(True)
    assert b.on_board("PAUSE") is False   # 정지 중 판은 안 봄
    assert b.on_value(False) == "RELEASE"
    assert b.on_board("RUN") is False
    assert b.on_board("RUN") is False
    assert b.blocked is True


def test_pause_stop_run_releases():
    b = _after_first_board()
    assert b.on_board("PAUSE") is False
    assert b.on_board("STOP") is False
    assert b.on_board("RUN") is True
    assert b.blocked is False


def test_stop_run_without_pause_releases():
    b = _after_first_board()
    assert b.on_board("STOP") is False
    assert b.on_board("RUN") is True
    assert b.blocked is False


def test_same_true_again_is_nothing():
    b = EStopBlock()
    assert b.on_value(True) == "STOP"
    assert b.on_value(True) == ""
    assert b.on_value(True) == ""
    assert b.blocked is True


def test_new_stop_after_release_forgets_pause():
    b = _after_first_board()
    assert b.on_board("PAUSE") is False
    assert b.on_value(True) == "STOP"
    assert b.on_value(False) == "RELEASE"
    assert b.on_board("RUN") is False   # 첫 판
    assert b.on_board("RUN") is False
    assert b.blocked is True


def test_same_run_keeps_block():
    b = _released()
    for _ in range(5):
        assert b.on_board("RUN") is False
    assert b.blocked is True


def test_forget_pause():
    b = _after_first_board()
    assert b.on_board("PAUSE") is False
    b.forget_pause()
    assert b.on_board("RUN") is False
    assert b.blocked is True
    assert b.on_board("PAUSE") is False
    assert b.on_board("RUN") is True


def test_run_before_pause_is_told_once_per_release():
    """해제 뒤 PAUSE/STOP을 보기 전에 센 RUN 판: 풀지 않고(P9 그대로) 해제마다 한 번만 알린다 (최종 리뷰 F7)."""
    b = EStopBlock()
    assert b.run_before_pause is False
    b.on_value(True)
    assert b.on_board("RUN") is False and b.run_before_pause is False   # 정지 중 판은 안 봄
    assert b.on_value(False) == "RELEASE"
    assert b.on_board("RUN") is False and b.run_before_pause is False   # 첫 판은 세지 않음
    assert b.on_board("RUN") is False and b.run_before_pause is True
    assert b.on_board("RUN") is False and b.run_before_pause is False   # 한 번만
    assert b.on_board("PAUSE") is False and b.run_before_pause is False
    assert b.on_board("RUN") is True and b.run_before_pause is False
    b.on_value(True)
    b.on_value(False)
    b.on_board("RUN")
    assert b.on_board("RUN") is False and b.run_before_pause is True    # 다음 해제에서 다시 한 번


def test_pause_first_then_run_is_not_told():
    b = _after_first_board()
    assert b.on_board("PAUSE") is False and b.run_before_pause is False
    assert b.on_board("RUN") is True and b.run_before_pause is False


def test_false_again_after_release_is_nothing():
    b = _released()
    assert b.on_value(False) == ""


# ---- release_checks ----

def _pose(x=0.0, y=0.0):
    return SimpleNamespace(x=x, y=y)


def _checks(transport, hold=frozenset(), poses=None, stale=(), outside=()):
    poses = poses or {}
    return release_checks(
        transport, hold,
        pose_of=lambda r: poses.get(r),
        stale=lambda r: r in stale,
        outside_rest_spot=lambda x, y: (x, y) in outside)


def test_release_checks_hold_robot():
    assert _checks(["a"], frozenset({"a"}), {"a": _pose()}) == {"a"}


def test_release_checks_no_pose():
    assert _checks(["a"]) == {"a"}


def test_release_checks_stale():
    assert _checks(["a"], poses={"a": _pose()}, stale={"a"}) == {"a"}


def test_release_checks_outside_rest_spot():
    assert _checks(["a"], poses={"a": _pose(1, 2)}, outside={(1, 2)}) == {"a"}


def test_release_checks_inside_fresh_not_held_excluded():
    assert _checks(["a"], poses={"a": _pose()}) == set()


def test_release_checks_ignores_non_transport():
    # 청소 로봇은 transport에 없으므로 보류 · 위치 없음이어도 들어가지 않음
    assert _checks(["a"], frozenset({"clean"}), {"a": _pose()}) == set()
