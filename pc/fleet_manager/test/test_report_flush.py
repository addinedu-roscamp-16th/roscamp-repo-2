"""보고 보내기(Hello · ReportTrip · ReportOrder, IR-41)와 /fleet/robots 주기 검사.

ROS 그래프 없이 노드 메서드만 부른다.
"""
import time
from collections import deque
from functools import partial
from types import SimpleNamespace

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.comm_log import NULL_COMM_LOG, CommLog  # noqa: E402
from fleet_core.common.commands import ReportOrderCmd, ReportTripCmd  # noqa: E402
from fleet_interfaces.srv import Hello, ReportCommand, ReportOrder, ReportTrip  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from fleet_manager.open_trips import ListAsk, ListCaller  # noqa: E402
from fleet_manager.report_queue import COMMAND, EVENT, HELLO, ORDER, TRIP, ReportQueue  # noqa: E402
from rclpy.task import Future  # noqa: E402


class _ReportClient:
    """call_async가 답 없는 future를 내고 보낸 요청과 지운 요청을 적는다."""

    def __init__(self):
        self.sent = []
        self.requests = []
        self.removed = []

    def service_is_ready(self):
        return True

    def call_async(self, request):
        future = Future()
        self.sent.append(future)
        self.requests.append(request)
        return future

    def remove_pending_request(self, future):
        self.removed.append(future)


def report_node(limit=4, comm=None):
    events = []
    infos = []
    warnings = []
    applied = []
    logs = SimpleNamespace(warning=warnings.append, info=infos.append)
    node = SimpleNamespace(
        _reports=ReportQueue("boot-1", 1.0, 10.0, 3.0, limit, rand=lambda: 0.5),
        _report_clients={HELLO: _ReportClient(), TRIP: _ReportClient(), ORDER: _ReportClient(),
                         COMMAND: _ReportClient(), EVENT: _ReportClient()},
        _comm=comm if comm is not None else NULL_COMM_LOG,
        _pending={}, _not_ready_logged=set(), command_reports=deque(), infos=infos,
        _open_trips=ListCaller(1.0, 10.0, 3.0, rand=lambda: 0.5),
        _fleet_boot_id="boot-1", warnings=warnings, applied=applied,
        core=SimpleNamespace(on_report_applied=lambda o, r: applied.append((o, r))),
        get_logger=lambda: logs,
        _now=lambda: node.now, now=0.0,
        _dispatch=lambda command, now: events.append(command.code), events=events,
        _post=lambda handler, *args: handler(*args))  # 받은 편지함을 바로 비운 것과 같다
    node._report_answered = partial(FleetManagerNode._report_answered, node)
    node._drop_reports = partial(FleetManagerNode._drop_reports, node)
    return node


class _FakeLogger:
    def __init__(self, sink):
        self._sink = sink

    def warning(self, msg):
        self._sink.append(msg)


class _FakeNode:
    """CommLog가 읽는 만큼만 흉내 낸 노드 (test_comm_log.py 모양)."""

    def __init__(self, params=None):
        self.params = dict(params or {})
        self.warnings = []

    def get_name(self):
        return "fleet_manager"

    def get_logger(self):
        return _FakeLogger(self.warnings)

    def has_parameter(self, n):
        return n in self.params

    def declare_parameter(self, n, default):
        self.params[n] = default

    def get_parameter(self, n):
        return SimpleNamespace(value=self.params[n])


def comm_lines(node_params=None):
    """sink에 줄을 모으는 실제 CommLog. 반환 (log, lines)."""
    lines = []
    log = CommLog(_FakeNode(node_params), mode=lambda: "NORMAL", boot_id="b", sink=lines,
                  thread=False)
    return log, lines


class _BrokenClient(_ReportClient):
    def call_async(self, request):
        raise RuntimeError("rcl error")


def answer(future, response):
    future.set_result(response)


def hello(node, now=0.0):
    FleetManagerNode._flush_reports(node, now)
    answer(node._report_clients[HELLO].sent[-1], Hello.Response(accepted=True, epoch=7))


def shipped(order_id="O-001"):
    return ReportOrderCmd(order_id, "pode1", "SHIPPED", {"A": 1}, {}, "")


def test_the_first_epoch_starts_asking_for_the_open_trips():
    """재시작 복구(RQ-F1): Hello로 처음 epoch를 받으면 그 epoch로 목록 부르기를 시작한다."""
    node = report_node()
    caller = node._open_trips
    caller.on_board(["O-1"])
    assert caller.due(0.0, True) is None, "not before an epoch"
    hello(node)
    assert caller.due(time.monotonic(), True) == ListAsk(1, 7)  # 노드는 목록 시각을 monotonic으로 셈


def test_assigned_goes_to_the_bridge_after_hello():
    node = report_node()
    FleetManagerNode._dispatch(node, ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}), 0.0)
    FleetManagerNode._flush_reports(node, 0.0)
    assert [len(c.sent) for c in node._report_clients.values()] == [1, 0, 0, 0, 0]   # hello만
    answer(node._report_clients[HELLO].sent[0], Hello.Response(accepted=True, epoch=7))
    FleetManagerNode._flush_reports(node, 0.1)
    [req] = node._report_clients[TRIP].requests
    assert (req.trip_id, req.status, req.report_epoch, req.report_n) == ("T-1", "ASSIGNED", 7, 1)


def test_shipped_reaches_central_after_the_bridge_accepts():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    assert node._report_clients[ORDER].sent == [], "central waits for the bridge"
    [req] = node._report_clients[TRIP].requests
    assert (req.trip_id, req.status) == ("O-001", "SHIPPED")
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 0.2)
    [req] = node._report_clients[ORDER].requests
    assert (req.order_id, req.status) == ("O-001", "SHIPPED")
    answer(node._report_clients[ORDER].sent[0], ReportOrder.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 5.0)
    assert [len(c.sent) for c in node._report_clients.values()] == [1, 1, 1, 0, 0]
    assert node.events == [] and node._pending == {}


def test_a_final_answer_is_handed_to_the_core():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True, result="APPLIED"))
    FleetManagerNode._flush_reports(node, 0.2)
    assert node.applied == [("O-001", "APPLIED")]
    assert len(node._report_clients[ORDER].requests) == 1


def test_a_late_report_is_warned_handed_over_and_not_sent_to_central():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0],
           ReportTrip.Response(accepted=True, result="LATE_REPORT"))
    FleetManagerNode._flush_reports(node, 0.2)
    assert node.applied == [("O-001", "LATE_REPORT")]
    [line] = node.warnings
    assert "LATE_REPORT" in line
    assert node._report_clients[ORDER].requests == []


def test_a_false_final_answer_is_not_handed_over():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=False, result=""))
    assert node.applied == []


def test_a_refused_order_report_raises_the_event():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 0.2)
    answer(node._report_clients[ORDER].sent[0], ReportOrder.Response(accepted=False, reason="ORDER_STATE"))
    assert node.events == ["ORDER_REPORT_REFUSED"]
    FleetManagerNode._flush_reports(node, 20.0)
    assert len(node._report_clients[ORDER].sent) == 1, "a refused report is not sent again"


def test_a_not_ready_order_report_is_sent_again_without_an_event():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 0.2)
    answer(node._report_clients[ORDER].sent[0],
           ReportOrder.Response(accepted=False, reason="NOT_READY"))
    assert node.events == []
    FleetManagerNode._flush_reports(node, 1.3)
    assert len(node._report_clients[ORDER].requests) == 2
    answer(node._report_clients[ORDER].sent[1], ReportOrder.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 20.0)
    assert node.events == [] and node._pending == {}
    assert len(node._report_clients[ORDER].requests) == 2


def test_not_ready_is_logged_once_per_order_not_every_retry():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True))
    now = 0.2
    for i in range(3):  # 세 번 NOT_READY
        FleetManagerNode._flush_reports(node, now)
        answer(node._report_clients[ORDER].sent[i],
               ReportOrder.Response(accepted=False, reason="NOT_READY"))
        now += 20.0
    assert len([m for m in node.infos if "NOT_READY" in m]) == 1
    assert node.events == []


def test_the_refused_event_text_omits_an_empty_reason():
    details = []
    node = report_node()
    node._dispatch = lambda command, now: details.append(command.detail)
    hello(node)
    FleetManagerNode._flush_reports(node, 0.0)
    node._reports.add(shipped())
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[TRIP].sent[0], ReportTrip.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 0.2)
    answer(node._report_clients[ORDER].sent[0], ReportOrder.Response(accepted=False))
    assert len(details) == 1 and "reason=" not in details[0]



def test_a_request_past_the_reply_limit_is_removed_from_its_client():
    node = report_node()
    client = node._report_clients[HELLO]
    FleetManagerNode._flush_reports(node, 0.0)
    FleetManagerNode._flush_reports(node, 2.9)
    assert client.removed == []
    FleetManagerNode._flush_reports(node, 3.0)
    assert client.removed == client.sent[:1]
    assert node._pending == {}


def test_a_failed_reply_keeps_the_report_for_sending_again():
    node = report_node()
    hello(node)
    FleetManagerNode._dispatch(node, shipped(), 0.0)
    FleetManagerNode._flush_reports(node, 0.0)
    client = node._report_clients[TRIP]
    client.sent[0].set_exception(RuntimeError("bridge went away"))
    FleetManagerNode._flush_reports(node, 0.9)
    assert len(client.sent) == 1, "the first interval is 1 s"
    FleetManagerNode._flush_reports(node, 1.0)
    assert len(client.sent) == 2
    assert client.requests[1].report_n == client.requests[0].report_n, "the same report again"


@pytest.mark.parametrize("bad", ["0.0", "-5.0", ".inf"])
def test_a_robots_rate_that_is_not_positive_is_refused(bad):
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]", "-p", f"robots_hz:={bad}"])
    try:
        with pytest.raises(ValueError, match="robots_hz"):
            FleetManagerNode()
    finally:
        rclpy.shutdown()


def test_command_result_goes_to_the_bridge_after_hello():
    node = report_node()
    FleetManagerNode.report_command(node, "r-1", "force_partial", "T-1", "ACCEPTED")
    FleetManagerNode._flush_reports(node, 0.0)
    assert node._report_clients[COMMAND].requests == []   # hello 전에는 보내지 않는다
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    [req] = node._report_clients[COMMAND].requests
    assert (req.request_id, req.result) == ("r-1", "ACCEPTED")


def test_command_result_is_sent_again_after_a_false_answer():
    node = report_node()
    FleetManagerNode.report_command(node, "r-1", "force_partial", "T-1", "ACCEPTED")
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[COMMAND].sent[0], ReportCommand.Response(accepted=False))
    node.now = 1.1
    FleetManagerNode._flush_reports(node, 1.1)
    assert [r.request_id for r in node._report_clients[COMMAND].requests] == ["r-1", "r-1"]


def test_command_result_is_not_sent_again_after_an_accepted_answer():
    node = report_node()
    FleetManagerNode.report_command(node, "r-1", "force_partial", "T-1", "ACCEPTED")
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[COMMAND].sent[0], ReportCommand.Response(accepted=True))
    node.now = 5.0
    FleetManagerNode._flush_reports(node, 5.0)
    assert len(node._report_clients[COMMAND].requests) == 1


def test_command_result_without_request_id_is_kept_locally_only():
    node = report_node()
    FleetManagerNode.report_command(node, "", "lock", "pode1", "ACCEPTED")
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    assert len(node.command_reports) == 1
    assert node._report_clients[COMMAND].requests == []


# ---- 사건 알림 ReportEvent (C-09a) ----
from fleet_core.common.commands import EventOut  # noqa: E402
from fleet_interfaces.srv import ReportEvent  # noqa: E402
from fleet_manager.report_queue import CommandReport, EventReport  # noqa: E402


def event_node():
    node = report_node()
    node._report_clients[EVENT] = _ReportClient()
    published = []
    node._events_pub = SimpleNamespace(publish=published.append)
    node.published = published
    node._log_event = lambda event: None
    node._queue_event = partial(FleetManagerNode._queue_event, node)
    return node


def test_warn_event_goes_to_the_bridge_after_hello_and_to_the_topic():
    node = event_node()
    FleetManagerNode._dispatch(
        node, EventOut("ERROR", "SWAP_FAILED", "arm2: failed", "pode1", trip_id="T-9"), 0.0)
    assert len(node.published) == 1  # 토픽은 그대로
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    [req] = node._report_clients[EVENT].requests
    assert isinstance(req, ReportEvent.Request)
    assert (req.level, req.source, req.code, req.robot_id, req.trip_id, req.detail) == (
        "ERROR", "pode1", "SWAP_FAILED", "pode1", "T-9", "arm2: failed")
    assert len(req.event_id) == 36  # UUID
    answer(node._report_clients[EVENT].sent[0], ReportEvent.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 30.0)
    assert len(node._report_clients[EVENT].requests) == 1


def test_info_event_stays_on_the_topic_only():
    node = event_node()
    FleetManagerNode._dispatch(node, EventOut("INFO", "ORDER_BOUND", "x", "pode1"), 0.0)
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    assert node._report_clients[EVENT].requests == []


def test_mode_switched_is_the_one_info_event_sent_to_the_bridge():
    """MODE_SWITCHED(INFO)는 브리지 모드 전환 절차(C-15)가 끝을 판정하는 근거라 ReportEvent로도 보낸다."""
    node = event_node()
    FleetManagerNode._dispatch(
        node, EventOut("INFO", "MODE_SWITCHED", "mode=TEST epoch=2 open_trips=0 offline="), 0.0)
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    [req] = node._report_clients[EVENT].requests
    assert (req.level, req.source, req.code, req.robot_id) == (
        "INFO", "fleet_manager", "MODE_SWITCHED", "")
    assert len(node.published) == 1


def test_refused_event_is_sent_again_with_the_same_id():
    node = event_node()
    FleetManagerNode._dispatch(node, EventOut("WARN", "COMM_LOST", "x", "pode1"), 0.0)
    hello(node)
    FleetManagerNode._flush_reports(node, 0.1)
    answer(node._report_clients[EVENT].sent[0], ReportEvent.Response(accepted=False))
    FleetManagerNode._flush_reports(node, 2.0)
    first, again = node._report_clients[EVENT].requests
    assert again.event_id == first.event_id


def test_a_send_error_fails_only_that_request():
    """call_async 예외 하나가 같은 틱의 다른 보고를 막지 않고, 그 요청만 실패로 다시 보낸다."""
    node = event_node()
    hello(node)
    calls = {"n": 0}
    client = node._report_clients[EVENT]
    original = client.call_async

    def broken_once(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("rcl error")
        return original(request)
    client.call_async = broken_once
    FleetManagerNode._dispatch(node, EventOut("WARN", "COMM_LOST", "x", "pode1"), 0.1)
    FleetManagerNode._dispatch(node, ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    assert len(node._report_clients[TRIP].requests) == 1
    assert client.requests == [] and node._pending.keys() == {
        k for k, (kind, _) in node._pending.items() if kind == TRIP}
    FleetManagerNode._flush_reports(node, 1.5)
    assert len(client.requests) == 1


# ---- 통신 기록 줄 (TT-103) ----
def test_each_kind_writes_answer():
    log, lines = comm_lines()
    node = report_node(comm=log)
    hello(node)
    node._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    node._reports.add(shipped("O-1"))
    node._reports.add_command(CommandReport("r-1", "force_partial", "T-1", "ACCEPTED", "", "", 0.0))
    node._reports.add_event(EventReport("e-1", "WARN", "COMM_LOST", "x", "pode1", "", "", 0.0))
    FleetManagerNode._flush_reports(node, 0.1)
    for future in node._report_clients[TRIP].sent:   # T-1과 O-1(주문 보고는 ReportTrip이 먼저)
        answer(future, ReportTrip.Response(accepted=True))
    answer(node._report_clients[COMMAND].sent[0], ReportCommand.Response(accepted=True))
    answer(node._report_clients[EVENT].sent[0], ReportEvent.Response(accepted=True))
    FleetManagerNode._flush_reports(node, 0.2)
    answer(node._report_clients[ORDER].sent[0], ReportOrder.Response(accepted=True))
    srv = [ln for ln in lines if ln.get("kind") == "srv"]
    assert sorted((ln["name"], ln["ref"], ln["phase"], ln["result"]) for ln in srv
                  if ln["phase"] == "answer") == sorted([
        ("hello", "boot-1", "answer", "OK"), ("report_trip", "T-1#7.1", "answer", "OK"),
        ("report_trip", "O-1#7.2", "answer", "OK"),   # ref = trip_id#report_epoch.report_n
        ("report_order", "O-1", "answer", "OK"), ("report_command", "r-1", "answer", "OK"),
        ("report_event", "e-1", "answer", "OK")])
    assert all(ln["limit_ms"] == 3000 and ln["target"] == "" for ln in srv)


def test_timeout_writes_drop_and_removes():
    log, lines = comm_lines()
    node = report_node(comm=log)
    FleetManagerNode._flush_reports(node, 0.0)
    future = node._report_clients[HELLO].sent[0]
    FleetManagerNode._flush_reports(node, 3.0)
    assert [(ln["name"], ln["phase"], ln["result"]) for ln in lines if ln.get("phase") == "drop"] == [
        ("hello", "drop", "TIMEOUT")]
    assert node._report_clients[HELLO].removed[:1] == [future]


def test_late_answer_after_timeout_adds_no_line():
    log, lines = comm_lines()
    node = report_node(comm=log)
    FleetManagerNode._flush_reports(node, 0.0)
    future = node._report_clients[HELLO].sent[0]
    FleetManagerNode._flush_reports(node, 3.0)
    count = len(lines)
    answer(future, Hello.Response(accepted=True, epoch=7))
    assert len(lines) == count


def test_not_ready_writes_one_line():
    log, lines = comm_lines()
    node = report_node(comm=log)
    node._report_clients[HELLO].service_is_ready = lambda: False
    FleetManagerNode._flush_reports(node, 0.0)
    FleetManagerNode._flush_reports(node, 1.0)
    ready = [ln for ln in lines if ln.get("phase") == "ready"]
    assert [(ln["name"], ln["result"]) for ln in ready] == [("hello", "NOT_READY")]
    assert node._report_clients[HELLO].sent == []


def test_reset_drops_pending_as_resync():
    log, lines = comm_lines()
    node = report_node(comm=log)
    FleetManagerNode._flush_reports(node, 0.0)
    future = node._report_clients[HELLO].sent[0]
    [key] = list(node._pending)
    FleetManagerNode._drop_reports(node, [key], "RESYNC")
    assert [(ln["name"], ln["phase"], ln["result"]) for ln in lines if ln.get("phase") == "drop"] == [
        ("hello", "drop", "RESYNC")]
    assert node._report_clients[HELLO].removed == [future] and node._pending == {}


def test_call_async_error_writes_no_line():
    log, lines = comm_lines()
    node = report_node(comm=log)
    node._report_clients[TRIP] = _BrokenClient()
    hello(node)
    FleetManagerNode._dispatch(node, ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}), 0.1)
    FleetManagerNode._flush_reports(node, 0.1)
    assert len(node.warnings) == 1
    assert [ln for ln in lines if ln.get("name") == "report_trip"] == []


def test_reports_still_go_with_comm_log_off():
    log, lines = comm_lines({"comm_log": False})
    node = report_node(comm=log)
    hello(node)
    assert node._reports.epoch == 7 and lines == []
