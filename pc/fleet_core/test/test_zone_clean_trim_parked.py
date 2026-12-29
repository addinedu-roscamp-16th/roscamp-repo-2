"""clean_trim_parked: 주차한 운반 로봇에 걸리는 줄은 걸리는 부분만 빈틈으로 남기고 나머지를 닦는다.

장면: pode1이 P-3 (0.64, 0.103)에 주차한다. 줄 12는 (1.288, 0.138)-(0.688, 0.138), 줄 13은 (0.663, 0.238)-(1.263, 0.238)이다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import _longest_clear, _path_gap
from test_zone_clean_wait import _lines_sent, _run
from test_zone_clean_wait_holder import LINE_P3, _head, _ready
from test_zone_cleaning import CLEANER_NAME

LINE_13 = 13


def _trim(k=LINE_P3, on=True, **over):
    w = _ready(clean_skip_parked=True, clean_trim_parked=on, **over)
    _head(w, k)
    return w


def test_off_by_default_and_needs_clean_skip_parked():
    assert load_params().clean_trim_parked is False
    with pytest.raises(ValueError, match="clean_skip_parked"):
        replace(load_params(), clean_skip_parked=False, clean_trim_parked=True)


def test_the_longest_clear_part():
    a, u = (0.0, 0.0), (1.0, 0.0)
    assert _longest_clear(a, u, 1.0, []) == (0.0, 1.0)
    assert _longest_clear(a, u, 1.0, [((1.0, 0.0), 0.2)]) == pytest.approx((0.0, 0.8))
    assert _longest_clear(a, u, 1.0, [((0.0, 0.0), 0.2)]) == pytest.approx((0.2, 1.0))
    assert _longest_clear(a, u, 1.0, [((0.4, 0.0), 0.1)]) == pytest.approx((0.5, 1.0))
    assert _longest_clear(a, u, 1.0, [((0.1, 0.0), 0.2), ((0.2, 0.0), 0.2)]) == pytest.approx((0.4, 1.0))
    assert _longest_clear(a, u, 1.0, [((0.5, 0.3), 0.2)]) == (0.0, 1.0)  # 줄 옆으로 멀다
    assert _longest_clear(a, u, 1.0, [((0.5, 0.0), 0.9)]) == (0.0, 0.0)
    assert _longest_clear(a, u, 1.0, [((2.0, 0.0), 0.2), ((-1.0, 0.0), 0.2)]) == (0.0, 1.0)


@pytest.mark.parametrize("k", [LINE_P3, LINE_13])
def test_only_the_end_near_the_parked_robot_is_left(k):
    w = _trim(k)
    a, b = w.job.segs[k]
    _run(w, 1.0)
    sent = _lines_sent(w)
    assert sent and sent[0].detail.startswith(f"line {k} ") and not w.events("CLEAN_LINE_SKIPPED")
    kept, p3 = w.job.segs[k], w.site.node_pose("P-3")
    assert _path_gap(p3, kept) > w.params.clean_conflict_reach_m
    assert _path_gap(p3, w.job.leg.points) > w.params.clean_conflict_reach_m
    (gap,) = w.job.gaps
    assert math.dist(*gap) + math.dist(*kept) == pytest.approx(math.dist(a, b))
    assert 0.05 < math.dist(*gap) < 0.17
    (note,) = w.events("CLEAN_GAP")
    assert note.detail.startswith(f"line {k} ") and note.detail.endswith("pode1 is parked")


def test_off_skips_the_whole_line():
    w = _trim(on=False)
    seg = w.job.segs[LINE_P3]
    _run(w, 1.0)
    assert [e.detail.split()[1] for e in w.events("CLEAN_LINE_SKIPPED")] == [str(LINE_P3)]
    assert w.job.segs[LINE_P3] == seg and not w.job.gaps and not w.events("CLEAN_GAP")


def test_a_robot_with_work_ahead_is_waited_for_not_trimmed():
    w = _trim()
    w.t._robots["pode1"].called = True
    seg = w.job.segs[LINE_P3]
    w.t._clean_line(w.t._robots[CLEANER_NAME], w.job, w.t._clock())
    assert w.job.segs[LINE_P3] == seg and not w.job.gaps and w.job.wait_line == LINE_P3


def test_a_line_left_too_short_is_skipped_as_before():
    w = _trim()
    a, _ = w.job.segs[LINE_P3]
    short = ((0.85, a[1]), (0.69, a[1]))  # 남는 부분이 청소 폭보다 짧다
    w.job.segs[LINE_P3] = short
    _run(w, 1.0)
    assert LINE_P3 in w.job.skipped and w.job.segs[LINE_P3] == short and not w.job.gaps


def test_the_same_gap_is_not_left_twice():
    """지난 바퀴의 빈틈 줄이 아직 있으면 같은 부분을 또 남기지 않는다."""
    w = _trim()
    _run(w, 1.0)
    (gap,) = w.job.gaps
    m, job = w.t._robots[CLEANER_NAME], w.job
    w.t._clean_cancel(m, job)
    job.leg = None
    job.queue, job.waiting = [], []
    w.t._clean_carry_lap(m, job, w.t._clock())
    assert job.segs[-1] == gap and not job.gaps and not job.trimmed
    assert w.t._clean_trim(m, job, LINE_P3, "pode1") and not job.gaps
