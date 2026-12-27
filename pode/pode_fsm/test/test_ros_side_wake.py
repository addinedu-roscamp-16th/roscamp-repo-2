"""보조 노드 실행기: 콜백 뒤 빈 wait set을 다시 짜지 않고, 콜백 차례와 다른 스레드의 깨움은 그대로다."""
import threading
import time

import pytest

pytest.importorskip("rclpy")

import rclpy  # noqa: E402
import rclpy.executors as executors  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.node import Node  # noqa: E402
from std_msgs.msg import Int32  # noqa: E402

from pode_fsm.node import SelfWakeSkip, SideNode  # noqa: E402


class _Guard:
    def __init__(self):
        self.triggers = 0
        self.handle = "h"

    def trigger(self):
        self.triggers += 1


def test_skips_only_the_spin_thread():
    guard = _Guard()
    wake = SelfWakeSkip(guard)
    wake.spin_ident = threading.get_ident()
    wake.trigger()
    assert guard.triggers == 0
    other = threading.Thread(target=wake.trigger)
    other.start()
    other.join()
    assert guard.triggers == 1
    assert wake.handle == "h"  # 나머지는 원래 깨우개 것


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not pred():
        time.sleep(0.01)
    return pred()


def test_side_node_runs_every_message_in_order_with_fewer_wait_sets(monkeypatch, rclpy_session):
    # rclpy_session: 도메인 · LOCALHOST가 안전할 때만 돈다(토픽을 실제로 주고받는다)
    ctx = Context()
    rclpy.init(context=ctx)
    owner = Node("wake_owner", context=ctx)
    side = SideNode(owner, "wake")
    got = []
    side.node.create_subscription(Int32, "wake_probe", lambda m: got.append(m.data), 100)
    waits = []
    real = executors._rclpy

    class Counting:
        def __getattr__(self, name):
            return getattr(real, name)

        def WaitSet(self, *a):  # noqa: N802 - rclpy 이름 그대로
            if threading.current_thread() is side._thread:
                waits.append(1)
            return real.WaitSet(*a)

    monkeypatch.setattr(executors, "_rclpy", Counting())
    side.start()
    pub = owner.create_publisher(Int32, "wake_probe", 100)
    try:
        assert _wait(lambda: pub.get_subscription_count() == 1)
        time.sleep(0.3)
        waits.clear()
        for k in range(20):
            pub.publish(Int32(data=k))
            time.sleep(0.03)
        assert _wait(lambda: len(got) == 20)
        assert got == list(range(20))
        # 메시지마다 wait set 하나(빈 것을 한 번 더 짜면 40쯤)
        assert len(waits) <= 25
        # 다른 스레드에서 만든 일도 깨워서 돈다
        done = threading.Event()
        side._executor.create_task(done.set)
        assert done.wait(2.0)
    finally:
        side.destroy()
        owner.destroy_node()
        ctx.try_shutdown()
