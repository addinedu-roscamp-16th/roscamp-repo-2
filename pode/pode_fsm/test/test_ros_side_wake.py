"""보조 노드 실행기: 콜백 뒤 빈 wait set을 다시 짜지 않고, 콜백 차례와 다른 스레드의 깨움은 그대로다."""
import threading
import time

import pytest

pytest.importorskip("rclpy")

import rclpy  # noqa: E402
import rclpy.executors as executors  # noqa: E402
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.task import Future  # noqa: E402
from std_msgs.msg import Int32  # noqa: E402

import pode_fsm.node as fsm_node  # noqa: E402
from pode_fsm.node import SelfWakeSkip, SideNode  # noqa: E402


class _Guard:
    def __init__(self):
        self.triggers = 0
        self.handle = "h"

    def trigger(self):
        self.triggers += 1


def _handler(wake):
    wake.trigger()


def test_skips_only_the_handler_on_the_spin_thread():
    guard = _Guard()
    wake = SelfWakeSkip(guard, _handler.__code__)
    wake.spin_ident = threading.get_ident()
    _handler(wake)  # 스핀 스레드의 handler: 건너뛴다
    assert guard.triggers == 0
    wake.trigger()  # 스핀 스레드라도 handler 밖(일 만들기 · 노드 추가): 당긴다
    assert guard.triggers == 1
    other = threading.Thread(target=_handler, args=(wake,))  # 다른 스레드: 당긴다
    other.start()
    other.join()
    assert guard.triggers == 2
    assert wake.handle == "h"  # 나머지는 원래 깨우개 것
    plain = SelfWakeSkip(guard)  # skip이 없으면 아무것도 건너뛰지 않는다
    plain.spin_ident = threading.get_ident()
    _handler(plain)
    assert guard.triggers == 3


def test_the_rclpy_handler_code_is_found():
    """지금 rclpy에서 handler를 찾는다(못 찾으면 줄이는 효과가 없어지고 동작은 원래대로다)."""
    assert fsm_node._HANDLER_CODE is not None and fsm_node._HANDLER_CODE.co_name == "handler"


def test_an_executor_without_the_private_guard_is_left_as_it_is(monkeypatch):
    """rclpy가 _guard를 없애거나 이름을 바꾸면 깨우개를 감싸지 않고 원래대로 돈다(노드가 죽지 않는다)."""
    class _Bare:
        def __init__(self, context=None):
            self.added = []

        def add_node(self, node):
            self.added.append(node)

    class _Owner:
        context = None

        def get_name(self):
            return "bare_owner"

        def get_namespace(self):
            return "/"

    class _SideNodeStub:
        def get_name(self):
            return "bare_side"

    monkeypatch.setattr(fsm_node, "SingleThreadedExecutor", _Bare)
    monkeypatch.setattr(fsm_node, "Node", lambda *a, **k: _SideNodeStub())
    side = SideNode(_Owner(), "bare")
    assert side._wake is None and not hasattr(side._executor, "_guard")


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


def _side(name, before_start=None):
    ctx = Context()
    rclpy.init(context=ctx)
    owner = Node(f"{name}_owner", context=ctx)
    side = SideNode(owner, name)
    if before_start is not None:
        before_start(side)
    side.start()
    time.sleep(0.3)  # 시작 때 당긴 깨우개를 실행기가 다 쓰고 wait에 든 뒤에 시험한다
    return ctx, owner, side


def _close(ctx, owner, side):
    side.destroy()
    owner.destroy_node()
    ctx.try_shutdown()


def test_a_task_made_on_the_spin_thread_runs_without_another_event(rclpy_session):
    """스핀 스레드에서 돈 일 A가 일 B를 만들면 B도 곧 돈다(다른 메시지 · 타이머가 없어도)."""
    ctx, owner, side = _side("wake_task")
    try:
        done = threading.Event()
        side._executor.create_task(lambda: side._executor.create_task(done.set))
        assert done.wait(2.0)
    finally:
        _close(ctx, owner, side)


def test_a_node_added_on_the_spin_thread_gets_its_timer_without_another_event(rclpy_session):
    """스핀 스레드에서 노드를 더하면 그 노드의 타이머가 다음 wait set에 든다."""
    ctx, owner, side = _side("wake_add")
    extra = Node("wake_add_extra", context=ctx)
    fired = threading.Event()
    extra.create_timer(0.05, fired.set)
    try:
        side._executor.create_task(lambda: side._executor.add_node(extra))
        assert fired.wait(2.0)
    finally:
        side._executor.remove_node(extra)
        extra.destroy_node()
        _close(ctx, owner, side)


def test_without_the_handler_code_the_side_node_runs_as_before(monkeypatch, rclpy_session):
    """handler를 못 찾은 판: 건너뛰지 않고 메시지 · 일 · 종료가 원래대로 돈다."""
    monkeypatch.setattr(fsm_node, "_HANDLER_CODE", None)
    ctx, owner, side = _side("wake_plain")
    got = []
    side.node.create_subscription(Int32, "wake_plain_probe", lambda m: got.append(m.data), 10)
    pub = owner.create_publisher(Int32, "wake_plain_probe", 10)
    try:
        assert side._wake._skip is None
        assert _wait(lambda: pub.get_subscription_count() == 1)
        for k in range(5):
            pub.publish(Int32(data=k))
        assert _wait(lambda: got == list(range(5)))
        done = threading.Event()
        side._executor.create_task(lambda: side._executor.create_task(done.set))
        assert done.wait(2.0)
    finally:
        _close(ctx, owner, side)
    assert not side._thread.is_alive() or _wait(lambda: not side._thread.is_alive())


def test_a_resumed_async_callback_frees_its_group_for_a_waiting_message(rclpy_session):
    """비동기 콜백이 기다리던 것을 받아 끝나면(콜백 그룹 해제), 같은 그룹에서 기다리던 메시지가 곧 돈다.
    해제를 알리는 깨우개는 handler가 당겨 건너뛰지만, 그 뒤 wait set을 새로 짜므로 다른 사건이 없어도 된다."""
    gate, got, started = Future(), [], threading.Event()

    def add_subs(side):
        group = MutuallyExclusiveCallbackGroup()

        async def slow(msg):
            started.set()
            await gate
            got.append(("a", msg.data))

        side.node.create_subscription(Int32, "wake_group_a", slow, 10, callback_group=group)
        side.node.create_subscription(Int32, "wake_group_b", lambda m: got.append(("b", m.data)), 10,
                                      callback_group=group)

    ctx, owner, side = _side("wake_group", add_subs)
    pub_a = owner.create_publisher(Int32, "wake_group_a", 10)
    pub_b = owner.create_publisher(Int32, "wake_group_b", 10)
    try:
        assert _wait(lambda: pub_a.get_subscription_count() == 1 and pub_b.get_subscription_count() == 1)
        pub_a.publish(Int32(data=1))
        assert started.wait(2.0)
        pub_b.publish(Int32(data=2))  # 그룹이 바빠 아직 돌지 않는다
        time.sleep(0.3)
        assert got == []
        gate.set_result(True)  # 다른 스레드에서 풀어 준다
        assert _wait(lambda: got == [("a", 1), ("b", 2)], 2.0)
    finally:
        _close(ctx, owner, side)
