"""config/dock.yaml · params.py · contract 시험."""
import pytest
import yaml
from conftest import CONTRACT, PKG
from pode_dock.contract import load_contract, robot_from_namespace
from pode_dock.params import DockParams, param_defaults, parse_dock_markers


def _yaml_params():
    with open(PKG / "config" / "dock.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["/**"]["ros__parameters"]


def test_yaml_matches_params_table():
    values = _yaml_params()
    defaults = param_defaults()
    assert set(values) == set(defaults)
    for name, default in defaults.items():
        # ROS는 int와 float를 다른 형으로 본다. 같은 형이어야 노드가 뜬다
        assert type(values[name]) is type(default), name
        assert values[name] == default, name
    DockParams(**values)


def test_safety_values_are_not_loosened():
    p = DockParams(**_yaml_params())
    assert p.max_linear <= 0.03 and p.reverse_speed <= 0.03
    assert p.max_angular_side <= 0.15 and p.max_angular_park <= 0.25
    assert p.odom_timeout_s <= 0.5 and p.image_timeout_s <= 0.3
    assert p.forward_tol_m <= 0.005 and p.lateral_tol_m <= 0.005


def test_parse_dock_markers():
    assert parse_dock_markers([]) == {}
    assert parse_dock_markers(["WORK:1", " OUTBOUND : 3 "]) == {"WORK": 1, "OUTBOUND": 3}
    for bad in (["WORK"], ["WORK:4"], ["WORK:x"], [":1"], ["WORK:1", "WORK:2"]):
        with pytest.raises(ValueError):
            parse_dock_markers(bad)


def test_stop_measure_not_built_yet():
    with pytest.raises(ValueError):
        DockParams(side_approach="stop_measure")


def test_contract_dock_name():
    contract = load_contract(CONTRACT)
    assert contract.name("dock", pode="pode1") == "/pode1/dock"
    assert contract.type("dock") == "fleet_interfaces/action/Dock"
    pods = contract.placeholders["pode"]
    assert robot_from_namespace("/pode2", pods) == "pode2"
    with pytest.raises(ValueError):
        robot_from_namespace("/", pods)
    with pytest.raises(ValueError):
        robot_from_namespace("/pode9", pods)
