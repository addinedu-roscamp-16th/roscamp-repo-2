"""clean_avoid 비용 지도 입력: FleetManager가 기록하고 교통 층에 치명 칸 지도로 넘긴다."""
from __future__ import annotations

import json
from dataclasses import replace

from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.manager import FleetManager


def test_costmap_is_recorded_and_reaches_the_cleaner_traffic():
    lines = []
    now = [5.0]
    site = load_fleet_map("v7")
    fm = FleetManager(site, replace(load_params(), clean_avoid=True), ["pode3"], lambda: now[0],
                      ["pode3"])
    fm.record_to(lines.append)
    fm.on_costmap("pode3", 0.01, -0.15, -0.15, 10, 5, [[0, 3], [12, 2]])
    lm = fm.traffic.__dict__["_avoid_maps"]["pode3"]
    assert lm.cells == frozenset({0, 1, 2, 12, 13}) and lm.at == 5.0
    rec = json.loads(lines[-1])
    assert rec["in"] == "on_costmap" and rec["args"][0] == "pode3"


def test_a_costmap_for_an_unknown_robot_is_refused():
    fm = FleetManager(load_fleet_map("v7"), replace(load_params(), clean_avoid=True), ["pode3"],
                      lambda: 0.0, ["pode3"])
    fm.on_costmap("nobody", 0.01, 0.0, 0.0, 1, 1, [])
    assert "_avoid_maps" not in fm.traffic.__dict__


def test_the_cell_memo_keeps_only_the_latest_map_layout():
    """칸 번호로 기억한 칸 판정은 지도 원점 · 칸 크기 · 폭이 바뀌면 새로 시작한다(원점이 계속 바뀌어도 쌓이지 않는다).
    기억한 값은 그 자리에서 새로 셈한 값과 같다."""
    now = [5.0]
    fm = FleetManager(load_fleet_map("v7"), replace(load_params(), clean_avoid=True), ["pode3"],
                      lambda: now[0], ["pode3"])
    origins = [-0.15 + 0.001 * k for k in range(5)]
    for ox in origins:
        now[0] += 1.0
        fm.on_costmap("pode3", 0.01, ox, -0.15, 10, 5, [[0, 3], [12, 2]])
    memo = fm.traffic.__dict__["_avoid_cell_memo"]
    key = (0.01, origins[-1], -0.15, 10)
    assert list(memo) == [key]
    lm = fm.traffic.__dict__["_avoid_maps"]["pode3"]
    assert sorted(memo[key]) == sorted(lm.cells)
    for index, (c, floor, _) in memo[key].items():
        assert c == lm.centre(index) and floor == fm.traffic._avoid_floor(c)
