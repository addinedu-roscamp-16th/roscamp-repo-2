"""pode_fsm.launch.py 인자. launch 패키지는 필요하고 실행 중인 ROS 그래프는 필요 없다."""
import importlib.util
from pathlib import Path

import pytest

launch = pytest.importorskip("launch")
# 패키지 자체 launch/ 폴더가 없는 ROS launch 패키지를 빈 namespace로 가릴 수 있다
pytest.importorskip("launch.actions")

LAUNCH = Path(__file__).resolve().parents[1] / "launch" / "pode_fsm.launch.py"
REAL = Path(__file__).resolve().parents[3] / "tools" / "real_pode" / "real_pode.launch.py"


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


# ---- 교착 감시(fsm_watch) ----
def _load():
    spec = importlib.util.spec_from_file_location("pode_fsm_launch", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _started(watch: str):
    """launch가 실제로 만드는 것: (실행 파일 이름들, 이벤트 처리기 수, beat 파일 자리)."""
    module, context = _load(), launch.LaunchContext()
    context.launch_configurations.update({**defaults(), "fsm_watch": watch})
    out = []
    for action in module.generate_launch_description().entities:
        if isinstance(action, launch.actions.OpaqueFunction):
            for made in action.execute(context) or []:
                if isinstance(made, launch.actions.SetLaunchConfiguration):
                    made.execute(context)
                out.append(made)
    nodes = [a.node_executable for a in out if hasattr(a, "node_executable")]
    handlers = [a for a in out if isinstance(a, launch.actions.RegisterEventHandler)]
    return nodes, len(handlers), context.launch_configurations["fsm_beat_file"]


def test_the_hang_watch_is_off_by_default_and_adds_nothing():
    assert defaults()["fsm_watch"] == "false"
    assert _started("false") == (["pode_fsm_node"], 0, "")


def test_the_hang_watch_adds_one_watcher_and_one_exit_handler():
    nodes, handlers, beat = _started("true")
    assert nodes == ["pode_fsm_node", "pode_fsm_watch"] and handlers == 1
    assert beat.startswith("/dev/shm/pode_fsm_") and beat.endswith("_pode1")


def test_only_a_ticket_for_the_dead_process_restarts_it(tmp_path):
    """그냥 꺼진 것(오류, 사람이 끈 것)은 지금처럼 꺼진 채로 둔다."""
    from types import SimpleNamespace

    from pode_fsm.hang import write_ticket
    beat = tmp_path / "beat"
    again, context = _load()._again(str(beat)), launch.LaunchContext()
    event = SimpleNamespace(pid=11, cmd=["pode_fsm_node", "--ros-args"], cwd=None, env=None,
                            returncode=-9)
    assert again(event, context) is None
    write_ticket(beat, 12, 5.0, "x")
    assert again(event, context) is None
    write_ticket(beat, 11, 5.0, "x")
    event.returncode = 1  # 표를 쓴 뒤 감시가 끄기 전에 스스로 꺼졌다
    assert again(event, context) is None
    event.returncode = -9
    made = again(event, context)
    assert [type(a).__name__ for a in made] == ["RegisterEventHandler", "ExecuteProcess"]
    context._set_is_shutdown(True)
    assert again(event, context) is None


def test_a_ticket_left_by_an_earlier_run_is_removed_at_launch(tmp_path, monkeypatch):
    from pode_fsm.hang import read_ticket, write_ticket
    _, _, beat = _started("true")
    write_ticket(beat, 11, 5.0, "x")
    _started("true")
    assert read_ticket(beat) is None


def _killed_under_the_real_launch(tmp_path, ticket: bool = False, name: str = "pode_fsm_node"):
    """실물 launch의 '하나라도 끝나면 모두 내린다' 규칙 아래에서 pode_fsm 자리의 프로세스를 끈다: (띄운 횟수, 내려갔나)."""
    import os
    import signal
    import threading
    import time

    from pode_fsm.hang import beat_file_of, write_ticket
    pytest.importorskip("yaml")
    spec = importlib.util.spec_from_file_location("real_pode_launch", REAL)
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    ns, pids = f"t{os.getpid()}", tmp_path / "pids"
    beat = str(beat_file_of(ns))
    fsm = launch.actions.ExecuteProcess(cmd=["sh", "-c", f"echo $$ >> {pids}; exec sleep 30"], name=name)
    service = launch.LaunchService(noninteractive=True)
    service.include_launch_description(launch.LaunchDescription([
        launch.actions.SetLaunchConfiguration("namespace", ns),
        launch.actions.SetLaunchConfiguration("fsm_watch", "true"),
        *_load()._watched(fsm, beat), launch.actions.ExecuteProcess(cmd=["sleep", "30"]),
        real.down_with_any(None)]))
    out = []

    def started() -> int:
        return len(pids.read_text().split()) if pids.exists() else 0

    def until(done) -> None:
        end = time.monotonic() + 10.0
        while not done() and time.monotonic() < end:
            time.sleep(0.05)

    def kill():
        until(lambda: started() == 1)
        pid = int(pids.read_text())
        if ticket:
            write_ticket(beat, pid, 5.0, "x")
        os.kill(pid, signal.SIGKILL)
        until(lambda: started() == 2 or service.context.is_shutdown or name == "pode_fsm_watch")
        time.sleep(1.0)
        out.extend([started(), service.context.is_shutdown])
        service.shutdown()
    thread = threading.Thread(target=kill)
    thread.start()
    try:
        service.run()
    finally:
        thread.join()
        Path(f"{beat}.restart").unlink(missing_ok=True)
    return tuple(out)


def test_the_real_launch_stays_up_when_the_watcher_restarts_the_fsm(tmp_path):
    assert _killed_under_the_real_launch(tmp_path, ticket=True) == (2, False)


def test_the_real_launch_still_goes_down_when_the_fsm_dies_by_itself(tmp_path):
    assert _killed_under_the_real_launch(tmp_path, ticket=False) == (1, True)


def test_the_real_launch_stays_up_when_the_watcher_itself_dies(tmp_path):
    """감시는 보조 프로그램이다. 죽어도 주행 묶음은 그대로 두고, 감시는 다시 띄우지 않는다."""
    assert _killed_under_the_real_launch(tmp_path, name="pode_fsm_watch") == (1, False)
