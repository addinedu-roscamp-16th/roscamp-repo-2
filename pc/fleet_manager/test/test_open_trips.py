# 목록 부르기 상태 ListCaller · 자리 판정 시험 (ROS 없이 돎, C-01 RQ-F1)
import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_manager.open_trips import ListAsk, ListCaller, Recovered, outside_rest_spot


def caller(rand=lambda: 0.5):
    return ListCaller(1.0, 10.0, 3.0, rand)


def started(rand=lambda: 0.5, epoch=4):
    c = caller(rand)
    c.start(epoch, 0.0)
    c.on_board(frozenset({"A"}))
    return c


def test_no_request_before_a_board_and_each_request_takes_the_board_it_was_sent_with():
    c = caller()
    c.start(4, 0.0)
    assert c.due(0.0, True) is None and c.waiting(0.0) == "board"
    c.on_board(frozenset({"A"}))
    a1 = c.due(0.0, True)
    assert a1 == ListAsk(1, 4)
    c.on_board(frozenset({"A", "B"}))
    assert c.answer(1, 0.5, False) is None            # 실패 -> 1 s 뒤
    assert c.due(0.9, True) is None
    a2 = c.due(1.5, True)
    assert c.answer(a2.number, 1.6, True, ["t"]) == Recovered(frozenset({"A", "B"}), ("t",))


def test_intervals_grow_one_two_four_eight_ten_ten():
    c = started()
    t, gaps = 0.0, []
    for _ in range(6):
        a = c.due(t, True)
        assert a is not None
        c.answer(a.number, t, False)
        # 실패 시각 t 뒤 다음 요청이 가능해지는 가장 이른 시각을 찾음
        gap = next(g for g in [x / 100 for x in range(1, 2000)] if c.due(t + g, False) is None
                   and _ready_at(c, t + g))
        gaps.append(gap)
        t += gap
    assert gaps == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0]


def _ready_at(c, now):
    # due를 ready=True로 불러 보지 않고(요청이 나가 버림) 속 상태로 다음 시각과 비교
    return now >= c._next_at - 1e-9


@pytest.mark.parametrize("r, gap", [(0.0, 0.8), (1.0, 1.2)])
def test_intervals_carry_twenty_percent_jitter(r, gap):
    c = started(lambda: r)
    a = c.due(0.0, True)
    c.answer(a.number, 5.0, False)
    assert c.due(5.0 + gap - 0.01, True) is None
    assert c.due(5.0 + gap + 0.01, True) is not None


def test_no_reply_in_three_seconds_counts_as_a_failure():
    c = started()
    a = c.due(0.0, True)
    assert c.expire(2.9) is None
    assert c.expire(3.0) == a.number
    assert c.due(3.9, True) is None
    assert c.due(4.0, True) is not None


def test_a_late_answer_to_an_old_request_is_dropped():
    c = started()
    a1 = c.due(0.0, True)
    assert c.expire(3.0) == a1.number
    a2 = c.due(4.0, True)
    assert a2.number != a1.number
    assert c.answer(a1.number, 4.1, True) is None and not c.done
    assert c.answer(a2.number, 4.2, True, ["t"]) == Recovered(frozenset({"A"}), ("t",))
    assert c.done


def test_an_empty_accepted_list_is_a_success():
    c = started()
    a = c.due(0.0, True)
    assert c.answer(a.number, 0.1, True, []) == Recovered(frozenset({"A"}), ())
    assert c.done and c.due(100.0, True) is None and c.waiting(100.0) == ""


def test_an_unknown_number_changes_nothing():
    c = started()
    a = c.due(0.0, True)
    assert c.answer(999, 0.1, True) is None and not c.done
    assert c.answer(a.number, 0.2, None) is None      # None도 실패
    assert c.due(1.1, True) is None and c.due(1.2, True) is not None


def test_not_ready_does_not_grow_the_interval():
    c = started()
    for t in (0.0, 1.0, 5.0, 20.0):
        assert c.due(t, False) is None
    a = c.due(30.0, True)
    c.answer(a.number, 30.0, False)
    assert c.due(30.9, True) is None
    assert c.due(31.0, True) is not None


def test_start_again_drops_the_old_request_and_restarts():
    c = started()
    a1 = c.due(0.0, True)
    c.start(5, 2.0)
    assert c.answer(a1.number, 2.1, True) is None and not c.done
    nxt = c.due(2.0, True)
    assert nxt.epoch == 5


def test_start_again_clears_done():
    c = started()
    a = c.due(0.0, True)
    c.answer(a.number, 0.1, True)
    assert c.done
    c.start(6, 1.0)
    assert not c.done and c.waiting(1.0) == "list"       # 주문판은 남김(stop만 지움)


def test_stop_drops_the_board_and_the_old_answer():
    c = started()
    a = c.due(0.0, True)
    assert c.stop() == a.number
    assert c.answer(a.number, 0.1, True) is None and not c.done
    assert c.waiting(0.2) == "" and c.due(0.2, True) is None
    assert c.stop() is None                              # 기다리던 요청 없음
    c.start(7, 1.0)                                      # 주문판도 지워졌으니 새로 받아야 함
    assert c.due(1.0, True) is None and c.waiting(1.0) == "board"
    c.on_board(frozenset({"Z"}))
    assert c.due(1.0, True) == ListAsk(2, 7)             # 번호는 이어 감


def test_stop_forgets_the_step():
    c = started()
    for t in (0.0, 1.0):
        a = c.due(t, True)
        c.answer(a.number, t, False)
    c.stop()
    c.start(8, 10.0)
    c.on_board(frozenset())
    a = c.due(10.0, True)
    c.answer(a.number, 10.0, False)
    assert c.due(10.9, True) is None and c.due(11.0, True) is not None   # 1 s로 되돌아옴


def test_waiting_says_list_after_a_board():
    c = caller()
    assert c.waiting(0.0) == ""                          # 시작 전
    c.start(1, 0.0)
    assert c.waiting(0.0) == "board"
    c.on_board(frozenset())
    assert c.waiting(0.0) == "list"
    a = c.due(0.0, True)
    assert c.waiting(0.5) == "list"
    c.answer(a.number, 0.5, True)
    assert c.waiting(0.6) == ""


@pytest.mark.parametrize("xy, outside", [
    ((0.12, 0.103), False),         # P-1 위
    ((0.12, 0.103 + 0.14), True),   # 0.14 m지만 가장 가까운 노드가 E-1인 자리는 밖
    ((0.12 - 0.16, 0.103), True),   # 가장 가까운 노드는 P-1이나 0.16 m (허용 0.15 밖)
])
def test_outside_rest_spot_on_v7(xy, outside):
    site = load_fleet_map("v7")
    tol = load_params().arrival_tolerance_m
    assert outside_rest_spot(site, *xy, tol) is outside


# ---- F-18 (가) 경계: 가장 가까운 노드가 P-n이고 0.15 m 이내일 때만 안 (Codex 교차 확인 보완) ----
@pytest.mark.parametrize("node, dx, dy, outside", [
    ("P-2", 0.0, 0.0, False),      # P-2 · P-3 위도 안
    ("P-3", 0.0, 0.0, False),
    ("E-1", 0.0, 0.0, True),       # 칸 입구 E-n 위: P-n에서 0.137 m지만 가장 가까운 노드가 E-n이라 밖
    ("E-2", 0.0, 0.0, True),
    ("E-3", 0.0, 0.0, True),
    ("P-2", 0.0, 0.06, False),     # P-2와 E-2 사이 P 쪽: 가장 가까운 노드가 P-2
    ("P-2", 0.0, 0.08, True),      # P-2와 E-2 사이 E 쪽: 가장 가까운 노드가 E-2
    ("P-1", 0.0, -0.149, False),   # 허용 거리 0.15 m 경계 (가장 가까운 노드는 그대로 P-1)
    ("P-1", 0.0, -0.151, True),
    ("P-3", 0.149, 0.0, False),
    ("P-3", 0.151, 0.0, True),
])
def test_rest_spot_boundaries_on_v7(node, dx, dy, outside):
    site = load_fleet_map("v7")
    tol = load_params().arrival_tolerance_m
    assert tol == pytest.approx(0.15)
    x, y = site.node_pose(node)
    assert outside_rest_spot(site, x + dx, y + dy, tol) is outside
