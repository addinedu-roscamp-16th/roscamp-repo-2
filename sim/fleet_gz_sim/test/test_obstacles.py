"""시뮬 장애물 일정: 읽기와 검사, 연결 위 점, 반복, 놓기·치우기 시각, gz 요청. ROS 없이 돈다."""
import math
from pathlib import Path

import pytest

pytest.importorskip("fleet_core")
from fleet_core.fleet_map import load_fleet_map  # noqa: E402
from fleet_gz_sim import obstacles  # noqa: E402

PKG = Path(__file__).resolve().parents[1]
SITE = load_fleet_map("d2")


def parse(**top):
    data = {"obstacles": [{"at_s": 10, "link": ["X_W", "X_E"], "duration_s": 20}]}
    data.update(top)
    return obstacles.parse_schedule(data, SITE)


def entry(**fields):
    one = {"at_s": 10, "link": ["X_W", "X_E"], "duration_s": 20}
    one.update(fields)
    return one


# ---- 읽기와 검사 ------------------------------------------------------------------------------

def test_parse_fills_defaults_and_sorts_by_time():
    schedule = obstacles.parse_schedule({"obstacles": [
        entry(at_s=50, link=["N_W", "N_E"]), entry(at_s=10, fraction=0.25)]}, SITE)
    assert schedule.repeat_every_s is None
    assert schedule.size_m == obstacles.DEFAULT_SIZE_M
    first, second = schedule.obstacles
    assert (first.at_s, first.edge, first.fraction) == (10.0, ("X_W", "X_E"), 0.25)
    assert (second.edge, second.fraction, second.duration_s) == (("N_W", "N_E"), 0.5, 20.0)


def test_parse_reads_repeat_and_size():
    schedule = parse(repeat_every_s=300, size_m=[0.1, 0.2, 0.3])
    assert schedule.repeat_every_s == 300.0
    assert schedule.size_m == (0.1, 0.2, 0.3)


def test_lateral_offset_moves_box_perpendicular_to_its_link():
    baseline = obstacles.parse_schedule({"obstacles": [entry()]}, SITE).obstacles[0]
    shifted = obstacles.parse_schedule({"obstacles": [entry(lateral_m=0.06)]}, SITE).obstacles[0]
    assert shifted.x - baseline.x == pytest.approx(-0.06 * math.sin(baseline.yaw))
    assert shifted.y - baseline.y == pytest.approx(0.06 * math.cos(baseline.yaw))


def test_an_edge_may_be_named_against_its_direction():
    """W->X_W는 Retreat 이음만이고 X_W->W는 work_in의 일부다. 어느 쪽이든 같은 바닥이다."""
    schedule = obstacles.parse_schedule({"obstacles": [entry(link=["X_W", "W"]),
                                                       entry(at_s=40, link=["N_W", "P-1"])]},
                                        SITE)
    assert [o.edge for o in schedule.obstacles] == [("X_W", "W"), ("N_W", "P-1")]


@pytest.mark.parametrize("data, words", [
    ({"obstacles": [entry()], "speed": 1}, "speed"),
    ({"obstacles": [entry(colour="red")]}, "colour"),
    ({}, "obstacles"),
    ({"obstacles": []}, "obstacles"),
    ({"obstacles": [{"link": ["X_W", "X_E"], "duration_s": 20}]}, "at_s"),
    ({"obstacles": [{"at_s": 1, "duration_s": 20}]}, "link"),
    ({"obstacles": [{"at_s": 1, "link": ["X_W", "X_E"]}]}, "duration_s"),
    ({"obstacles": [entry(link=["W", "X_E"])]}, "W->X_E"),
    ({"obstacles": [entry(link=["W", "nowhere"])]}, "nowhere"),
    ({"obstacles": [entry(link=["W"])]}, "link"),
    ({"obstacles": [entry(lane=["X_W", "X_E"])]}, "lane"),  # 옛 키
    ({"obstacles": [entry(fraction=0)]}, "fraction"),
    ({"obstacles": [entry(fraction=1.0)]}, "fraction"),
    ({"obstacles": [entry(fraction=1.5)]}, "fraction"),
    ({"obstacles": [entry(duration_s=0)]}, "duration_s"),
    ({"obstacles": [entry(duration_s=-5)]}, "duration_s"),
    ({"obstacles": [entry(at_s=-1)]}, "at_s"),
    ({"obstacles": [entry(at_s="soon")]}, "at_s"),
    ({"obstacles": [entry(at_s=True)]}, "at_s"),
    ({"obstacles": [entry()], "repeat_every_s": 0}, "repeat_every_s"),
    ({"obstacles": [entry(at_s=290, duration_s=20)], "repeat_every_s": 300}, "repeat_every_s"),
    ({"obstacles": [entry()], "size_m": [0.1, 0.1]}, "size_m"),
    ({"obstacles": [entry()], "size_m": [0.1, 0.1, 0]}, "size_m"),
    ({"obstacles": [entry(at_s=10, duration_s=20), entry(at_s=29, duration_s=5)]}, "overlap"),
    ({"obstacles": [entry(at_s=10, link=["P-1", "P-3"]), entry(at_s=20, link=["P-3", "P-1"])]},
     "overlap"),
    # YAML .nan과 .inf는 float이고 NaN과의 비교는 늘 거짓이라 걸러지지 않았다
    ({"obstacles": [entry(at_s=math.nan)]}, "at_s"),
    ({"obstacles": [entry(at_s=math.inf)]}, "at_s"),
    ({"obstacles": [entry(duration_s=math.inf)]}, "duration_s"),
    ({"obstacles": [entry(duration_s=math.nan)]}, "duration_s"),
    ({"obstacles": [entry(fraction=math.nan)]}, "fraction"),
    ({"obstacles": [entry(lateral_m=math.nan)]}, "lateral_m"),
    ({"obstacles": [entry()], "repeat_every_s": math.nan}, "repeat_every_s"),
    ({"obstacles": [entry()], "size_m": [0.1, 0.1, math.inf]}, "size_m"),
])
def test_bad_schedules_are_refused_with_the_reason(data, words):
    with pytest.raises(obstacles.ScheduleError, match=words):
        obstacles.parse_schedule(data, SITE)


def test_back_to_back_and_other_edges_do_not_overlap():
    schedule = obstacles.parse_schedule({"obstacles": [
        entry(at_s=10, duration_s=20), entry(at_s=30, duration_s=5),
        entry(at_s=12, link=["N_W", "N_E"])]}, SITE)
    assert len(schedule.obstacles) == 3


def test_non_mapping_file_is_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(obstacles.ScheduleError):
        obstacles.load_schedule(path, SITE)


# ---- 연결 위 점 ------------------------------------------------------------------------------

def test_edge_point_is_along_the_segment_with_the_edge_yaw():
    # X_W (0.35, 0.89) -> X_E (1.63, 0.89): 동쪽
    x, y, yaw = obstacles.edge_point(SITE, ("X_W", "X_E"), 0.25)
    assert (x, y) == pytest.approx((0.67, 0.89))
    assert yaw == pytest.approx(0.0)


def test_edge_point_follows_the_named_direction():
    x, y, yaw = obstacles.edge_point(SITE, ("X_E", "X_W"), 0.5)
    assert (x, y) == pytest.approx((0.99, 0.89))
    assert yaw == pytest.approx(math.pi)


def test_parsed_obstacle_carries_its_point():
    one = parse().obstacles[0]
    assert (one.x, one.y, one.yaw) == pytest.approx((0.99, 0.89, 0.0))
    assert one.label == "X_W->X_E"


# ---- 로봇과의 거리 ---------------------------------------------------------------------------

def test_clear_of_robots():
    point = (1.0, 1.0)
    assert obstacles.clear_of_robots(point, [(2.0, 2.0), (1.0, 1.4)], 0.35)
    assert not obstacles.clear_of_robots(point, [(2.0, 2.0), (1.0, 1.3)], 0.35)
    assert obstacles.clear_of_robots(point, [], 0.35)


def test_robot_without_a_position_counts_as_not_clear():
    assert not obstacles.clear_of_robots((1.0, 1.0), [(3.0, 3.0), None], 0.35)


# ---- 반복과 시각 -----------------------------------------------------------------------------

def two_entry_schedule(repeat=None):
    data = {"obstacles": [entry(at_s=10, duration_s=20),
                          entry(at_s=50, link=["N_W", "N_E"], duration_s=30)]}
    if repeat:
        data["repeat_every_s"] = repeat
    return obstacles.parse_schedule(data, SITE)


FAR = [(0.0, 0.0)]


def test_occurrences_repeat_shifted_by_the_period():
    got = obstacles.occurrences(two_entry_schedule(repeat=100))
    first = [next(got) for _ in range(5)]
    assert [(o.number, o.due_s) for o in first] == [
        (1, 10.0), (2, 50.0), (3, 110.0), (4, 150.0), (5, 210.0)]
    assert first[2].obstacle is first[0].obstacle
    assert first[2].name == "obstacle_3"


def test_occurrences_without_repeat_end():
    assert [o.due_s for o in obstacles.occurrences(two_entry_schedule())] == [10.0, 50.0]


PLACED, SKIPPED, UNKNOWN = "placed", "skipped", "unknown"  # obstacles.PLACED, ...


def names(occs):
    return [o.name for o in occs]


def test_spawn_outcome_names():
    assert (obstacles.PLACED, obstacles.SKIPPED, obstacles.UNKNOWN) == (PLACED, SKIPPED, UNKNOWN)


def test_planner_places_when_due_and_removes_after_the_duration():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    assert planner.step(9.9, FAR, 0.35) == obstacles.Step()
    step = planner.step(10.0, FAR, 0.35)
    assert names(step.spawn) == ["obstacle_1"]
    planner.spawned(step.spawn[0], 10.0, PLACED)
    assert planner.step(29.9, FAR, 0.35) == obstacles.Step()
    step = planner.step(30.0, FAR, 0.35)
    assert names(step.remove) == ["obstacle_1"]
    planner.removed(step.remove[0], 30.0, ok=True)
    assert planner.step(31.0, FAR, 0.35) == obstacles.Step()
    assert planner.in_gazebo() == []


def test_planner_waits_for_a_robot_to_move_away_and_counts_duration_from_placing():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    on_box = [(0.99, 0.89)]
    step = planner.step(10.0, on_box, 0.35)
    assert step.spawn == [] and names(step.waiting) == ["obstacle_1"]
    assert planner.step(15.0, on_box, 0.35).spawn == []
    [occ] = planner.step(16.0, FAR, 0.35).spawn
    planner.spawned(occ, 16.0, PLACED)
    assert planner.step(35.9, FAR, 0.35).remove == []
    assert names(planner.step(36.0, FAR, 0.35).remove) == ["obstacle_1"]


def test_hold_time_counts_from_the_actual_spawn_not_from_the_hand_off():
    """gz 호출은 차례로 돌아 놓기가 내준 지 몇 초 뒤에 끝날 수 있다."""
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    assert planner.step(29.0, FAR, 0.35).remove == []  # 호출이 아직 돌고 있어 치울 것 없음
    planner.spawned(occ, 14.0, PLACED)
    assert planner.step(33.9, FAR, 0.35).remove == []
    assert names(planner.step(34.0, FAR, 0.35).remove) == ["obstacle_1"]


def test_planner_gives_up_after_the_maximum_delay():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    on_box = [(0.99, 0.89)]
    planner.step(10.0, on_box, 0.35)
    assert planner.step(30.0, on_box, 0.35).give_up == []
    step = planner.step(30.1, on_box, 0.35)
    assert names(step.give_up) == ["obstacle_1"]
    assert planner.step(31.0, FAR, 0.35) == obstacles.Step()


def test_an_entry_past_the_maximum_delay_is_given_up_even_if_the_spot_is_free_now():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    planner.step(10.0, [(0.99, 0.89)], 0.35)  # 기다림
    step = planner.step(31.0, FAR, 0.35)  # 다음 확인이 늦게 오고 자리는 비었다
    assert step.spawn == [] and names(step.give_up) == ["obstacle_1"]


def test_a_spawn_skipped_at_the_last_check_waits_again_under_the_same_delay_limit():
    """작업 스레드는 gz 호출 직전에 로봇을 다시 본다(try_spawn)."""
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    planner.spawned(occ, 11.0, SKIPPED)
    assert planner.in_gazebo() == []
    on_box = [(0.99, 0.89)]
    assert names(planner.step(12.0, on_box, 0.35).waiting) == ["obstacle_1"]
    assert names(planner.step(13.0, FAR, 0.35).spawn) == ["obstacle_1"]
    planner2 = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner2.step(10.0, FAR, 0.35).spawn
    planner2.spawned(occ, 30.5, SKIPPED)
    assert names(planner2.step(30.5, FAR, 0.35).give_up) == ["obstacle_1"]


def test_a_spawn_without_a_clear_answer_is_removed_in_case_it_landed():
    """답을 잃어도 Gazebo가 상자를 만들지 않았다는 뜻은 아니다."""
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    planner.spawned(occ, 13.0, UNKNOWN)
    assert names(planner.in_gazebo()) == ["obstacle_1"]
    assert planner.placed() == []
    step = planner.step(13.2, FAR, 0.35)
    assert names(step.remove) == ["obstacle_1"]
    planner.removed(step.remove[0], 13.5, ok=True)
    assert planner.in_gazebo() == []


def test_a_failed_remove_is_tried_again_and_reported_once_it_runs_out_of_tries():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    planner.spawned(occ, 10.0, PLACED)
    t = 30.0
    for attempt in range(obstacles.MAX_REMOVE_TRIES):
        step = planner.step(t, FAR, 0.35)
        assert names(step.remove) == ["obstacle_1"], attempt
        planner.removed(step.remove[0], t, ok=False)
        assert names(planner.in_gazebo()) == ["obstacle_1"]
        if attempt < obstacles.MAX_REMOVE_TRIES - 1:
            assert planner.step(t + obstacles.REMOVE_RETRY_S - 0.1, FAR, 0.35).remove == []
        t += obstacles.REMOVE_RETRY_S
    step = planner.step(t, FAR, 0.35)
    assert step.remove == [] and names(step.lost) == ["obstacle_1"]
    assert planner.step(t + 5.0, FAR, 0.35) == obstacles.Step()  # obstacle_2 때가 되기 전
    assert names(planner.in_gazebo()) == ["obstacle_1"]  # 끝낼 때 정리가 여전히 시도한다


def test_planner_catches_up_several_due_at_once_and_repeats():
    planner = obstacles.Planner(two_entry_schedule(repeat=100), start_s=0.0, max_delay_s=20.0)
    step = planner.step(25.0, FAR, 0.35)
    assert names(step.spawn) == ["obstacle_1"]  # 10 s에 도래했고 지연 한도 안
    step = planner.step(55.0, FAR, 0.35)
    assert names(step.spawn) == ["obstacle_2"]
    assert names(planner.step(110.0, FAR, 0.35).spawn) == ["obstacle_3"]


def test_planner_skips_what_was_due_before_it_started():
    planner = obstacles.Planner(two_entry_schedule(repeat=100), start_s=120.0, max_delay_s=20.0)
    assert planner.step(120.0, FAR, 0.35).spawn == []
    assert names(planner.step(150.0, FAR, 0.35).spawn) == ["obstacle_4"]


def test_planner_lists_what_is_placed_and_what_may_be_in_gazebo():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    assert planner.placed() == [] and names(planner.in_gazebo()) == ["obstacle_1"]
    planner.spawned(occ, 10.5, PLACED)
    assert names(planner.placed()) == ["obstacle_1"]
    assert names(planner.in_gazebo()) == ["obstacle_1"]


# ---- 놓기 직전 마지막 확인과 오래된 위치 ----

def test_try_spawn_checks_the_robots_again_right_before_the_call():
    occ = obstacles.Occurrence(1, parse().obstacles[0], 10.0)
    calls = []
    far, near = [(0.0, 0.0)], [(0.99, 0.89)]
    assert obstacles.try_spawn(occ, lambda: near, 0.35, lambda: calls.append(1) or True) \
        == SKIPPED
    assert calls == []
    assert obstacles.try_spawn(occ, lambda: far, 0.35, lambda: True) == PLACED
    assert obstacles.try_spawn(occ, lambda: far, 0.35, lambda: False) == UNKNOWN


def test_a_stale_position_counts_as_unknown():
    truth = {"pode1": ((0.0, 0.0), 100.0), "pode2": ((3.0, 3.0), 98.0)}
    got = obstacles.fresh_positions(truth, ["pode1", "pode2", "pode3"], now=100.5,
                                    max_age_s=1.0)
    assert got == [(0.0, 0.0), None, None]
    assert not obstacles.clear_of_robots((1.0, 1.0), got, 0.35)


def test_a_non_finite_position_counts_as_unknown():
    truth = {"pode1": ((math.inf, 0.0), 100.0), "pode2": ((0.0, math.nan), 100.0)}
    assert obstacles.fresh_positions(truth, ["pode1", "pode2"], now=100.0,
                                     max_age_s=1.0) == [None, None]


def test_try_spawn_gives_a_late_entry_back_without_calling():
    """놓기가 작업 큐에서 max_delay_s를 넘기면 계획이 포기한다."""
    occ = obstacles.Occurrence(1, parse().obstacles[0], 10.0)
    calls = []
    got = obstacles.try_spawn(occ, lambda: [(0.0, 0.0)], 0.35, lambda: calls.append(1) or True,
                              too_late=lambda: True)
    assert got == SKIPPED and calls == []
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    [occ] = planner.step(10.0, FAR, 0.35).spawn
    planner.spawned(occ, 31.0, got)
    assert names(planner.step(31.0, FAR, 0.35).give_up) == ["obstacle_1"]


def test_planner_late_check_matches_try_spawn():
    planner = obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=20.0)
    occ = obstacles.Occurrence(1, parse().obstacles[0], 10.0)
    assert not planner.too_late(occ, 30.0)
    assert planner.too_late(occ, 30.1)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0])
def test_planner_refuses_a_bad_delay_limit(bad):
    with pytest.raises(ValueError, match="max_delay_s"):
        obstacles.Planner(two_entry_schedule(), start_s=0.0, max_delay_s=bad)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -0.1])
def test_bad_clearance_is_refused(bad):
    with pytest.raises(ValueError, match="clearance_m"):
        obstacles.check_clearance(bad)


# ---- gz service 요청 ------------------------------------------------------------------------

def test_spawn_argv_names_the_world_service_and_a_static_box():
    one = parse(size_m=[0.12, 0.12, 0.25]).obstacles[0]
    argv = obstacles.spawn_argv("arena", "obstacle_3", one, (0.12, 0.12, 0.25))
    assert argv[:3] == ["gz", "service", "-s"]
    assert argv[argv.index("-s") + 1] == "/world/arena/create"
    assert argv[argv.index("--reqtype") + 1] == "gz.msgs.EntityFactory"
    assert argv[argv.index("--reptype") + 1] == "gz.msgs.Boolean"
    assert int(argv[argv.index("--timeout") + 1]) == 3000
    req = argv[argv.index("--req") + 1]
    assert req.startswith('sdf: "') and '"' not in req[6:req.index('" pose')]
    assert "<model name='obstacle_3'>" in req and "<static>true</static>" in req
    assert "<collision" in req and "<visual" in req
    assert req.count("<size>0.12 0.12 0.25</size>") == 2
    assert "<pose>0 0 0.125 0 0 0</pose>" in req  # 상자 밑면이 바닥에 닿는다
    assert 'name: "obstacle_3"' in req
    assert "position: {x: 0.99 y: 0.89 z: 0}" in req
    qz, qw = math.sin(0.0), math.cos(0.0)
    assert f"orientation: {{x: 0 y: 0 z: {qz:.6g} w: {qw:.6g}}}" in req


def test_remove_argv_names_the_model():
    argv = obstacles.remove_argv("arena", "obstacle_3", timeout_ms=1000)
    assert argv == ["gz", "service", "-s", "/world/arena/remove",
                    "--reqtype", "gz.msgs.Entity", "--reptype", "gz.msgs.Boolean",
                    "--timeout", "1000", "--req", 'name: "obstacle_3" type: MODEL']


def test_reply_ok_reads_the_boolean_reply():
    assert obstacles.reply_ok("data: true\n\n")
    assert not obstacles.reply_ok("data: false\n")
    assert not obstacles.reply_ok("Service call timed out\n")


# ---- 기본 일정 -------------------------------------------------------------------------------

def test_the_d2_schedule_puts_one_box_in_the_yard_and_one_in_the_express():
    schedule = obstacles.load_schedule(PKG / "obstacles" / "d2_yard_express.yaml", SITE)
    assert schedule.repeat_every_s == 300.0
    zones = [SITE.zone_at(o.x, o.y) for o in schedule.obstacles]
    assert zones == ["HALL", "EXPRESS"]
    assert all(o.duration_s >= 60.0 for o in schedule.obstacles)  # 막힘으로 표시될 만큼 길다


# ---- RViz 표시 --------------------------------------------------------------------------------

def test_marker_specs_clear_everything_then_draw_a_box_and_label_per_placed_obstacle():
    one = parse(size_m=[0.12, 0.12, 0.25]).obstacles[0]
    placed = [obstacles.Occurrence(3, one, 10.0), obstacles.Occurrence(7, one, 20.0)]
    specs = obstacles.marker_specs(placed, (0.12, 0.12, 0.25))
    assert specs[0] == {"action": "deleteall"}
    cubes = [s for s in specs if s.get("type") == "cube"]
    texts = [s for s in specs if s.get("type") == "text"]
    assert [c["id"] for c in cubes] == [3, 7] and [t["id"] for t in texts] == [3, 7]
    cube, text = cubes[0], texts[0]
    assert cube["action"] == "add" and cube["ns"] != text["ns"]
    assert (cube["x"], cube["y"], cube["z"]) == pytest.approx((0.99, 0.89, 0.125))
    assert cube["yaw"] == pytest.approx(0.0)
    assert cube["scale"] == (0.12, 0.12, 0.25)
    r, g, b, a = cube["color"]
    assert r > 0.8 and 0.3 < g < 0.6 and b < 0.2 and a == 1.0
    assert text["text"] == "obstacle_3" and text["action"] == "add"
    assert text["z"] > 0.25 and (text["x"], text["y"]) == pytest.approx((0.99, 0.89))


def test_marker_specs_with_nothing_placed_only_clear():
    assert obstacles.marker_specs([], obstacles.DEFAULT_SIZE_M) == [{"action": "deleteall"}]
