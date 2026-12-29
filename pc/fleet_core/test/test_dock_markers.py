"""도킹 마커 표(dock_markers, S7-2 · 3 · 4): 마커 자리와 거리로 도크 자리와 앞 자리를 계산하고 잘못된 표는 거절한다."""
import copy
import math

import pytest
import yaml
from fleet_core.fleet_map import FleetMap, FleetMapError, load_fleet_map
from fleet_core.fleet_map.markers import FRONT, PARK, SIDE, _Dist, _end_pose

V7 = load_fleet_map("v7")
RAW = yaml.safe_load(V7.source_text)
# 도킹 노드 기본값(aruco_parking_integrated): 측면은 카메라~벽 0.06, 옆으로 0.03, 주차는 카메라~마커 0.15에서 0.08 후진
# 정면 주차(ID 3)는 카메라~마커 0.18에서 끝난다(target_forward_front_m)
DIST = _Dist(camera_m=0.033, wall_m=0.06, step_m=0.03, approach_m=0.10, park_camera_m=0.15,
             reverse_m=0.08, front_camera_m=0.18)


def with_markers(change):
    data = copy.deepcopy(RAW)
    change(data["dock_markers"])
    return data


def test_a_side_dock_ends_beside_the_marker_facing_along_the_wall():
    # 동쪽 벽 마커(안쪽 방향 서쪽): 벽에서 0.093, 마커보다 0.03 북쪽, 북쪽을 본다(마커는 오른쪽)
    x, y, yaw = _end_pose(DIST, SIDE, math.pi, 1.98, 0.465)
    assert (x, y) == pytest.approx((1.887, 0.495)) and math.degrees(yaw) == pytest.approx(90.0)
    # 북쪽 벽 마커(안쪽 방향 남쪽): 마커보다 0.03 서쪽, 서쪽을 본다
    x, y, yaw = _end_pose(DIST, SIDE, -math.pi / 2, 0.315, 0.98)
    assert (x, y) == pytest.approx((0.285, 0.887))
    assert math.degrees(math.remainder(yaw, math.tau)) == pytest.approx(-180.0)


def test_a_parking_dock_ends_straight_out_of_the_marker_facing_away():
    x, y, yaw = _end_pose(DIST, PARK, math.pi / 2, 0.12, 0.0)
    assert (x, y) == pytest.approx((0.12, 0.103)) and math.degrees(yaw) == pytest.approx(90.0)


def test_a_front_dock_ends_straight_out_of_the_marker_facing_it():
    # 서쪽 벽 마커(안쪽 방향 동쪽): 카메라~마커 0.18 + 카메라 0.033, 마커를 본다(서쪽)
    x, y, yaw = _end_pose(DIST, FRONT, 0.0, 0.0, 0.887)
    assert (x, y) == pytest.approx((0.213, 0.887))
    assert abs(math.remainder(yaw - math.pi, math.tau)) < 1e-9


def test_the_v7_docks_are_where_docking_ends():
    # 출고(O)는 북쪽 벽 마커 ID 1에 측면으로 붙어 서쪽을 보고 끝난다
    for name, pose, yaw in (("W", (1.887, 0.505), 90.0), ("O", (0.22, 0.887), 180.0),
                            ("P-1", (0.12, 0.103), 90.0), ("P-3", (0.64, 0.103), 90.0)):
        assert V7.node_pose(name) == pytest.approx(pose), name
        assert abs(math.remainder(math.radians(yaw) - V7.nodes[name].yaw, math.tau)) < 1e-9


def test_made_fronts_stand_at_front_m_and_face_the_marker():
    assert V7.node_pose("W_F") == pytest.approx((1.98 - 0.16, 0.475))
    assert V7.node_pose("O_F") == pytest.approx((0.30, 0.78))
    # O_F는 마커(x 0.25)보다 5 cm 동쪽에서 마커 중심을 본다: 북쪽에서 왼쪽으로 약 14도
    assert math.degrees(V7.fronts["O"].yaw) == pytest.approx(90 + math.degrees(math.atan2(0.05, 0.20)))
    assert V7.nodes["O_F"].yaw == pytest.approx(V7.fronts["O"].yaw)
    assert V7.nodes["W_F"].zone == "WORK_DOCK" and V7.nodes["O_F"].zone == "OUT_DOCK"


def test_moving_a_marker_moves_its_dock_and_front():
    def move(markers):
        markers["docks"]["W"]["at"] = 0.465
    site = FleetMap(with_markers(move))
    assert site.node_pose("W") == pytest.approx((1.887, 0.495))
    assert site.node_pose("W_F") == pytest.approx((1.82, 0.465))


def test_without_front_at_the_front_is_straight_out_of_the_marker():
    site = FleetMap(with_markers(lambda m: m["docks"]["O"].pop("front_at")))
    assert site.node_pose("O_F") == pytest.approx((0.25, 0.78))
    assert math.degrees(site.fronts["O"].yaw) == pytest.approx(90.0)


@pytest.mark.parametrize("change, match", [
    (lambda m: m["docks"]["W"].update(id=4), "id must be"),
    (lambda m: m["docks"]["O"].update(front_m=0.13), "closer than the docking start"),
    (lambda m: m["docks"]["O"].update(front_at="x"), "front_at must be"),
    (lambda m: m["docks"]["O"].update(front_at=True), "front_at must be"),
    (lambda m: m["docks"]["O"].update(front_at=0.40), "more than 30 deg"),
    # 마커 서쪽에 서면 도킹 노드가 오른쪽으로 돌아 지도의 끝 자세와 달라진다
    (lambda m: m["docks"]["O"].update(front_at=0.20), "wrong side"),
    (lambda m: m["docks"]["P-1"].update(front_at=0.12), "front_at needs front_m"),
    (lambda m: m["docks"]["W"].update(wall="up"), "wall must be"),
    (lambda m: m["docks"]["W"].update(kind="fork"), "kind must be"),
    (lambda m: m["docks"]["W"].update(at="x"), "at must be"),
    (lambda m: m["docks"]["W"].update(front=""), "front must name"),
    (lambda m: m["docks"]["W"].update(front_m=0.12), "closer than the docking start"),
    (lambda m: m["docks"]["P-1"].update(front="Q2"), "off the line"),
    (lambda m: m["docks"]["P-1"].update(front="NOPE"), "is not a node"),
    (lambda m: m["side"].update(wall_m=-0.1), "wall_m must be"),
    (lambda m: m.update(docks={}), "needs distances"),
    (lambda m: m["docks"].update(W=1), "needs id"),
    (lambda m: m["docks"].pop("P-2"), "P-2"),
])
def test_a_wrong_marker_table_is_refused(change, match):
    with pytest.raises(FleetMapError, match=match):
        FleetMap(with_markers(change))


def test_a_made_front_may_not_reuse_a_node_name():
    data = with_markers(lambda m: m["docks"]["W"].update(front="Q1"))
    with pytest.raises(FleetMapError, match="Q1"):
        FleetMap(data)




def test_an_id_3_dock_needs_the_front_distance():
    """front 거리는 ID 3 도크가 있을 때만 요구한다(front가 없는 예전 지도 재생은 test_world_clean_route_legs가 본다)."""
    with pytest.raises(FleetMapError, match="ID 3"):
        FleetMap(with_markers(lambda m: (m["docks"]["O"].update(id=3), m.pop("front"))))
