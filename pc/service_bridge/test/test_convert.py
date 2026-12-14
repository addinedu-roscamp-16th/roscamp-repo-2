"""ROS 요청 → core 자료형 변환."""
import pytest

pytest.importorskip("fleet_interfaces")

from builtin_interfaces.msg import Time  # noqa: E402
from fleet_interfaces.msg import OrderItem, RobotStatus, RobotStatusArray  # noqa: E402
from fleet_interfaces.srv import Reinstate, ReportCommand, ReportEvent, ReportTrip  # noqa: E402
from service_bridge.ros import convert  # noqa: E402


def test_report_in_sums_same_kind():
    req = ReportTrip.Request(trip_id="t", report_epoch=7, report_n=1, status="FILLING",
                             placed=[OrderItem(kind="mentos", count=1), OrderItem(kind="mentos", count=1)])
    assert convert.report_in(req).placed == {"mentos": 2}


def test_robots_renames_order_id():
    msg = RobotStatusArray(robots=[RobotStatus(
        robot_id="pode1", fsm_state="MOVING", fault="NONE", order_id="T-1",
        battery=50.0, x=1.5, y=2.5)])
    out = convert.robots(msg)
    assert out == [{"robot_id": "pode1", "fsm_state": "MOVING", "fault": "NONE",
                    "battery": 50.0, "x": 1.5, "y": 2.5, "trip_id": "T-1", "kind": "",
                    "fault_reason": ""}]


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
