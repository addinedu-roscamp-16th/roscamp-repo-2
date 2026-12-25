"""시작 자리 의심(G11): 로봇은 LOCALIZING으로 남아 goal을 받지 않고(test_zone_wait_localizing),
관제는 RobotState.detail의 START_POSE_SUSPECT를 운영자 경보(ERROR 사건)로 낸다."""
from fleet_core.common.commands import EventOut
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.manager import FleetManager

SITE = load_fleet_map("v7")
SUSPECT = "START_POSE_SUSPECT score=0.31<0.60 at (0.12, 0.10, 90 deg)"


def _core():
    core = FleetManager(SITE, load_params(), ["pode1", "pode2"], lambda: 0.0)
    return core


def _events(out, code):
    return [o for o in out if isinstance(o, EventOut) and o.code == code]


def test_a_start_pose_suspect_note_raises_an_operator_alert():
    core = _core()
    core.on_robot_note("pode1", SUSPECT)
    assert _events(core.tick(), "START_POSE_SUSPECT") == [
        EventOut("ERROR", "START_POSE_SUSPECT",
                 f"{SUSPECT}; no goals until it is placed right", "pode1")]


def test_a_recovered_note_is_a_warning():
    core = _core()
    core.on_robot_note("pode1", "START_POSE_RECOVERED score=0.95 at (0.38, 0.10, 90 deg)")
    assert _events(core.tick(), "START_POSE_RECOVERED") == [
        EventOut("WARN", "START_POSE_RECOVERED",
                 "START_POSE_RECOVERED score=0.95 at (0.38, 0.10, 90 deg)", "pode1")]


def test_a_restarted_fsm_note_is_a_warning():
    """로봇이 교착으로 멈춘 pode_fsm을 스스로 다시 띄웠다(감시 켬일 때만)."""
    core = _core()
    note = "FSM_RESTARTED pode_fsm 4827 got no heartbeat for 5.2 s while the watcher did"
    core.on_robot_note("pode1", note)
    assert _events(core.tick(), "FSM_RESTARTED") == [
        EventOut("WARN", "FSM_RESTARTED", note, "pode1")]
