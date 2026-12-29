"""estop 노드: /safety/estop을 LATCHED로 내고 /safety/release를 받는다 (ES-03).

값 판단 · 저장 · stamp 규칙은 state.EStopCore가 하고, 이 파일은 ROS와 HTTP를 이어 줄 뿐이다.
시계는 실제 시계(time.time_ns)를 쓴다. 시뮬 시계(use_sim_time)를 따르지 않는다.
"""
import os
import threading
import time

import rclpy
from ament_index_python.packages import get_package_share_directory
from builtin_interfaces.msg import Time
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_interfaces.msg import EStop
from fleet_interfaces.srv import EStopRelease
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node

from estop.http_api import close_http_server, make_http_server
from estop.state import DEFAULT_STATE_FILE, EStopCore, StateFile, ns_from_time


def _time_msg(ns):
    return Time(sec=ns // 10**9, nanosec=ns % 10**9)


class EStopNode(Node):
    def __init__(self, parameter_overrides=None):
        super().__init__("estop", parameter_overrides=parameter_overrides)
        self._server = None
        self._thread = None
        self._closed = False
        state_file = self.declare_parameter("state_file", DEFAULT_STATE_FILE).value
        http_host = self.declare_parameter("http_host", "0.0.0.0").value
        http_port = self.declare_parameter("http_port", 8100).value

        contract = load_contract(
            get_package_share_directory("fleet_interfaces") + "/contract.yaml")
        self._pub = self.create_publisher(
            EStop, contract.name("estop"), to_ros_qos(contract.qos("estop")))
        self._srv = self.create_service(
            EStopRelease, contract.name("estop_release"), self._on_release)

        store = StateFile(os.path.expanduser(state_file))
        self._core = EStopCore(
            store, time.time_ns, self._publish, self.get_logger().error)
        try:
            # 포트를 먼저 잡는다(bind = 한 PC 한 실행 잠금). 이미 쓰이면 예외로 노드가 뜨지 않고,
            # 그때까지 /safety/estop에는 아무것도 나가지 않아 이미 정지 중인 값을 덮지 않는다.
            self._server = make_http_server(self._core, http_host, http_port)
            value = self._core.start()      # 파일을 읽고 BOOT를 판단해 첫 발행
            self._thread = threading.Thread(
                target=self._server.serve_forever, name="estop-http", daemon=True)
            self._thread.start()
        except BaseException:
            self.close()
            self.destroy_node()
            raise
        self.http_port = self._server.server_address[1]
        self.get_logger().info(
            f"estop 시작: active={value.active} source={value.source} "
            f"stamp={value.stamp_ns} state_file={os.path.abspath(store.path)} "
            f"http={http_host}:{self.http_port}")

    def _publish(self, value):
        msg = EStop()
        msg.active = value.active
        msg.source = value.source
        msg.stamp = _time_msg(value.stamp_ns)
        self._pub.publish(msg)

    def _on_release(self, request, response):
        stamp_ns = ns_from_time(request.stamp.sec, request.stamp.nanosec)
        reply = self._core.release(request.request_id, stamp_ns)
        response.accepted = reply.accepted
        response.reason = reply.reason
        response.request_id = reply.request_id
        response.detail = reply.detail
        return response

    def close(self):
        """HTTP를 먼저 끄고(진행 중 요청을 기다림) 그다음 서비스 · 발행기를 정리한다. 두 번 불러도 안전."""
        if self._closed:
            return
        self._closed = True
        if self._server is not None:
            if self._thread is not None and self._thread.is_alive():
                close_http_server(self._server)     # shutdown은 serve_forever가 돌 때만 끝남
                self._thread.join(5)
            else:
                self._server.server_close()
        self.destroy_service(self._srv)
        self.destroy_publisher(self._pub)


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = EStopNode()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.close()
            node.destroy_node()
        rclpy.try_shutdown()
