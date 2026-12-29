"""ETA 프로필(eta_profile): Nav2 controller에 따라 달라지는 ETA 전용 값(ETA_PROFILE_KEYS)을 프로필로 고른다.
맨 위 키가 기본 프로필 rpp의 값이고, 다른 프로필은 eta_profiles에 적은 값으로 그 키만 덮는다.
기본(rpp, 또는 프로필 키가 없는 옛 파일)이면 ETA는 예전과 똑같다. 고른 프로필에 빈 값이 있으면 읽을 때 거절한다."""
from dataclasses import fields, replace

import pytest
import yaml
from fleet_core.common.params import DEFAULT_PARAMS, ETA_PROFILE_KEYS, FleetParams, load_params
from fleet_core.fleet_map import load_fleet_map, shortest_path
from fleet_core.traffic.zone import routes
from fleet_core.traffic.zone.routes import PASS, STOP
from test_zone_distance_left import driving_to_n_w, feed

SHIPPED = yaml.safe_load(DEFAULT_PARAMS.read_text(encoding="utf-8"))
REAL = DEFAULT_PARAMS.with_name("fleet_params_real.yaml")
V7 = load_fleet_map("v7")
MPPI = {"nav_eta_speed_ratio": 0.8, "nav_turn_rps": 0.5, "nav_goal_tolerance_m": 0.10}
# main 2c2475de의 기본 파일로 잰 ETA(driving_to_n_w, 거리 보고 0.80 m 뒤). 기본 프로필은 이 값 그대로여야 한다
MAIN_ETA_S = {"left_s": 9.083333333333334, "eta_left_s": 9.083333333333334}


def write(tmp_path, data):
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def old_file():
    """프로필 키가 없는 옛 파라미터 파일(main 2c2475de 모양)."""
    return {k: v for k, v in SHIPPED.items() if k not in ("eta_profile", "eta_profiles")}


def with_profile(name, values=None):
    return {**SHIPPED, "eta_profile": name,
            "eta_profiles": {**SHIPPED["eta_profiles"], **({name: values} if values else {})}}


# ---- 기본: rpp, 예전과 같음 ----

def test_the_shipped_files_pick_rpp_and_leave_mppi_empty():
    for path in (DEFAULT_PARAMS, REAL):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["eta_profile"] == "rpp"
        assert data["eta_profiles"] == {"mppi": dict.fromkeys(ETA_PROFILE_KEYS)}
    assert FleetParams.__dataclass_fields__["eta_profile"].default == "rpp"
    assert load_params().eta_profile == "rpp"


def test_the_profile_keys_are_the_controller_dependent_eta_values():
    assert ETA_PROFILE_KEYS == ("nav_eta_speed_ratio", "nav_turn_rps", "nav_goal_tolerance_m")


def test_rpp_values_are_the_values_before_profiles():
    params = load_params()
    assert (params.nav_eta_speed_ratio, params.nav_turn_rps, params.nav_goal_tolerance_m) == (
        1.0, 1.0, 0.05)


@pytest.mark.parametrize("path", [DEFAULT_PARAMS, REAL])
def test_an_old_file_without_profile_keys_loads_the_same_params(tmp_path, path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    old = {k: v for k, v in data.items() if k not in ("eta_profile", "eta_profiles")}
    loaded = load_params(write(tmp_path, old))
    assert loaded == load_params(path)
    assert loaded.eta_profile == "rpp"


def test_naming_rpp_or_not_gives_the_same_params(tmp_path):
    named = load_params(write(tmp_path, {**old_file(), "eta_profile": "rpp"}))
    assert named == load_params()


def eta_after_feed(params):
    world, goal_id, m = driving_to_n_w()
    world.traffic.params = params
    feed(world, goal_id, 0.80)
    route = m.route
    return (world.traffic._left_s(m, route, route.granted, STOP),
            world.traffic._eta_left_s(m, route, route.granted, PASS))


def test_the_default_profile_keeps_the_fleet_eta_of_main(tmp_path):
    old = load_params(write(tmp_path, old_file()))
    now = replace(load_params(), use_order_model=True)
    assert eta_after_feed(now) == eta_after_feed(replace(old, use_order_model=True))
    left, from_plan = eta_after_feed(now)
    assert left == MAIN_ETA_S["left_s"]
    assert from_plan == MAIN_ETA_S["eta_left_s"]


# ---- 프로필을 바꾸면 그 값으로 ----

def test_picking_a_filled_profile_takes_its_values(tmp_path):
    params = load_params(write(tmp_path, with_profile("mppi", MPPI)))
    assert params.eta_profile == "mppi"
    for key, value in MPPI.items():
        assert getattr(params, key) == value
    base = load_params()
    others = [f.name for f in fields(FleetParams) if f.name not in (*MPPI, "eta_profile")]
    assert all(getattr(params, name) == getattr(base, name) for name in others)


def test_a_filled_profile_changes_the_eta(tmp_path):
    params = load_params(write(tmp_path, with_profile("mppi", MPPI)))
    run = shortest_path(V7, "E-1", "Q2")
    base = load_params()
    assert routes.travel_s(params, run) == pytest.approx(routes.travel_s(base, run) / 0.8)
    now = eta_after_feed(replace(base, use_order_model=True))
    slow = eta_after_feed(replace(params, use_order_model=True))
    assert slow[0] > now[0] and slow[1] > now[1]


def test_profile_values_get_the_same_checks_as_the_top_level_keys(tmp_path):
    with pytest.raises(ValueError, match="nav_eta_speed_ratio"):
        load_params(write(tmp_path, with_profile("mppi", {**MPPI, "nav_eta_speed_ratio": 1.5})))
    with pytest.raises(ValueError, match="nav_goal_tolerance_m"):
        load_params(write(tmp_path, with_profile("mppi", {**MPPI, "nav_goal_tolerance_m": -1.0})))


# ---- 빈 프로필은 거절 ----

def test_picking_the_empty_mppi_profile_is_refused(tmp_path):
    with pytest.raises(ValueError, match="eta_profile 'mppi'.*nav_eta_speed_ratio"):
        load_params(write(tmp_path, {**SHIPPED, "eta_profile": "mppi"}))


@pytest.mark.parametrize("key", ETA_PROFILE_KEYS)
def test_one_empty_or_missing_value_is_refused(tmp_path, key):
    partial = {**MPPI, key: None}
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, with_profile("mppi", partial)))
    missing = {k: v for k, v in MPPI.items() if k != key}
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, with_profile("mppi", missing)))


def test_an_empty_profile_that_is_not_picked_is_fine():
    assert load_params().eta_profile == "rpp"


# ---- 알 수 없는 이름 · 키는 거절 ----

@pytest.mark.parametrize("name", ["dwb", "RPP", "", 1, None, ["rpp"]])
def test_an_unknown_profile_name_is_refused(tmp_path, name):
    with pytest.raises(ValueError, match="eta_profile"):
        load_params(write(tmp_path, {**SHIPPED, "eta_profile": name}))


def test_a_profile_name_without_profiles_is_refused_unless_rpp(tmp_path):
    with pytest.raises(ValueError, match="eta_profile"):
        load_params(write(tmp_path, {**old_file(), "eta_profile": "mppi"}))


def test_rpp_cannot_be_listed_again_under_profiles(tmp_path):
    data = {**SHIPPED, "eta_profiles": {**SHIPPED["eta_profiles"], "rpp": MPPI}}
    with pytest.raises(ValueError, match="rpp"):
        load_params(write(tmp_path, data))


@pytest.mark.parametrize("key", ["nav_speed_mps", "nav_pass_m", "stall_s", "speed"])
def test_a_profile_may_hold_only_profile_keys(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, with_profile("mppi", {**MPPI, key: 0.1})))


@pytest.mark.parametrize("bad", [[], "mppi", {"mppi": [0.8]}, {"mppi": None}])
def test_profiles_must_map_names_to_values(tmp_path, bad):
    with pytest.raises(ValueError, match="eta_profiles"):
        load_params(write(tmp_path, {**SHIPPED, "eta_profiles": bad}))
