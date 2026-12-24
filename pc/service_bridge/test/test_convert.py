"""ROS 요청 → core 자료형 변환."""
import json
import math

import pytest

pytest.importorskip("fleet_interfaces")

from builtin_interfaces.msg import Time  # noqa: E402
from fleet_interfaces.msg import EStop, OrderItem, RobotStatus, RobotStatusArray  # noqa: E402
from fleet_interfaces.srv import (ConfirmClear, ForceInput, Reinstate, ReportCommand, ReportEvent,  # noqa: E402
                                  ReportTrip)
from service_bridge.core.estop import EStopView  # noqa: E402
from service_bridge.ros import convert  # noqa: E402


def test_report_in_sums_same_kind():
    req = ReportTrip.Request(trip_id="t", report_epoch=7, report_n=1, status="FILLING",
                             placed=[OrderItem(kind="mentos", count=1), OrderItem(kind="mentos", count=1)])
    assert convert.report_in(req).placed == {"mentos": 2}


def test_robots_renames_order_id():
    msg = RobotStatusArray(robots=[RobotStatus(
        robot_id="pode1", fsm_state="MOVING", fault="NONE", order_id="T-1",
        battery=50.0, x=1.5, y=2.5, yaw=0.25)])
    out = convert.robots(msg)
    assert out == [{"robot_id": "pode1", "fsm_state": "MOVING", "fault": "NONE",
                    "battery": 50.0, "x": 1.5, "y": 2.5, "yaw": 0.25, "trip_id": "T-1", "kind": "",
                    "fault_reason": "", "mode": "", "forced": [], "lock": False}]


def test_robots_yaw_is_float():
    out = convert.robots(RobotStatusArray(robots=[RobotStatus(robot_id="pode1", yaw=-math.pi)]))
    assert type(out[0]["yaw"]) is float and out[0]["yaw"] == -math.pi


def test_robots_nonfinite_become_null():
    msg = RobotStatusArray(robots=[
        RobotStatus(robot_id="pode1", battery=math.inf, x=math.nan, y=-math.inf, yaw=math.nan),
        RobotStatus(robot_id="pode2", battery=50.0, x=0.12, y=0.103, yaw=1.5)])
    out = convert.robots(msg)
    assert [out[0][k] for k in ("battery", "x", "y", "yaw")] == [None, None, None, None]
    assert (out[1]["battery"], out[1]["x"], out[1]["y"], out[1]["yaw"]) == (50.0, 0.12, 0.103, 1.5)
    json.dumps(out, allow_nan=False)   # 예외 없음


def test_robots_carry_the_kind():
    msg = RobotStatusArray(robots=[RobotStatus(robot_id="pode1", kind="POD"),
                                   RobotStatus(robot_id="arm_ship", kind="ARM")])
    assert [r["kind"] for r in convert.robots(msg)] == ["POD", "ARM"]


def test_robots_carry_the_fault_reason():
    msg = RobotStatusArray(robots=[RobotStatus(
        robot_id="pode1", kind="POD", fault="NONE", fault_reason="BASKET_CHECK")])
    assert convert.robots(msg)[0]["fault_reason"] == "BASKET_CHECK"


def test_report_in_carries_stamp():
    req = ReportTrip.Request(trip_id="t", stamp=Time(sec=1764000000, nanosec=500_000_000))
    assert convert.report_in(req).stamp == "2025-11-24T16:00:00.500000+00:00"
    assert convert.report_in(ReportTrip.Request(stamp=Time(sec=1764000000))).stamp == \
        "2025-11-24T16:00:00+00:00"


def test_command_in_copies_fields():
    """여섯 칸이 이름 그대로 옮겨지고 stamp만 ISO 문자열로 바뀐다 (칸이 빠지면 DB에 빈 값이 들어감)."""
    req = ReportCommand.Request(
        request_id="R-1", command="set_lock", target="pode1", result="ACCEPTED",
        reason="NONE", detail="d", stamp=Time(sec=1764000000, nanosec=500_000_000))
    got = convert.command_in(req)
    assert (got.request_id, got.command, got.target, got.result, got.reason, got.detail) == \
        ("R-1", "set_lock", "pode1", "ACCEPTED", "NONE", "d")
    assert got.stamp == "2025-11-24T16:00:00.500000+00:00"


def test_event_in_copies_fields():
    """ReportEvent 여덟 칸이 이름 그대로 옮겨지고 stamp만 ISO 문자열로 바뀐다 (C-09a)."""
    req = ReportEvent.Request(
        event_id="E-1", level="ERROR", source="pode1", code="SWAP_FAILED", robot_id="pode1",
        trip_id="T-1", detail="d", stamp=Time(sec=1764000000))
    got = convert.event_in(req)
    assert (got.event_id, got.level, got.source, got.code, got.robot_id, got.trip_id,
            got.detail) == ("E-1", "ERROR", "pode1", "SWAP_FAILED", "pode1", "T-1", "d")
    assert got.stamp == "2025-11-24T16:00:00+00:00"


def test_command_request_mark_missing():
    r = convert.command_request("TripCommand", "R", "T-1", {"a": 1})
    assert list(r.mark_missing) == [OrderItem(kind="a", count=1)]
    assert list(convert.command_request("TripCommand", "R", "T-1").mark_missing) == []


def test_command_request_reinstate_carries_basket():
    r = convert.command_request("Reinstate", "R", "pode1", basket="NONE")
    assert isinstance(r, Reinstate.Request)
    assert (r.robot_id, r.basket, r.request_id, r.note) == ("pode1", "NONE", "R", "")


def test_command_request_confirm_clear_carries_zones():
    req = convert.command_request("ConfirmClear", "rid-1", "pode2", zone_ids=("HALL", "WORK_DOCK"))
    assert isinstance(req, ConfirmClear.Request)
    assert (req.robot_id, list(req.zone_ids), req.request_id) == ("pode2", ["HALL", "WORK_DOCK"], "rid-1")
    assert req.note == "관리자 화면 운행 복귀 확인"


def test_force_input_request_and_robot_mode_forced():
    """시험 강제 입력(TM-13): 접수한 kind · key · value를 ForceInput에 그대로, 로봇 줄에 mode · forced."""
    r = convert.command_request("ForceInput", "R", "arm_ship",
                                force={"kind": "CONDITION", "key": "swap_fail", "value": "TAKE_FULL"})
    assert isinstance(r, ForceInput.Request)
    assert (r.request_id, r.robot_id, r.kind, r.key, r.value) == \
        ("R", "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL")
    msg = RobotStatusArray(robots=[RobotStatus(robot_id="pode1", mode="TEST",
                                               forced=["nav_fail", "ERROR"])])
    got = convert.robots(msg)[0]
    assert (got["mode"], got["forced"]) == ("TEST", ["nav_fail", "ERROR"])
    assert isinstance(got["forced"], list)


def test_robots_carry_the_lock():
    msg = RobotStatusArray(robots=[RobotStatus(robot_id="pode1", lock=False),
                                   RobotStatus(robot_id="pode2", lock=True)])
    assert [r["lock"] for r in convert.robots(msg)] == [False, True]


def test_estop_view_from_msg():
    m = EStop(active=True, source="TABLET", stamp=Time(sec=7, nanosec=9))
    assert convert.estop(m) == EStopView(True, "TABLET", (7, 9))
