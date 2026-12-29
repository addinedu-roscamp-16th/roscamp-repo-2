"""소리 없는 멈춤(D15): 쥘 수 없는 지점(W · W_X · O · O_X)의 clean_reach_m 안에 선 청소 로봇.

(나) clean_private_leave: 멀어지는 다리는 그 지점을 쥘 목록에서 뺀다.
(다) clean_private_goal_m: 설 자리를 그 지점들에서 그 거리 밖에 둔다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map.geometry import point_segment_distance
from fleet_core.traffic.zone.cleaning import BACK, LINE, private_nodes
from test_zone_cleaning import CLEANER_NAME, World


def _world(**kw):
    w = World({"pode1": "P-3", CLEANER_NAME: "P-1"}, params=replace(load_params(), **kw))
    w.step()
    return w


def _beside(w, node="W", gap=0.172):
    """node에서 gap만큼 남서쪽에 선 청소 로봇."""
    t, (x, y) = w.t, w.site.node_pose(node)
    me = t._robots[CLEANER_NAME]
    me.x, me.y = x - gap * math.cos(0.1), y + gap * math.sin(0.1)
    return t, me


def test_both_switches_are_off_by_default():
    p = load_params()
    assert p.clean_private_leave is False and p.clean_private_goal_m == 0


@pytest.mark.parametrize("value", [-0.1, float("nan"), True, "0.25", 0.1])
def test_the_goal_distance_is_off_or_at_least_the_holding_reach(value):
    with pytest.raises(ValueError, match="clean_private_goal_m"):
        replace(load_params(), clean_private_goal_m=value)


@pytest.mark.parametrize("on", [False, True])
def test_a_leg_away_from_a_private_node_is_sent_only_with_the_switch(on):
    w = _world(clean_private_leave=on)
    t, me = _beside(w)
    away = t._leg(LINE, "x", [(me.x, me.y), (me.x - 0.3, me.y)], None, 7)
    assert ("W" in away.nodes) is not on
    assert t._clean_off_floor(away) is not on
    assert (t._clean_conflict(me, away) == "") is on
    # 다가가는 다리는 켜도 거절한다
    near = t._leg(LINE, "x", [(me.x, me.y), (me.x + 0.05, me.y)], None, 7)
    assert "W" in near.nodes and "not a shared zone" in t._clean_conflict(me, near)


@pytest.mark.parametrize("on", [False, True])
def test_the_way_home_is_not_refused_silently(on):
    w = _world(clean_private_leave=on)
    t, me = _beside(w)
    job = w.job
    job.stage = BACK
    leg = t._clean_ready(me, t._back_leg(me, job))
    assert (leg is not None) is on


def test_shared_nodes_are_held_as_before():
    w, v = _world(clean_private_leave=True), _world()
    for a, b in v.t._clean_plan.lines:
        assert w.t._leg(LINE, "x", [a, b], None).nodes == v.t._leg(LINE, "x", [a, b], None).nodes


def test_every_stand_point_is_kept_off_the_private_nodes():
    gap = 0.25
    v, w = _world(), _world(clean_private_goal_m=gap)
    spots = [w.site.node_pose(n) for n in private_nodes(w.site)]
    assert set(private_nodes(w.site)) == {"W", "W_X", "O", "O_X"}
    old, new = v.t._clean_plan.lines, w.t._clean_plan.lines
    assert len(old) == len(new)
    short = [k for k, (a, b) in enumerate(old) if min(point_segment_distance(q, a, b) for q in spots) < gap]
    assert short
    for k, (a, b) in enumerate(new):
        assert min(point_segment_distance(q, a, b) for q in spots) >= gap - 1e-6
        if k not in short:
            assert (a, b) == old[k]
        else:  # 같은 줄 위에서 짧아지기만 한다
            assert all(point_segment_distance(p, *old[k]) < 1e-6 for p in (a, b))
    assert w.t._beside_private((spots[0][0] - 0.2, spots[0][1]))
    assert not v.t._beside_private(spots[0])
