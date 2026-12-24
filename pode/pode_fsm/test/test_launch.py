"""pode_fsm.launch.py 인자. launch 패키지는 필요하고 실행 중인 ROS 그래프는 필요 없다."""
import importlib.util
from pathlib import Path

import pytest

launch = pytest.importorskip("launch")
# 패키지 자체 launch/ 폴더가 없는 ROS launch 패키지를 빈 namespace로 가릴 수 있다
pytest.importorskip("launch.actions")

LAUNCH = Path(__file__).resolve().parents[1] / "launch" / "pode_fsm.launch.py"


def defaults() -> dict:
    spec = importlib.util.spec_from_file_location("pode_fsm_launch", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = launch.LaunchContext()
    out = {}
    for action in module.generate_launch_description().entities:
        if isinstance(action, launch.actions.DeclareLaunchArgument):
            out[action.name] = launch.utilities.perform_substitutions(
                context, action.default_value)
    return out


def test_lock_boundary_paths_use_the_through_controller_by_default():
    """pode_nav_config가 FollowPath 옆에 FollowPathThrough를 올리고, 빈 값이면 끈다."""
    assert defaults()["through_controller_id"] == "FollowPathThrough"


def test_the_horizon_cap_defaults_to_the_fsm_params():
    """더 느린 로봇은 자기 속도를 여기 넘긴다(RPP가 잠금 경계 제한을 속도로 쓰므로 제한이 로봇 속도보다 높으면 안 된다)."""
    from pode_fsm.core import FsmParams
    assert float(defaults()["horizon_cap_mps"]) == FsmParams().horizon_cap_mps


def test_no_motion_is_off_by_default():
    """설계 4.5: 동작 없음은 실행 인자 no_motion 하나로 켠다. 기본은 꺼짐(실주행)."""
    assert defaults()["no_motion"] == "false"


def test_the_no_motion_argument_reaches_the_node_parameter():
    text = LAUNCH.read_text(encoding="utf-8")
    assert '"no_motion": ParameterValue(LaunchConfiguration("no_motion"), value_type=bool)' \
        in text


def test_the_move_plan_reads_the_kept_path_by_default_and_reaches_the_node():
    assert defaults()["move_plan_source_topic"] == "plan_kept"
    text = LAUNCH.read_text(encoding="utf-8")
    assert '"move_plan_source_topic": ParameterValue(' in text


def test_the_follow_watch_args_default_to_the_fsm_params():
    """명령 유실 감지는 켜고(1.0 s) 다시 보내기는 끈다(0)."""
    from pode_fsm.core import FsmParams
    d, p = defaults(), FsmParams()
    assert float(d["follow_lost_detect_s"]) == p.follow_lost_detect_s == 1.0
    assert float(d["follow_watch_s"]) == p.follow_watch_s == 0.0
    assert int(d["follow_resend_max"]) == p.follow_resend_max == 2


def test_the_start_pose_check_is_on_by_default_and_reaches_the_node():
    """시작 자리 확인(G11)은 기본 켬(12-07), loc_trust:=false로 끈다."""
    d = defaults()
    assert d["loc_trust"] == "true" and d["loc_trust_recover"] == "true"
    text = LAUNCH.read_text(encoding="utf-8")
    for name, kind in (("loc_trust", "bool"), ("loc_trust_recover", "bool"),
                       ("loc_trust_slots", "str"), ("loc_trust_threshold", "float")):
        assert f'"{name}": ParameterValue(LaunchConfiguration("{name}"), value_type={kind})' \
            in text


def test_the_cpu_switches_are_off_by_default_and_reach_the_node():
    d = defaults()
    assert (d["pose_relay_topic"], d["lean_timers"]) == ("", "false")
    text = LAUNCH.read_text(encoding="utf-8")
    assert '"pose_relay_topic": ParameterValue(' in text
    assert '"lean_timers": ParameterValue(LaunchConfiguration("lean_timers"), value_type=bool)' \
        in text


def test_amcl_refresh_is_off_by_default_and_reaches_the_node():
    assert defaults()["amcl_refresh"] == "false"
    assert '"amcl_refresh": ParameterValue(' in LAUNCH.read_text(encoding="utf-8")


def test_hold_last_pose_is_off_by_default_and_reaches_the_node():
    assert defaults()["hold_last_pose"] == "false"
    assert '"hold_last_pose": ParameterValue(' in LAUNCH.read_text(encoding="utf-8")


def test_early_yield_is_off_by_default_and_reaches_the_node():
    assert defaults()["early_yield"] == "false"
    assert '"early_yield": ParameterValue(' in LAUNCH.read_text(encoding="utf-8")


def test_vision_link_is_off_by_default_and_reaches_the_node():
    assert defaults()["vision_link"] == "false"
    assert '"vision_link": ParameterValue(' in LAUNCH.read_text(encoding="utf-8")
