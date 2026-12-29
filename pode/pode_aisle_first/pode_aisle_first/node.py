"""aisle_first 노드: 통로 안에서 못 지나가면 전역 costmap의 장애물 층을 켠다(nav2.launch.py aisle_first:=true).
  ros2 run pode_aisle_first aisle_first --ros-args -r __ns:=/pode1 -r /tf:=tf -r /tf_static:=tf_static -p use_sim_time:=true
규칙은 rules.py. 위치는 TF(map -> base_footprint), 주행 여부는 주행 action의 goal 상태로 본다
(상태를 받은 적이 없으면 planner가 내는 plan으로 본다).
people_wait(std_msgs/Bool)가 true인 동안은 사람을 기다리는 중으로 보고 진척 시간을 세지 않는다.
받은 적이 없거나 마지막 메시지가 people_wait_timeout_s(2.0 s)보다 오래되면 기다림이 없는 것과 같다.
people_wait_topic을 비우면 구독하지 않는다.
pose_relay_topic을 주면 TF 대신 그 토픽(pode_pose_relay/PoseRelay)에서 위치를 받는다.
"""
from __future__ import annotations

import rclpy
from action_msgs.msg import GoalStatusArray
from nav2_msgs.srv import ClearEntireCostmap
from nav_msgs.msg import Path
from rcl_interfaces.msg import Parameter as ParameterMsg
from rcl_interfaces.msg import ParameterType, ParameterValue
from rcl_interfaces.srv import SetParameters
from rclpy.duration import Duration
from rclpy.event_handler import SubscriptionEventCallbacks
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from std_msgs.msg import Bool
from tf2_ros import Buffer, TransformException, TransformListener

from pode_aisle_first.rules import (
    OBSTACLES_OFF,
    OBSTACLES_ON,
    Rules,
    State,
    active_goal,
    goal_changed,
    log_line,
    navigating,
    step,
)

# ---- 이름 ----
PLAN = "plan"
PEOPLE_WAIT = "people_wait"  # 임시 이름(사람 앞 멈춤 노드가 낸다)
STATUS = "navigate_to_pose/_action/status"
SET_PARAMETERS = "global_costmap/global_costmap/set_parameters"
CLEAR = "global_costmap/clear_entirely_global_costmap"
LAYER_ENABLED = "obstacle_layer.enabled"


def _enabled(value: bool) -> ParameterMsg:
    return ParameterMsg(name=LAYER_ENABLED,
                        value=ParameterValue(type=ParameterType.PARAMETER_BOOL, bool_value=value))


class AisleFirst(Node):
    _relay = False  # 자세 중계 모드(pose_relay_topic을 줬을 때)

    def __init__(self, **kwargs):
        super().__init__("aisle_first", **kwargs)
        declare = self.declare_parameter
        self.rules = Rules(plan_timeout_s=float(declare("plan_timeout_s", 2.5).value),
                           progress_m=float(declare("progress_m", 0.05).value),
                           stall_s=float(declare("stall_s", 5.0).value),
                           resume_m=float(declare("resume_m", 0.40).value),
                           goal_change_m=float(declare("goal_change_m", 0.20).value))
        self.global_frame = declare("global_frame", "map").value
        self.base_frame = declare("robot_base_frame", "base_footprint").value
        self.state = State()
        self.last_plan_t = None
        self.active = None  # 주행 action에 끝나지 않은 goal이 있는지 (상태를 받기 전에는 None)
        self.goal_id = None  # 마지막으로 본 끝나지 않은 goal의 id
        self.goal = None  # 마지막으로 받은 전역 경로의 끝점
        self.new_goal = False
        self.waiting = False  # 마지막으로 받은 people_wait 값(받은 적이 없으면 거짓)
        self.waiting_t = None  # 그 값을 받은 시각
        # 사람 멈춤 노드는 켜져 있는 동안 5 Hz로 계속 낸다. 이보다 오래 안 오면 거짓으로 본다
        self.wait_timeout_s = float(declare("people_wait_timeout_s", 2.0).value)
        if not self.wait_timeout_s > 0.0:
            raise ValueError(f"people_wait_timeout_s must be > 0, got {self.wait_timeout_s}")
        self.ops = []  # 차례로 낼 요청: ("set", bool) 또는 ("clear",)
        self.inflight = None  # (요청, future, 보낸 시각)
        # 응답이 이만큼 안 오면 그 요청을 버리고 다시 낸다(응답 유실에 묶이지 않게)
        self.request_timeout_s = float(declare("request_timeout_s", 2.0).value)
        if not self.request_timeout_s > 0.0:
            raise ValueError(f"request_timeout_s must be > 0, got {self.request_timeout_s}")
        self.tf = Buffer()
        relay = declare("pose_relay_topic", "").value
        if relay:
            from pode_pose_relay.msg import PoseRelay  # 이 패키지가 없어도 기본 모드는 돈다
            self._relay = True
            self._relay_stamps = {}  # 변환마다 마지막으로 넣은 시각
            self.create_subscription(PoseRelay, relay, self._on_relay, 1)
        else:
            self.tf_listener = TransformListener(self.tf, self)
        self.set_client = self.create_client(SetParameters, SET_PARAMETERS)
        self.clear_client = self.create_client(ClearEntireCostmap, CLEAR)
        self.create_subscription(Path, PLAN, self._on_plan, 10)
        # action 상태 토픽은 마지막 값을 남겨 둔다: 늦게 떠도 지금 상태를 받는다
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(GoalStatusArray, STATUS, self._on_status, latched)
        people_wait = declare("people_wait_topic", PEOPLE_WAIT).value
        if people_wait:
            self.create_subscription(Bool, people_wait, self._on_people_wait, 10)
        self.create_timer(float(declare("tick_s", 0.2).value), self.tick)
        self.get_logger().info(f"aisle_first: {self.rules}, {self.global_frame} -> "
                               f"{self.base_frame}, people_wait {people_wait or 'off'}"
                               + (f", pose {relay}" if relay else ""))

    def create_subscription(self, *args, event_callbacks=None, **kwargs):
        # 중계 모드: QoS 이벤트 처리기를 꺼서 깨어날 때마다 wait set에 들어가는 실체를 줄인다
        if event_callbacks is None and self._relay:
            event_callbacks = SubscriptionEventCallbacks(use_default_callbacks=False)
        return super().create_subscription(*args, event_callbacks=event_callbacks, **kwargs)

    def now_s(self) -> float:
        return self.get_clock().now().nanoseconds * 1e-9

    def _on_plan(self, msg):
        self.last_plan_t = self.now_s()
        if not msg.poses:
            return
        end = msg.poses[-1].pose.position
        # goal 상태를 받고 있으면 새 goal은 goal id로 안다
        if self.active is None and goal_changed(self.goal, (end.x, end.y), self.rules):
            self.new_goal = True
        self.goal = (end.x, end.y)

    def _on_people_wait(self, msg):
        self.waiting = bool(msg.data)
        self.waiting_t = self.now_s()

    def people_waiting(self, now: float) -> bool:
        """사람을 기다리는 중인지: 마지막 값이 참이고 people_wait_timeout_s 안에 받았다."""
        return (self.waiting and self.waiting_t is not None
                and 0.0 <= now - self.waiting_t <= self.wait_timeout_s)

    def _on_status(self, msg):
        goal_id = active_goal(
            (s.status, bytes(s.goal_info.goal_id.uuid),
             s.goal_info.stamp.sec + s.goal_info.stamp.nanosec * 1e-9) for s in msg.status_list)
        self.active = goal_id is not None
        if goal_id is not None and goal_id != self.goal_id:
            self.goal_id = goal_id
            self.new_goal = True

    def _on_relay(self, msg):
        for t in (msg.map_to_odom, msg.odom_to_base):
            # 시각이 같은 변환을 다시 넣으면 tf2가 매번 경고한다
            if self._relay_stamps.get(t.child_frame_id) != t.header.stamp:
                self._relay_stamps[t.child_frame_id] = t.header.stamp
                self.tf.set_transform(t, "pose_relay")

    def position(self):
        try:
            t = self.tf.lookup_transform(self.global_frame, self.base_frame, Time(),
                                         timeout=Duration(seconds=0.0))
        except TransformException:
            return None
        return t.transform.translation.x, t.transform.translation.y

    # ---- 한 박자: 규칙을 돌리고 밀린 요청을 하나씩 낸다 ----
    def tick(self):
        now = self.now_s()
        xy = self.position()
        before = self.state.mode
        new_goal, self.new_goal = self.new_goal, False
        self.state, action = step(self.state, now, xy,
                                  navigating(self.last_plan_t, now, self.rules, self.active),
                                  self.rules,
                                  new_goal=new_goal, waiting=self.people_waiting(now))
        if action == OBSTACLES_ON:
            self.ops = [("set", True)]
        elif action == OBSTACLES_OFF:
            self.ops = [("set", False), ("clear",)]
        if self.state.mode != before:
            self.get_logger().info(log_line(self.state, xy))
        self._send()

    def _send(self):
        if self.inflight is not None:
            op, future, sent = self.inflight
            if not future.done():
                if 0.0 <= self.now_s() - sent < self.request_timeout_s:  # 시계가 되돌면 다시 낸다
                    return
                self.get_logger().warn(f"aisle_first: {op} timed out, retrying")
                future.cancel()
                self.inflight = None
            else:
                self.inflight = None
                if self._succeeded(op, future) and self.ops and self.ops[0] == op:
                    self.ops.pop(0)
        if not self.ops:
            return
        op = self.ops[0]
        client = self.clear_client if op[0] == "clear" else self.set_client
        if not client.service_is_ready():
            return  # 다음 박자에 다시
        if op[0] == "clear":
            future = client.call_async(ClearEntireCostmap.Request())
        else:
            future = client.call_async(SetParameters.Request(parameters=[_enabled(op[1])]))
        self.inflight = (op, future, self.now_s())

    def _succeeded(self, op, future) -> bool:
        if future.exception() is not None or future.result() is None:
            self.get_logger().warn(f"aisle_first: {op} failed, retrying")
            return False
        if op[0] == "set" and not all(r.successful for r in future.result().results):
            reasons = [r.reason for r in future.result().results]
            self.get_logger().warn(f"aisle_first: {LAYER_ENABLED}={op[1]} refused: {reasons}")
            return False
        return True


def main():
    rclpy.init()
    node = AisleFirst()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
