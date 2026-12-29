"""보조 노드 스레드: 신호로 context가 먼저 닫혀 wait set을 못 만들면 조용히 끝난다.

실행기 spin을 바꿔 그 예외를 바로 내게 한다(실제 SIGINT 경합은 재현하지 않는다)."""
import threading

import pytest

pytest.importorskip("rclpy")

import rclpy  # noqa: E402
from rclpy._rclpy_pybind11 import RCLError  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.node import Node  # noqa: E402

from pode_fsm.node import SideNode  # noqa: E402

CLOSED = ("failed to initialize wait set: the given context is not valid, either rcl_init() "
          "was not called or rcl_shutdown() was called.")


def _run_side(monkeypatch, shut_first: bool):
    ctx = Context()
    rclpy.init(context=ctx)
    owner = Node("side_owner", context=ctx)
    side = SideNode(owner, "probe")
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda a: errors.append(a.exc_value))

    def spin():
        if shut_first:
            ctx.try_shutdown()
        raise RCLError(CLOSED)

    monkeypatch.setattr(side._executor, "spin", spin)
    side.start()
    side._thread.join(2.0)
    assert not side._thread.is_alive()
    if ctx.ok():
        side.destroy()
        owner.destroy_node()
        ctx.try_shutdown()
    return errors


def test_closed_context_ends_thread_quietly(monkeypatch):
    assert _run_side(monkeypatch, shut_first=True) == []


def test_error_with_open_context_is_not_hidden(monkeypatch):
    errors = _run_side(monkeypatch, shut_first=False)
    assert len(errors) == 1 and isinstance(errors[0], RCLError)
