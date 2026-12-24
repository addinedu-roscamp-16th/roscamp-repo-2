"""시나리오 YAML 읽기와 검증. ROS가 필요 없다."""
from pathlib import Path

import pytest
from fake_robots.common import load_fleet_params, split_fake_arms
from fake_robots.scenario import (
    OBJECT_RADIUS_M,
    ScenarioError,
    expand_random,
    load_scenario,
    parse_scenario,
    scenario_map_file,
)
from fleet_core.fleet_map import load_fleet_map

SCENARIOS = Path(__file__).parents[1] / "scenarios"
SIX = {"basic_orders", "order_burst", "shared_lane_failure", "stock_shortage", "stuck_robot",
       "operator_recovery", "blocked_lane", "auto_isolation", "reinstate",
       # real_*: 실물 두/세 대 시험, 가짜 로봇 없이
       "real_two_orders", "real_three_orders", "arm_fault", "operator_abort",
       # 강제 입력 키마다 하나(RQ-F4)
       "force_nav_fail_2", "force_nav_fail_3", "force_pode_error", "force_arm_error",
       "force_swap_fail", "force_unknown_key",
       # Dock 실패(S7-6): 재시도로 회복, 세 번 실패로 격리
       "dock_fail_retry", "dock_fail_isolation",
       # 도크 앞 자리 도킹(S7-2 · 4): 성공, 작업대 · 출고 · 주차 실패 한 번씩
       "dock_front_orders", "dock_front_fail_retry",
       "no_plan_clears_off", "no_plan_clears_on", "no_plan_own_cell_off", "no_plan_own_cell_on",
       "no_plan_stays_off", "no_plan_stays_on",
       "no_plan_stays_early_off", "no_plan_stays_early_on",
       "no_plan_clears_early_off", "no_plan_clears_early_on"}
# 시간 초과로 끝나는 시나리오: 돌아오지 않는 로봇, 격리된 채 서 있는 Pode, 출고 도크에 남는 Pode,
# 운영자 결정을 기다리는 보류 주문
TIMED_OUT = {"stuck_robot", "force_pode_error", "force_swap_fail", "dock_fail_isolation"}


@pytest.fixture(scope="module")
def site():
    return load_fleet_map("d2")


def minimal(**over):
    data = {
        "seed": 1,
        "speed_factor": 2.0,
        "timeout_s": 100,
        "stock": {"arm_left": {"A": 2}, "arm_right": {"C": 1}},
        "orders": [{"at_s": 0, "id": "O-1", "items": {"A": 1}}],
        "robots": {"pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}},
    }
    data.update(over)
    return data


def test_defaults_are_filled(site):
    sc = parse_scenario(minimal(), site)
    assert sc.arm.seconds_per_item == 4.0 and sc.arm.swap_seconds == 8.0
    assert sc.arm.fail_rate == 0.0 and sc.dock.duration_s == 3.0 and sc.faults == []
    assert sc.expect.zone_holder_max == 1 and sc.expect.all_orders_finished is True
    assert sc.expect.orders_shipped is None and sc.expect.orders_shipped_min == 0
    assert sc.expect.fifo_violations == 0
    assert sc.robots["pode1"].report_delay_s == 0.0 and sc.robots["pode1"].stop_error_m == 0.0


def test_the_ship_arm_stand_settings(site):
    """설계 6판 9장: 가짜 출고 팔 StandBox의 시간 하나와 결과 순서 목록. 기본은 20 s, 모두 ok."""
    sc = parse_scenario(minimal(), site)
    assert (sc.arm.stand_seconds, sc.arm.stand_outcomes) == (20.0, ())
    sc = parse_scenario(minimal(arm={"stand_seconds": 3, "stand_outcomes": ["STAND_FAILED", "ok"]}), site)
    assert (sc.arm.stand_seconds, sc.arm.stand_outcomes) == (3.0, ("STAND_FAILED", "ok"))


@pytest.mark.parametrize("arm", [{"stand_seconds": 0}, {"stand_outcomes": ["PLACE_FAILED"]},
                                 {"stand_outcomes": "ok"}])
def test_bad_stand_settings_are_refused(site, arm):
    with pytest.raises(ScenarioError):
        parse_scenario(minimal(arm=arm), site)


def test_a_robot_can_fail_its_first_dockings_at_a_station(site):
    """S7-6: dock.fails = 로봇 · 스테이션마다 처음 몇 번의 도킹을 success=false로 끝낼지. 기본은 없다."""
    assert parse_scenario(minimal(), site).dock.fails == {}
    assert parse_scenario(minimal(dock={"fails": None}), site).dock.fails == {}
    sc = parse_scenario(minimal(dock={"fails": {"pode1": {"OUTBOUND": 3, "WORK": 0}}}), site)
    assert sc.dock.fails == {"pode1": {"OUTBOUND": 3, "WORK": 0}} and sc.dock.duration_s == 3.0
    # 주차 칸도 dock_id다(주차 마커 도킹, S7-4)
    assert parse_scenario(minimal(dock={"fails": {"pode1": {"P-2": 1}}}), site).dock.fails == {
        "pode1": {"P-2": 1}}
    for bad in ({"pode9": {"WORK": 1}}, {"pode1": {"WORK": -1}}, {"pode1": {"WORK": 1.5}},
                {"pode1": {"HALL": 1}}, {"pode1": 2}, ["pode1"], [], False, 0):
        with pytest.raises(ScenarioError):
            parse_scenario(minimal(dock={"fails": bad}), site)


def test_a_robot_can_report_late_and_stop_off_target(site):
    robots = {"pode1": {"start": "P-1", "report_delay_s": 0.5, "stop_error_m": 0.02}}
    cfg = parse_scenario(minimal(robots=robots), site).robots["pode1"]
    assert (cfg.report_delay_s, cfg.stop_error_m) == (0.5, 0.02)


@pytest.mark.parametrize("key", ["report_delay_s", "stop_error_m"])
def test_a_negative_delay_or_stop_error_is_refused(site, key):
    robots = {"pode1": {"start": "P-1", key: -0.1}}
    with pytest.raises(ScenarioError, match=key):
        parse_scenario(minimal(robots=robots), site)


def test_inventory_defaults_to_the_stock_total(site):
    sc = parse_scenario(minimal(stock={"arm_left": {"A": 2, "B": 1}, "arm_right": {"A": 3}}), site)
    assert sc.inventory == {"A": 5, "B": 1}


def test_inventory_is_taken_as_written(site):
    sc = parse_scenario(minimal(inventory={"A": 9, "Z": 0}), site)
    assert sc.inventory == {"A": 9, "Z": 0}


def test_orders_are_in_registration_order(site):
    sc = parse_scenario(minimal(orders=[
        {"at_s": 5, "id": "late", "items": {"A": 1}},
        {"at_s": 0, "id": "first", "items": {"A": 1}},
        {"at_s": 0, "id": "second", "items": {"A": 1}},
    ]), site)
    assert sc.order_ids == ["first", "second", "late"]


def test_start_is_a_node_name(site):
    assert parse_scenario(minimal(), site).robots["pode1"].start == "P-1"
    data = minimal()
    data["robots"]["pode1"]["start"] = "W_Q"
    assert parse_scenario(data, site).robots["pode1"].start == "W_Q"


@pytest.mark.parametrize("start", ["HALL", "X_W", "N_E", [3, 4], "NOPE"])
def test_a_zone_a_node_to_pass_through_or_a_cell_is_not_a_valid_start(site, start):
    data = minimal()
    data["robots"]["pode1"]["start"] = start
    with pytest.raises(ScenarioError, match="start"):
        parse_scenario(data, site)


@pytest.mark.parametrize("bad", [
    {"stations": {"X": 1}},
    {"arrivals": []},
    {"stock": {"arm_ship": {"A": 1}}},
    {"stock": {"arm_left": {"A": -1}}},
    {"inventory": {"A": -1}},
    {"orders": [{"at_s": 0, "items": {"A": 1}}]},
    {"orders": [{"at_s": 0, "id": "O-1", "items": {}}]},
    {"orders": [{"at_s": 0, "id": "O-1", "items": {"A": 0}}]},
    {"orders": [{"at_s": -1, "id": "O-1", "items": {"A": 1}}]},
    {"orders": [{"at_s": 0, "id": "O-1", "items": {"A": 1}},
                {"at_s": 0, "id": "O-1", "items": {"A": 1}}]},
    {"faults": [{"at_s": 5, "robot": "pode9", "type": "stuck"}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "explode"}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "arm": "arm_ship", "type": "arm_fail"}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode9", "type": "operator_remove"}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "blocked"}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "obstacle_behind", "duration_s": 5}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "obstacle_behind", "distance_m": 0.2}],
     "expect": {"orders_shipped_min": 1}},
    {"robots": {"pode1": {"start": "P-1", "localizing_s": -1.0}}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "drift", "offset_m": 0.3}],
     "expect": {"orders_shipped_min": 1}},
    {"faults": [{"at_s": 5, "robot": "pode1", "type": "drift", "duration_s": 5}],
     "expect": {"orders_shipped_min": 1}},
    {"expect": {"no_such_check": 1}},
    {"expect": {"all_boxes_delivered": True}},
    {"speed_factor": 0},
])
def test_invalid_scenarios_are_rejected(site, bad):
    with pytest.raises(ScenarioError):
        parse_scenario(minimal(**bad), site)


@pytest.mark.parametrize("expect", [
    {}, {"orders_shipped": 0}, {"orders_shipped_min": 0}, {"orders_partial": 3},
])
def test_a_failure_scenario_cannot_pass_with_nothing_shipped(site, expect):
    faults = [{"at_s": 5, "robot": "pode1", "type": "stuck"}]
    with pytest.raises(ScenarioError, match="shipped"):
        parse_scenario(minimal(faults=faults, expect=expect), site)


@pytest.mark.parametrize("expect", [{"orders_shipped": 1}, {"orders_shipped_min": 1}])
def test_a_failure_scenario_expecting_shipped_orders_is_fine(site, expect):
    faults = [{"at_s": 5, "robot": "pode1", "type": "stuck"}]
    assert parse_scenario(minimal(faults=faults, expect=expect), site).faults


def test_fault_fields_for_arms(site):
    sc = parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[
        {"at_s": 1, "arm": "arm_left", "type": "arm_fail", "count": 3, "after_items": 1},
        {"at_s": 2, "type": "swap_partial", "count": 2},
    ]), site)
    fail, partial = sc.faults
    assert (fail.arm, fail.count, fail.after_items) == ("arm_left", 3, 1)
    assert (partial.type, partial.count) == ("swap_partial", 2)


def test_gone_robots_are_the_stuck_and_the_removed(site):
    sc = parse_scenario(minimal(
        robots={r: {"start": s} for r, s in (("pode1", "P-1"), ("pode2", "P-2"),
                                             ("pode3", "P-3"))},
        expect={"orders_shipped_min": 1},
        faults=[{"at_s": 1, "robot": "pode1", "type": "stuck"},
                {"at_s": 1, "robot": "pode2", "type": "operator_remove"},
                {"at_s": 1, "robot": "pode3", "type": "comm_loss", "duration_s": 1}]), site)
    assert sc.gone_robots == {"pode1", "pode2"}


def _with_reinstate(*extra, basket=None):
    back = {"at_s": 20, "robot": "pode1", "type": "operator_reinstate", "start": "P-1"}
    if basket is not None:
        back["basket"] = basket
    return minimal(expect={"orders_shipped_min": 1}, faults=[
        {"at_s": 10, "robot": "pode1", "type": "operator_remove"}, back, *extra])


def test_operator_reinstate_puts_a_removed_robot_back_on_a_node(site):
    sc = parse_scenario(_with_reinstate(), site)
    back = sc.faults[1]
    assert back.type == "operator_reinstate" and back.start == "P-1"
    assert back.basket == "EMPTY"
    assert parse_scenario(_with_reinstate(basket="NONE"), site).faults[1].basket == "NONE"
    assert sc.gone_robots == set(), "a robot put back is not gone"


@pytest.mark.parametrize("change", [
    {"start": None},
    {"start": "NOPE"},
    {"basket": "FULL"},
    {"at_s": 5},  # 치우기 전
])
def test_a_wrong_reinstate_is_rejected(site, change):
    data = _with_reinstate()
    back = data["faults"][1]
    for key, value in change.items():
        if value is None:
            back.pop(key)
        else:
            back[key] = value
    with pytest.raises(ScenarioError):
        parse_scenario(data, site)


def test_a_stuck_robot_removed_and_put_back_is_not_gone(site):
    """FaultSchedule.stuck과 같은 뜻: 재투입은 그 전의 stuck을 끝낸다."""
    data = _with_reinstate()
    data["faults"].insert(0, {"at_s": 5, "robot": "pode1", "type": "stuck"})
    assert parse_scenario(data, site).gone_robots == set()
    data["faults"].append({"at_s": 30, "robot": "pode1", "type": "stuck"})
    assert parse_scenario(data, site).gone_robots == {"pode1"}


def test_a_robot_removed_again_after_its_reinstate_is_gone(site):
    data = _with_reinstate({"at_s": 30, "robot": "pode1", "type": "operator_remove"})
    assert parse_scenario(data, site).gone_robots == {"pode1"}


def test_the_reinstate_scenario_clears_puts_back_and_expects_work_from_the_robot(site):
    sc = load_scenario(SCENARIOS / "reinstate.yaml", site)
    remove = next(f for f in sc.faults if f.type == "operator_remove")
    back = next(f for f in sc.faults if f.type == "operator_reinstate")
    assert back.robot == remove.robot and back.at_s > remove.at_s
    assert sc.expect.orders_shipped == len(sc.orders)
    assert sc.expect.bound_after_reinstate_min >= 1
    assert sc.expect.shipped_after_reinstate_min >= 1
    assert sc.expect.event_counts.get("ROBOT_REINSTATED") == 1
    assert sc.expect.event_counts.get("ROBOT_NOT_REPORTING") == 0


def shipped():
    return {f.stem: f for f in sorted(SCENARIOS.glob("*.yaml"))}


def site_of(path, default):
    """시나리오가 `map`으로 고른 배치, 없으면 기본 배치."""
    chosen = scenario_map_file(path)
    return load_fleet_map(chosen) if chosen else default


def test_exactly_the_six_scenarios_are_shipped(site):
    assert set(shipped()) == SIX
    for f in shipped().values():
        load_scenario(f, site_of(f, site))


@pytest.mark.parametrize("layout", ["d2"])
def test_a_scenario_can_choose_a_layout(tmp_path, layout):
    assert scenario_map_file(SCENARIOS / "real_two_orders.yaml") == "v7"
    path = tmp_path / "x.yaml"
    path.write_text(f"map: {layout}\n", encoding="utf-8")
    assert scenario_map_file(path) == layout
    assert load_fleet_map(layout).parking


def test_every_scenario_checks_path_not_connected(site):
    """정상이면 PATH_NOT_CONNECTED는 0이다."""
    expected = {name: load_scenario(f, site_of(f, site)).expect.path_not_connected
                for name, f in shipped().items()}
    assert set(expected.values()) == {0}


def test_only_the_fault_scenarios_leave_robot_idle_unchecked(site):
    """고장 없는 시나리오에서 ROBOT_IDLE은 0이어야 한다(오탐 검사)."""
    for name, f in shipped().items():
        sc = load_scenario(f, site_of(f, site))
        assert sc.expect.robot_idle == (None if sc.faults else 0), name


def test_an_unknown_map_name_is_refused(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text("map: no_such_map\n", encoding="utf-8")
    with pytest.raises(ScenarioError, match="no_such_map"):
        scenario_map_file(path)


@pytest.mark.parametrize("name", sorted(SIX))
def test_every_robot_starts_in_a_waiting_cell(site, name):
    chosen = site_of(SCENARIOS / f"{name}.yaml", site)
    sc = load_scenario(SCENARIOS / f"{name}.yaml", chosen)
    assert {r.start for r in sc.robots.values()} <= set(chosen.parking)


@pytest.mark.parametrize("name", sorted(SIX))
def test_every_scenario_checks_order_of_work(site, name):
    path = SCENARIOS / f"{name}.yaml"
    raw = load_scenario(path, site_of(path, site)).expect
    assert raw.fifo_violations == 0
    assert max(raw.orders_shipped or 0, raw.orders_shipped_min) >= 1


def test_basic_orders_is_six_orders_without_faults(site):
    sc = load_scenario(SCENARIOS / "basic_orders.yaml", site)
    assert len(sc.orders) == 6 and not sc.faults and sc.expect.orders_shipped == 6


def test_order_burst_is_eight_at_once_and_more_later(site):
    sc = load_scenario(SCENARIOS / "order_burst.yaml", site)
    at_start = [o for o in sc.orders if o.at_s == 0]
    assert len(at_start) == 8 and len(sc.orders) > 8
    assert sc.expect.direct_returns_min >= 1 and sc.expect.parked_while_backlog == 0


def test_shared_lane_failure_has_both_faults(site):
    sc = load_scenario(SCENARIOS / "shared_lane_failure.yaml", site)
    assert {f.type for f in sc.faults} == {"comm_loss", "nav_abort"}


def test_nav_abort_target_must_be_a_node_and_only_for_nav_abort(site):
    def with_fault(fault):
        robots = {"pode1": {"start": "P-3", "speed_scale": 1.0, "pose_noise_m": 0.0}}
        return minimal(robots=robots, faults=[fault], expect={"orders_shipped": 1})
    sc = parse_scenario(with_fault({"at_s": 0, "robot": "pode1", "type": "nav_abort",
                                    "target": "W"}), site)
    assert sc.faults[0].target == "W"
    with pytest.raises(ScenarioError, match="target"):
        parse_scenario(with_fault({"at_s": 0, "robot": "pode1", "type": "nav_abort",
                                   "target": "NOWHERE"}), site)
    with pytest.raises(ScenarioError, match="target"):
        parse_scenario(with_fault({"at_s": 0, "robot": "pode1", "type": "stuck",
                                   "target": "W"}), site)


def fillable(sc, order):
    """다른 주문은 무시하고 선반이 이 주문에 줄 수 있는 것."""
    return {k: min(c, sum(s.get(k, 0) for s in sc.stock.values())) for k, c in order.items.items()}


def test_stock_shortage_derivation_matches_the_expected_counts(site):
    sc = load_scenario(SCENARIOS / "stock_shortage.yaml", site)
    capacity = load_fleet_params()["basket_capacity"]
    outcome = {"SHIPPED": 0, "PARTIAL": 0, "CANCELED": 0, "OVER_CAPACITY": 0}
    for order in sc.orders:
        got = fillable(sc, order)
        if sum(order.items.values()) > capacity:
            outcome["OVER_CAPACITY"] += 1  # 보고 없이 ORDER_OVER_CAPACITY
        elif not any(got.values()):
            outcome["CANCELED"] += 1
        elif got == order.items:
            outcome["SHIPPED"] += 1
        else:
            outcome["PARTIAL"] += 1
    ex = sc.expect
    assert outcome == {"SHIPPED": ex.orders_shipped, "PARTIAL": ex.orders_partial,
                       "CANCELED": ex.orders_canceled,
                       "OVER_CAPACITY": list(ex.order_results.values()).count("OVER_CAPACITY")}
    assert ex.orders_held == 0
    on_shelf = {k for s in sc.stock.values() for k in s}
    wanted = {k for o in sc.orders for k in o.items}
    gone = wanted - on_shelf
    assert {k for k in gone if sc.inventory.get(k, 0) == 0}, "no OUT_OF_STOCK case"
    assert {k for k in gone if sc.inventory.get(k, 0) > 0}, "no STOCK_MISMATCH case"
    assert {"OUT_OF_STOCK", "STOCK_MISMATCH"} <= set(ex.events_include)
    assert (ex.event_counts["OUT_OF_STOCK"], ex.event_counts["STOCK_MISMATCH"]) == (2, 2)


def test_stuck_scenario_expects_warnings_and_unfinished_orders(site):
    sc = load_scenario(SCENARIOS / "stuck_robot.yaml", site)
    assert sc.expect.all_orders_finished is False and sc.expect.orders_shipped == 2
    assert {"COMM_LOST", "DOCK_QUEUED"} <= set(sc.expect.events_include)  # D2: 출고 도크 앞 줄


def resolved_after_the_error(sc, arm):
    """ARM_FAULT는 다시 보내지 않으므로 한 번 실패, 팔은 [장애 처리 완료]까지 ERROR."""
    fix = next(f for f in sc.faults if f.type == "operator_fault_resolved")
    assert sc.arm.error_until_resolved and fix.arm == arm and fix.after_event == "ARM_ERROR"
    ex = sc.expect
    assert ex.event_counts["ARM_ERROR"] == 1 and ex.event_counts["FILL_RETRY"] == 0
    assert ex.fill_dispatch_while_arm_error == 0 and ex.fill_dispatch_after_resolved_min >= 1


def test_operator_recovery_fails_once_is_resolved_then_clears(site):
    sc = load_scenario(SCENARIOS / "operator_recovery.yaml", site)
    fail = next(f for f in sc.faults if f.type == "arm_fail")
    remove = next(f for f in sc.faults if f.type == "operator_remove")
    assert fail.count == 1 and remove.at_s > fail.at_s
    resolved_after_the_error(sc, fail.arm)
    assert sc.expect.orders_shipped == len(sc.orders)
    assert sc.expect.all_orders_finished is True
    assert "ORDER_REQUEUED" in sc.expect.events_include
    # 팔 고장은 격리하지 않고 HELD ARM_FAULT. 치울 때 빈 바구니라 되돌린다
    counts = sc.expect.event_counts
    assert (counts["ROBOT_ISOLATED"], counts["ORDER_HELD"], counts["ORDER_REQUEUED"]) == (0, 1, 2)
    assert sc.force_ship_after_s is None
    assert sc.expect.robots_isolated == 0 and sc.expect.hold_reasons == {"O-001": "ARM_FAULT"}


def test_auto_isolation_ships_before_the_operator_and_requeues_once(site):
    """팔 고장은 격리하지 않는다. O-002는 HELD ARM_FAULT로 묶였다가 운영자가 치울 때 한 번 되돌려져 출고된다."""
    sc = load_scenario(SCENARIOS / "auto_isolation.yaml", site)
    fail = next(f for f in sc.faults if f.type == "arm_fail")
    remove = next(f for f in sc.faults if f.type == "operator_remove")
    assert fail.count == 1 and remove.at_s > fail.at_s
    resolved_after_the_error(sc, fail.arm)
    assert sc.force_ship_after_s is None, "the operator clears it, nobody force-ships"
    first = sc.orders[0]
    assert all(sc.stock[fail.arm].get(kind, 0) == 0 for kind in first.items), \
        "the first order needs no item of the failing arm"
    counts = sc.expect.event_counts
    assert (counts["ROBOT_ISOLATED"], counts["ORDER_HELD"]) == (0, 1)
    assert sc.expect.robots_isolated == 0
    assert sc.expect.hold_reasons == {"O-002": "ARM_FAULT"}
    assert counts["ORDER_REQUEUED"] == 1 and counts["ZONES_CLEARED"] == 1
    assert sc.expect.orders_shipped == len(sc.orders) and sc.expect.orders_held == 0
    assert sc.expect.shipped_before_operator_min >= 1  # O-001은 묶인 pode1을 치우기 전에 나간다


def test_params_file_gives_the_basket_capacity():
    assert load_fleet_params()["basket_capacity"] >= 1


def test_fake_arms_together_or_not_at_all(site):
    assert split_fake_arms("arm_left arm_right arm_ship", site) == (
        True, ["arm_left", "arm_right"], ["arm_ship"])
    assert split_fake_arms("arm_ship", site) == (False, [], ["arm_ship"])
    assert split_fake_arms("arm_left arm_right", site) == (True, ["arm_left", "arm_right"], [])
    assert split_fake_arms("", site) == (False, [], [])


@pytest.mark.parametrize("none", ["none", "None", "NONE", " none "])
def test_fake_arms_none_means_no_fake_arms(site, none):
    assert split_fake_arms(none, site) == (False, [], [])


@pytest.mark.parametrize("bad", ["arm_left", "arm_right arm_ship", "arm9",
                                 "arm_left arm_right workcell"])
def test_fake_arms_rejects_half_a_workcell_and_unknown_names(site, bad):
    with pytest.raises(ValueError):
        split_fake_arms(bad, site)


def test_stock_shortage_results_are_tied_to_each_order(site):
    sc = load_scenario(SCENARIOS / "stock_shortage.yaml", site)
    capacity = load_fleet_params()["basket_capacity"]
    derived = {}
    for order in sc.orders:
        got = fillable(sc, order)
        if sum(order.items.values()) > capacity:
            derived[order.id] = "OVER_CAPACITY"
        elif not any(got.values()):
            derived[order.id] = "CANCELED"
        else:
            derived[order.id] = "SHIPPED" if got == order.items else "PARTIAL"
    assert sc.expect.order_results == derived


def test_only_the_stuck_scenario_may_run_out_of_time(site):
    declared = {path.stem for path in SCENARIOS.glob("*.yaml")
                if load_scenario(path, site_of(path, site)).expect.timed_out}
    assert declared == TIMED_OUT


def test_order_results_must_name_a_scenario_order_and_a_known_result(site):
    data = {"robots": {"pode1": {"start": "P-1"}},
            "orders": [{"id": "O-1", "items": {"A": 1}}]}
    for bad in ({"O-9": "SHIPPED"}, {"O-1": "LOST"}):
        with pytest.raises(ScenarioError):
            parse_scenario({**data, "expect": {"order_results": bad}}, site)


def test_a_slow_cancel_is_an_arm_option(site):
    sc = load_scenario(SCENARIOS / "operator_recovery.yaml", site)
    assert sc.arm.cancel_seconds > 0
    assert parse_scenario({"robots": {"pode1": {"start": "P-1"}}}, site).arm.cancel_seconds == 0.0


def test_blocked_and_localizing_are_read(site):
    sc = parse_scenario(minimal(
        robots={"pode1": {"start": "P-1", "localizing_s": 2.0}},
        expect={"orders_shipped_min": 1},
        faults=[{"at_s": 8, "robot": "pode1", "type": "blocked", "duration_s": 15}]), site)
    (block,) = sc.faults
    assert (block.type, block.at_s, block.duration_s) == ("blocked", 8.0, 15.0)
    assert sc.robots["pode1"].localizing_s == 2.0
    assert not sc.gone_robots, "a blocked robot goes on"
    assert parse_scenario(minimal(), site).robots["pode1"].localizing_s == 0.0


def test_an_obstacle_behind_is_read(site):
    sc = parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[
        {"at_s": 8, "robot": "pode1", "type": "obstacle_behind", "duration_s": 15,
         "distance_m": 0.2}]), site)
    (behind,) = sc.faults
    assert (behind.type, behind.duration_s, behind.distance_m) == ("obstacle_behind", 15.0, 0.2)
    assert not sc.gone_robots


def test_blocked_lane_blocks_one_robot_long_enough_to_mark_the_way(site):
    sc = load_scenario(SCENARIOS / "blocked_lane.yaml", site)
    (block,) = sc.faults
    params = load_fleet_params()
    assert block.type == "blocked"
    # 물체가 나타난 뒤 로봇이 자가 복구를 끝내고 BLOCKED를 보고하기까지 6.4 s까지 걸렸다(WSL)
    assert block.duration_s > params["blocked_mark_s"] + 8.0
    assert block.duration_s < params["blocked_timeout_s"]
    assert any(r.localizing_s > 0 for r in sc.robots.values())
    assert "ZONE_MARKED_BLOCKED" in sc.expect.events_include


def test_drift_fields_are_read(site):
    sc = parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[
        {"at_s": 5, "robot": "pode1", "type": "drift", "duration_s": 8, "offset_m": -0.3}]), site)
    (drift,) = sc.faults
    assert (drift.type, drift.at_s, drift.duration_s, drift.offset_m) == ("drift", 5.0, 8.0, -0.3)
    assert sc.expect.released_while_off_lane == 0
    assert not sc.gone_robots, "a drifting robot comes back"


# -- low_battery와 random ------------------------------------------------------------------

FIVE_ORDERS = [{"at_s": 0, "id": f"O-{i}", "items": {"A": 1}} for i in range(1, 6)]
THREE_ROBOTS = {"pode1": {"start": "P-1"}, "pode2": {"start": "P-2"},
                "pode3": {"start": "P-3"}}
SOME_SHIPPED = {"orders_shipped_min": 1}


def random_data(**random):
    return minimal(orders=[dict(o) for o in FIVE_ORDERS], robots=dict(THREE_ROBOTS),
                   stock={"arm_left": {"A": 9}, "arm_right": {"C": 1}}, expect=SOME_SHIPPED,
                   random=random or {"order_gap_s": [5, 40],
                                     "low_battery": {"from_s": 20, "to_s": 150,
                                                     "charge_s": 30}})


def test_low_battery_is_a_robot_fault_with_a_charge_time(site):
    data = minimal(faults=[{"type": "low_battery", "robot": "pode1", "at_s": 40,
                            "duration_s": 30}], expect=SOME_SHIPPED)
    [f] = parse_scenario(data, site).faults
    assert (f.type, f.robot, f.at_s, f.duration_s) == ("low_battery", "pode1", 40.0, 30.0)


@pytest.mark.parametrize("fault", [
    {"type": "low_battery", "robot": "pode1", "at_s": 40},
    {"type": "low_battery", "robot": "pode1", "at_s": 40, "duration_s": 0},
    {"type": "low_battery", "robot": "nobody", "at_s": 40, "duration_s": 30},
])
def test_a_low_battery_needs_a_known_robot_and_a_positive_charge_time(site, fault):
    with pytest.raises(ScenarioError):
        parse_scenario(minimal(faults=[fault], expect=SOME_SHIPPED), site)


def test_expand_random_draws_order_times_and_one_low_battery_per_robot():
    data = random_data()
    before = repr(data)
    out = expand_random(data, seed=5)
    assert repr(data) == before  # 입력은 그대로
    assert "random" not in out and out["seed"] == 5
    times = [o["at_s"] for o in out["orders"]]
    assert [o["id"] for o in out["orders"]] == [o["id"] for o in FIVE_ORDERS]  # 파일 순서
    gaps = [b - a for a, b in zip([0.0, *times], times, strict=False)]
    assert all(4.85 <= g <= 40.15 for g in gaps), gaps
    assert all(round(t, 1) == t for t in times)
    batteries = [f for f in out["faults"] if f["type"] == "low_battery"]
    assert [f["robot"] for f in batteries] == ["pode1", "pode2", "pode3"]
    assert all(20 <= f["at_s"] <= 150 and f["duration_s"] == 30 for f in batteries)
    assert all(round(f["at_s"], 1) == f["at_s"] for f in batteries)


def test_expand_random_is_reproducible_and_seeded():
    data = random_data()
    assert expand_random(data, 5) == expand_random(data, 5)
    assert expand_random(data, 5)["orders"] != expand_random(data, 6)["orders"]
    assert expand_random(data) == expand_random(data, data["seed"])  # None: 파일의 seed


def test_expand_random_draws_orders_first_then_robots_by_name():
    import random as stdlib_random
    data = random_data()
    data["robots"] = {"pode3": {"start": "P-3"}, "pode1": {"start": "P-1"}}
    rng = stdlib_random.Random(9)
    times, t = [], 0.0
    for _ in FIVE_ORDERS:
        t += rng.uniform(5, 40)
        times.append(round(t, 1))
    lows = {r: round(rng.uniform(20, 150), 1) for r in ("pode1", "pode3")}
    out = expand_random(data, 9)
    assert [o["at_s"] for o in out["orders"]] == times
    assert {f["robot"]: f["at_s"] for f in out["faults"]} == lows


def test_expand_random_keeps_existing_faults_and_either_part_may_be_missing():
    data = random_data(low_battery={"from_s": 0, "to_s": 0, "charge_s": 1})
    data["faults"] = [{"type": "comm_loss", "robot": "pode1", "at_s": 3, "duration_s": 1}]
    out = expand_random(data, 1)
    assert [o["at_s"] for o in out["orders"]] == [0] * 5  # 주문 시각은 그대로
    assert out["faults"][0] == data["faults"][0]
    assert [f["at_s"] for f in out["faults"][1:]] == [0.0, 0.0, 0.0]
    only_orders = expand_random(random_data(order_gap_s=[1, 1]), 1)
    assert [o["at_s"] for o in only_orders["orders"]] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert not only_orders.get("faults")


def test_data_without_random_comes_back_unchanged(site):
    data = minimal(faults=[{"type": "comm_loss", "robot": "pode1", "at_s": 3,
                            "duration_s": 1}], expect=SOME_SHIPPED)
    out = expand_random(data, 42)
    assert out == data and out is not data
    assert parse_scenario(data, site) == parse_scenario(data, site, seed=42)


@pytest.mark.parametrize("random", [
    {"order_gap_s": [40, 5]},
    {"order_gap_s": [-1, 5]},
    {"order_gap_s": [5]},
    {"order_gap_s": "5"},
    {"low_battery": {"from_s": 150, "to_s": 20, "charge_s": 30}},
    {"low_battery": {"from_s": -1, "to_s": 20, "charge_s": 30}},
    {"low_battery": {"from_s": 0, "to_s": 20, "charge_s": 0}},
    {"low_battery": {"from_s": 0, "to_s": 20}},
    {"low_battery": {"from_s": 0, "to_s": 20, "charge_s": 5, "extra": 1}},
    {"surprise": 1},
])
def test_bad_random_blocks_are_refused(site, random):
    with pytest.raises(ScenarioError):
        parse_scenario(random_data(**random), site)


def test_parse_and_load_expand_random_with_the_given_seed(site, tmp_path):
    import yaml
    data = random_data()
    path = tmp_path / "r.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    by_file = load_scenario(path, site)
    assert by_file == parse_scenario(expand_random(data), site)
    assert by_file.seed == data["seed"]
    seeded = load_scenario(path, site, seed=8)
    assert seeded == parse_scenario(data, site, seed=8) and seeded.seed == 8
    assert [o.at_s for o in seeded.orders] != [o.at_s for o in by_file.orders]
    assert sum(f.type == "low_battery" for f in seeded.faults) == 3


def test_parked_while_backlog_may_be_null(site):
    data = minimal(expect={"parked_while_backlog": None})
    assert parse_scenario(data, site).expect.parked_while_backlog is None


class _ParamNode:
    """load_scenario_param이 쓰는 rclpy Node의 일부."""

    def __init__(self, **given):
        self._given, self.declared = given, {}

    def has_parameter(self, name):
        return name in self.declared

    def declare_parameter(self, name, default):
        assert name not in self.declared, f"{name} declared twice"
        self.declared[name] = self._given.get(name, default)

    def get_parameter(self, name):
        class _P:
            value = self.declared[name]
        return _P()


def test_every_node_loads_the_same_expanded_scenario_with_scenario_seed(site, tmp_path):
    import yaml
    from fake_robots.common import load_scenario_param
    data = random_data()
    path = tmp_path / "r.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    by_file = load_scenario_param(_ParamNode(scenario_file=str(path)), site)
    assert by_file == load_scenario(path, site)  # -1(기본): 파일의 seed
    node = _ParamNode(scenario_file=str(path), scenario_seed=8)
    assert load_scenario_param(node, site) == load_scenario(path, site, seed=8)
    assert node.declared["scenario_seed"] == 8


def object_fault(**over):
    fault = {"at_s": 8, "type": "object", "x": 1.0, "y": 0.5, "duration_s": 4}
    fault.update(over)
    return fault


def test_an_object_not_on_the_map_is_read(site):
    """지도에 없는 물체: 로봇에 묶이지 않는다. 짧으면 지나가는 사람, 길면 놓고 간 상자."""
    sc = parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[
        object_fault(), object_fault(at_s=20, x=1.5, y=0.8, duration_s=300, radius_m=0.15)]),
        site)
    person, box = sc.faults
    assert (person.type, person.at_s, person.duration_s, person.x, person.y, person.robot) == (
        "object", 8.0, 4.0, 1.0, 0.5, "")
    assert person.radius_m == OBJECT_RADIUS_M == 0.10
    assert (box.x, box.y, box.duration_s, box.radius_m) == (1.5, 0.8, 300.0, 0.15)
    assert not sc.gone_robots


@pytest.mark.parametrize("change", [
    {"x": None}, {"y": None}, {"x": "1.0"}, {"y": True}, {"x": float("nan")},
    {"duration_s": None}, {"duration_s": 0}, {"duration_s": -1},
    {"radius_m": 0}, {"radius_m": -0.1}, {"radius_m": "big"},
    {"robot": "pode1"},
    {"x": 50.0}, {"y": -50.0},
    {"duration_s": float("nan")}, {"duration_s": float("inf")},
    {"radius_m": float("nan")}, {"radius_m": float("inf")},
    {"at_s": float("nan")}, {"at_s": float("inf")}, {"at_s": -1}, {"at_s": "8"},
])
def test_a_bad_object_is_refused(site, change):
    fault = {k: v for k, v in object_fault(**change).items() if v is not None}
    with pytest.raises(ScenarioError):
        parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[fault]), site)


def test_object_fields_are_refused_on_other_faults(site):
    fault = {"at_s": 8, "robot": "pode1", "type": "blocked", "duration_s": 15, "x": 1.0}
    with pytest.raises(ScenarioError, match="object"):
        parse_scenario(minimal(expect={"orders_shipped_min": 1}, faults=[fault]), site)


def test_the_shipped_scenarios_parse_as_before_with_no_object(site):
    """예전 시나리오는 그대로 읽힌다: 새 필드는 기본값이다."""
    for name, f in shipped().items():
        for fault in load_scenario(f, site_of(f, site)).faults:
            assert fault.type != "object", name
            assert (fault.x, fault.y, fault.radius_m) == (0.0, 0.0, OBJECT_RADIUS_M), name


def test_arm_fault_holds_for_the_arm_then_force_ships_into_partial(site):
    path = SCENARIOS / "arm_fault.yaml"
    sc = load_scenario(path, site_of(path, site))
    capacity = load_fleet_params()["basket_capacity"]
    held = sc.orders[0]
    fail = next(f for f in sc.faults if f.type == "arm_fail")
    # ARM_FAULT는 다시 보내지 않는다: 일부를 놓은 뒤 한 번 실패
    assert fail.count == 1 and fail.after_items >= 1
    units = held.items.get("A", 0) + held.items.get("B", 0)
    assert capacity >= units > fail.after_items, "the attempt must reach the fault"
    resolved_after_the_error(sc, fail.arm)
    assert sc.force_ship_after_s is not None and sc.force_ship_after_s > 0
    ex = sc.expect
    assert ex.order_results[held.id] == "PARTIAL"
    assert ex.hold_reasons == {held.id: "ARM_FAULT"}
    assert ex.robots_isolated == 0 and ex.orders_held == 0
    assert {"ORDER_HELD", "FORCE_SHIP", "ORDER_PARTIAL"} <= set(ex.events_include)
    assert ex.event_counts["ROBOT_ISOLATED"] == 0


def test_force_ship_after_s_must_not_be_negative(site):
    assert parse_scenario(minimal(), site).force_ship_after_s is None
    assert parse_scenario(minimal(force_ship_after_s=5), site).force_ship_after_s == 5.0
    with pytest.raises(ScenarioError, match="force_ship_after_s"):
        parse_scenario(minimal(force_ship_after_s=-1), site)


def test_hold_reasons_need_a_scenario_order_and_a_known_reason(site):
    for bad in ({"O-9": "ARM_FAULT"}, {"O-1": "LOST"}):
        with pytest.raises(ScenarioError):
            parse_scenario(minimal(expect={"hold_reasons": bad}), site)
    ok = parse_scenario(minimal(expect={"hold_reasons": {"O-1": "ARM_FAULT"}}), site)
    assert ok.expect.hold_reasons == {"O-1": "ARM_FAULT"}


def test_order_results_accept_canceled_held_and_over_capacity(site):
    data = {"robots": {"pode1": {"start": "P-1"}},
            "orders": [{"id": "O-1", "items": {"A": 1}}]}
    for result in ("CANCELED", "HELD", "OVER_CAPACITY"):
        parse_scenario({**data, "expect": {"order_results": {"O-1": result}}}, site)


SHIPPED = SIX


def test_exactly_these_scenarios_are_shipped(site):
    assert set(shipped()) == SHIPPED
    for f in shipped().values():
        load_scenario(f, site_of(f, site))


def test_only_the_stuck_robot_scenario_expects_to_run_out_of_time(site):
    declared = {path.stem for path in SCENARIOS.glob("*.yaml")
                if load_scenario(path, site_of(path, site)).expect.timed_out}
    assert declared == TIMED_OUT
