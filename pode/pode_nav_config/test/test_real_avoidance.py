"""실물 launch(tools/real_pode)의 LiDAR 회피 연결(12-16): avoidance 인자 off · observe · drive, start.sh AVOID."""
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

launch = pytest.importorskip("launch")
pytest.importorskip("launch_ros")

REPO = Path(__file__).resolve().parents[3]
KIT = REPO / "tools" / "real_pode"


@pytest.fixture(scope="module")
def real():
    spec = importlib.util.spec_from_file_location("real_pode_launch", KIT / "real_pode.launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def context(**configs):
    ctx = launch.LaunchContext()
    ctx.launch_configurations.update({"namespace": "pode1", **configs})
    return ctx


def switch(real, mode):
    ctx = context(avoidance=mode)
    for action in real._avoid_switch(ctx):
        action.visit(ctx)
    return ctx.launch_configurations["cmd_vel_output"], ctx.launch_configurations["avoidance_switch"]


def test_the_default_is_off_and_changes_nothing(real):
    assert switch(real, "off") == ("cmd_vel", "false")
    assert real._avoidance(context(avoidance="off")) == []


def test_observe_keeps_nav2_on_the_wheels(real):
    assert switch(real, "observe") == ("cmd_vel", "false")


def test_drive_puts_nav2_behind_the_selector_and_turns_the_fsm_switch_on(real):
    assert switch(real, "drive") == ("cmd_vel_nav", "true")


def test_the_mode_reaches_nav2_and_the_fsm(real):
    assert "cmd_vel_output" in real.NAV2_ARGS
    assert "avoidance_switch" in real.FSM_ARGS


@pytest.mark.parametrize("mode", ["ture", "on", "1"])
def test_an_unknown_mode_stops_the_launch(real, mode):
    with pytest.raises(ValueError, match="avoidance"):
        real._avoid_switch(context(avoidance=mode))


def test_avoidance_refuses_the_wall_band_filter_on_the_same_topic(real):
    with pytest.raises(ValueError, match="narrow_strips"):
        real._avoid_switch(context(avoidance="observe", narrow_strips="0,0,1,1"))
    assert switch(real, "off") == ("cmd_vel", "false")


def test_the_bolt_filter_is_found_in_the_repo_on_the_pc(real):
    import avoid_nodes  # real_pode.launch.py가 KIT를 sys.path에 넣는다
    assert avoid_nodes.bolt_filter_path() == REPO / "pode" / "podeamr" / "lidar_filtered_pub.py"


def parts(real, mode, **more):
    pytest.importorskip("ament_index_python")
    from ament_index_python.packages import PackageNotFoundError
    try:
        return real._avoidance(context(avoidance=mode, **more))
    except PackageNotFoundError:
        pytest.skip("pode_avoidance is not built")


def text(part):
    from launch.utilities import perform_substitutions, normalize_to_list_of_substitutions
    return perform_substitutions(context(), normalize_to_list_of_substitutions(part))


def include_args(include):
    return {text(k): text(v) for k, v in include.launch_arguments}


@pytest.mark.parametrize("mode, motion, selector", [("observe", "0", False), ("drive", "1", True)])
def test_the_avoidance_parts(real, mode, motion, selector):
    from launch.actions import ExecuteProcess, IncludeLaunchDescription
    from launch_ros.actions import Node
    out = parts(real, mode)
    [bolt] = [a for a in out if isinstance(a, ExecuteProcess) and not isinstance(a, Node)]
    cmd = " ".join(text(part) for part in bolt.cmd)
    assert "/scan:=/pode1/scan" in cmd and "/scan_filtered:=/pode1/scan_filtered" in cmd
    [avoid] = [a for a in out if isinstance(a, IncludeLaunchDescription)]
    given = include_args(avoid)
    assert given["enable_motion"] == motion and given["isolated_zone_approved"] == motion
    assert given["external_selector_ready"] == ("true" if selector else "false")
    assert given["scan_topic"] == "scan_filtered" and given["namespace"] == "pode1"
    assert bool([a for a in out if isinstance(a, Node)]) is selector


@pytest.mark.parametrize("mode, selector", [("observe", False), ("drive", True)])
def test_avoidance_host_pc_leaves_only_the_selector_on_the_robot(real, mode, selector):
    # 12-17: 볼트 거르기와 회피 노드는 PC(avoid_pc.sh)가 띄운다
    from launch.actions import ExecuteProcess, IncludeLaunchDescription
    from launch_ros.actions import Node
    out = parts(real, mode, avoidance_host="pc", avoid_core="3")
    assert not [a for a in out if isinstance(a, IncludeLaunchDescription)]
    assert not [a for a in out if isinstance(a, ExecuteProcess) and not isinstance(a, Node)]
    assert bool([a for a in out if isinstance(a, Node)]) is selector


def test_an_unknown_avoidance_host_stops_the_launch(real):
    with pytest.raises(ValueError, match="avoidance_host"):
        real._avoidance(context(avoidance="drive", avoidance_host="cloud"))


def start(env, *args):
    clean = {k: v for k, v in os.environ.items()
             if k not in ("AVOID", "AVOID_HOST", "CLEANER", "NO_MOTION", "PEER_ROBOTS")}
    return subprocess.run(["bash", str(KIT / "start.sh"), *args], env={**clean, **env},
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("env, message", [
    ({"AVOID": "yes"}, "bad AVOID"),
    ({"AVOID": "drive", "CLEANER": "1"}, "does not take CLEANER=1"),
    ({"AVOID_HOST": "pc"}, "AVOID_HOST=pc needs AVOID"),
    ({"AVOID": "drive", "AVOID_HOST": "cloud"}, "bad AVOID_HOST"),
])
def test_start_refuses_bad_avoid_choices(env, message):
    done = start(env, "pode1", "0.12", "0.10", "1.5708")
    assert done.returncode == 2 and message in done.stdout


def test_start_refuses_avoid_without_motion():
    done = start({"AVOID": "observe", "NO_MOTION": "1"}, "pode1")
    assert done.returncode == 2 and "does not take AVOID" in done.stdout


def test_start_passes_avoid_to_the_launch():
    text = (KIT / "start.sh").read_text(encoding="utf-8")
    assert 'extra+=(avoidance:="${13}")' in text and '"$goal" "$avoid"' in text
