"""관리 명령 보내기: DB가 안 될 때 낡은 목록으로 5번 · 창을 넘겨 보내지 않음 (가짜 시계, ROS 없이)."""
import pytest
from unittest import mock

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from service_bridge.core.admin_commands import SendItem  # noqa: E402
from service_bridge.core.db import DbHolder  # noqa: E402
from service_bridge.ros import command_sender as cs  # noqa: E402


class _Client:
    def __init__(self):
        self.sent = 0

    def service_is_ready(self):
        return True

    def call_async(self, req):
        self.sent += 1
        f = mock.Mock()
        f.done.return_value = False
        return f

    def remove_pending_request(self, f):
        pass


class _Pool:
    def connection(self, timeout):
        raise RuntimeError("pool timeout")


def _sender(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(cs, "time", mock.Mock(monotonic=lambda: clock[0]))
    monkeypatch.setattr(cs, "retry_delay", lambda a: 1.0)
    monkeypatch.setattr(cs, "convert", mock.Mock())
    p = _Pool()
    s = cs.CommandSender(mock.Mock(), DbHolder.fixed(p, p, "", mode="NORMAL"), contract=None)
    s._guard = mock.Mock()
    client = _Client()
    s._clients = {"force_partial": client}
    item = SendItem("R-1", "force_partial", "T-1", False)
    s._rows["R-1"] = cs._Row(item, inherited=False, db=s._db.current())
    return s, client, item, clock


def _run(s, clock, secs, read_fails=True):
    for step in range(int(secs / cs.FAST_SEC)):
        clock[0] += cs.FAST_SEC
        s._fast()
        if s._guard.trigger.called:
            s._guard.trigger.reset_mock()
            s._tick()
        if step % int(cs.TICK_SEC / cs.FAST_SEC) == 0:
            s._tick()


def test_reads_failing_do_not_resend_past_the_window_or_five_tries(monkeypatch):
    s, client, item, clock = _sender(monkeypatch)
    s._read_ok, s._read_at, s._items = True, clock[0], [item]  # 한 번 읽고 보낸 뒤 DB가 끊김
    s._send([item])
    _run(s, clock, 60)
    assert client.sent <= cs.MAX_TRIES
    # 마지막으로 읽은 뒤 1.5 TICK이 지나면 더는 보내지 않는다
    assert client.sent <= 2


def test_failing_finish_write_does_not_resend_past_five_tries(monkeypatch):
    s, client, item, clock = _sender(monkeypatch)
    row = s._rows["R-1"]
    row.tries = cs.MAX_TRIES  # 5번 다 씀. 마무리 쓰기가 계속 실패함
    s._send([item])
    expired = SendItem("R-1", "force_partial", "T-1", True)
    s._finish_rows([expired])
    s._send([expired])
    assert client.sent == 0 and "R-1" in s._rows
