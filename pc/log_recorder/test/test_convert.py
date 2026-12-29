import json

from builtin_interfaces.msg import Time
from fleet_interfaces.msg import FleetEvent, RobotState
from geometry_msgs.msg import PoseStamped
from rcl_interfaces.msg import Log
from std_msgs.msg import Header, String

from log_recorder.convert import MAX_SKEW_NS, pick_ts, sanitize, to_jsonable

RECV = 1_800_000_000 * 10**9


def t(ns):
    return Time(sec=ns // 10**9, nanosec=ns % 10**9)


def test_robot_state_to_json():
    d = to_jsonable(RobotState(robot_id="pode1", battery=0.5))
    assert d["robot_id"] == "pode1" and d["pose"]["x"] == 0.0
    json.dumps(d, allow_nan=False)


def test_nan_and_inf_become_strings():
    d = to_jsonable(RobotState(battery=float("nan"), obstacle_x=float("inf")))
    assert d["battery"] == "NaN" and d["obstacle_x"] == "Infinity"
    assert sanitize(float("-inf")) == "-Infinity"
    json.dumps(d, allow_nan=False)


def test_nul_char_replaced():
    assert to_jsonable(FleetEvent(detail="a\x00b"))["detail"] == "a�b"


def test_bytes_and_arrays_become_jsonable():
    assert sanitize(b"\x01\xff") == "01ff"
    assert sanitize((1, 2)) == [1, 2]
    import array
    assert sanitize(array.array("d", [1.0, 2.0])) == [1.0, 2.0]


def test_pick_ts_header():
    ns = RECV - 10**9
    d = to_jsonable(PoseStamped(header=Header(stamp=t(ns))))
    assert pick_ts(d, RECV) == (ns, "header")


def test_pick_ts_stamp_field():
    ns = RECV - 10**9
    d = to_jsonable(FleetEvent(stamp=t(ns)))
    assert pick_ts(d, RECV) == (ns, "stamp")


def test_pick_ts_zero_stamp_uses_recv():
    assert pick_ts(to_jsonable(FleetEvent()), RECV) == (RECV, "recv")


def test_pick_ts_sim_time_uses_recv():
    d = to_jsonable(FleetEvent(stamp=t(100 * 10**9)))
    assert pick_ts(d, RECV) == (RECV, "recv")
    assert MAX_SKEW_NS == 3600 * 10**9


def test_pick_ts_log_stamp():
    ns = RECV - 5 * 10**9
    assert pick_ts(to_jsonable(Log(stamp=t(ns))), RECV) == (ns, "stamp")


def test_pick_ts_no_stamp_uses_recv():
    assert pick_ts(to_jsonable(String(data="x")), RECV) == (RECV, "recv")
