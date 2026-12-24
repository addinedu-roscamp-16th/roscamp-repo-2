"""clean_rejoin_check: 우회 · 줄 시작까지 가기 · 바퀴 끝 다시 시도를 보내기 전에 복귀점에서 줄 앞을 본다.

12-18 Gazebo 네 판(results/2026-12-18/real1217_gz README 10.2 F): 복귀점 앞 줄이 막힌 것을 보낼 때 이미 알았는데
도착한 뒤에야 보고 헛걸음을 했다. 켜면 지금 비용 지도와 앞서 본 물체 칸(avoid_seen)으로 미리 보고 건너뜀으로 적는다.
장면은 test_zone_clean_avoid · test_zone_clean_nav2_avoid의 것을 그대로 쓴다.
"""
from __future__ import annotations

import math
from dataclasses import replace

from fleet_core.common.params import DEFAULT_PARAMS, load_params
from fleet_core.traffic.zone.cleaning import BACK
from test_zone_clean_avoid import RES, _box, _codes, _feed, _go_around, _lmap
from test_zone_clean_nav2_avoid import LINE_6, SHELF_BOX, _details
from test_zone_cleaning import CLEANER_NAME, World

REAL = DEFAULT_PARAMS.with_name("fleet_params_real.yaml")


def _world(on=True, **over):
    return World(params=replace(load_params(), clean_avoid=True, clean_rejoin_check=on, **over))


def _seen(w, line, rects):
    """rects 안 칸을 계획 줄 line의 앞서 본 물체 칸으로 둔다(지금 비용 지도에는 없다)."""
    lmap = _lmap(w, rects, walls=False)
    w.job.avoid_seen.setdefault(line, set()).update((c, RES / 2) for c in map(lmap.centre, lmap.cells))


def _line_gaps(w, k):
    return [d for d in _details(w, "CLEAN_AVOID_GAP") if d.startswith(f"line {k} ")]


# ---- 스위치 ----
def test_off_by_default_in_both_profiles():
    for params in (load_params(), load_params(REAL)):
        assert params.clean_rejoin_check is False
        assert math.isclose(params.clean_rejoin_min_m, 0.10)


# ---- 1. 줄 위 상자를 돌아가는 우회(_avoid_go) ----
FIRST_S = 0.16


def _detour(on, second=None, seen=None):
    """줄(0.575 m) 앞 0.16 m 상자에 서서 돌아갈지 정한다. 복귀점은 0.35 m.
    second · seen: 0.52 m의 둘째 상자(복귀점은 그대로, 그 앞 0.20 m 안 몸 자리에 걸림)를 지도로 · 앞서 본 칸으로 둔다."""
    w = _world(on)
    k, a, b, _ = w.to_line()
    first, other = _box(w.at(a, b, FIRST_S)), _box(w.at(a, b, 0.52))
    if seen:
        _seen(w, k, [other])
    _feed(w, [first, other] if second else [first])
    w.step()
    return w, k, a, b


def test_off_goes_around_even_when_the_line_beyond_is_blocked():
    w, k, a, b = _detour(False, second=True)
    assert w.moves("nav_goal")[-1].target_id == f"clean_detour_{k}"
    assert w.job.detour is not None and w.job.detour.line == k


def test_on_does_not_go_around_to_a_line_blocked_on_the_costmap():
    w, k, a, b = _detour(True, second=True)
    assert not w.moves("nav_goal") and w.job.detour is None
    gap = _line_gaps(w, k)
    assert len(gap) == 1 and "is blocked at" in gap[0]
    assert k not in w.job.queue and k not in w.job.waiting
    # 건너뛴 구간(멈춘 자리부터 줄 끝)은 바퀴 끝 다시 시도로 남는다
    line, p0, p1 = w.job.avoid_gaps[0]
    assert line == k and math.dist(p1, b) < 1e-6 and math.dist(p0, a) < 0.05


def test_on_does_not_go_around_to_a_line_blocked_by_a_seen_object():
    w, k, a, b = _detour(True, seen=True)
    assert not w.moves("nav_goal")
    assert any("is blocked at" in d for d in _details(w, "CLEAN_AVOID_GAP"))


def test_off_ignores_the_seen_object():
    w, k, a, b = _detour(False, seen=True)
    assert w.moves("nav_goal")[-1].target_id == f"clean_detour_{k}"


def test_on_goes_around_when_the_line_beyond_is_clear():
    w, k, a, b = _detour(True)
    nav = w.moves("nav_goal")[-1]
    assert nav.target_id == f"clean_detour_{k}" and w.job.detour.line == k
    assert "CLEAN_AVOID_GAP" not in _codes(w)


def test_on_does_not_go_around_to_a_short_rest_of_the_line():
    w = _world()
    k, a, b, _ = w.to_line()
    # 0.30 m 상자 너머 첫 빈자리(0.475 m)에서 줄 끝까지 0.10 m(test_zone_clean_avoid의 장면)
    _feed(w, [_box(w.at(a, b, 0.30))])
    w.step()
    assert not w.moves("nav_goal")
    gap = _line_gaps(w, k)
    assert len(gap) == 1 and gap[0].split(": ", 1)[1].startswith("only ")
    assert k not in w.job.queue


def test_off_goes_around_to_a_short_rest_of_the_line():
    w = _world(False)
    k, a, b, _ = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.30))])
    w.step()
    assert w.moves("nav_goal")[-1].target_id == f"clean_detour_{k}"


# ---- 2. 줄 시작까지 가는 길(_avoid_transit, clean_nav2_avoid): 북쪽 진열대 아래 물체를 지나 줄 6으로 ----
SECOND_6 = _box((1.50, 0.638))  # 줄 6 복귀점(x 1.288)은 그대로, 그 앞 0.20 m 안 몸 자리에 걸린다


def _transit(on, second=None, seen=None):
    w = World(params=replace(load_params(), clean_avoid=True, clean_nav2_avoid=True, clean_rejoin_check=on))
    k, a, b, _ = w.to_line(5)
    w.job.queue = [LINE_6, 7, 8]
    if seen:
        _seen(w, LINE_6, [SECOND_6])
    w.pos[CLEANER_NAME] = w.at(a, b, 0.24)
    _feed(w, [SHELF_BOX, SECOND_6] if second else [SHELF_BOX])
    w.step()
    assert "CLEAN_AVOID_STOP" in _codes(w)
    return w


def test_off_goes_to_a_line_start_blocked_beyond_the_object():
    for kw in ({"second": True}, {"seen": True}):
        w = _transit(False, **kw)
        assert w.moves("nav_goal")[-1].target_id == f"clean_detour_{LINE_6}"


def test_on_does_not_go_to_a_line_start_blocked_on_the_costmap_or_seen():
    for kw in ({"second": True}, {"seen": True}):
        w = _transit(True, **kw)
        assert not any(n.target_id == f"clean_detour_{LINE_6}" for n in w.moves("nav_goal"))
        assert any(d.startswith(f"line {LINE_6} ") and "is blocked at" in d
                   for d in _details(w, "CLEAN_AVOID_GAP"))
        assert LINE_6 not in w.job.queue
        # 다음 줄로 넘어간다
        assert w.job.leg is not None and w.job.leg.line != LINE_6


def test_on_goes_to_a_clear_line_start_beyond_the_object():
    w = _transit(True)
    nav = w.moves("nav_goal")[-1]
    assert nav.target_id == f"clean_detour_{LINE_6}" and w.job.detour.line == LINE_6


# ---- 3. 바퀴 끝 다시 시도(_avoid_retry_start 뒤 다시 시도 줄을 보낼 때) ----
def _gone_around(w):
    """줄 0.16 m 상자를 돌아가 건너뛴 구간을 남기고 남은 줄을 다 끝낸 것으로 둔다(지도는 아직 보내지 않음)."""
    job = w.job
    k, a, b, _ = w.to_line()
    c = w.at(a, b, FIRST_S)
    rect = _box(c)
    _feed(w, [rect])
    w.step()
    nav = w.moves("nav_goal")[-1]
    _feed(w, [rect])
    _go_around(w, a, b, nav, c)
    assert job.avoid_gaps
    job.queue, job.waiting = [], []
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id, job.leg = None, None
    w.state[CLEANER_NAME] = "IDLE"
    return k, rect


def _retry_lines(w):
    return [q for q in w.moves("follow_path") if q.target_id.startswith("clean_line_")
            and int(q.target_id.rsplit("_", 1)[1]) in w.job.avoid_retry]


def test_off_sends_the_retry_line_towards_a_seen_object():
    w = _world(False)
    k, rect = _gone_around(w)
    _seen(w, k, [rect])
    _feed(w, [])
    w.step()
    assert _retry_lines(w) and "CLEAN_SKIPPED" not in _codes(w)


def test_on_skips_a_retry_line_blocked_by_a_seen_object_or_the_costmap():
    for seen in (True, False):
        w = _world()
        k, rect = _gone_around(w)
        if seen:
            _seen(w, k, [rect])
        _feed(w, [] if seen else [rect])
        w.step()
        assert not _retry_lines(w)
        skipped = _details(w, "CLEAN_SKIPPED")
        assert skipped and all("is blocked at" in d for d in skipped)
        assert _codes(w).count("CLEAN_AVOID_RETRY") == len(skipped)


def test_on_sends_a_clear_retry_line():
    w = _world()
    _gone_around(w)
    _feed(w, [])
    w.step()
    assert _retry_lines(w) and "CLEAN_SKIPPED" not in _codes(w)


def test_on_skips_a_short_retry_line_and_off_sends_it():
    for on in (False, True):
        w = _world(on)
        k, rect = _gone_around(w)
        job = w.job
        a, b = w.t._clean_plan.lines[k]
        far = math.dist(a, b) - 0.20
        job.avoid_gaps = [(k, w.at(a, b, far), w.at(a, b, far + 0.05))]
        _feed(w, [])
        w.step()
        if on:
            assert not _retry_lines(w)
            assert any(": only " in d for d in _details(w, "CLEAN_SKIPPED"))
        else:
            assert _retry_lines(w) and "CLEAN_SKIPPED" not in _codes(w)


# ---- 4. 바퀴가 끝난다: 모든 다시 시도를 건너뛰어도 다음 단계(집)로 간다 ----
def test_the_lap_ends_when_every_retry_is_skipped():
    w = _world()
    k, rect = _gone_around(w)
    _seen(w, k, [rect])
    w.job.avoid_gaps = [*w.job.avoid_gaps, *w.job.avoid_gaps]  # 같은 구간 둘
    _feed(w, [])
    for _ in range(5):
        w.step()
    assert w.job.avoid_retried and not w.job.avoid_gaps
    assert not w.job.queue and not w.job.waiting
    assert w.job.stage == BACK and w.job.leg is not None and w.job.leg.kind == BACK
    assert _codes(w).count("CLEAN_SKIPPED") == 2 and not _retry_lines(w)


# ---- Codex 검토(12-18)로 찾은 결함 ----
def test_a_retry_line_picked_ahead_of_a_held_line_is_checked_too():
    """앞줄이 막혀 뒤의 빈 줄을 먼저 고를 때(_clean_free_line)도 다시 시도 줄은 복귀점 앞을 본다."""
    w = _world()
    k, rect = _gone_around(w)
    _seen(w, k, [rect])
    m, job = w.t._robots[CLEANER_NAME], w.job
    job.avoid_retried = True
    gaps, job.avoid_gaps = job.avoid_gaps, []
    for line, p0, p1 in gaps:
        idx = len(job.segs)
        job.segs.append((p0, p1))
        job.avoid_retry[idx] = (line, p0, p1)
    job.queue = [0, *job.avoid_retry, 1]
    leg = w.t._clean_free_line(m, job, 0, "Q1 is held by pode1")
    w.out += w.t.take_output()
    # 건너뛰며 새로 기억한 구간을 다음 차례의 _avoid_cut이 큐에 반영하도록, 이번에는 뒤의 줄도 보내지 않는다
    assert leg is None and job.queue == [0, 1]
    # 같은 차례에 또 불려도(_clean_hold_long 뒤 _clean_ahead) 자르기 전에는 뒤의 줄을 보내지 않는다
    assert job.avoid_cut_due or not w.params.clean_avoid_remember
    job.avoid_cut_due = True
    assert w.t._clean_free_line(m, job, 0, "Q1 is held by pode1") is None
    assert all(i not in job.queue for i in job.avoid_retry)
    assert any("is blocked at" in d for d in _details(w, "CLEAN_SKIPPED"))


def test_a_refused_retry_transit_does_not_count_where_the_robot_stands_as_cleaned():
    """줄 시작 가기를 복귀점 검사로 거절한 다시 시도 줄: 로봇이 우연히 그 줄 위에 있어도 닦은 것으로 세지 않고,
    기억하는 칸은 복귀점 앞을 막은 칸이다."""
    w = World(params=replace(load_params(), clean_avoid=True, clean_nav2_avoid=True, clean_rejoin_check=True,
                             clean_avoid_remember=True))
    m, job = w.t._robots[CLEANER_NAME], w.job
    w.to_line(5)
    a, b = w.t._clean_plan.lines[LINE_6]
    _seen(w, LINE_6, [SECOND_6])
    w.t._cancel_goal(m)
    job.goal_id = job.leg = job.detour = None
    job.queue, job.waiting = [], []
    job.avoid_gaps = [(LINE_6, a, b)]
    w.pos[CLEANER_NAME] = w.at(a, b, 0.45)  # 줄 6 위(받은 적 없음)
    _feed(w, [SHELF_BOX])
    w.t._avoid_retry_start(m, job)
    idx = next(iter(job.avoid_retry))
    leg = w.t._line_leg(m, job, idx)
    d = w.t._avoid_transit(m, job, idx, leg)[1]
    assert d.s_back is not None
    assert w.t._avoid_transit_refused(m, job, d)
    w.out += w.t.take_output()
    assert idx not in job.done
    skipped = _details(w, "CLEAN_SKIPPED")
    assert len(skipped) == 1 and "is blocked at" in skipped[0] and "cleaned up to" not in skipped[0]
    hits = [c for g in job.avoid_kept.get(LINE_6, ()) for c in g.hits]
    assert hits and all(c[0] > 1.40 for c in hits)  # SHELF_BOX(x 1.06 ~ 1.14)가 아니라 SECOND_6
