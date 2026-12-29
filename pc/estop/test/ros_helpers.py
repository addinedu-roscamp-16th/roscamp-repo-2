"""estop 노드 ROS 시험 도우미. 맨 위에서 rclpy를 가져오므로 ROS 시험 모듈이 importorskip 뒤에만 가져온다."""
import http.client
import time

from ament_index_python.packages import get_package_share_directory
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_interfaces.msg import EStop
from fleet_interfaces.srv import EStopRelease
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node

LIMIT_S = 5.0


def _contract():
    return load_contract(get_package_share_directory("fleet_interfaces") + "/contract.yaml")


def stamp_ns(stamp):
    return stamp.sec * 10**9 + stamp.nanosec


def _spin_until(executor, done):
    deadline = time.monotonic() + LIMIT_S
    while not done() and time.monotonic() < deadline:
        executor.spin_once(timeout_sec=0.05)
    assert done(), "시간 안에 끝나지 않음"


def latch_one(node):
    """늦게 붙은 LATCHED 구독자로 /safety/estop 메시지 하나를 받는다."""
    contract = _contract()
    probe = Node("estop_probe")
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(probe)
    got = []
    probe.create_subscription(
        EStop, contract.name("estop"), got.append, to_ros_qos(contract.qos("estop")))
    try:
        _spin_until(executor, lambda: bool(got))
    finally:
        executor.remove_node(probe)
        executor.remove_node(node)
        probe.destroy_node()
    return got[0]


def call_release(node, request_id, stamp):
    """EStopRelease를 불러 답을 받는다. 두 노드를 한 실행기에 올려 돌린다."""
    contract = _contract()
    probe = Node("estop_release_probe")
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(probe)
    client = probe.create_client(EStopRelease, contract.name("estop_release"))
    try:
        _spin_until(executor, lambda: client.service_is_ready())
        request = EStopRelease.Request()
        request.request_id = request_id
        request.stamp = stamp
        future = client.call_async(request)
        _spin_until(executor, future.done)
        return future.result()
    finally:
        executor.remove_node(probe)
        executor.remove_node(node)
        probe.destroy_node()


def post(port, path, body=None, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request(method, path, body=body, headers={"Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data



def spin_until(node, done, others=()):
    """node(와 others)를 한 실행기에 올려 done()이 참이 될 때까지 돌린다."""
    executor = SingleThreadedExecutor()
    for n in (node, *others):
        executor.add_node(n)
    try:
        _spin_until(executor, done)
    finally:
        for n in (node, *others):
            executor.remove_node(n)


def spin_for(seconds, nodes):
    """nodes를 정해진 시간 동안 돌린다."""
    executor = SingleThreadedExecutor()
    for n in nodes:
        executor.add_node(n)
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.05)
    finally:
        for n in nodes:
            executor.remove_node(n)


def collect_for(node, seconds):
    """새로 붙은 LATCHED 구독자가 seconds 동안 받는 /safety/estop 메시지 전부."""
    contract = _contract()
    probe = Node("estop_collect_probe")
    got = []
    probe.create_subscription(
        EStop, contract.name("estop"), got.append, to_ros_qos(contract.qos("estop")))
    try:
        spin_for(seconds, [node, probe])
    finally:
        probe.destroy_node()
    return got


# 대역 같은 다른 노드에도 쓴다(latch_one은 어떤 노드든 받는다).
latch_one_from = latch_one
