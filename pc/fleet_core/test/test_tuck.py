"""좁은 통로에서 한쪽으로 붙어 설 자리 계산(통로 교차)."""
import math

import pytest
from fleet_core import tuck
from fleet_core.fleet_map import load_fleet_map

SITE = load_fleet_map("v7")
BOX = SITE.bounds()
SOLIDS = tuple(dict.fromkeys(tuple(r) for r in (*SITE.shelves, *SITE.sim_shelves)))
SHELF_A, S_WEST, S_EAST = SITE.shelves[:3]
SOUTH = (0.0, S_WEST[1])  # 남쪽 통로: 벽과 진열대 남쪽 면
MIDDLE = (S_WEST[3], SHELF_A[1])  # 가운데 통로: 남쪽 진열대 북쪽 면과 진열대 A 남쪽 면
LINE_Y = 0.2375  # 남쪽 통로 위쪽 청소 줄
CLEAR = 0.05  # 붙어 서는 틈(clean_tuck_clear_m). 0.03이면 설 자리에서 돌 때 면과 1.5 mm라 tuck.plan이 버린다
TUCK_Y = SOUTH[1] - CLEAR - tuck.BODY_HALF_M  # 진열대 면에서 몸 옆면을 5 cm 띄운 자리
MID_TUCK_Y = MIDDLE[1] - CLEAR - tuck.BODY_HALF_M
# 11-25 Gazebo 측정 때의 진열대 면(지도를 줄자 값으로 바꾸기 전)
OLD_SOUTH, OLD_MIDDLE = (0.0, 0.3475), (0.3875, 0.735)


def _flat(points) -> list:
    return [v for q in points for v in q]


def _plan(here, yaw, axis=0, **over):
    kw = {"clear": CLEAR, "radius": 0.083, "rows": 3, **over}
    return tuck.plan(SOLIDS, BOX, here, yaw, axis, **kw)


# ---- 지나갈 줄 수 ----
@pytest.mark.parametrize("faces, centre, rows", [
    (OLD_SOUTH, 0.2615, 3),   # 진열대 쪽에 붙음: Gazebo에서 지나갔다
    (OLD_SOUTH, 0.086, 2),    # 벽 쪽에 붙음: Gazebo에서 충돌 판정으로 섰다
    (SOUTH, TUCK_Y, 3),       # 지금 지도에서 붙어 서는 자리(틈 0.03이면 4)
])
def test_the_rows_left_beside_a_body_in_the_south_aisle(faces, centre, rows):
    half = tuck.MARK_HALF_M
    assert tuck.pass_rows(*faces, centre - half, centre + half) == rows


@pytest.mark.parametrize("faces, centre, rows", [(OLD_MIDDLE, 0.649, 2), (MIDDLE, MID_TUCK_Y, 1)])  # 틈 0.03이면 지금 지도도 2
def test_the_upper_side_of_the_middle_aisle_leaves_too_few_rows(faces, centre, rows):
    half = tuck.MARK_HALF_M
    assert tuck.pass_rows(*faces, centre - half, centre + half) == rows


@pytest.mark.parametrize("faces, mid", [(OLD_SOUTH, 0.174), (SOUTH, sum(SOUTH) / 2)])
def test_a_body_in_the_middle_of_the_aisle_leaves_no_row(faces, mid):
    assert tuck.pass_rows(*faces, mid - 0.075, mid + 0.075) == 0


def test_an_empty_aisle_has_rows_from_three_cells_off_each_face():
    """벽(칸 경계 위)에서는 셋째 칸부터, 진열대 면(칸 안)에서는 그 칸에서 셋째 칸부터다: 0.0625~0.2625."""
    assert tuck.pass_rows(*OLD_SOUTH, 1.0, 1.0) == 9
    assert tuck.pass_rows(*SOUTH, 1.0, 1.0) == 10  # 지금 지도: 0.0625~0.2875


# ---- 통로의 양쪽 면 ----
@pytest.mark.parametrize("p, faces", [
    ((1.40, 0.20), SOUTH), ((0.85, 0.10), SOUTH), ((0.85, 0.55), MIDDLE),
    ((1.12, 0.20), (0.0, SHELF_A[1])),  # 진열대 틈 아래: 위쪽 면은 진열대 A
    ((0.30, 0.50), (0.0, 0.98)),
])
def test_the_faces_across_an_aisle_along_x(p, faces):
    assert tuck.faces(SOLIDS, BOX, p, 0) == pytest.approx(faces)


def test_the_faces_across_a_way_along_y():
    """남쪽 진열대 사이 틈을 y 방향으로 지나는 길."""
    mid = (S_WEST[2] + S_EAST[0]) / 2, (S_WEST[1] + S_WEST[3]) / 2
    assert tuck.faces(SOLIDS, BOX, mid, 1) == pytest.approx((S_WEST[2], S_EAST[0]))


# ---- 붙어 설 자리와 가는 길 ----
def test_the_south_aisle_tucks_to_the_shelf_side():
    """좌표가 큰 쪽 면: 운반 로봇의 길은 반 칸 원점 쪽에 그려져 청소 로봇에서 멀어진다."""
    t = _plan((1.30, LINE_Y), 0.0)
    assert t.rows == 3 and t.yaw == pytest.approx(0.0)
    assert _flat(t.path) == pytest.approx(_flat([(1.30, LINE_Y), (1.38, TUCK_Y), (1.43, TUCK_Y)]))
    assert t.spot == pytest.approx((1.43, TUCK_Y))
    assert t.back == pytest.approx((1.51, LINE_Y))


def test_the_far_row_still_goes_to_the_shelf_side_with_a_longer_lead():
    t = _plan((1.30, 0.1375), 0.0)
    lead = 1.5 * (TUCK_Y - 0.1375)
    assert t.path[1] == pytest.approx((1.30 + lead, TUCK_Y))
    assert t.spot == pytest.approx((1.30 + lead + 0.05, TUCK_Y))


def test_a_cleaner_heading_west_tucks_westward():
    t = _plan((1.50, LINE_Y), math.pi)
    assert t.yaw == pytest.approx(math.pi)
    assert _flat(t.path) == pytest.approx(_flat([(1.50, LINE_Y), (1.42, TUCK_Y), (1.37, TUCK_Y)]))


def test_the_middle_aisle_has_no_tuck_unless_one_row_is_enough():
    assert _plan((1.27, 0.5375), 0.0) is None
    assert _plan((1.27, 0.5375), 0.0, rows=2) is None
    assert _plan((1.27, 0.6375), 0.0, rows=2) is None
    assert _plan((1.27, 0.5375), 0.0, rows=1).spot[1] == pytest.approx(MID_TUCK_Y)
    assert _plan((1.27, 0.6375), 0.0, rows=1).spot[1] == pytest.approx(MID_TUCK_Y)


def test_the_body_stays_clear_of_both_faces_all_the_way():
    t = _plan((1.30, LINE_Y), 0.0)
    for (ax, ay), (bx, by) in zip(t.path, t.path[1:], strict=False):
        for k in range(11):
            q = (ax + (bx - ax) * k / 10, ay + (by - ay) * k / 10)
            assert 0.083 - 1e-9 <= q[1] <= SOUTH[1] - 0.083 + 1e-9


def test_no_tuck_in_a_wide_place():
    assert _plan((0.30, 0.50), 0.0) is None


@pytest.mark.parametrize("x", [0.93, 1.12, 1.20, 1.60])
def test_the_gap_between_the_shelves_is_the_same_aisle(x):
    """진열대 틈 아래와 진열대 끝 가까이도 진열대 줄에 맞춰 붙는다."""
    t = _plan((x, LINE_Y), 0.0)
    assert t is not None and t.spot[1] == pytest.approx(TUCK_Y) and t.rows == 3


def test_no_tuck_when_something_stands_on_the_way_to_the_spot():
    box = (1.36, 0.27, 1.42, SOUTH[1])
    assert tuck.plan((*SOLIDS, box), BOX, (1.30, LINE_Y), 0.0, 0, clear=CLEAR, radius=0.083,
                     rows=3) is None



def test_a_gap_of_three_centimetres_leaves_no_room_to_turn():
    """틈 0.03: 설 자리에서 돌 때 뒤 모서리(0.0845)가 진열대 면에서 1.5 mm라 TURN_CLEAR_M에 못 미쳐 붙지 않는다."""
    assert _plan((1.30, LINE_Y), 0.0, clear=0.03) is None
    spot = (1.43, SOUTH[1] - 0.03 - tuck.BODY_HALF_M)
    assert tuck.turn_gap(SOLIDS, BOX, spot) == pytest.approx(0.0015, abs=1e-4)


def test_no_tuck_when_too_few_rows_are_left():
    assert _plan((1.30, LINE_Y), 0.0, rows=4) is None  # 남는 칸 3의 바로 위


def test_a_spot_already_on_the_tuck_line_only_goes_straight_on():
    t = _plan((1.30, TUCK_Y), 0.0)
    assert _flat(t.path) == pytest.approx(_flat([(1.30, TUCK_Y), (1.35, TUCK_Y)]))
    assert t.back == pytest.approx((1.35, TUCK_Y))


NOW_GRID_M, NOW_INSCRIBED_M = 0.01, 0.056 + 0.01  # 지금 Nav2: 1 cm 지도(a1), 발자국 0.056 + padding 0.01


def test_the_grid_values_match_the_old_nav2_map_and_the_now_map_shares_its_origin():
    """본뜬 값은 옛 지도 갈래 a(0.025 m, 원점 -0.15)와 발자국 0.06 + padding 0.01이다.
    지금 Nav2는 1 cm 지도 a1(같은 원점)과 발자국 0.056 + padding 0.01을 쓴다."""
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    arena = yaml.safe_load((root / "tools/real_pode/maps/arena_v7_a.yaml").read_text())
    assert arena["resolution"] == tuck.NAV_GRID_M and arena["origin"][:2] == [tuck.NAV_ORIGIN_M] * 2
    assert tuck.NAV_INSCRIBED_M == pytest.approx(0.06 + 0.01)
    for maps in ("sim/fleet_gz_sim/maps", "tools/real_pode/maps"):
        now = yaml.safe_load((root / maps / "arena_v7_a1.yaml").read_text())
        assert now["resolution"] == NOW_GRID_M and now["origin"][:2] == [tuck.NAV_ORIGIN_M] * 2
    nav = (root / "pode/pode_nav_config/params/nav2_params.yaml").read_text(encoding="utf-8")
    assert 'footprint: "[[0.056, 0.056], [0.056, -0.056], [-0.056, -0.056], [-0.056, 0.056]]"' in nav
    assert "footprint_padding: 0.01" in nav
    body = (root / "pode/pode_peer_obstacles/pode_peer_obstacles/body.py").read_text()
    assert f"RADIUS_M = {tuck.MARK_HALF_M}" in body
    assert "[0.029, 0.056]" in nav and tuck.BODY_HALF_M == 0.056


def test_two_or_more_model_rows_leave_a_passable_row_on_the_now_costmap():
    """본뜬 값이 칸을 2칸 이상 세는 곳은 지금 costmap(1 cm, inscribed 0.066)에도 지날 칸이 있다.
    (1칸만 셀 때는 지금 costmap에서 막히는 곳이 있다. 붙어 서기 기본 clean_tuck_rows는 3)"""
    found = 0
    for i in range(50):  # 두 격자의 공배수 0.05 m 안에서 면 자리를 1 mm씩 옮긴다
        lo = 0.30 + i * 0.001
        for w in range(40):
            hi = lo + 0.15 + w * 0.005
            for b in range(0, 60):
                body_lo = lo + b * 0.005
                body_hi = body_lo + 2 * tuck.MARK_HALF_M
                if body_hi > hi:
                    break
                if tuck.pass_rows(lo, hi, body_lo, body_hi) < 2:
                    continue
                found += 1
                assert tuck.pass_rows(lo, hi, body_lo, body_hi, grid=NOW_GRID_M, inscribed=NOW_INSCRIBED_M) >= 1, \
                    (lo, hi, body_lo)
    assert found > 1000


def test_the_lane_shut_reach_is_not_shorter_than_on_the_now_costmap():
    """띠가 계획을 막는다고 보는 거리(몸 반폭 + 칸 + inscribed)는 지금 costmap보다 짧지 않다."""
    assert tuck.NAV_GRID_M + tuck.NAV_INSCRIBED_M >= NOW_GRID_M + NOW_INSCRIBED_M


# ---- 선 몸에서 운반 로봇 쪽으로 찍히는 띠 ----
SPOT = (1.40, 0.2615)


def test_the_lane_runs_from_the_body_toward_the_viewer_and_stops_short_of_it():
    def ends(yaw, viewer):
        (ax, ay), (bx, by) = tuck.lane(SPOT, yaw, viewer, 0.30)
        return [ax, ay, bx, by]

    assert ends(0.0, (0.64, 0.24)) == pytest.approx([1.024, 0.2615, 1.324, 0.2615])
    assert ends(0.0, (1.86, 0.15)) == pytest.approx([1.44, 0.2615, 1.66, 0.2615])
    assert ends(0.0, (1.05, 0.12)) == pytest.approx([1.25, 0.2615, 1.324, 0.2615])
    assert ends(math.pi, (0.64, 0.24)) == pytest.approx([1.36, 0.2615, 1.06, 0.2615])


@pytest.mark.parametrize("viewer, length", [((1.40, 0.11), 0.30), ((1.15, 0.12), 0.30),
                                            ((0.64, 0.60), 0.30), ((0.64, 0.24), 0.0)])
def test_no_lane_beside_the_body_near_it_far_to_the_side_or_with_no_length(viewer, length):
    assert tuck.lane(SPOT, 0.0, viewer, length) is None


def test_the_lane_shuts_the_node_under_the_shelf_gap_but_not_the_far_end():
    """남쪽 통로 진열대 쪽(x 1.40)에 서면 서쪽에서 오는 로봇에게 틈 아래 지점 GAP_S가 띠에 덮인다."""
    viewer = (0.64, 0.24)
    assert tuck.lane_shuts(SPOT, 0.0, viewer, 0.30, (1.12, 0.22))
    assert not tuck.lane_shuts(SPOT, 0.0, viewer, 0.30, (1.66, 0.15))  # Q2는 몸 건너편
    assert not tuck.lane_shuts(SPOT, 0.0, viewer, 0.30, (1.12, 0.05))  # 옆으로 멀다
    assert not tuck.lane_shuts(SPOT, 0.0, viewer, 0.0, (1.12, 0.22))


def test_the_lane_values_match_the_node_that_marks_it():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    body = (root / "pode/pode_peer_obstacles/pode_peer_obstacles/body.py").read_text()
    assert f"LANE_KEEP_M = {tuck.LANE_KEEP_M:.2f}" in body
    assert f"LANE_SIDE_M = {tuck.LANE_SIDE_M:.2f}" in body
    assert "FOOTPRINT = ((0.040, 0.021)" in body and "(-0.076, 0.037)" in body
    assert (tuck.BODY_FRONT_M, tuck.BODY_REAR_M) == (0.040, -0.076)


def test_the_turn_gap_sees_a_thin_bar_crossing_the_body(monkeypatch):
    """막대가 몸 가운데를 가로질러 어느 꼭짓점도 상대 안에 들지 않아도 겹침(0)이다.
    0도 하나만 본다: 한 바퀴를 다 돌면 다른 각도에서 꼭짓점이 막대 안에 들어 변 교차 판정 없이도 0이 된다."""
    monkeypatch.setattr(tuck, "TURN_STEP_DEG", 360)
    bar = (0.90, 0.495, 1.10, 0.505)  # 폭 1 cm, 몸(0.116 x 0.112)을 양쪽 밖까지 가로지름
    assert tuck.turn_gap((bar,), (0.0, 0.0, 2.0, 1.0), (1.0, 0.5)) == 0.0
