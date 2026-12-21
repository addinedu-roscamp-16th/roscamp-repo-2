"""Single final cmd_vel publisher. Starts stopped and fails closed on stale input."""
import math
import time

import rclpy
from fleet_interfaces.srv import SetDriveSource
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from std_msgs.msg import Bool, String
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy


class DriveSelector(Node):
    def __init__(self):
        super().__init__('drive_selector')
        self.declare_parameter('input_timeout_s', 0.3)
        self.declare_parameter('stopped_speed_mps', 0.005)
        self.declare_parameter('stopped_turn_rps', 0.02)
        # 12-18 사람 정지: person_stop(PC person_detector)이 참이면 어느 소스든 0을 낸다.
        # 소식이 person_stale_s 넘게 없으면 무시하고(달림) 노란 경고만 남긴다(사용자 결정).
        self.declare_parameter('person_stale_s', 0.5)
        self.person = (False, None)              # (마지막 값, 받은 시각)
        self.person_state = 'NONE'               # NONE | CLEAR | STOP | STALE: 바뀔 때 로그
        self.source = 'STOP'
        self.session_id = ''
        # 12-18 DOCK: PC 도킹 중계(dock_relay)가 STOP → DOCK → STOP → NAV로 바꾼다. 입력은 cmd_vel_dock
        self.last = {'NAV': (None, 0.0), 'AVOID': (None, 0.0), 'DOCK': (None, 0.0)}
        self.odom = None
        self.seen = {}
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(Twist, 'cmd_vel', qos)
        self.create_subscription(Twist, 'cmd_vel_nav', lambda m: self._input('NAV', m), qos)
        self.create_subscription(Twist, 'cmd_vel_avoid', lambda m: self._input('AVOID', m), qos)
        self.create_subscription(Twist, 'cmd_vel_dock', lambda m: self._input('DOCK', m), qos)
        self.create_subscription(Odometry, 'odom', self._odom, qos)
        self.create_subscription(Bool, 'person_stop', self._person, qos)
        self.create_service(SetDriveSource, 'drive_source', self._set)
        # 12-21 RViz 표시용: 지금 바퀴를 쥔 소스(STOP · NAV · AVOID · DOCK, 사람 정지면 PERSON_STOP).
        # contract LATCHED(늦게 켠 RViz 마커 노드도 마지막 값을 받음). 바뀔 때와 1 s마다 발행
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.state_pub = self.create_publisher(String, 'drive_source_state', latched)
        self.state_sent = (None, 0.0)            # (마지막으로 보낸 값, 보낸 시각)
        self.create_timer(0.05, self._tick)

    def _input(self, source, msg):
        self.last[source] = (msg, time.monotonic())

    def _person(self, msg):
        self.person = (bool(msg.data), time.monotonic())

    def _person_blocks(self):
        value, at = self.person
        if at is None or time.monotonic() - at > self.get_parameter('person_stale_s').value:
            state = 'NONE' if at is None else 'STALE'
            if state == 'STALE':
                self.get_logger().warn('person_stop stale: ignored (driving without person stop)',
                                       throttle_duration_sec=5.0)
        else:
            state = 'STOP' if value else 'CLEAR'
        if state != self.person_state:
            text = f'[PERSON GATE] {self.person_state} -> {state} source={self.source}'
            # rclpy는 한 호출 자리에서 등급(info/warn)을 바꾸면 ValueError로 노드가 죽는다(12-18 실물): 자리를 나눈다
            if state in ('STOP', 'STALE'):
                self.get_logger().warn(text)
            else:
                self.get_logger().info(text)
            self.person_state = state
        return state == 'STOP'

    def _odom(self, msg):
        t = msg.twist.twist
        self.odom = (math.hypot(t.linear.x, t.linear.y), abs(t.angular.z), time.monotonic())

    def _stopped(self):
        if self.odom is None or time.monotonic() - self.odom[2] > 0.3:
            return False
        return (self.odom[0] <= self.get_parameter('stopped_speed_mps').value and
                self.odom[1] <= self.get_parameter('stopped_turn_rps').value)

    def _set(self, request, response):
        if request.request_id in self.seen:
            prior_source, prior_session, accepted, reason, stopped = self.seen[request.request_id]
            response.accepted = accepted if (prior_source, prior_session) == (request.source, request.session_id) else False
            response.reason = reason if response.accepted else 'REQUEST_ID_REUSED'
            response.stopped = stopped
            return response
        reason = ''
        # 12-18: 지금과 같은 소스를 다시 청하면(응답을 못 받아 다시 묻는 경우) 바꾸지 않고 받았다고 답한다.
        # AVOID는 같은 회피(session_id)일 때만.
        same = (request.source == self.source and request.source != 'STOP'
                and (request.source != 'AVOID' or request.session_id == self.session_id))
        if same:
            pass
        elif request.source not in ('STOP', 'NAV', 'AVOID', 'DOCK'):
            reason = 'UNKNOWN_SOURCE'
        elif request.source != 'STOP' and (self.source != 'STOP' or not self._stopped()):
            reason = 'NOT_STOPPED'
        elif request.source == 'AVOID' and not request.session_id:
            reason = 'SESSION_REQUIRED'
        if not reason and not same:
            self.source = request.source
            self.session_id = request.session_id if request.source == 'AVOID' else ''
            if request.source in self.last:
                self.last[request.source] = (None, 0.0)
            self.pub.publish(Twist())
        response.accepted = not bool(reason)
        response.reason = reason
        response.stopped = self._stopped()
        self.seen[request.request_id] = (request.source, request.session_id,
                                         response.accepted, response.reason, response.stopped)
        return response

    def _tick(self):
        msg, at = self.last.get(self.source, (None, 0.0))
        person = self._person_blocks()          # 소스와 상관없이 매번 판정(상태 로그 유지)
        if (msg is None or time.monotonic() - at > self.get_parameter('input_timeout_s').value
                or self.source == 'STOP' or person):
            msg = Twist()
        self.pub.publish(msg)
        self._publish_state('PERSON_STOP' if person else self.source)

    def _publish_state(self, value):
        now = time.monotonic()
        if value != self.state_sent[0] or now - self.state_sent[1] >= 1.0:
            self.state_pub.publish(String(data=value))
            self.state_sent = (value, now)


def main():
    rclpy.init()
    node = DriveSelector()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.pub.publish(Twist())
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
