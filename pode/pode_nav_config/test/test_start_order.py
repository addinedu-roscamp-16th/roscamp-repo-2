"""start_order.py: action 서버가 보이기 전에는 lifecycle manager를 켜지 않는다(G12).

rclpy로 가짜 manager(manage_nodes)와 늦게 뜨는 가짜 compute_path_keep을 띄운다. ROS 2와
nav2_msgs가 필요하다."""
import importlib.util
import threading
import time
import uuid
from pathlib import Path

import pytest

rclpy = pytest.importorskip("rclpy")
from nav2_msgs.action import ComputePathToPose  # noqa: E402
from nav2_msgs.srv import ManageLifecycleNodes  # noqa: E402
from rclpy.action import ActionServer  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[1] / "launch" / "start_order.py"


def _module():
    spec = importlib.util.spec_from_file_location("start_order", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def ros():
    rclpy.init()
    ns = "/t_gate_" + uuid.uuid4().hex[:8]  # 같은 도메인의 다른 시험과 섞이지 않게
    helper = rclpy.create_node("helper", namespace=ns)
    executor = MultiThreadedExecutor()
    executor.add_node(helper)
    spinner = threading.Thread(target=executor.spin, daemon=True)
    spinner.start()
    yield ns, helper, executor
    executor.shutdown()
    helper.destroy_node()
    rclpy.try_shutdown()


def _manager(helper, calls, success=True, reset_ok=True, answer_after_s=0.0):
    """success가 목록이면 STARTUP마다 차례로 그 값을 돌려준다. RESET은 reset_ok.
    answer_after_s만큼 늦게 답한다(manager가 노드를 켜는 데 오래 걸리는 것)."""
    answers = list(success) if isinstance(success, (list, tuple)) else None

    def handle(request, response):
        calls.append((time.monotonic(), request.command))
        time.sleep(answer_after_s)
        if request.command != ManageLifecycleNodes.Request.STARTUP:
            response.success = reset_ok
        else:
            response.success = answers.pop(0) if answers is not None else success
        return response
    return helper.create_service(ManageLifecycleNodes,
                                 "lifecycle_manager_navigation/manage_nodes", handle)


class Log:
    """logger 흉내: 수준별로 글을 모은다."""

    def __init__(self):
        self.lines = []

    def __getattr__(self, level):
        return lambda text: self.lines.append((level, text))


def _gate(ns, executor, result, delay_s=0.0, module=None, logger=None, stopped=None,
          faults=None, sent=None):
    # launch에서는 launch_ros의 노드다. 여기서는 helper와 같은 executor가 spin한다
    node = rclpy.create_node("gate", namespace=ns)
    executor.add_node(node)
    if faults is not None:
        _faulty(node, faults, sent)
    work = (module or _module()).start_after_server
    more = () if stopped is None else (stopped,)
    thread = threading.Thread(target=lambda: result.append(work(
        node, f"{ns}/compute_path_keep", f"{ns}/lifecycle_manager_navigation", delay_s,
        logger or node.get_logger(), *more)), daemon=True)
    thread.start()
    return node, thread


def test_the_manager_starts_only_after_the_action_server_is_up(ros):
    ns, helper, executor = ros
    calls, result = [], []
    _manager(helper, calls)
    node, thread = _gate(ns, executor, result)
    time.sleep(3.0)
    assert calls == [], "the manager must wait for compute_path_keep"
    up = time.monotonic()
    server = ActionServer(helper, ComputePathToPose, "compute_path_keep",
                          lambda handle: ComputePathToPose.Result())
    thread.join(timeout=15.0)
    assert result == [True]
    [(when, command)] = calls
    assert when >= up and command == ManageLifecycleNodes.Request.STARTUP
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


STARTUP = ManageLifecycleNodes.Request.STARTUP
RESET = ManageLifecycleNodes.Request.RESET


def _server(helper):
    return ActionServer(helper, ComputePathToPose, "compute_path_keep",
                        lambda handle: ComputePathToPose.Result())


def test_a_failed_startup_is_reset_and_retried_until_it_succeeds(ros):
    """manager의 STARTUP이 실패하면 노드를 RESET하고 서버를 다시 본 뒤 다시 켠다."""
    ns, helper, executor = ros
    calls, result = [], []
    _manager(helper, calls, success=[False, True])
    server = _server(helper)
    node, thread = _gate(ns, executor, result)
    thread.join(timeout=20.0)
    assert result == [True]
    assert [c for _, c in calls] == [STARTUP, RESET, STARTUP]
    time.sleep(2.0)
    assert len(calls) == 3, "no second STARTUP after one succeeded"
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_the_server_is_checked_again_right_before_startup(ros):
    """서버를 본 뒤 manager를 기다리는 사이 서버가 내려가면(plan_keep respawn) 다시 기다린다."""
    ns, helper, executor = ros
    calls, result = [], []
    server = _server(helper)
    node, thread = _gate(ns, executor, result)
    time.sleep(2.0)  # 서버는 보였고 manager 서비스는 아직 없다
    server.destroy()
    time.sleep(1.0)
    _manager(helper, calls)
    time.sleep(3.0)
    assert calls == [], "STARTUP must wait while compute_path_keep is down"
    back = time.monotonic()
    server = _server(helper)
    thread.join(timeout=15.0)
    assert result == [True]
    [(when, command)] = calls
    assert when >= back and command == STARTUP
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_a_delay_is_kept_even_when_the_server_is_already_up(ros):
    ns, helper, executor = ros
    calls, result = [], []
    _manager(helper, calls)
    server = ActionServer(helper, ComputePathToPose, "compute_path_keep",
                          lambda handle: ComputePathToPose.Result())
    begun = time.monotonic()
    node, thread = _gate(ns, executor, result, delay_s=2.0)
    thread.join(timeout=15.0)
    assert result == [True]
    [(when, _)] = calls
    assert when - begun >= 2.0
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_stopping_the_launch_ends_the_wait_without_a_startup(ros):
    ns, helper, executor = ros
    calls, result = [], []
    _manager(helper, calls)
    node = rclpy.create_node("gate", namespace=ns)
    executor.add_node(node)
    stop = threading.Event()
    thread = threading.Thread(target=lambda: result.append(_module().start_after_server(
        node, f"{ns}/compute_path_keep", f"{ns}/lifecycle_manager_navigation", 0.0,
        node.get_logger(), stop.is_set)), daemon=True)
    thread.start()
    time.sleep(1.5)
    stop.set()
    thread.join(timeout=5.0)
    assert result == [False] and calls == []
    executor.remove_node(node)
    node.destroy_node()


def test_a_slow_startup_is_waited_for_and_never_sent_twice(ros):
    """manager가 오래 걸려도 같은 답을 기다린다. 시간 상한이 없으니 RESET도 둘째 STARTUP도 없다."""
    ns, helper, executor = ros
    calls, result, log = [], [], Log()
    _manager(helper, calls, answer_after_s=6.0)
    server = _server(helper)
    module = _module()
    module.CALL_TIMEOUT_S = 1.0  # 예전 코드의 상한(600초)을 짧게 해도 기다려야 한다
    node, thread = _gate(ns, executor, result, module=module, logger=log)
    thread.join(timeout=20.0)
    assert result == [True]
    time.sleep(2.0)
    assert [c for _, c in calls] == [STARTUP]
    assert any(level == "warning" and "startup" in text for level, text in log.lines)
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_a_failed_reset_stops_without_another_startup(ros):
    ns, helper, executor = ros
    calls, result, log = [], [], Log()
    _manager(helper, calls, success=[False, True], reset_ok=False)
    server = _server(helper)
    node, thread = _gate(ns, executor, result, logger=log)
    thread.join(timeout=15.0)
    assert result == [False]
    time.sleep(2.0)
    assert [c for _, c in calls] == [STARTUP, RESET]
    errors = [text for level, text in log.lines if level == "error"]
    assert any("stays off" in text and "restart" in text for text in errors)
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_stopping_the_launch_ends_the_wait_for_a_startup_answer(ros):
    ns, helper, executor = ros
    calls, result = [], []
    _manager(helper, calls, answer_after_s=8.0)
    server = _server(helper)
    stop = threading.Event()
    node, thread = _gate(ns, executor, result, stopped=stop.is_set)
    time.sleep(2.0)
    assert [c for _, c in calls] == [STARTUP]
    stop.set()
    thread.join(timeout=3.0)
    assert not thread.is_alive() and result == [False]
    assert [c for _, c in calls] == [STARTUP]
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


# ---- client 고장 넣기: 보낸 명령을 적고, 차례에 맞는 고장을 낸다 ----
class FakeFuture:
    """이미 끝난 future 흉내. result()는 answer()를 부른다."""

    def __init__(self, answer):
        self.answer = answer

    def done(self):
        return True

    def cancel(self):
        pass

    def result(self):
        return self.answer()


def _faulty(node, faults, sent):
    """node.create_client가 만든 client의 call_async를 바꾼다.
    faults: 명령 -> 차례별 고장 목록(None이면 진짜 요청). sent에 보낸 명령을 적는다."""
    make = node.create_client

    def create_client(*args, **kwargs):
        client = make(*args, **kwargs)
        real = client.call_async

        def call_async(request):
            sent.append(request.command)
            queue = faults.get(request.command, [])
            fault = queue.pop(0) if queue else None
            return fault(real, request) if fault else real(request)
        client.call_async = call_async
        return client
    node.create_client = create_client


def _raise_on_send(real, request):
    raise RuntimeError("send failed")


def _broken_answer(real, request):
    def answer():
        raise RuntimeError("no response")
    return FakeFuture(answer)


def _answer(success, then=lambda: None):
    """success로 답하는 고장. 답을 읽을 때 then()을 부른다."""
    def fault(real, request):
        def answer():
            then()
            return ManageLifecycleNodes.Response(success=success)
        return FakeFuture(answer)
    return fault


def _finish(server, executor, node):
    server.destroy()
    executor.remove_node(node)
    node.destroy_node()


def test_an_exception_for_the_startup_answer_stops_without_reset(ros):
    """STARTUP 답 대신 예외면 모름이다: RESET도 다시 STARTUP도 없이 ERROR로 멈춘다."""
    ns, helper, executor = ros
    calls, result, sent, log = [], [], [], Log()
    _manager(helper, calls)
    server = _server(helper)
    node, thread = _gate(ns, executor, result, logger=log,
                         faults={STARTUP: [_broken_answer]}, sent=sent)
    thread.join(timeout=15.0)
    assert result == [False]
    time.sleep(2.0)
    assert sent == [STARTUP] and calls == []
    assert any(level == "error" for level, _ in log.lines)
    _finish(server, executor, node)


def test_an_exception_for_the_reset_answer_stops(ros):
    ns, helper, executor = ros
    calls, result, sent, log = [], [], [], Log()
    _manager(helper, calls)
    server = _server(helper)
    node, thread = _gate(ns, executor, result, logger=log,
                         faults={STARTUP: [_answer(False)], RESET: [_broken_answer]}, sent=sent)
    thread.join(timeout=15.0)
    assert result == [False]
    time.sleep(2.0)
    assert sent == [STARTUP, RESET] and calls == []
    assert any(level == "error" for level, _ in log.lines)
    _finish(server, executor, node)


def test_a_stop_with_an_answered_startup_sends_no_reset(ros):
    """종료와 답이 겹쳐 future가 이미 끝났어도 종료를 먼저 본다."""
    ns, helper, executor = ros
    calls, result, sent = [], [], []
    _manager(helper, calls)
    server = _server(helper)
    node, thread = _gate(ns, executor, result, stopped=lambda: bool(sent),
                         faults={STARTUP: [_answer(False)]}, sent=sent)
    thread.join(timeout=15.0)
    assert result == [False]
    time.sleep(2.0)
    assert sent == [STARTUP] and calls == []
    _finish(server, executor, node)


def test_a_stop_while_reading_the_answer_sends_no_reset(ros):
    """새 요청(RESET) 바로 앞에서도 종료를 본다."""
    ns, helper, executor = ros
    calls, result, sent = [], [], []
    stop = threading.Event()
    _manager(helper, calls)
    server = _server(helper)
    node, thread = _gate(ns, executor, result, stopped=stop.is_set,
                         faults={STARTUP: [_answer(False, then=stop.set)]}, sent=sent)
    thread.join(timeout=15.0)
    assert result == [False]
    time.sleep(2.0)
    assert sent == [STARTUP] and calls == []
    _finish(server, executor, node)


def test_a_startup_that_cannot_be_sent_takes_the_reset_path(ros):
    """call_async 자체가 예외면 요청이 가지 않았으니 실패 답과 같다: RESET 뒤 다시 켠다."""
    ns, helper, executor = ros
    calls, result, sent = [], [], []
    _manager(helper, calls)
    server = _server(helper)
    node, thread = _gate(ns, executor, result,
                         faults={STARTUP: [_raise_on_send]}, sent=sent)
    thread.join(timeout=20.0)
    assert result == [True]
    assert sent == [STARTUP, RESET, STARTUP]
    assert [c for _, c in calls] == [RESET, STARTUP]
    _finish(server, executor, node)
