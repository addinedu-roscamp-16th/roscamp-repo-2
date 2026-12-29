"""주 노드의 QoS 이벤트 처리기를 끈 대신, 시작 때 모든 토픽이 상대와 QoS가 맞는지 본다.

rclpy는 발행자 · 구독마다 QoS가 맞지 않을 때 경고하는 처리기를 기본으로 붙인다. 이 처리기도
wait set에 들어가 주 실행기가 깨어날 때마다 비용이 든다. 그래서 주 노드에서는 끄고, 그 경고 대신
실물 launch처럼 띄운 노드의 토픽마다 실물 상대의 QoS로 (1) 호환 판정과 (2) 실제 연결을 본다.
새 토픽을 더하면 PEERS에 상대 QoS를 적어야 이 시험이 통과한다."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.msg")

from conftest import CONTRACT, wait_until  # noqa: E402
from pode_fsm.contract import load_contract, to_ros_qos  # noqa: E402
from rclpy.qos import (  # noqa: E402
    DurabilityPolicy,
    QoSCompatibility,
    QoSProfile,
    ReliabilityPolicy,
    qos_check_compatible,
    qos_profile_parameter_events,
    qos_profile_sensor_data,
)

C = load_contract(CONTRACT)
NS = "pode9"
# 실물 상대의 QoS(Nav2 Jazzy: costmap · map · mask는 reliable transient_local 1, controller의
# speed_limit 구독은 QoS(10) reliable volatile. RViz 마커는 기본 reliable volatile)
LATCHED_1 = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
RELIABLE_10 = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.VOLATILE)
# 토픽 → (pode_fsm 쪽, 메시지 형, 상대 QoS). 구독은 상대가 발행자, 발행은 상대가 구독이다
PEERS = {
    "/fleet/heartbeat": ("sub", "std_msgs.msg.Header", to_ros_qos(C.qos("heartbeat"))),
    "/fleet/robots": ("sub", "fleet_interfaces.msg.RobotStatusArray", to_ros_qos(C.qos("robots"))),
    f"/{NS}/local_costmap/costmap": ("sub", "nav_msgs.msg.OccupancyGrid", LATCHED_1),
    f"/{NS}/map": ("sub", "nav_msgs.msg.OccupancyGrid", LATCHED_1),
    f"/{NS}/keepout_filter_mask": ("sub", "nav_msgs.msg.OccupancyGrid", LATCHED_1),
    f"/{NS}/battery": ("sub", "sensor_msgs.msg.BatteryState", qos_profile_sensor_data),
    f"/{NS}/state": ("pub", "fleet_interfaces.msg.RobotState",
                     to_ros_qos(C.qos("robot_state"))),
    f"/{NS}/move_plan": ("pub", "fleet_interfaces.msg.MovePlan",
                         to_ros_qos(C.qos("move_plan"))),
    f"/{NS}/speed_limit": ("pub", "nav2_msgs.msg.SpeedLimit", RELIABLE_10),
    f"/{NS}/order_markers": ("pub", "visualization_msgs.msg.MarkerArray", RELIABLE_10),
    "/parameter_events": ("pub", "rcl_interfaces.msg.ParameterEvent",
                          qos_profile_parameter_events),
}


def _type(path):
    import importlib
    module, name = path.rsplit(".", 1)
    return getattr(importlib.import_module(module), name)


def _launch_like_node():
    # 실물 launch처럼 이름공간과 /tf 다시 잇기를 주고, 배터리 토픽도 켠다
    from pode_fsm.node import PodeFsmNode
    from rclpy.parameter import Parameter
    return PodeFsmNode(namespace=NS, cli_args=[
        "--ros-args", "-r", "/tf:=tf", "-r", "/tf_static:=tf_static"],
        parameter_overrides=[Parameter("contract_file", value=str(CONTRACT)),
                             Parameter("battery_topic", value="battery"),
                             Parameter("loc_trust", value=False)])


def _event_handlers(node):
    from rclpy.event_handler import EventHandler
    return [w for w in node.waitables if isinstance(w, EventHandler)]


def test_the_main_node_has_no_qos_event_handlers(rclpy_session):
    node = _launch_like_node()
    try:
        assert node.publishers and node.subscriptions
        assert _event_handlers(node) == []
    finally:
        node.stop()
        node.destroy_node()


def test_every_main_node_topic_is_qos_compatible_with_its_real_peer(rclpy_session):
    node = _launch_like_node()
    try:
        ours = {s.topic_name: ("sub", s.qos_profile) for s in node.subscriptions}
        ours.update({p.topic_name: ("pub", p.qos_profile) for p in node.publishers})
        assert set(ours) == set(PEERS), "add the peer QoS of a new topic to PEERS"
        for topic, (side, qos) in ours.items():
            assert side == PEERS[topic][0], topic
            peer = PEERS[topic][2]
            pub, sub = (peer, qos) if side == "sub" else (qos, peer)
            result, reason = qos_check_compatible(pub, sub)
            assert result != QoSCompatibility.ERROR, f"{topic}: {reason}"
    finally:
        node.stop()
        node.destroy_node()


def test_every_main_node_topic_connects_to_a_peer_with_the_real_qos(harness):
    # 판정만이 아니라 DDS가 실제로 잇는지 본다(경고 처리기가 하던 일)
    # 상대를 먼저 띄워 아무와도 이어지지 않은 것을 본 뒤 FSM을 띄운다(이어진 상대가 FSM임을 보장)
    from rclpy.node import Node
    peer = harness.add(Node("qos_peer"))
    ends = {}
    for topic, (side, kind, qos) in PEERS.items():
        if topic == "/parameter_events":
            continue
        if side == "sub":
            ends[topic] = peer.create_publisher(_type(kind), topic, qos)
        else:
            ends[topic] = peer.create_subscription(_type(kind), topic, lambda _m: None, qos)

    def unmatched():
        out = []
        for topic, end in ends.items():
            n = (end.get_subscription_count() if hasattr(end, "get_subscription_count")
                 else end.get_publisher_count())
            if n < 1:
                out.append(topic)
        return out
    time.sleep(1.0)
    assert sorted(unmatched()) == sorted(ends), "nothing but pode_fsm may match the peers"
    fsm = harness.add(_launch_like_node())
    assert wait_until(lambda: not unmatched(), 10.0), unmatched()
    assert fsm.get_name() == "pode_fsm"


def test_a_peer_with_a_mismatched_qos_is_caught(harness):
    # 대조군: 상태(best_effort)를 reliable로 구독하는 상대는 이어지지 않아야 시험이 뜻이 있다
    from fleet_interfaces.msg import RobotState
    from rclpy.node import Node
    harness.add(_launch_like_node())
    peer = harness.add(Node("qos_bad_peer"))
    good = peer.create_subscription(RobotState, f"/{NS}/state", lambda _m: None,
                                    to_ros_qos(C.qos("robot_state")))
    sub = peer.create_subscription(RobotState, f"/{NS}/state", lambda _m: None, RELIABLE_10)
    # 맞는 QoS의 구독이 이어진 뒤에도(탐색은 끝났다) 틀린 QoS의 구독은 0이어야 한다
    assert wait_until(lambda: good.get_publisher_count() >= 1, 10.0)
    time.sleep(0.5)
    assert sub.get_publisher_count() == 0
    ok = qos_check_compatible(to_ros_qos(C.qos("robot_state")), RELIABLE_10)[0]
    assert ok == QoSCompatibility.ERROR
