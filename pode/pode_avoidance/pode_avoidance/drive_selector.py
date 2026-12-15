"""Single final cmd_vel publisher. Starts stopped and fails closed on stale input."""
import math
import time

import rclpy
from fleet_interfaces.srv import SetDriveSource
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy


class DriveSelector(Node):
    def __init__(self):
        super().__init__('drive_selector')
        self.declare_parameter('input_timeout_s', 0.3)
        self.declare_parameter('stopped_speed_mps', 0.005)
        self.declare_parameter('stopped_turn_rps', 0.02)
        self.source = 'STOP'
        self.session_id = ''
        self.last = {'NAV': (None, 0.0), 'AVOID': (None, 0.0)}
        self.odom = None
        self.seen = {}
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(Twist, 'cmd_vel', qos)
        self.create_subscription(Twist, 'cmd_vel_nav', lambda m: self._input('NAV', m), qos)
        self.create_subscription(Twist, 'cmd_vel_avoid', lambda m: self._input('AVOID', m), qos)
        self.create_subscription(Odometry, 'odom', self._odom, qos)
        self.create_service(SetDriveSource, 'drive_source', self._set)
        self.create_timer(0.05, self._tick)

    def _input(self, source, msg):
        self.last[source] = (msg, time.monotonic())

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
        if request.source not in ('STOP', 'NAV', 'AVOID'):
            reason = 'UNKNOWN_SOURCE'
        elif request.source != 'STOP' and (self.source != 'STOP' or not self._stopped()):
            reason = 'NOT_STOPPED'
        elif request.source == 'AVOID' and not request.session_id:
            reason = 'SESSION_REQUIRED'
        if not reason:
            self.source = request.source
            self.session_id = request.session_id if request.source == 'AVOID' else ''
            self.last['NAV' if request.source == 'NAV' else 'AVOID'] = (None, 0.0)
            self.pub.publish(Twist())
        response.accepted = not bool(reason)
        response.reason = reason
        response.stopped = self._stopped()
        self.seen[request.request_id] = (request.source, request.session_id,
                                         response.accepted, response.reason, response.stopped)
        return response

    def _tick(self):
        msg, at = self.last.get(self.source, (None, 0.0))
        if (msg is None or time.monotonic() - at > self.get_parameter('input_timeout_s').value
                or self.source == 'STOP'):
            msg = Twist()
        self.pub.publish(msg)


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
