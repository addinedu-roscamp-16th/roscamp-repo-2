"""central 단계: 연결 설정 → 주문판 갱신 → 실행 중 전환과 목록 반영 (ROS 없음)."""
from central.board import Board
from central.lifecycle import CONNECTING, RUNNING, SYNCING, Lifecycle

T1, T2 = object(), object()


def _new(rand=lambda: 0.5):
    board = Board()
    return board, Lifecycle(board, "boot0", rand)


def test_starts_connecting_and_needs_both_conditions():
    _, life = _new()
    assert life.state == CONNECTING and life.boot_id == "boot0"
    assert life.ready_to_sync(True, False) is False
    assert life.ready_to_sync(False, True) is False
    assert life.state == CONNECTING
    assert life.ready_to_sync(True, True) is True
    assert life.state == SYNCING


def test_list_loads_in_order_and_runs():
    board, life = _new()
    life.ready_to_sync(True, True)
    life.on_run_mode()
    assert life.on_list(True, [("t2", {"A": 1}, T1, "RECEIVED"),
                               ("t1", {"B": 2}, T2, "RECEIVED")]) is True
    assert [(e.trip_id, e.items, e.created_at) for e in board.entries()] == [
        ("t2", {"A": 1}, T1), ("t1", {"B": 2}, T2)]
    assert life.state == RUNNING


def test_held_status_is_marked():
    board, life = _new()
    life.ready_to_sync(True, True)
    life.on_list(True, [("t1", {"A": 1}, T1, "HELD"), ("t2", {"A": 1}, T2, "RECEIVED")])
    assert board.held() == {"t1"}


def test_empty_list_runs_with_empty_board():
    board, life = _new()
    life.ready_to_sync(True, True)
    life.on_run_mode()
    assert life.on_list(True, []) is True
    assert life.state == RUNNING and board.entries() == []


def test_rejected_list_keeps_syncing_and_backs_off():
    board, life = _new(rand=lambda: 0.5)
    life.ready_to_sync(True, True)
    assert life.on_list(False, []) is False
    assert life.state == SYNCING and board.entries() == []
    assert [life.next_retry_sec() for _ in range(6)] == [1, 2, 4, 8, 10, 10]


def test_retry_jitter_stays_within_20_percent():
    _, low = _new(rand=lambda: 0.0)
    _, high = _new(rand=lambda: 1.0)
    assert abs(low.next_retry_sec() - 0.8) < 1e-9
    assert abs(high.next_retry_sec() - 1.2) < 1e-9


def test_resubmit_of_listed_trip_is_accepted_once():
    board, life = _new()
    life.ready_to_sync(True, True)
    life.on_list(True, [("t1", {"A": 1}, T1, "RECEIVED")])
    assert board.submit("t1", {"A": 1}, T2) == (True, "")
    assert len(board.entries()) == 1 and board.entries()[0].created_at is T1


def test_load_skips_empty_items_and_known_trips():
    board = Board()
    board.submit("t1", {"A": 1}, T1)
    board.load([("t1", {"B": 5}, T2, False), ("t2", {}, T2, False), ("t3", {"C": 1}, T2, True)])
    assert [e.trip_id for e in board.entries()] == ["t1", "t3"]
    assert board.entries()[0].items == {"A": 1}
    assert board.held() == {"t3"}


def test_not_running_does_not_accept_work():
    _, life = _new()
    assert life.accepts_work() is False
    life.ready_to_sync(True, True)
    assert life.accepts_work() is False
    life.on_run_mode()
    life.on_list(True, [])
    assert life.accepts_work() is True


def test_list_without_run_mode_stays_syncing():
    board, life = _new()
    life.ready_to_sync(True, True)
    assert life.on_list(True, [("t1", {"A": 1}, T1, "RECEIVED")]) is True
    assert life.state == SYNCING and life.waiting_for_mode is True
    assert [e.trip_id for e in board.entries()] == ["t1"] and life.accepts_work() is False
    assert life.on_run_mode() is True and life.state == RUNNING
    assert life.on_run_mode() is False


def test_run_mode_before_list_runs_on_list():
    _, life = _new()
    assert life.on_run_mode() is False and life.state == CONNECTING
    life.ready_to_sync(True, True)
    assert life.on_list(True, []) is True and life.state == RUNNING


def test_rejected_list_then_retry_keeps_the_mode():
    _, life = _new()
    life.ready_to_sync(True, True); life.on_run_mode()
    assert life.on_list(False, []) is False and life.state == SYNCING
    assert life.on_list(True, []) is True and life.state == RUNNING


def test_waiting_note_names_what_is_missing():
    from central.lifecycle import waiting_note
    assert waiting_note(False, False) == "목록 서비스 · system mode 대기"
    assert waiting_note(False, True) == "목록 서비스 대기"
    assert waiting_note(True, False) == "system mode 대기"
    assert waiting_note(True, True) == ""


def test_resync_clears_board_and_runs_on_list_without_mode_wait():
    """운영 모드가 바뀌면 SYNCING으로 돌아가 주문판을 비운다. 작업 모드는 다시 안 받아도 된다 (TM-02)."""
    board, life = _new()
    life.ready_to_sync(True, True)
    life.on_run_mode()
    life.on_list(True, [("A", {"x": 1}, T1, "RECEIVED")])
    assert life.state == RUNNING and board.knows("A")
    assert life.resync() is True
    assert life.state == SYNCING
    assert board.entries() == [] and board.knows("A") is False
    assert life.on_list(True, [("A", {"x": 1}, T1, "RECEIVED")]) is True
    assert life.state == RUNNING


def test_resync_ignored_while_connecting():
    _, life = _new()
    assert life.resync() is False
    assert life.state == CONNECTING
