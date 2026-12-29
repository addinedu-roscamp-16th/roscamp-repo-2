"""clean_hold_eta: 남이 쥔 지점이 늦게 풀릴 줄 앞에서 서지 않고, 걸리는 끝을 빼고 닦거나 다음 빈 줄을 먼저 닦는다.

장면(실물 na6): pode1이 W에 도킹하는 동안 Q1 (1.829, 0.26)을 쥔다. 줄 9는 (1.263, 0.238)-(1.863, 0.238)이라 동쪽 끝만 걸리고,
줄 10은 (1.863, 0.288)-(1.663, 0.288)이라 통째로 걸린다.
"""
from __future__ import annotations

import math

import pytest

from fleet_core.common.params import load_params
from fleet_core.traffic.mission import DOCKING, TO_WORK
from fleet_core.traffic.zone.cleaning import _path_gap
from fleet_core.traffic.zone.merge_pace import DockUse
from test_zone_clean_wait_holder import _head, _ready
from test_zone_cleaning import CLEANER_NAME

LINE_9, LINE_10 = 9, 10


def _docking(monkeypatch, k, on=True, since_s=0.0, node="Q1", **over):
    """pode1이 W에 도킹 중이고 node를 쥔다. 도킹은 since_s 전에 시작했고 지난 점유는 26 s다."""
    w = _ready(clean_hold_eta=on, **over)
    t = w.t
    needed, m = t._still_needed, t._robots["pode1"]
    monkeypatch.setattr(t, "_still_needed", lambda r: (needed(r)[0], needed(r)[1] | {node})
                        if r.name == "pode1" else needed(r))
    monkeypatch.setattr(t, "_watch_dock_uses", lambda now: None)
    w.pos["pode1"] = (2.05, 0.26)
    assert t.grants.take("pode1", [], [node])
    w.step()
    m.phase, m.dest = DOCKING, "WORK"
    use = t._dock_uses[t.site.stations["WORK"].dock] = DockUse("pode1", t._clock() - since_s)
    use.past.append(26.0)
    _head(w, k)
    return w


def _pick(w):
    return w.t._clean_line(w.t._robots[CLEANER_NAME], w.job, w.t._clock())


def _events(w, code):
    return [e for e in w.t._out if getattr(e, "code", "") == code]


def test_off_by_default():
    assert load_params().clean_hold_eta is False


def test_off_stands_before_the_line(monkeypatch):
    w = _docking(monkeypatch, LINE_9, on=False)
    seg = w.job.segs[LINE_9]
    assert _pick(w) is None
    assert w.job.wait_line == LINE_9 and w.job.segs[LINE_9] == seg and not w.job.gaps


def test_the_end_near_the_held_node_is_left_as_a_gap(monkeypatch):
    w = _docking(monkeypatch, LINE_9)
    a, b = w.job.segs[LINE_9]
    leg = _pick(w)
    assert leg is not None and leg.line == LINE_9 and w.job.wait_line is None
    kept, q1 = w.job.segs[LINE_9], w.site.node_pose("Q1")
    assert _path_gap(q1, leg.points) > w.params.clean_reach_m
    (gap,) = w.job.gaps
    assert math.dist(*gap) + math.dist(*kept) == pytest.approx(math.dist(a, b))
    assert math.dist(*kept) > 0.35
    (note,) = _events(w, "CLEAN_GAP")
    assert note.detail.startswith("line 9 ") and note.detail.endswith("Q1 is held by pode1")


def test_a_line_that_cannot_be_trimmed_lets_a_free_line_go_first(monkeypatch):
    w = _docking(monkeypatch, LINE_10)
    seg = w.job.segs[LINE_10]
    leg = _pick(w)
    assert leg is not None and leg.line not in (LINE_10, -1)
    assert w.job.segs[LINE_10] == seg and LINE_10 not in w.job.trimmed
    assert LINE_10 in w.job.queue and w.job.wait_line is None
    assert _events(w, "CLEAN_LINE_AHEAD")


def test_a_node_that_is_free_soon_is_waited_for(monkeypatch):
    w = _docking(monkeypatch, LINE_9, since_s=23.0)
    assert w.t._hold_left_s("Q1", w.t._clock()) == pytest.approx(3.0)
    assert _pick(w) is None and w.job.wait_line == LINE_9 and not w.job.gaps


def test_an_unknown_time_counts_as_long(monkeypatch):
    w = _docking(monkeypatch, LINE_9)
    w.t._robots["pode1"].phase = TO_WORK  # 경로도 goal도 없다
    assert w.t._hold_left_s("Q1", w.t._clock()) is None
    assert _pick(w) is not None and len(w.job.gaps) == 1


def test_a_line_is_trimmed_once_a_lap(monkeypatch):
    w = _docking(monkeypatch, LINE_9)
    w.job.trimmed.add(LINE_9)
    leg = _pick(w)
    assert leg is not None and leg.line != LINE_9 and not w.job.gaps

