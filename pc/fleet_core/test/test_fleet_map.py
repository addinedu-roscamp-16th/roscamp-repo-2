"""구역 지도: 지점, 구역, 고정 경로, 연결, 스테이션을 읽고 검사한다."""
import copy
import math

import pytest
from fleet_core.fleet_map import (
    KNOWN_LAYOUTS,
    LAYOUTS,
    TEST_LAYOUTS,
    FleetMap,
    FleetMapError,
    distance,
    load_fleet_map,
    shortest_path,
)

# 가로 2 m, 세로 1 m. 북쪽 띠가 도크(서) - 갈림목 - 급행 - 갈림목 - 도크(동), 나머지는 마당이다.
SMALL = {
    "name": "small",
    "bounds": [0.0, 0.0, 2.0, 1.0],
    "shelves": [[0.5, 0.75, 1.5, 0.8]],
    "zones": {
        "HALL": {"kind": "shared", "capacity": 2,
                 "rects": [[0.0, 0.0, 2.0, 0.75], [0.0, 0.75, 0.5, 0.8], [1.5, 0.75, 2.0, 0.8]]},
        "DOCK_W": {"kind": "dock", "rects": [[0.0, 0.8, 0.3, 1.0]]},
        "J_W": {"kind": "dock", "rects": [[0.3, 0.8, 0.5, 1.0]]},
        "EXPRESS": {"kind": "lane", "rects": [[0.5, 0.8, 1.5, 1.0]]},
        "J_E": {"kind": "dock", "rects": [[1.5, 0.8, 1.7, 1.0]]},
        "DOCK_E": {"kind": "dock", "rects": [[1.7, 0.8, 2.0, 1.0]]},
    },
    "nodes": {
        "W": {"x": 0.2, "y": 0.9, "kind": "dock", "yaw_deg": 180},
        "O": {"x": 1.8, "y": 0.9, "kind": "dock", "yaw_deg": 0},
        "X_W": {"x": 0.4, "y": 0.9, "kind": "pass"},
        "X_E": {"x": 1.6, "y": 0.9, "kind": "pass"},
        "N_W": {"x": 0.4, "y": 0.6, "kind": "fork"},
        "N_E": {"x": 1.6, "y": 0.6, "kind": "fork"},
        "W_Q": {"x": 0.2, "y": 0.5, "kind": "wait"},
        "O_Q": {"x": 1.8, "y": 0.5, "kind": "wait"},
        "P-1": {"x": 0.2, "y": 0.15, "kind": "parking", "yaw_deg": 90},
        "P-2": {"x": 1.8, "y": 0.15, "kind": "parking"},
    },
    "paths": {
        "work_in": {"points": ["N_W", "X_W", "W"]},
        "work_out": {"points": ["W", "X_W"], "reverse": True},
        "out_in": {"points": ["N_E", "X_E", "O"]},
        "out_out": {"points": ["O", "X_E"], "reverse": True},
        "express": {"points": ["X_W", "X_E"], "two_way": True},
        "j_w_down": {"points": ["X_W", "N_W"]},
        "j_e_down": {"points": ["X_E", "N_E"]},
    },
    "nav": [{"nodes": ["N_W", "N_E", "W_Q", "O_Q", "P-1", "P-2"]}],
    "stations": {
        "WORK": {"dock": "W", "queue": ["W_Q"], "server": "workcell",
                 "arms": ["arm_left", "arm_right"], "action": "fill"},
        "OUTBOUND": {"dock": "O", "queue": ["O_Q"], "server": "arm_ship", "arms": ["arm_ship"],
                     "action": "swap"},
    },
    "parking": ["P-1", "P-2"],
}


def build(**changes) -> FleetMap:
    data = copy.deepcopy(SMALL)
    for key, value in changes.items():
        if value is None:
            data.pop(key)
        else:
            data[key] = value
    return FleetMap(data)


def edited(section: str, name: str, **fields):
    """SMALL의 한 항목만 바꾼 사본의 그 구획."""
    part = copy.deepcopy(SMALL[section])
    part[name] = {**part[name], **fields}
    return part


# ---- 읽은 것 --------------------------------------------------------------------------------


def test_a_node_knows_its_zone_kind_and_heading():
    site = build()
    dock = site.nodes["W"]
    assert (dock.x, dock.y, dock.zone, dock.kind) == (0.2, 0.9, "DOCK_W", "dock")
    assert dock.yaw == pytest.approx(math.pi)
    assert site.nodes["N_W"].zone == "HALL" and site.nodes["N_W"].yaw is None
    assert site.nodes["X_W"].zone == "J_W"


def test_a_zone_keeps_its_kind_and_how_many_robots_it_takes():
    site = build()
    assert site.zones["HALL"].kind == "shared" and site.zones["HALL"].capacity == 2
    assert site.zones["J_W"].kind == "dock" and site.zones["J_W"].capacity == 1
    assert site.zones["EXPRESS"].kind == "lane" and site.zones["EXPRESS"].capacity == 2


def test_only_docks_wait_spots_and_parking_are_places_to_wait():
    site = build()
    waiting = {name for name in site.nodes if site.can_wait(name)}
    assert waiting == {"W", "O", "W_Q", "O_Q", "P-1", "P-2"}


def test_a_fixed_path_becomes_one_follow_edge_per_stretch():
    site = build()
    first, second = site.edge("N_W", "X_W"), site.edge("X_W", "W")
    assert (first.mode, first.path, first.zones) == ("follow_path", "work_in", ("HALL", "J_W"))
    assert (second.mode, second.zones) == ("follow_path", ("J_W", "DOCK_W"))
    assert first.points == ((0.4, 0.6), (0.4, 0.9))
    assert first.length == pytest.approx(0.3)
    assert site.edge("W", "N_W") is None


def test_a_reverse_path_is_driven_as_a_retreat():
    site = build()
    out = site.edge("W", "X_W")
    assert (out.mode, out.path, out.zones) == ("retreat", "work_out", ("DOCK_W", "J_W"))


def test_a_path_may_bend_at_a_point_that_is_not_a_node():
    paths = edited("paths", "work_out", points=["W", [0.4, 0.9], "N_W"])
    site = build(paths=paths)
    out = site.edge("W", "N_W")
    assert (out.mode, out.zones) == ("retreat", ("DOCK_W", "J_W", "HALL"))
    assert out.points == ((0.2, 0.9), (0.4, 0.9), (0.4, 0.6))
    assert out.length == pytest.approx(0.5)
    assert site.edge("W", "X_W") is None


def test_a_bend_is_a_pair_of_numbers_between_two_nodes():
    refused("bend", paths=edited("paths", "work_out", points=["W", [0.4], "N_W"]))
    refused("node", paths=edited("paths", "work_out", points=[[0.3, 0.9], "W", "N_W"]))


def test_room_beside_the_shelves_is_checked_on_every_piece_of_a_bent_path():
    near_shelf = ["W", [0.47, 0.9], [0.47, 0.6], "N_W"]
    refused("shelf", paths=edited("paths", "work_out", points=near_shelf))


def test_a_line_that_goes_round_a_shelf_end_too_close_is_a_warning():
    site = build(turn_radius_m=0.0)  # 곧은 선만 본다. 호는 아래 시험
    near = [w for w in site.warnings if "end of the shelf" in w]
    assert any("work_in from N_W to X_W" in w for w in near)
    assert any("j_e_down from X_E to N_E" in w for w in near)
    assert not any("express" in w for w in near), "the express runs beside the shelf, not round it"
    assert build(shelf_end_clear_m=0.10, turn_radius_m=0.0).warnings == site.warnings[len(near):]


def test_a_retreat_that_ends_inside_a_narrow_strip_is_a_warning():
    site = build()
    assert any("work_out ends at X_W" in w and "turn" in w for w in site.warnings)
    paths = edited("paths", "work_out", points=["W", [0.4, 0.9], "N_W"])
    assert not any("work_out ends" in w for w in build(paths=paths).warnings)


def test_a_fixed_line_that_leaves_a_zone_and_comes_back_into_it_is_refused():
    """구역 쥐기는 한 연결이 구역을 한 번 지난다고 본다: 다시 들어오면 받지 않는다."""
    refused("leaves DOCK_W and comes back into it",
            paths=edited("paths", "work_out", points=["W", [0.4, 0.9], [0.25, 0.85], "X_W"]))


def test_a_fixed_line_that_turns_back_or_crosses_itself_is_refused():
    """진행 자리는 가장 가까운 조각에 내리고, 되돌아가거나 스스로 건너는 선은 받지 않는다."""
    refused("turns back", paths=edited("paths", "work_out",
                                       points=["W", [0.45, 0.9], [0.35, 0.92], "N_W"]))
    refused("crosses itself", paths=edited("paths", "work_in",
                                           points=["N_W", [0.4, 0.95], [0.45, 0.95], [0.45, 0.85],
                                                   [0.35, 0.85], [0.35, 0.9], "X_W", "W"]))
    assert build(paths=edited("paths", "work_out", points=["W", [0.4, 0.9], "N_W"]))


def test_the_shelf_end_check_measures_the_arc_the_robot_drives_at_a_corner():
    """Pode는 꺾이는 곳을 turn_radius_m 호로 돈다. 진열대 끝 밖에 놓인 호의 점도 잰다."""
    site = build()
    corner = [w for w in site.warnings if "corner" in w]
    # 호의 가운데는 진열대 모서리 (0.5, 0.8), 반지름은 0.10이다
    assert any("express from X_E to X_W, then j_w_down at X_W" in w and "0.100 m" in w
               for w in corner), corner
    assert not any("corner" in w for w in build(turn_radius_m=0.0).warnings)


def test_corner_arc_on_a_first_or_last_piece_may_use_the_whole_piece():
    """호는 첫 선분과 마지막 선분을 다 쓸 수 있다: D2 work_out의 첫 선분 0.17 m에서 접점 거리는 0.10 m다."""
    from fleet_core.fleet_map.checks import corner_arc
    a, b, c = (0.18, 0.89), (0.35, 0.89), (0.35, 0.65)
    halved = corner_arc(a, b, c, 0.10)
    whole = corner_arc(a, b, c, 0.10, shares=(1.0, 1.0))
    assert math.dist(halved[9], b) == pytest.approx(0.085 * (math.sqrt(2) - 1))
    assert math.dist(whole[9], b) == pytest.approx(0.10 * (math.sqrt(2) - 1))
    # 한쪽만 다 쓰는 호: 첫 선분 0.08 m, 다음 선분 0.15 m
    a2, c2 = (0.27, 0.89), (0.35, 0.74)
    mixed = corner_arc(a2, b, c2, 0.10, shares=(1.0, 0.5))
    assert math.dist(mixed[9], b) == pytest.approx(0.075 * (math.sqrt(2) - 1))


def test_the_shelf_end_check_warns_with_the_arc_closer_to_the_shelf():
    """이어 달릴 때는 두 호를 다 재어 진열대에 더 가까운 쪽으로 경고한다(반 호는 경고 밖, 다 쓰는 호는 경고 안)."""
    from fleet_core.fleet_map.checks import corner_arc, shelf_end_warnings
    from fleet_core.fleet_map.geometry import point_rect_distance

    class Edge:
        mode, path, a, b = "follow_path", "probe", "A", "C"
        points = ((0.18, 0.89), (0.35, 0.89), (0.35, 0.65))

    class Site:
        nodes = {}
        shelves = ((0.20, 0.775, 0.30, 0.79),)

        def edges(self):
            return [Edge]

        def edges_from(self, _node):
            return []

    shelf = Site.shelves[0]
    halved = min(point_rect_distance(shelf, *p) for p in corner_arc(*Edge.points, 0.10))
    whole = min(point_rect_distance(shelf, *p)
                for p in corner_arc(*Edge.points, 0.10, shares=(1.0, 1.0)))
    assert whole < halved
    clear = (whole + halved) / 2
    warnings = [w for w in shelf_end_warnings(Site(), clear, turn_radius=0.10) if "corner" in w]
    assert len(warnings) == 1 and f"{whole:.3f} m" in warnings[0]


def test_a_two_way_path_gives_an_edge_each_way_and_names_the_lane_it_crosses():
    site = build()
    east, west = site.edge("X_W", "X_E"), site.edge("X_E", "X_W")
    assert east.zones == ("J_W", "EXPRESS", "J_E") and west.zones == ("J_E", "EXPRESS", "J_W")
    assert east.lane == west.lane == "EXPRESS"
    assert site.edge("N_W", "X_W").lane == ""


def test_nodes_of_one_nav_group_reach_each_other_by_nav_goal():
    site = build()
    hop = site.edge("P-1", "O_Q")
    assert (hop.mode, hop.path, hop.zones) == ("nav_goal", "", ("HALL",))
    assert hop.length == pytest.approx(math.hypot(1.6, 0.35))
    assert site.edge("O_Q", "P-1").mode == "nav_goal"
    assert {edge.b for edge in site.edges_from("N_W")} == {"X_W", "N_E", "W_Q", "O_Q", "P-1", "P-2"}


def test_a_nav_group_may_name_the_zones_it_crosses():
    zones = copy.deepcopy(SMALL["zones"])
    zones["HALL"]["rects"] = [[0.0, 0.0, 0.9, 0.75], [0.0, 0.75, 0.5, 0.8]]
    zones["GAP"] = {"kind": "shared", "capacity": 1, "rects": [[0.9, 0.0, 1.1, 0.75]]}
    zones["HALL_E"] = {"kind": "shared", "capacity": 2,
                       "rects": [[1.1, 0.0, 2.0, 0.75], [1.5, 0.75, 2.0, 0.8]]}
    nav = [{"nodes": ["N_W", "W_Q", "P-1"]}, {"nodes": ["N_E", "O_Q", "P-2"]},
           {"nodes": ["N_W", "N_E"], "zones": ["HALL", "GAP", "HALL_E"]}]
    site = build(zones=zones, nav=nav)
    assert site.edge("N_W", "N_E").zones == ("HALL", "GAP", "HALL_E")
    assert site.edge("N_E", "N_W").zones == ("HALL_E", "GAP", "HALL")
    assert site.edge("W_Q", "O_Q") is None


LEAVE_W = {"nodes": ["W", "N_W"], "leave_dock": True}


def test_a_robot_may_leave_its_dock_by_nav_goal_one_way():
    """도크에서 마당으로는 Nav2 goal로 풀려 나가고, 들어오는 쪽은 도크 자리라 고정 경로다."""
    site = build(nav=[*SMALL["nav"], LEAVE_W])
    out = site.edge("W", "N_W")
    assert (out.mode, out.path, out.zones) == ("nav_goal", "", ("DOCK_W", "HALL"))
    assert out.length == pytest.approx(math.hypot(0.2, 0.3)) and out.extra_m == 0.0
    assert site.edge("N_W", "W") is None
    assert shortest_path(site, "W", "O")[0].mode == "retreat", "the shorter way still wins"


def test_a_nav_group_may_add_length_to_the_price_of_its_edges():
    """extra_m: 길 고르기에서 그 이음을 이만큼 더 길게 친다(ETA의 길이는 그대로)."""
    site = build(nav=[*SMALL["nav"], {**LEAVE_W, "extra_m": 0.3}])
    out = site.edge("W", "N_W")
    assert out.extra_m == 0.3 and out.price_m == pytest.approx(out.length + 0.3)
    assert site.edge("N_W", "N_E").price_m == site.edge("N_W", "N_E").length

    def no_express(edge):
        return math.inf if edge.lane else edge.price_m
    # 급행 없이 도크에서 바로 마당으로 가는 길이 더 짧지만 extra_m 0.3을 더하면 뒤집힌다
    assert shortest_path(site, "W", "O", no_express)[0].b == "X_W"
    plain = build(nav=[*SMALL["nav"], LEAVE_W])
    assert shortest_path(plain, "W", "O", no_express)[0].b == "N_W"


def test_stations_keep_the_fields_orders_and_arms_read():
    site = build()
    work = site.stations["WORK"]
    assert (work.id, work.dock, work.queue, work.server, work.arms, work.action) == (
        "WORK", "W", ("W_Q",), "workcell", ("arm_left", "arm_right"), "fill")
    assert site.parking == ("P-1", "P-2")
    assert site.docks == {"W", "O"}


def test_bounds_and_shelves_are_kept_for_the_world_builders():
    site = build()
    assert site.bounds() == (0.0, 0.0, 2.0, 1.0)
    assert site.shelves == ((0.5, 0.75, 1.5, 0.8),)
    assert site.name == "small"


def test_sim_shelves_default_to_the_shelves():
    assert build().sim_shelves == ((0.5, 0.75, 1.5, 0.8),)


def test_sim_shelves_change_only_the_sim_copy():
    site = build(sim_shelves=[[0.5, 0.75, 1.5, 0.79]])
    assert site.sim_shelves == ((0.5, 0.75, 1.5, 0.79),)
    assert site.shelves == ((0.5, 0.75, 1.5, 0.8),)


@pytest.mark.parametrize("raw", [[], [[0.5, 0.75, 1.5, 0.79], [0.1, 0.1, 0.2, 0.2]],
                                 [[0.5, 0.8, 1.5, 0.75]], 1, "0.5 0.75 1.5 0.79",
                                 {"a": [0.5, 0.75, 1.5, 0.79]}])
def test_sim_shelves_need_one_rectangle_per_shelf(raw):
    with pytest.raises(FleetMapError, match="sim shel"):
        build(sim_shelves=raw)


def test_sim_shelves_written_without_a_value_are_refused():
    # `sim_shelves:`만 쓰고 값을 빠뜨리면 YAML은 null이다. 없는 키처럼 실측 진열대로 넘어가지 않는다
    data = copy.deepcopy(SMALL)
    data["sim_shelves"] = None
    with pytest.raises(FleetMapError, match="sim shel"):
        FleetMap(data)


SECOND_SHELF = [0.8, 0.3, 1.2, 0.35]  # 고정 경로가 없는 마당 가운데


def test_sim_shelves_in_another_order_are_refused():
    shelves = [[0.5, 0.75, 1.5, 0.8], SECOND_SHELF]
    assert build(shelves=shelves, sim_shelves=shelves).sim_shelves == tuple(map(tuple, shelves))
    with pytest.raises(FleetMapError, match="sim shelves: rectangle 1"):
        build(shelves=shelves, sim_shelves=shelves[::-1])


def test_a_sim_shelf_must_overlap_its_own_shelf():
    with pytest.raises(FleetMapError, match="sim shelves: rectangle 1"):
        build(sim_shelves=[SECOND_SHELF])


def test_sim_shelves_swapped_between_overlapping_shelves_are_refused():
    # 진열대끼리 겹쳐도 순서가 바뀐 목록을 거른다: 자기 짝과 가장 많이 겹쳐야 한다
    shelves = [[0.5, 0.75, 1.5, 0.8], [0.7, 0.3, 1.1, 0.35], [0.9, 0.3, 1.3, 0.35]]
    assert build(shelves=shelves, sim_shelves=shelves).sim_shelves == tuple(map(tuple, shelves))
    swapped = [shelves[0], shelves[2], shelves[1]]
    with pytest.raises(FleetMapError, match="sim shelves: rectangle 2"):
        build(shelves=shelves, sim_shelves=swapped)


def test_a_sim_shelf_overlapping_two_shelves_equally_is_refused():
    # 두 진열대와 같은 넓이로 겹치면 짝을 가릴 수 없다: 순서가 바뀌어도 모르니 거절한다
    shelves = [[0.5, 0.75, 1.5, 0.8], [0.7, 0.3, 1.1, 0.35], [0.9, 0.3, 1.3, 0.35]]
    both = [0.95, 0.3, 1.05, 0.35]  # 둘이 겹친 띠(0.9~1.1) 안
    with pytest.raises(FleetMapError, match="sim shelves: rectangle 2"):
        build(shelves=shelves, sim_shelves=[shelves[0], both, shelves[2]])


# ---- 자리 묻기 ------------------------------------------------------------------------------


def test_zone_at_names_the_zone_under_a_point():
    site = build()
    assert site.zone_at(1.0, 0.3) == "HALL"
    assert site.zone_at(0.1, 0.78) == "HALL"
    assert site.zone_at(1.0, 0.9) == "EXPRESS"
    assert site.zone_at(1.0, 0.78) is None  # 진열대 자리는 구역이 아니다
    assert site.zone_at(3.0, 0.5) is None


def test_nodes_in_lists_the_nodes_of_one_zone_in_map_order():
    site = build()
    assert site.nodes_in("HALL") == ["N_W", "N_E", "W_Q", "O_Q", "P-1", "P-2"]
    assert site.nodes_in("EXPRESS") == []


def test_distance_to_zone_is_zero_inside_and_grows_outside():
    site = build()
    assert site.distance_to_zone(1.0, 0.9, "EXPRESS") == 0.0
    assert site.distance_to_zone(1.0, 0.7, "EXPRESS") == pytest.approx(0.1)
    assert site.distance_to_zone(0.3, 0.7, "EXPRESS") == pytest.approx(math.hypot(0.2, 0.1))
    with pytest.raises(KeyError):
        site.distance_to_zone(0.0, 0.0, "NOWHERE")


def test_nearest_node_can_be_limited_to_some_nodes_and_a_radius():
    site = build()
    assert site.nearest_node(0.22, 0.52) == "W_Q"
    assert site.nearest_node(0.22, 0.52, nodes=site.parking) == "P-1"
    assert site.nearest_node(1.0, 0.3, radius=0.1) is None


def test_node_pose_gives_the_point():
    assert build().node_pose("O_Q") == (1.8, 0.5)


# ---- 길 -------------------------------------------------------------------------------------


def test_route_is_the_shortest_chain_of_edges():
    site = build()
    way = shortest_path(site, "P-1", "W")
    assert [edge.b for edge in way] == ["N_W", "X_W", "W"]
    assert [edge.mode for edge in way] == ["nav_goal", "follow_path", "follow_path"]


def test_route_takes_the_express_from_dock_to_dock():
    way = shortest_path(build(), "W", "O")
    assert [(edge.mode, edge.b) for edge in way] == [
        ("retreat", "X_W"), ("follow_path", "X_E"), ("follow_path", "O")]


def test_route_follows_the_cost_it_is_given():
    site = build()

    def no_express(edge):
        return math.inf if edge.lane else edge.length

    way = shortest_path(site, "W", "O", cost=no_express)
    assert [edge.b for edge in way] == ["X_W", "N_W", "N_E", "X_E", "O"]


def test_route_to_the_same_node_is_empty_and_an_unreachable_one_is_none():
    site = build()
    assert shortest_path(site, "W", "W") == []
    assert shortest_path(site, "W", "O", cost=lambda edge: math.inf) is None


def test_distance_is_the_shortest_real_length_not_the_price():
    data = copy.deepcopy(SMALL)
    data["nav"].append({"nodes": ["W", "N_W"], "leave_dock": True, "extra_m": 0.3})
    site = FleetMap(data)
    assert distance(site, "W", "N_E") == pytest.approx(math.hypot(0.2, 0.3) + 1.2)
    assert [edge.b for edge in shortest_path(site, "W", "N_E")][0] == "X_W"
    assert distance(site, "W", "W") == 0.0


# ---- 잘못 적은 지도 -------------------------------------------------------------------------


def refused(match: str, **changes):
    with pytest.raises(FleetMapError, match=match):
        build(**changes)


def test_a_zone_needs_a_known_kind_and_a_shared_zone_its_capacity():
    refused("kind", zones=edited("zones", "HALL", kind="yard"))
    hall = copy.deepcopy(SMALL["zones"])
    del hall["HALL"]["capacity"]
    refused("capacity", zones=hall)
    refused("one robot", zones=edited("zones", "J_W", capacity=2))


def test_zones_may_not_overlap_or_leave_the_floor():
    refused("overlap", zones=edited("zones", "J_W", rects=[[0.2, 0.8, 0.5, 1.0]]))
    refused("outside", zones=edited("zones", "DOCK_E", rects=[[1.7, 0.8, 2.1, 1.0]]))


def test_a_node_must_stand_in_a_zone_of_the_right_kind():
    refused("no zone", nodes=edited("nodes", "N_W", x=1.0, y=0.78))
    refused("shared", nodes=edited("nodes", "W_Q", x=1.0, y=0.9))
    refused("dock zone", nodes=edited("nodes", "W", y=0.6))
    refused("kind", nodes=edited("nodes", "W_Q", kind="queue"))


def test_only_a_fork_can_be_a_through_node():
    """through: 이어진 Nav2 goal을 그 지점을 거쳐 한 goal로 합치므로 갈림만 받는다."""
    assert not build().nodes["N_W"].through
    assert build(nodes=edited("nodes", "N_W", through=True)).nodes["N_W"].through
    refused("only a fork", nodes=edited("nodes", "W_Q", through=True))


def lane_spot(kind="wait", queue=True, onward=("O",), at=(1.3, 0.9)):
    """급행 안에 출고 대기 자리 O_X를 더한 SMALL 바꿈(v7의 급행 서쪽 끝 대기 자리와 같은 꼴)."""
    nodes = copy.deepcopy(SMALL["nodes"])
    nodes["O_X"] = {"x": at[0], "y": at[1], "kind": kind}
    paths = copy.deepcopy(SMALL["paths"])
    paths["to_o_x"] = {"points": ["X_W", "O_X"]}
    for index, end in enumerate(onward):
        paths[f"from_o_x_{index}"] = {"points": ["O_X", end]}
    stations = copy.deepcopy(SMALL["stations"])
    if queue:
        stations["OUTBOUND"]["queue"] = ["O_Q", "O_X"]
    return {"nodes": nodes, "paths": paths, "stations": stations}


def test_a_queue_spot_may_wait_in_a_lane_if_it_leads_only_to_its_dock():
    """v7 급행 서쪽 끝 대기: 스테이션의 대기 자리이고 그 도크로만 이어지면 한 줄 구역 안의 대기 노드도 받는다."""
    site = build(**lane_spot())
    spot = site.nodes["O_X"]
    assert (spot.kind, spot.zone) == ("wait", "EXPRESS") and site.can_wait("O_X")
    assert site.stations["OUTBOUND"].queue == ("O_Q", "O_X")
    assert [edge.b for edge in site.edges_from("O_X")] == ["O"]


def test_waiting_outside_shared_zones_is_still_refused_otherwise():
    refused("shared", **lane_spot(queue=False))           # 대기 자리가 아니다
    refused("only to its dock", **lane_spot(onward=("O", "X_E")))  # 도크 말고도 나간다
    refused("only to its dock", **lane_spot(onward=()))   # 어디로도 나가지 않는다
    refused("shared", **lane_spot(kind="parking"))
    refused("shared", **lane_spot(kind="fork"))
    refused("shared", **lane_spot(at=(1.55, 0.92)))       # 도크 구역(J_E) 안의 대기 자리


def test_a_node_may_not_sit_on_a_shelf_or_a_wall():
    refused("shelf", nodes=edited("nodes", "N_W", x=0.47, y=0.72))
    refused("wall", nodes=edited("nodes", "P-1", x=0.03))


def test_a_fixed_path_needs_known_nodes_and_room_beside_the_shelves():
    refused("NOPE", paths=edited("paths", "work_in", points=["N_W", "NOPE", "W"]))
    refused("two", paths=edited("paths", "work_in", points=["N_W"]))
    nodes = copy.deepcopy(SMALL["nodes"])
    nodes["N_W"]["x"] = nodes["X_W"]["x"] = 0.46
    refused("shelf", nodes=nodes)


def test_an_edge_is_written_once():
    paths = copy.deepcopy(SMALL["paths"])
    paths["again"] = {"points": ["X_W", "N_W"]}
    refused("twice", paths=paths)


def test_a_nav_group_stays_in_shared_zones():
    refused("shared", nav=[{"nodes": ["N_W", "N_E", "W_Q", "O_Q", "P-1", "P-2", "X_W"]}])
    refused("zones", nav=[{"nodes": ["N_W", "N_E", "W_Q", "O_Q", "P-1", "P-2"],
                           "zones": ["HALL", "EXPRESS"]}])


def test_leaving_a_dock_by_nav_goal_is_a_pair_from_a_dock_into_shared_zones():
    nav = SMALL["nav"]
    refused("pair", nav=[*nav, {"nodes": ["W", "N_W", "W_Q"], "leave_dock": True}])
    refused("not a dock", nav=[*nav, {"nodes": ["N_W", "N_E"], "leave_dock": True}])
    refused("not a dock", nav=[*nav, {"nodes": ["X_W", "N_W"], "leave_dock": True}])  # 갈림목
    refused("shared", nav=[*nav, {"nodes": ["W", "O"], "leave_dock": True}])
    refused("J_W", nav=[*nav, {"nodes": ["W", "N_E"], "leave_dock": True}])  # 갈림목을 지난다
    refused("extra_m", nav=[*nav, {**LEAVE_W, "extra_m": -0.1}])
    refused("extra_m", nav=[*nav, {**LEAVE_W, "extra_m": "far"}])


def test_there_is_one_fill_station_and_one_swap_station():
    stations = copy.deepcopy(SMALL["stations"])
    stations["OUTBOUND"]["action"] = "fill"
    refused("fill", stations=stations)
    refused("dock", stations=edited("stations", "WORK", dock="W_Q"))
    refused("queue", stations=edited("stations", "WORK", queue=["N_W"]))


def test_every_parking_spot_reaches_both_docks_and_back():
    paths = copy.deepcopy(SMALL["paths"])
    del paths["out_in"]
    refused("no way", paths=paths)


def test_parking_lists_every_parking_node():
    refused("parking", parking=["P-1"])
    refused("parking", parking=["P-1", "P-2", "W_Q"])


# ---- 파일 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("layout", KNOWN_LAYOUTS)
def test_shipped_maps_load(layout):
    site = load_fleet_map(layout)
    assert site.name == f"arena_{layout}"
    # v7 북쪽 벽은 SLAM 실측 0.98, 나머지 배치는 그림 0.99
    assert site.bounds() == (0.0, 0.0, 1.98, 0.98 if layout == "v7" else 0.99)
    assert len(site.parking) == 3
    assert site.source_text


def test_d2_matches_the_instruction():
    site = load_fleet_map("d2")
    assert site.name == "arena_d2"
    assert site.shelves == ((0.50, 0.775, 1.48, 0.79),)
    assert site.node_pose("W") == (0.18, 0.89) and site.node_pose("O") == (1.80, 0.89)
    assert site.zones["HALL"].capacity == 3
    assert [edge.b for edge in shortest_path(site, "W", "O")] == ["N_W", "X_W", "X_E", "O"]
    # 곧은 선은 진열대 끝에서 0.15 m, 급행과 갈림목 사이 호는 0.115 m까지 다가간다
    assert len(site.warnings) == 4
    assert all("corner" in w and "0.115 m" in w for w in site.warnings), site.warnings
    assert not any("ends at" in w for w in site.warnings), "D2 backs into the hall"


def test_the_test_layout_d2_shelf_is_d2_plus_one_shelf_and_is_not_a_candidate():
    # 배치를 더해도 유지되는 조건만 본다: 목록의 값 전체를 고정하지 않는다
    assert "d2_shelf" in TEST_LAYOUTS and "d2_shelf" not in LAYOUTS
    assert not set(LAYOUTS) & set(TEST_LAYOUTS)
    assert KNOWN_LAYOUTS == (*LAYOUTS, *TEST_LAYOUTS)
    d2, test = load_fleet_map("d2"), load_fleet_map("d2_shelf")
    assert test.name == "arena_d2_shelf"
    assert test.shelves[0] == d2.shelves[0] and len(test.shelves) == 2
    # D처럼 마당을 둘로 나누지 않는다: 마당은 구역 하나, 새 진열대는 마당 안에 있다
    assert list(test.zones) == list(d2.zones) and test.zones["HALL"].capacity == 3
    x0, y0, x1, y1 = test.shelves[1]
    assert y1 < 0.775 and (x1 - x0) < 0.5 * 1.98
    assert test.nodes.keys() == d2.nodes.keys() and len(test.parking) == 3
    assert test.warnings == d2.warnings
    # 지도 파일은 이름과 더한 진열대 한 줄만 다르다: D2의 지점이나 경로를 고치면 같이 고친다
    import yaml

    plain, shelf = (yaml.safe_load(site.source_text) for site in (d2, test))
    assert (plain.pop("name"), shelf.pop("name")) == ("arena_d2", "arena_d2_shelf")
    assert shelf.pop("shelves")[:-1] == plain.pop("shelves")
    assert shelf == plain


def test_load_accepts_a_path(tmp_path):
    import yaml

    target = tmp_path / "mine.yaml"
    target.write_text(yaml.safe_dump(SMALL), encoding="utf-8")
    assert load_fleet_map(target).name == "small"


def test_stations_keep_the_fields_the_arm_and_the_orders_read():
    site = build()
    work = site.stations["WORK"]
    assert (work.id, work.dock, work.queue, work.server, work.arms, work.action) == (
        "WORK", "W", ("W_Q",), "workcell", ("arm_left", "arm_right"), "fill")
    assert site.parking == ("P-1", "P-2")
    assert site.docks == {"W", "O"}


# ---- 길 가운데 선이 몸 반경(0.085 m) 안으로 지나는데 구역 목록에 없는 구역(경고만) ----
def _sides(site):
    return sorted((w.split()[3], w.split()[5], w.split()[10].rstrip(","))
                  for w in site.side_warnings)


def test_d2_warns_of_the_eight_paths_beside_a_dock_they_do_not_list():
    site = load_fleet_map("d2")
    assert _sides(site) == sorted([
        ("N_W", "X_W", "WORK_DOCK"), ("N_E", "X_E", "OUT_DOCK"),
        ("X_W", "X_E", "WORK_DOCK"), ("X_W", "X_E", "OUT_DOCK"),
        ("X_E", "X_W", "WORK_DOCK"), ("X_E", "X_W", "OUT_DOCK"),
        ("X_W", "N_W", "WORK_DOCK"), ("X_E", "N_E", "OUT_DOCK")])
    assert all("0.050 m" in w for w in site.side_warnings), site.side_warnings
    assert len(site.warnings) == 4, "kept apart from the shelf-end warnings"


def test_v7_warns_of_four_paths_beside_a_zone_they_do_not_list():
    site = load_fleet_map("v7")
    # 도크 앞 자리로 가는 두 길(S7-2)은 옆 길(out_in, express)과 같은 경고를 받는다
    assert _sides(site) == [("O_IN", "O", "EXPRESS"), ("O_IN", "O_F", "EXPRESS"),
                            ("O_X", "O_F", "HALL"), ("W_X", "O_X", "HALL")]
    assert site.warnings == ()
