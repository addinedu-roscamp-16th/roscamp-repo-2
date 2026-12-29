"""estop 시험 공용 fixture. ROS는 가져오지 않는다."""
import pytest
from estop.state import EStopCore, StateFile


class Published(list):
    """발행한 값을 쌓고, 발행 순간 디스크에 있던 값을 disk에 나란히 쌓는다."""

    def __init__(self, store):
        super().__init__()
        self._store = store
        self.disk = []

    def __call__(self, value):
        self.disk.append(self._store.load())
        self.append(value)


@pytest.fixture
def make_core(tmp_path):
    def make(clock=None, path=None, log=None):
        store = StateFile(path or tmp_path / "estop_state.json")
        published = Published(store)
        core = EStopCore(store, clock or (lambda: 1_000), published,
                         log=log or (lambda msg: None))
        return core, published
    return make


def _serve_released(make_core, read_timeout_s=3.0):
    """해제된 상태의 core로 서버를 127.0.0.1:0에 띄운다. (core, published, server, thread)"""
    import threading

    from estop.http_api import make_http_server
    core, published = make_core()
    core.start()
    reply = core.release("setup", core.value.stamp_ns)
    assert reply.accepted
    server = make_http_server(core, "127.0.0.1", 0, read_timeout_s)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return core, published, server, thread


@pytest.fixture
def served(make_core):
    from estop.http_api import close_http_server
    core, published, server, thread = _serve_released(make_core)
    yield core, published, server.server_address[1]
    close_http_server(server)
    thread.join(5)


@pytest.fixture
def served_stopped(make_core):
    from estop.http_api import close_http_server
    core, published, server, thread = _serve_released(make_core)
    core.request_stop("ADMIN")
    yield core, published, server.server_address[1]
    close_http_server(server)
    thread.join(5)


@pytest.fixture
def ros_node(tmp_path):
    """EStopNode 공장. 만든 노드는 시험이 끝나면 close() · destroy_node()."""
    rclpy = pytest.importorskip("rclpy")
    pytest.importorskip("fleet_interfaces")
    from estop.estop_node import EStopNode
    from rclpy.parameter import Parameter

    if not rclpy.ok():
        rclpy.init()
    nodes = []

    def make(state_file=None, http_host="127.0.0.1", http_port=0):
        node = EStopNode(parameter_overrides=[
            Parameter("state_file", value=str(state_file or tmp_path / "s.json")),
            Parameter("http_host", value=http_host),
            Parameter("http_port", value=http_port),
        ])
        nodes.append(node)
        return node

    yield make
    for node in nodes:
        node.close()
        node.destroy_node()
    rclpy.try_shutdown()
