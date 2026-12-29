"""시작 자리 확인(G11). ROS 없이 지도에 광선을 쏘아 만든 가짜 스캔으로 점수와 복구를 본다."""
import math

import pytest
from conftest import REPO
from loc_scan_sim import ANGLE_INC, ANGLE_MIN, MOUNT, RANGE_MAX, RANGE_MIN, RayMap, cast
from pode_fsm.loc_trust import (
    REINIT,
    START_RECOVERED,
    START_SUSPECT,
    SUSPECT,
    TRUSTED,
    InitialPose,
    Log,
    StartCheck,
    TrustParams,
    WallMap,
    beams_from_scan,
    busy_slots,
    laser_pose,
    parse_slots,
    pick_slot,
    read_map_yaml,
    score,
)

# 시뮬 v7 1 cm 지도. 팀 저장소에는 시뮬 도구가 없어 실물 키트 사본(같은 pgm, 주석만 다름)을 읽는다
V7 = REPO / "sim" / "fleet_gz_sim" / "maps" / "arena_v7_fine.yaml"
if not V7.exists():
    V7 = REPO / "tools" / "real_pode" / "maps" / "arena_v7_fine.yaml"
REAL = REPO / "tools" / "real_pode" / "maps" / "arena_real_slam.yaml"
SLOTS_TEXT = "P-1:0.12,0.10,90;P-2:0.38,0.10,90;P-3:0.64,0.10,90"
P = TrustParams()
SLOTS = parse_slots(SLOTS_TEXT)
AT = {s.name: (s.x, s.y, s.yaw) for s in SLOTS}


@pytest.fixture(scope="module", params=[V7, REAL], ids=["gazebo_v7", "real_slam"])
def arena(request):
    grid = read_map_yaml(request.param)
    return RayMap(grid), WallMap.from_occupancy(grid["width"], grid["height"],
                                                grid["resolution"], grid["origin_x"],
                                                grid["origin_y"], grid["data"])


def turned(pose, deg):
    return (pose[0], pose[1], pose[2] + math.radians(deg))


def beams_at(rays, truth, peers=(), seed=0):
    ranges = cast(rays, truth, peers, noise=0.02, seed=seed)
    return beams_from_scan(ranges, ANGLE_MIN, ANGLE_INC, RANGE_MIN, RANGE_MAX, P)


def score_at(walls, believed, beams, peers=()):
    return score(walls, laser_pose(believed, MOUNT), beams, P, peers)


def others(name):
    return [AT[n][:2] for n in AT if n != name]


# ---- 입력 읽기 ----
def test_slots_parse_in_degrees():
    assert [s.name for s in SLOTS] == ["P-1", "P-2", "P-3"]
    assert SLOTS[1].x == pytest.approx(0.38) and SLOTS[1].yaw == pytest.approx(math.pi / 2)


def test_cast_hits_the_west_wall_from_p1():
    walls = WallMap.from_yaml(V7)
    # v7 서쪽 벽 안쪽 면은 x 0.01 근처: P-1(0.12)에서 서쪽으로 약 0.1 m
    assert walls.cast(0.12, 0.40, math.pi, 1.5) == pytest.approx(0.11, abs=0.03)
    assert walls.cast(0.12, 0.40, math.pi, 0.05) == math.inf


def test_no_return_beams_are_dropped():
    beams = beams_from_scan([math.inf, math.nan, 12.0, 0.01, 0.5], 0.0, 0.1, 0.05, 12.0, P)
    assert beams == [(0.5, pytest.approx(0.4))]


# ---- 판정: 맞는 자리는 통과, 틀린 자리와 방향은 막는다 ----
@pytest.mark.parametrize("slot", ["P-1", "P-2", "P-3"])
@pytest.mark.parametrize("crowd", [False, True], ids=["alone", "neighbours"])
def test_the_right_slot_passes(arena, slot, crowd):
    rays, walls = arena
    peers = others(slot) if crowd else []
    sc, used = score_at(walls, AT[slot], beams_at(rays, AT[slot], peers), peers)
    assert used >= P.min_beams
    assert sc >= P.threshold


def test_a_hand_placed_robot_still_passes(arena):
    """손으로 놓은 오차(2 cm, 3도)로는 경보가 나지 않는다."""
    rays, walls = arena
    x, y, yaw = AT["P-2"]
    for k, (dx, dy, deg) in enumerate([(0.02, 0.02, 3), (-0.02, 0.0, -3), (0.0, -0.02, 2)]):
        beams = beams_at(rays, (x + dx, y + dy, yaw + math.radians(deg)), others("P-2"), seed=k)
        assert score_at(walls, AT["P-2"], beams, others("P-2"))[0] >= P.threshold


@pytest.mark.parametrize("truth,believed", [("P-2", "P-1"), ("P-1", "P-2"), ("P-3", "P-2")])
def test_a_swapped_slot_26_cm_away_fails(arena, truth, believed):
    rays, walls = arena
    beams = beams_at(rays, AT[truth])
    assert score_at(walls, AT[believed], beams)[0] < P.threshold


@pytest.mark.parametrize("deg", [10, -10, 20, -20, 30, -30])
@pytest.mark.parametrize("slot", ["P-1", "P-2", "P-3"])
def test_a_wrong_heading_fails(arena, slot, deg):
    rays, walls = arena
    beams = beams_at(rays, AT[slot], others(slot))
    assert score_at(walls, turned(AT[slot], deg), beams, others(slot))[0] < P.threshold


# ---- 복구: 맞는 자리로만, 모르면 멈춘다 ----
@pytest.mark.parametrize("truth", ["P-1", "P-2"])
def test_recovery_finds_the_swapped_slot(arena, truth):
    rays, walls = arena
    pick = pick_slot(walls, beams_at(rays, AT[truth]), SLOTS, MOUNT, [], set(), P)
    assert pick.slot == truth, pick.reason
    assert math.dist(pick.pose[:2], AT[truth][:2]) <= 0.045
    assert abs(math.remainder(pick.pose[2] - AT[truth][2], math.tau)) <= math.radians(5.1)


@pytest.mark.parametrize("deg", [-30, 20])
def test_recovery_finds_the_heading(arena, deg):
    rays, walls = arena
    truth = turned(AT["P-3"], deg)
    beams = beams_at(rays, truth, others("P-3"))
    pick = pick_slot(walls, beams, SLOTS, MOUNT, others("P-3"), set(), P)
    assert pick.slot == "P-3", pick.reason
    assert abs(math.remainder(pick.pose[2] - truth[2], math.tau)) <= math.radians(5.1)


def test_a_busy_true_slot_is_never_replaced_by_a_wrong_one(arena):
    """관제가 P-2에 다른 로봇이 있다고 알면 P-2는 후보가 아니다: 남은 자리가 틀리면 멈춘다."""
    rays, walls = arena
    peer_at_p2 = [AT["P-2"][:2]]
    beams = beams_at(rays, AT["P-2"])
    busy = busy_slots(SLOTS, peer_at_p2, P.slot_busy_m)
    assert busy == {"P-2"}
    pick = pick_slot(walls, beams, SLOTS, MOUNT, [], busy, P)
    assert pick.slot == "" and "P-2 is taken" in pick.reason


def test_a_busy_neighbour_does_not_stop_recovery(arena):
    rays, walls = arena
    peers = [AT["P-1"][:2]]
    beams = beams_at(rays, AT["P-2"], peers)
    busy = busy_slots(SLOTS, peers, P.slot_busy_m)
    pick = pick_slot(walls, beams, SLOTS, MOUNT, peers, busy, P)
    assert pick.slot == "P-2", pick.reason


def corridor():
    """폭 0.4 m, 길이 4 m 복도. 끝 벽에서 1.5 m 넘게 떨어진 두 자리는 스캔이 같다."""
    res, w, h = 0.01, 420, 60
    data = [0] * (w * h)
    for i in range(w):
        for j in range(h):
            if j < 5 or j >= h - 5 or i < 5 or i >= w - 5:
                data[j * w + i] = 100
    grid = {"width": w, "height": h, "resolution": res, "origin_x": 0.0, "origin_y": 0.0,
            "data": data}
    return RayMap(grid), WallMap.from_occupancy(w, h, res, 0.0, 0.0, data)


def test_a_symmetric_place_is_ambiguous_and_never_recovers():
    rays, walls = corridor()
    slots = parse_slots("A:2.00,0.30,0;B:2.26,0.30,0")
    beams = beams_at(rays, (2.0, 0.3, 0.0))
    assert score_at(walls, (2.26, 0.3, 0.0), beams)[0] >= P.threshold  # 점수로는 못 가른다
    pick = pick_slot(walls, beams, slots, MOUNT, [], set(), P)
    assert pick.slot == "" and pick.reason.startswith("ambiguous"), pick.reason


def test_a_busy_slot_still_counts_as_the_runner_up():
    """다른 로봇이 있다고 잘못 알려진 진짜 자리를 비교에서 빼면 같은 스캔의 틀린 자리가 뽑힌다."""
    rays, walls = corridor()
    slots = parse_slots("A:2.00,0.30,0;B:2.26,0.30,0")
    beams = beams_at(rays, (2.0, 0.3, 0.0))
    pick = pick_slot(walls, beams, slots, MOUNT, [], {"A"}, P)
    assert pick.slot == "", pick.reason


# ---- 시작 확인 상태 기계 ----
def step_all(check, t, base, beams, walls, peers=()):
    return check.step(t, base, beams, walls, MOUNT, peers)


@pytest.fixture(scope="module")
def v7():
    grid = read_map_yaml(V7)
    return RayMap(grid), WallMap.from_occupancy(grid["width"], grid["height"],
                                                grid["resolution"], grid["origin_x"],
                                                grid["origin_y"], grid["data"])


def test_check_holds_until_inputs_settle_then_trusts(v7):
    rays, walls = v7
    check = StartCheck(P, SLOTS)
    beams = beams_at(rays, AT["P-1"])
    assert check.hold
    assert step_all(check, 0.0, None, beams, walls) == [] and check.hold
    assert step_all(check, 1.0, AT["P-1"], beams, walls) == [] and check.hold
    assert step_all(check, 2.5, AT["P-1"], beams, walls) == [] and check.hold
    out = step_all(check, 3.0, AT["P-1"], beams, walls)
    assert check.phase == TRUSTED and not check.hold and check.note == ""
    assert isinstance(out[0], Log) and "start pose trusted" in out[0].text
    assert step_all(check, 10.0, AT["P-2"], beams, walls) == [] and not check.hold


def test_check_recovers_a_swap_and_reports_it(v7):
    rays, walls = v7
    check = StartCheck(P, SLOTS)
    beams = beams_at(rays, AT["P-2"])
    step_all(check, 0.0, AT["P-1"], beams, walls)
    out = step_all(check, 2.0, AT["P-1"], beams, walls)
    assert check.hold and check.note.startswith(START_SUSPECT)
    reinit = [o for o in out if isinstance(o, InitialPose)]
    assert len(reinit) == 1 and reinit[0].slot == "P-2" and check.phase == REINIT
    # AMCL이 새 자세를 받았다: 기다린 뒤 다시 재면 통과
    fixed = (reinit[0].x, reinit[0].y, reinit[0].yaw)
    assert step_all(check, 3.0, fixed, beams, walls) == []
    out = step_all(check, 4.1, fixed, beams, walls)
    assert not check.hold
    assert any(isinstance(o, Log) and START_RECOVERED in o.text for o in out)


def test_the_settle_wait_counts_from_when_the_pose_was_sent(v7):
    """후보 고르기나 발행이 늦어도 다시 놓은 뒤 settle_s를 기다린 다음에만 판정한다."""
    rays, walls = v7
    check = StartCheck(P, SLOTS)
    beams = beams_at(rays, AT["P-2"])
    step_all(check, 0.0, AT["P-1"], beams, walls)
    out = step_all(check, 2.0, AT["P-1"], beams, walls)
    [sent] = [o for o in out if isinstance(o, InitialPose)]
    check.reinit_sent(5.0)
    fixed = (sent.x, sent.y, sent.yaw)
    assert step_all(check, 6.5, fixed, beams, walls) == [] and check.phase == REINIT
    step_all(check, 7.1, fixed, beams, walls)
    assert not check.hold


def test_check_with_recovery_off_only_reports(v7):
    rays, walls = v7
    check = StartCheck(P, SLOTS, recover=False)
    beams = beams_at(rays, AT["P-2"])
    step_all(check, 0.0, AT["P-1"], beams, walls)
    out = step_all(check, 2.0, AT["P-1"], beams, walls)
    assert check.hold and check.phase == SUSPECT
    assert not [o for o in out if isinstance(o, InitialPose)]


def test_check_stays_stopped_when_ambiguous_and_frees_on_operator_fix():
    rays, walls = corridor()
    slots = parse_slots("A:2.00,0.30,0;B:2.26,0.30,0")
    check = StartCheck(P, slots)
    beams = beams_at(rays, (2.0, 0.3, 0.0))
    wrong = (2.0, 0.3, math.radians(25))
    step_all(check, 0.0, wrong, beams, walls)
    out = step_all(check, 2.0, wrong, beams, walls)
    assert check.hold and not [o for o in out if isinstance(o, InitialPose)]
    assert any(isinstance(o, Log) and "recovery refused: ambiguous" in o.text for o in out)
    note = check.note
    # 의심 중에는 글을 바꾸지 않는다(관제가 사건을 한 번만 낸다)
    assert step_all(check, 2.5, wrong, beams, walls) == []
    step_all(check, 3.1, wrong, beams, walls)
    assert check.note == note and check.hold
    # 운영자가 rviz로 자세를 고쳤다
    step_all(check, 4.2, (2.0, 0.3, 0.0), beams, walls)
    assert not check.hold


def test_check_gives_up_after_the_recovery_limit(v7):
    rays, walls = v7
    check = StartCheck(P, SLOTS)
    beams = beams_at(rays, AT["P-2"])
    step_all(check, 0.0, AT["P-1"], beams, walls)
    sent = [o for o in step_all(check, 2.0, AT["P-1"], beams, walls) if isinstance(o, InitialPose)]
    assert len(sent) == 1
    # AMCL이 새 자세를 받지 않았다고 치고 계속 틀린 자세를 준다
    later = []
    for t in (4.1, 5.2, 6.3, 7.4):
        later += step_all(check, t, AT["P-1"], beams, walls)
    assert not [o for o in later if isinstance(o, InitialPose)]
    assert check.hold and check.recoveries == 1
