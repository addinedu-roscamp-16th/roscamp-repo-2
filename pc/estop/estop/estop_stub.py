"""estop 대역: estop 노드가 없는 실행에서 /safety/estop에 active=false를 한 번 내고 그대로 둔다 (ES-03 · F-42 (다)).

estop 노드와 한 실행에 함께 띄우지 않는다(그건 launch가 지킨다). 이 파일의 확인은 안전망일 뿐 보증이 아니다.
- discover_wait_s(기본 5초) 기다린 뒤, 진짜 estop 노드의 흔적이 있으면 내지 않고 물러난다.
  흔적은 두 가지다: 자기 말고 다른 발행자가 /safety/estop에 보임, 또는 /safety/release 서비스가 보임.
- 5초 대기가 끝나면 발행기를 만들기 직전에 확인하고, 낸 뒤에는 1초마다 확인한다. 늦게 발견된 진짜 노드가 보이면
  ERROR를 남기고 발행기를 없애며 refused=True로 두고, main()은 종료 코드 1로 끝난다.
- 디스커버리 서버 환경처럼 발견이 느린 곳에서는 이 확인도 보증이 아니다.
- launch(fakes.launch.py · gz.launch.py)는 대역이 끝나면 실행 전체를 멈춘다.
"""
import sys
import time

import rclpy
from ament_index_python.packages import get_package_share_directory
from builtin_interfaces.msg import Time
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_interfaces.msg import EStop
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node


class EStopStub(Node):
    def __init__(self, parameter_overrides=None):
        super().__init__("estop_stub", parameter_overrides=parameter_overrides)
        self.done = False
        self.refused = False
        wait_s = self.declare_parameter("discover_wait_s", 5.0).value
        self._contract = load_contract(
            get_package_share_directory("fleet_interfaces") + "/contract.yaml")
        self._pub = None
        self._watch = None
        self._timer = self.create_timer(wait_s, self._on_wait_over)
        self.get_logger().info("estop_stub: active=false 대역(estop 노드가 없는 실행 전용)")

    def _real_estop_seen(self):
        """진짜 estop 노드의 흔적(다른 발행자 또는 해제 서비스)이 있으면 그 설명, 없으면 None."""
        topic = self._contract.name("estop")
        me = (self.get_name(), self.get_namespace())
        others = [i.node_name for i in self.get_publishers_info_by_topic(topic)
                  if (i.node_name, i.node_namespace) != me]
        if others:
            return f"{topic}에 다른 발행자({', '.join(others)})가 있다"
        service = self._contract.name("estop_release")
        if any(name == service for name, _ in self.get_service_names_and_types()):
            return f"{service} 서비스가 보인다"
        return None

    def _refuse(self, why):
        self.refused = True
        self.get_logger().error(f"{why}: 대역을 내지 않거나 거둔다(estop 노드와 함께 띄우지 않는다). "
            "겹친 동안 새로 붙은 구독자는 active=false를 들고 있을 수 있으니 그 노드를 다시 띄우거나 estop 노드를 다시 띄울 것")

    def _on_wait_over(self):
        self._timer.cancel()                # 한 번만
        why = self._real_estop_seen()
        if why:
            self._refuse(why)               # 발행기는 만들지 않는다(진짜 정지를 덮지 않음)
        else:
            # 발행기는 확인을 통과한 뒤에 만든다(자기 발행기가 확인에 섞이지 않게)
            topic = self._contract.name("estop")
            self._pub = self.create_publisher(
                EStop, topic, to_ros_qos(self._contract.qos("estop")))
            now = time.time_ns()
            msg = EStop()
            msg.active = False
            msg.source = "ADMIN"
            msg.stamp = Time(sec=now // 10**9, nanosec=now % 10**9)
            self._pub.publish(msg)
            self._watch = self.create_timer(1.0, self._on_watch)
        self.done = True

    def _on_watch(self):
        why = self._real_estop_seen()
        if why:
            self._watch.cancel()
            self.destroy_publisher(self._pub)
            self._pub = None
            self._refuse(why)


def main(args=None):
    rclpy.init(args=args)
    node = None
    code = 0
    try:
        node = EStopStub()
        # 발행기(LATCHED)를 살려 두고 계속 본다. 물러나면 종료 코드 1
        while rclpy.ok() and not node.refused:
            rclpy.spin_once(node, timeout_sec=0.1)
        if node.refused:
            code = 1
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
