"""동적 회피 전환 노드 dyn_switch (12-21, 사본 시험용).

FSM에는 지금 회피와 같은 이름(`avoidance/control` · `avoidance/state` · `avoidance/candidate` ·
`cmd_vel_avoid`)으로 회피 노드 하나처럼 보이고, 안에서 두 회피 중 하나를 고른다:

- 정적: 지금 회피 `lidar_avoidance`(코드 그대로, 이름만 `avoid_static/*`로 바꿔 띄움)
- 동적: v4.24 사본(`pode_dyn_avoid/v424.py`, 이 노드가 자식 프로세스로 띄움. 바퀴는 `avoid_dyn/cmd_vel`)

동적을 고르는 때(둘 중 하나):
  (가) v4.24 충돌 예측(`dyn/human_tracking/collision_risk`)이 2 s 안 충돌(COLLISION)
  (나) 정적 회피가 낸 후보(경로 위 새 물체)가 사람 상자(`person_detections`)와 맞음
       (상자 좌우 ±3° 안, 라이다 거리 차 0.15 m 안, 0.5 s 안의 인식)
그 밖에는 정적. 회피 하나(PREPARE ~ STOP) 동안은 고른 쪽을 바꾸지 않는다.

    ros2 run pode_dyn_avoid dyn_switch --ros-args -r __ns:=/pode1 -r /tf:=/pode1/tf -r /tf_static:=/pode1/tf_static
"""

import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import rclpy
from fleet_interfaces.msg import AvoidanceCandidate, AvoidanceState
from fleet_interfaces.srv import SetAvoidance
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from std_msgs.msg import String
from tf2_ros import Buffer, TransformException, TransformListener

ROBOT_RADIUS = 0.08          # v4.24 collision_predictor와 같은 몸 반지름(간격 표시용)
MATCH_MARGIN_DEG = 3.0       # 사람 상자 좌우 바깥 허용 각도
MATCH_DIST_M = 0.15          # 후보 거리와 사람 라이다 거리 차
DETECTION_FRESH_S = 0.5
RISK_FRESH_S = 0.3
CHOICE_KEEP_S = 10.0         # 후보 뒤 PREPARE까지(로봇이 멈추고 Nav2를 끄는 시간)
PREPARED_LIMIT_S = 30.0      # PREPARE 뒤 START가 없으면(FSM이 접음) 비운다
READY_FRESH_S = 2.5          # v4.24는 READY를 2 s마다 다시 찍는다
START_WAIT_S = 5.0           # START 뒤 v4.24 READY를 기다리는 시간(로봇이 막 멈춤)
FORWARD_TIMEOUT_S = 2.0      # 정적 회피 서비스 답
RESTART_DELAY_S = 2.0
CANDIDATE_PERIOD_S = 0.2
STOPPED_V, STOPPED_W = 0.005, 0.02
ODOM_FRESH_S = 0.3
FINAL = ('DONE', 'FAILED')


def bearing_to(pose, point):
    """로봇 자세 (x, y, yaw)에서 점 (x, y)까지 (로봇 기준 각도[도, 오른쪽 양수], 거리)."""
    dx, dy = point[0] - pose[0], point[1] - pose[1]
    ahead = math.atan2(dy, dx) - pose[2]
    ahead = math.atan2(math.sin(ahead), math.cos(ahead))
    return -math.degrees(ahead), math.hypot(dx, dy)


def person_matches(bearing_deg, distance, detections,
                   margin_deg=MATCH_MARGIN_DEG, dist_tol=MATCH_DIST_M):
    """후보 방향 · 거리가 사람 상자 하나와 맞는가. 상자에 라이다 거리가 없으면 방향만 본다."""
    for d in detections:
        if str(d.get('class_name', '')).strip().lower() != 'person':
            continue
        lo, hi = float(d['left_angle']), float(d['right_angle'])
        if not lo - margin_deg <= bearing_deg <= hi + margin_deg:
            continue
        dist = d.get('distance_m')
        if dist is None or abs(float(dist) - distance) <= dist_tol:
            return True
    return False


def parse_risk(text):
    """collision_risk JSON → (충돌인가, ttc). 모르거나 틀리면 (False, None)."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return False, None
    if not data.get('valid') or data.get('risk') != 'COLLISION':
        return False, None
    return True, data.get('ttc')


def classify(line):
    """v4.24 감독 출력 한 줄 → 사건 이름(없으면 None)."""
    if line.startswith('[V424 LAUNCH]'):
        return 'launch'
    if line.startswith('[V424 READY]'):
        return 'ready'
    if line.startswith('[V424 NOT READY]'):
        return 'not_ready'
    if line.startswith('[V424 ARMED]'):
        return 'armed'
    if line.startswith('[WAIT] Enter ignored'):
        return 'enter_ignored'
    if line.startswith('[V424 STOP]'):
        return 'done' if 'COMPLETED' in line else 'failed'
    return None


def v424_topics(ns):
    """v4.24 안의 절대 이름 → 로봇 이름 아래 이름(V424_TOPICS)."""
    own = {'/odom': f'/{ns}/odom', '/scan': f'/{ns}/scan',
           '/scan_filtered': f'/{ns}/dyn/scan_filtered',
           '/cmd_vel': f'/{ns}/avoid_dyn/cmd_vel',
           '/amr/vision_detections': f'/{ns}/person_detections'}
    for name in ('collision_risk', 'measurement_health', 'point', 'point_odom', 'predicted_path',
                 'prediction_valid', 'state', 'valid'):
        own[f'/human_tracking/{name}'] = f'/{ns}/dyn/human_tracking/{name}'
    for name in ('/sensor_fusion/target_distance', '/sensor_fusion/target_point', '/yolo/target_angle'):
        own[name] = f'/{ns}/dyn{name}'
    return own


class DynSwitch(Node):
    def __init__(self):
        super().__init__('dyn_switch')
        self.ns = self.get_namespace().strip('/') or 'pode1'
        default_script = str(Path(__file__).resolve().parent / 'v424.py')
        self.script = self.declare_parameter('v424_script', default_script).value
        self.log_path = self.declare_parameter('v424_log', '').value
        self.lock = threading.RLock()
        cb = ReentrantCallbackGroup()

        self.cand_pub = self.create_publisher(AvoidanceCandidate, 'avoidance/candidate', 5)
        self.state_pub = self.create_publisher(AvoidanceState, 'avoidance/state', 5)
        self.cmd_pub = self.create_publisher(Twist, 'cmd_vel_avoid', 10)
        self.create_subscription(AvoidanceCandidate, 'avoid_static/candidate', self.on_static_candidate, 5)
        self.create_subscription(AvoidanceState, 'avoid_static/state', self.on_static_state, 5)
        self.create_subscription(Twist, 'avoid_static/cmd_vel_avoid', self.on_static_cmd, 10)
        self.create_subscription(Twist, 'avoid_dyn/cmd_vel', self.on_dyn_cmd, 10)
        self.create_subscription(Odometry, 'odom', self.on_odom, qos_profile_sensor_data)
        self.create_subscription(String, 'person_detections', self.on_detections, qos_profile_sensor_data)
        self.create_subscription(String, 'dyn/human_tracking/collision_risk', self.on_risk, 10)
        self.create_subscription(Odometry, 'dyn/human_tracking/state', self.on_person, 10)
        self.static_client = self.create_client(SetAvoidance, 'avoid_static/control', callback_group=cb)
        self.create_service(SetAvoidance, 'avoidance/control', self.on_control, callback_group=cb)
        self.tf = Buffer()
        self.tf_listener = TransformListener(self.tf, self)

        self.active = None            # 'static' | 'dyn' (PREPARE ~ STOP)
        self.session = ''
        self.choice = None            # ('static' | 'dyn', 고른 시각, 이유)
        self.dyn_state = 'IDLE'
        self.dyn_reason = ''
        self.detections = None        # (받은 시각, list)
        self.risk = None              # (받은 시각, 충돌인가, ttc)
        self.person_odom = None       # (받은 시각, x, y)
        self.speed = None             # (|v|, |w|, 받은 시각)
        self.last_candidate_at = 0.0
        self.prepared_at = 0.0
        self.proc = None
        self.proc_events = {}         # 사건 이름 → 마지막 시각
        self.restart_at = 0.0
        self.log_file = open(self.log_path, 'a', buffering=1) if self.log_path else None
        self.create_timer(0.1, self.tick)
        self.get_logger().info(f'dyn_switch: {self.ns}, v4.24 {self.script}')

    # ---------- 들어오는 값 ----------
    def on_odom(self, msg):
        t = msg.twist.twist
        self.speed = (math.hypot(t.linear.x, t.linear.y), abs(t.angular.z), time.monotonic())

    def on_detections(self, msg):
        try:
            data = json.loads(msg.data)
            self.detections = (time.monotonic(), list(data['detections']))
        except (ValueError, TypeError, KeyError):
            pass

    def on_risk(self, msg):
        hit, ttc = parse_risk(msg.data)
        self.risk = (time.monotonic(), hit, ttc)

    def on_person(self, msg):
        p = msg.pose.pose.position
        self.person_odom = (time.monotonic(), p.x, p.y)

    def on_static_cmd(self, msg):
        if self.active != 'dyn':
            self.cmd_pub.publish(msg)

    def on_dyn_cmd(self, msg):
        if self.active == 'dyn':
            self.cmd_pub.publish(msg)

    def on_static_state(self, msg):
        if self.active != 'dyn':
            self.state_pub.publish(msg)

    def stopped(self):
        s = self.speed
        return (s is not None and time.monotonic() - s[2] <= ODOM_FRESH_S
                and s[0] <= STOPPED_V and s[1] <= STOPPED_W)

    def pose(self, frame='map'):
        try:
            tf = self.tf.lookup_transform(frame, 'base_footprint', Time())
        except TransformException:
            return None
        q = tf.transform.rotation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        return tf.transform.translation.x, tf.transform.translation.y, yaw

    def odom_to_map(self, x, y):
        try:
            tf = self.tf.lookup_transform('map', 'odom', Time())
        except TransformException:
            return None
        q = tf.transform.rotation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
        c, s = math.cos(yaw), math.sin(yaw)
        return (tf.transform.translation.x + c * x - s * y, tf.transform.translation.y + s * x + c * y)

    # ---------- v4.24 상태 ----------
    def dyn_alive(self):
        return self.proc is not None and self.proc.poll() is None and 'launch' in self.proc_events

    def dyn_ready(self):
        at = self.proc_events.get('ready')
        nr = self.proc_events.get('not_ready', 0.0)
        return (self.dyn_alive() and 'armed' not in self.proc_events and at is not None
                and at > nr and time.monotonic() - at <= READY_FRESH_S)

    def start_proc(self):
        env = os.environ.copy()
        for key in ('AMR_SCAN_TOPIC', 'V424_CHANNEL', 'AMR_CMD_TOPIC'):
            env.pop(key, None)
        env.update({
            'AMR_ENABLE_MOTION': '1', 'AMR_LATE_PERSON': '1', 'PYTHONNOUSERSITE': '1',
            'V424_TOPICS': ' '.join(f'{k}={v}' for k, v in v424_topics(self.ns).items()),
            'V424_ROS_ARGS': f'--ros-args -r /tf:=/{self.ns}/tf -r /tf_static:=/{self.ns}/tf_static',
        })
        self.proc_events = {}
        self.proc = subprocess.Popen(
            [sys.executable, '-u', self.script], env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            start_new_session=True)
        threading.Thread(target=self.read_proc, args=(self.proc,), daemon=True).start()
        self.get_logger().info(f'[AVOID MUX] v4.24 started (pid {self.proc.pid})')

    def read_proc(self, proc):
        for line in proc.stdout:
            line = line.rstrip('\n')
            if self.log_file:
                self.log_file.write(f'{time.strftime("%H:%M:%S")} {line}\n')
            event = classify(line)
            if event in ('launch', 'armed', 'done', 'failed') or line.startswith(('[V424 CMD]', '[V424 SIDE', '[SIDE')):
                print(f'[v424] {line}', flush=True)
            if event is None:
                continue
            with self.lock:
                self.proc_events[event] = time.monotonic()
                if event in ('done', 'failed') and self.active == 'dyn' and self.dyn_state == 'AVOIDING':
                    self.dyn_state = 'DONE' if event == 'done' else 'FAILED'
                    self.dyn_reason = line[len('[V424 STOP]'):].strip()
        with self.lock:
            if self.active == 'dyn' and self.dyn_state == 'AVOIDING':
                self.dyn_state, self.dyn_reason = 'FAILED', 'V424_EXITED'
            self.restart_at = time.monotonic() + RESTART_DELAY_S
        self.get_logger().warn(f'[AVOID MUX] v4.24 ended (rc {proc.wait()})')

    def stop_proc(self):
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        for sig, wait_s in ((signal.SIGINT, 3.0), (signal.SIGTERM, 1.0), (signal.SIGKILL, 0.5)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=wait_s)
                return
            except subprocess.TimeoutExpired:
                continue

    # ---------- 후보 ----------
    def recent_detections(self):
        d = self.detections
        if d is None or time.monotonic() - d[0] > DETECTION_FRESH_S:
            return []
        return d[1]

    def on_static_candidate(self, msg):
        with self.lock:
            if self.active is None and msg.detected:
                pose = self.pose()
                person = False
                if pose is not None:
                    bearing, dist = bearing_to(pose, (msg.obstacle_map.x, msg.obstacle_map.y))
                    person = person_matches(bearing, dist, self.recent_detections())
                if person and not self.dyn_alive():
                    self.get_logger().warn('[AVOID MUX] person on the path but v4.24 is not running: static',
                                           throttle_duration_sec=2.0)
                self.set_choice('dyn' if person and self.dyn_alive() else 'static',
                                'PERSON' if person else 'OBJECT')
        # 회피 중에도 그대로 넘긴다(FSM이 회피 중에는 무시). 정적 회피는 STARTED면 스스로 내지 않는다
        self.cand_pub.publish(msg)

    def set_choice(self, kind, why):
        old = self.choice
        self.choice = (kind, time.monotonic(), why)
        if old is None or old[0] != kind or old[2] != why or time.monotonic() - old[1] > CHOICE_KEEP_S:
            self.get_logger().info(f'[AVOID MUX] {why} -> {kind}')

    def dyn_candidate(self, now):
        """(가) v4.24 충돌 예측이 2 s 안 충돌이면 사람 자리를 후보로 낸다."""
        r, p = self.risk, self.person_odom
        if (r is None or not r[1] or now - r[0] > RISK_FRESH_S or p is None or now - p[0] > RISK_FRESH_S
                or not self.dyn_alive() or now - self.last_candidate_at < CANDIDATE_PERIOD_S):
            return
        spot = self.odom_to_map(p[1], p[2])
        pose = self.pose()
        if spot is None or pose is None:
            return
        self.last_candidate_at = now
        msg = AvoidanceCandidate()
        msg.robot_id = self.ns
        msg.detected = True
        msg.obstacle_kind = AvoidanceCandidate.OBSTACLE_OBJECT
        msg.obstacle_map.x, msg.obstacle_map.y = spot
        msg.body_gap_m = max(0.0, math.hypot(spot[0] - pose[0], spot[1] - pose[1]) - ROBOT_RADIUS)
        msg.stamp = self.get_clock().now().to_msg()
        self.set_choice('dyn', f'COLLISION ttc={r[2]}')
        self.cand_pub.publish(msg)

    # ---------- 주기 ----------
    def tick(self):
        now = time.monotonic()
        with self.lock:
            if self.active is None:
                self.dyn_candidate(now)
                if (self.proc is None or self.proc.poll() is not None) and now >= self.restart_at:
                    self.start_proc()
            elif self.active == 'dyn' and self.dyn_state == 'READY' and now - self.prepared_at > PREPARED_LIMIT_S:
                self.get_logger().warn('[AVOID MUX] no START after PREPARE: dyn episode dropped')
                self.active, self.session, self.dyn_state = None, '', 'IDLE'
            elif self.active == 'dyn':
                if self.dyn_state != 'AVOIDING' or self.proc is None or self.proc.poll() is not None:
                    self.cmd_pub.publish(Twist())
                self.publish_dyn_state()

    def publish_dyn_state(self):
        msg = AvoidanceState()
        msg.robot_id = self.ns
        msg.session_id = self.session
        msg.state = self.dyn_state
        msg.reason = self.dyn_reason
        msg.stopped = self.stopped()
        msg.stamp = self.get_clock().now().to_msg()
        self.state_pub.publish(msg)

    # ---------- FSM 서비스 ----------
    def forward(self, request):
        if not self.static_client.wait_for_service(timeout_sec=0.5):
            return None
        future = self.static_client.call_async(request)
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(FORWARD_TIMEOUT_S):
            return None
        try:
            return future.result()
        except Exception:
            return None

    def on_control(self, request, response):
        response.accepted = False
        response.stopped = self.stopped()
        if not request.request_id or not request.session_id:
            response.reason = 'REQUEST_ID_REQUIRED'
            return response
        cmd = request.command
        if cmd == 'PREPARE':
            return self.prepare(request, response)
        if cmd in ('START', 'STOP') and self.active == 'static':
            answer = self.forward(request)
            if answer is None:
                response.reason = 'STATIC_AVOIDANCE_NO_ANSWER'
                return response
            if cmd == 'STOP' and answer.accepted:
                with self.lock:
                    self.active, self.session = None, ''
            return answer
        if cmd == 'START':
            return self.start_dyn(request, response)
        if cmd == 'STOP':
            return self.stop_dyn(request, response)
        response.reason = 'UNKNOWN_COMMAND'
        return response

    def prepare(self, request, response):
        with self.lock:
            if self.active is not None:
                response.reason = 'BUSY'
                return response
            c = self.choice
            kind = c[0] if c is not None and time.monotonic() - c[1] <= CHOICE_KEEP_S else 'static'
            if kind == 'dyn' and not self.dyn_alive():
                self.get_logger().warn('[AVOID MUX] v4.24 stopped before PREPARE: static')
                kind = 'static'
            if kind == 'dyn':
                self.active, self.session = 'dyn', request.session_id
                self.dyn_state, self.dyn_reason = 'READY', ''
                self.prepared_at = time.monotonic()
                self.choice = None
                self.get_logger().info(f'[AVOID MUX] PREPARE -> dyn (session {request.session_id[:8]})')
                response.accepted, response.reason = True, ''
                return response
            self.active, self.session = 'static', request.session_id  # 정적 답 동안 후보 · 선택을 막는다
            self.choice = None
        answer = self.forward(request)
        with self.lock:
            if answer is None or not answer.accepted:
                self.active, self.session = None, ''
        if answer is None:
            response.reason = 'STATIC_AVOIDANCE_NO_ANSWER'
            return response
        self.get_logger().info(f'[AVOID MUX] PREPARE -> static accepted={answer.accepted} {answer.reason}')
        return answer

    def start_dyn(self, request, response):
        if self.active != 'dyn' or request.session_id != self.session or self.dyn_state != 'READY':
            response.reason = 'NOT_PREPARED'
            return response
        asked = time.monotonic()
        end = asked + START_WAIT_S
        while time.monotonic() < end:
            if self.dyn_ready():
                ignored = self.proc_events.get('enter_ignored', 0.0)
                try:
                    self.proc.stdin.write('\n')
                    self.proc.stdin.flush()
                except (BrokenPipeError, ValueError, OSError):
                    break
                sent = time.monotonic()
                while time.monotonic() - sent < 1.0:
                    if self.proc_events.get('armed', 0.0) >= sent - 0.05:
                        with self.lock:
                            self.dyn_state = 'AVOIDING'
                        self.get_logger().info('[AVOID MUX] v4.24 armed')
                        response.accepted, response.reason = True, ''
                        return response
                    if self.proc_events.get('enter_ignored', 0.0) > ignored:
                        break
                    time.sleep(0.02)
            time.sleep(0.05)
        with self.lock:
            # FSM은 START를 거절당하면 STOP 없이 회피를 접는다: 여기서 바로 비운다
            self.active, self.session = None, ''
            self.dyn_state, self.dyn_reason = 'IDLE', ''
        response.reason = 'V424_NOT_READY'
        self.get_logger().warn(f'[AVOID MUX] v4.24 not READY in {START_WAIT_S:.0f} s')
        return response

    def stop_dyn(self, request, response):
        if request.session_id != self.session:
            response.reason = 'WRONG_SESSION'
            return response
        if self.dyn_state == 'AVOIDING' or 'armed' in self.proc_events:
            self.stop_proc()   # 끝나지 않았으면 내린다(DONE이면 이미 스스로 끝남)
        self.cmd_pub.publish(Twist())
        response.stopped = self.stopped()
        if not response.stopped:
            response.reason = 'NOT_STOPPED'
            return response
        with self.lock:
            self.active, self.session = None, ''
            self.dyn_state, self.dyn_reason = 'IDLE', ''
            self.restart_at = time.monotonic() + RESTART_DELAY_S
        response.accepted, response.reason = True, ''
        self.get_logger().info('[AVOID MUX] dyn episode closed')
        return response

    def destroy_node(self):
        self.stop_proc()
        if self.log_file:
            self.log_file.close()
        super().destroy_node()


def main():
    rclpy.init()
    node = DynSwitch()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
