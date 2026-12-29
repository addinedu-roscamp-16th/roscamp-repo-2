"""청소 로봇 줄 앞 기다림의 두 스위치(12-14, 기본 끔).

① clean_wait_near_m: 다음 줄을 막는 지점을 쥔 운반 로봇이 그 지점에서 이 거리보다 멀면, 서서 기다리지 않고
   뒤의 빈 줄부터 보낸다. 막힌 줄은 맨 앞에 그대로 둔다. 빈 줄이 없으면 전처럼 기다린다.
② clean_skip_parked: 줄을 막는 운반 로봇이 주문 없이 주차해 있으면(PARKED, 주차 칸, 경로 · goal · 배차 없음)
   기다리지 않고 이 바퀴에서 그 줄을 바로 넘긴다.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from fleet_core.common.params import load_params
from fleet_core.traffic.mission import PARKED, TO_PARK
from test_zone_clean_wait import _head_blocked, _lines_sent, _run
from test_zone_cleaning import CLEANER_NAME, World

LINE_Q2 = 9  # 노드 GAP_S · Q1 · Q2를 지나는 줄(실물 12-14 판에서 Q2 때문에 기다린 줄)
LINE_P3 = 12  # 노드 E-3 · P-3을 지나는 줄(주차한 운반 로봇이 쥔 P-3)


def _ready(**flags):
    """운반 pode1은 P-3에 주차해 있고, 청소 로봇은 나가기를 끝내 첫 줄 앞에 있다."""
    w = World({"pode1": "P-3", CLEANER_NAME: "P-1"}, params=replace(load_params(), **flags))
    w.step()
    out = w.moves()[-1]
    w.pos[CLEANER_NAME] = (out.x, out.y)
    w.report()
    w.finish(out.goal_id)
    return w


def _head(w, k):
    job = w.job
    job.queue = [k] + [i for i in job.queue if i != k]
    cleaner = w.t._robots[CLEANER_NAME]
    assert k in [i for i in job.queue if w.t._line_leg(cleaner, job, i) is not None]


def _hold_q2(w, at, monkeypatch):
    """pode1이 at에 서서 Q2를 쥔다(Q2로 가는 길 위). 경로가 없어도 Q2를 놓지 않게 '아직 필요한 지점'에 넣고,
    청소 로봇이 다음 tick에 Q2를 먼저 쥐지 않게 먼저 쥔다."""
    t = w.t
    needed = t._still_needed
    monkeypatch.setattr(t, "_still_needed", lambda m: (needed(m)[0], needed(m)[1] | {"Q2"})
                        if m.name == "pode1" else needed(m))
    w.pos["pode1"] = at
    assert t.grants.take("pode1", [], ["Q2"])
    w.step()
    assert t.grants.node_holder("Q2") == "pode1"


def _ahead(w):
    return w.events("CLEAN_LINE_AHEAD")


# ---- ① 멀리 있는 운반 로봇이 쥔 지점: 서지 않고 뒤의 빈 줄부터 ----
def test_a_far_holder_lets_a_free_line_go_first(monkeypatch):
    w = _ready(clean_wait_near_m=0.5)
    _head(w, LINE_Q2)
    _hold_q2(w, w.site.node_pose("O_OUT"), monkeypatch)  # Q2에서 1.5 m
    _run(w, 1.0)
    assert not w.events("CLEAN_LINE_WAIT")
    ahead = _ahead(w)
    assert len(ahead) == 1 and f"before line {LINE_Q2}: Q2 is held by pode1" in ahead[0].detail
    sent = _lines_sent(w)
    assert sent and not sent[0].detail.startswith(f"line {LINE_Q2} ")
    assert w.job.queue[0] == LINE_Q2 and LINE_Q2 not in w.job.waiting
    assert not w.events("CLEAN_LINE_DEFERRED")


def test_a_line_sent_first_passes_the_same_checks_and_takes_its_nodes(monkeypatch):
    """뒤쪽 후보도 같은 겹침 검사를 거친다: pode1 옆을 지나는 줄 2 · 3은 건너뛰고 빈 줄 5를 보내며, 그 지점을 쥔다."""
    w = _ready(clean_wait_near_m=0.5)
    job = w.job
    job.queue = [LINE_Q2, 2, 3, 5] + [i for i in job.queue if i not in (LINE_Q2, 2, 3, 5)]
    _hold_q2(w, w.site.node_pose("O_OUT"), monkeypatch)  # pode1이 O_OUT에 서 있어 줄 2 · 3 옆이다
    _run(w, 1.0)
    ahead = _ahead(w)
    assert len(ahead) == 1 and ahead[0].detail.startswith(f"line 5 before line {LINE_Q2}: ")
    sent = _lines_sent(w)
    assert len(sent) == 1 and sent[0].detail.startswith("line 5 ")
    leg = w.job.leg
    assert leg.line == 5 and set(leg.nodes) <= set(w.t.grants.nodes_of(CLEANER_NAME))
    assert w.job.queue[:3] == [LINE_Q2, 2, 3] and not w.events("CLEAN_LINE_DEFERRED")


def test_the_switch_off_keeps_waiting_for_a_far_holder(monkeypatch):
    w = _ready()
    _head(w, LINE_Q2)
    _hold_q2(w, w.site.node_pose("O_OUT"), monkeypatch)
    _run(w, 3.0)
    waits = w.events("CLEAN_LINE_WAIT")
    assert len(waits) == 1 and waits[0].detail == f"line {LINE_Q2}: Q2 is held by pode1"
    assert not _ahead(w) and not _lines_sent(w)


def test_a_near_holder_is_still_waited_for(monkeypatch):
    w = _ready(clean_wait_near_m=0.5)
    _head(w, LINE_Q2)
    q2 = w.site.node_pose("Q2")
    _hold_q2(w, (q2[0], q2[1] + 0.3), monkeypatch)  # Q2에서 0.3 m
    _run(w, 3.0)
    waits = w.events("CLEAN_LINE_WAIT")
    assert len(waits) == 1 and waits[0].detail == f"line {LINE_Q2}: Q2 is held by pode1"
    assert not _ahead(w) and not _lines_sent(w)


def test_with_no_free_line_left_a_far_holder_is_waited_for(monkeypatch):
    w = _ready(clean_wait_near_m=0.5)
    w.job.queue = [LINE_Q2]
    _hold_q2(w, w.site.node_pose("O_OUT"), monkeypatch)
    _run(w, 3.0)
    assert w.events("CLEAN_LINE_WAIT") and not _ahead(w) and not _lines_sent(w)


def test_the_waiting_line_goes_once_the_far_holder_lets_go(monkeypatch):
    w = _ready(clean_wait_near_m=0.5)
    _head(w, LINE_Q2)
    _hold_q2(w, w.site.node_pose("O_OUT"), monkeypatch)
    _run(w, 1.0)
    first = _lines_sent(w)[0]
    monkeypatch.undo()
    assert w.t.grants.release_node("pode1", "Q2")
    assert w.t.grants.node_holder("Q2") == ""
    goal = [mv for mv in w.moves() if mv.goal_id][-1].goal_id
    w.finish(goal)
    _run(w, 1.0)
    sent = _lines_sent(w)
    assert len(sent) == 2 and sent[0] is first and sent[1].detail.startswith(f"line {LINE_Q2} ")


# ---- ② 주차한 운반 로봇이 막은 줄: 기다리지 않고 이 바퀴에서 넘김 ----
def test_a_line_held_by_a_parked_transport_is_skipped_at_once():
    w = _ready(clean_skip_parked=True)
    assert w.t._robots["pode1"].phase == PARKED and w.t.grants.node_holder("P-3") == "pode1"
    _head(w, LINE_P3)
    _run(w, 1.0)
    assert not w.events("CLEAN_LINE_WAIT") and not w.events("CLEAN_LINE_DEFERRED")
    skipped = w.events("CLEAN_LINE_SKIPPED")
    assert len(skipped) == 1 and skipped[0].detail.startswith(f"line {LINE_P3} ")
    assert "P-3 is held by pode1" in skipped[0].detail and "parked" in skipped[0].detail
    assert LINE_P3 in w.job.skipped and LINE_P3 not in w.job.queue
    sent = _lines_sent(w)
    assert sent and not sent[0].detail.startswith(f"line {LINE_P3} ")


def test_the_switch_off_keeps_waiting_for_a_parked_transport():
    w = _ready()
    _head(w, LINE_P3)
    _run(w, 3.0)
    waits = w.events("CLEAN_LINE_WAIT")
    assert len(waits) == 1 and waits[0].detail == f"line {LINE_P3}: P-3 is held by pode1"
    assert not w.events("CLEAN_LINE_SKIPPED") and not _lines_sent(w)


@pytest.mark.parametrize("field,value", [("phase", TO_PARK), ("route", object()), ("goal", object()),
                                         ("dispatch", object()), ("called", True)])
def test_a_transport_with_work_ahead_is_not_parked(field, value):
    w = _ready(clean_skip_parked=True)
    t = w.t
    assert t._parked_blocker("P-3 is held by pode1") == "pode1"
    assert t._parked_blocker("pode1 stands near") == "pode1"
    setattr(t._robots["pode1"], field, value)
    assert t._parked_blocker("P-3 is held by pode1") == ""
    assert t._parked_blocker("pode1 stands near") == ""


def test_other_reasons_and_the_cleaner_are_never_parked_blockers():
    w = _ready(clean_skip_parked=True)
    t = w.t
    assert t._parked_blocker("pode1's base passes near") == ""
    assert t._parked_blocker(f"P-1 is held by {CLEANER_NAME}") == ""
    assert _ready().t._parked_blocker("P-3 is held by pode1") == ""  # 스위치 끔


def test_a_parked_phase_away_from_the_parking_spot_is_waited_for():
    """PARKED 단계라도 주차 칸에서 벗어나 줄 옆에 서 있으면(밀렸거나 위치가 틀림) 기다린다."""
    w = _ready(clean_skip_parked=True)
    k = _head_blocked(w)
    _run(w, 3.0)
    waits = w.events("CLEAN_LINE_WAIT")
    assert len(waits) == 1 and waits[0].detail == f"line {k}: pode1 stands near"
    assert not w.events("CLEAN_LINE_SKIPPED")


def test_a_parked_transport_standing_near_the_line_skips_it():
    """주차 칸에 선 운반 로봇이 줄 옆에 있으면(쥔 지점이 아니어도) 같은 까닭으로 넘긴다."""
    w = _ready(clean_skip_parked=True)
    assert w.t.grants.release_node("pode1", "P-3")
    assert w.t.grants.node_holder("P-3") == ""
    _head(w, LINE_P3)
    _run(w, 1.0)
    skipped = w.events("CLEAN_LINE_SKIPPED")
    assert len(skipped) == 1 and "pode1 stands near" in skipped[0].detail
    assert not w.events("CLEAN_LINE_WAIT")


# ---- 파라미터 ----
@pytest.mark.parametrize("value", [-0.1, float("nan"), float("inf"), True])
def test_clean_wait_near_m_must_be_a_finite_number_at_least_zero(value):
    with pytest.raises(ValueError, match="clean_wait_near_m"):
        replace(load_params(), clean_wait_near_m=value)


def test_both_switches_are_off_by_default():
    params = load_params()
    assert params.clean_wait_near_m == 0.0 and params.clean_skip_parked is False
