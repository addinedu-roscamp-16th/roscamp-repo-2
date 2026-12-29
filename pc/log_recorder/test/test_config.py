from pathlib import Path

import pytest
from fleet_core.common.contract import load_contract

from log_recorder.config import ConfigError, load_config, parse_config

PKG = Path(__file__).resolve().parents[1]
CONTRACT = load_contract(PKG.parents[1] / "interfaces/fleet_interfaces/contract.yaml")


def default_specs():
    return load_config(PKG / "config/topics.yaml", CONTRACT)


def spec_named(name):
    return next(s for s in default_specs() if s.name == name)


def test_default_config_expands_to_15():
    specs = default_specs()
    assert len(specs) == 15
    assert {s.name for s in specs if s.key == "robot_state"} == {
        "/pode1/state", "/pode2/state", "/pode3/state"}
    assert "/fleet/heartbeat" not in {s.name for s in specs}
    assert next(s for s in specs if s.name == "/rosout").min_level == 30


def test_qos_comes_from_contract():
    s = spec_named("/central/events")
    assert (s.qos.reliability, s.qos.depth) == ("reliable", 50)


def test_state_flag_from_yaml_not_qos():
    specs = parse_config({"topics": [{"key": "robot_state"}]}, CONTRACT)
    assert specs and all(s.qos.reliability == "best_effort" and s.state is False for s in specs)
    assert all(s.state for s in default_specs() if s.key == "robot_state")


def test_over_50_rejected():
    topics = [{"name": f"/t{i}", "type": "std_msgs/msg/String", "qos": "EVENT"} for i in range(51)]
    with pytest.raises(ConfigError, match=r"51.*50"):
        parse_config({"topics": topics}, CONTRACT)


def test_max_topics_above_hard_limit_rejected():
    with pytest.raises(ConfigError, match="60"):
        parse_config({"max_topics": 60, "topics": [{"key": "events"}]}, CONTRACT)


def test_lower_max_topics_applies():
    import yaml
    data = yaml.safe_load((PKG / "config/topics.yaml").read_text(encoding="utf-8"))
    data["max_topics"] = 10
    with pytest.raises(ConfigError, match="10"):
        parse_config(data, CONTRACT)


def test_duplicate_topic_rejected():
    data = {"topics": [{"key": "events"},
                       {"name": "/central/events", "type": "fleet_interfaces/msg/FleetEvent", "qos": "EVENT"}]}
    with pytest.raises(ConfigError, match="/central/events"):
        parse_config(data, CONTRACT)


def test_unknown_key_rejected():
    with pytest.raises(ConfigError, match="nope"):
        parse_config({"topics": [{"key": "nope"}]}, CONTRACT)


def test_service_key_rejected():
    with pytest.raises(ConfigError, match="report_trip"):
        parse_config({"topics": [{"key": "report_trip"}]}, CONTRACT)


def test_name_entry_needs_type_and_qos():
    with pytest.raises(ConfigError, match="type"):
        parse_config({"topics": [{"name": "/x", "qos": "EVENT"}]}, CONTRACT)
    with pytest.raises(ConfigError, match="qos"):
        parse_config({"topics": [{"name": "/x", "type": "std_msgs/msg/String"}]}, CONTRACT)


def test_name_with_placeholder_rejected():
    with pytest.raises(ConfigError, match="/{pode}/x"):
        parse_config({"topics": [{"name": "/{pode}/x", "type": "std_msgs/msg/String", "qos": "EVENT"}]}, CONTRACT)


def test_min_level_only_for_log_type():
    with pytest.raises(ConfigError, match="min_level"):
        parse_config({"topics": [{"name": "/x", "type": "std_msgs/msg/String",
                                  "qos": "EVENT", "min_level": 30}]}, CONTRACT)


def test_unknown_field_rejected():
    with pytest.raises(ConfigError, match="stat"):
        parse_config({"topics": [{"key": "events", "stat": True}]}, CONTRACT)
